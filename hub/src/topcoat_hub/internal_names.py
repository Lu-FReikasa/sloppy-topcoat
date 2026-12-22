"""The names of the person's own network that must not reach the internet (D112 as amended
2026-12-22).

An employee's result reaches the chat in full, machine names included, so a model that has read it
could write such a name into a web query. The guard of the web tools (``web_access.guard``) knew
the nodes and the users of the hub. This module adds what a result can name besides them:

* the **machines** behind the nodes (``machines`` setting): the key a node name points at
  (``tools-cellar`` runs on ``cellar``) and the display name;
* the hosts that only a result named (:func:`hosts_in`): a computer without a node, written where
  only a host stands (``nas7.lan``, ``root@pve1``, ``\\\\nas7\\share``, ``http://pve1:8006``).

A name is found in whatever way it is written (:func:`named`): other separators, behind a dot or an
underscore, percent-encoded. A word that is no name of its own (``laptop``, ``server``) or the name
of public software (``jellyfin.lan``, a container of the inventory) is left out: refusing it would
end every search about that software and protect nothing.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import unquote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import machines
from topcoat_hub.chat_store import get_hub_setting
from topcoat_hub.models import InventoryItem, Node, ProjectNode
from topcoat_hub.redaction import PRIVATE_TLDS
from topcoat_hub.result_forms import RESULT_TYPES

MIN_NAME = 3
# words that name a kind of machine, a role or a vendor, not one machine of the person
_GENERIC = """amd arm intel nvidia apple linux windows win10 win11 macos android debian ubuntu
    fedora unraid proxmox synology truenas docker podman kubernetes laptop notebook desktop
    tower rechner computer server client host hostname localhost machine maschine node nodes
    tools tool dev test prod main local lan wan home office router switch gateway firewall modem
    printer nas gpu cpu www mail smtp imap ftp ssh dns dhcp vpn proxy api app web admin root
    user users git status media backup storage cloud unknown none null true false sha256 latest
    config fritz"""
GENERIC = frozenset(_GENERIC.split())
# self-hosted software that is often its own host name; public, so a search may name it
_SOFTWARE = """adguard audiobookshelf authelia authentik bazarr bitwarden caddy calibre
    calibreweb emby esphome forgejo frigate gitea gitlab grafana guacamole homeassistant homarr
    homepage immich influxdb jackett jellyfin jellyseerr keycloak kuma lidarr llamaserver loki
    mariadb mosquitto mqtt mysql navidrome nextcloud nginx nginxproxymanager nodered ollama
    openwebui opnsense overseerr paperless paperlessngx pfsense photoprism pihole plex portainer
    postgres postgresql prometheus prowlarr qbittorrent qdrant radarr redis sabnzbd searxng
    sonarr syncthing tautulli topcoat traefik transmission uptimekuma vaultwarden vikunja
    watchtower wireguard zigbee2mqtt"""
SOFTWARE = frozenset(_SOFTWARE.split())
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?"
# where only a host stands, whatever it is called
_HOST_PLACES = (
    re.compile(rf"(?<![\w@/\-])[\w.\-]{{1,64}}@({_LABEL})(?![\w\-]|\.\w)"),  # root@pve1
    re.compile(rf"(?<![\\\w])\\\\({_LABEL})\\"),  # \\nas7\share
)
# where a container or a word of the sentence can stand too: only a name with a digit or a hyphen
_LOOSE_PLACES = (
    re.compile(rf"(?i)\b[a-z][a-z0-9+.\-]*://({_LABEL})(?=[:/\s]|$)"),
    re.compile(
        rf"(?i)\b(?:host(?:name)?|machine|computer|rechner|maschine|pc)\b[ \t]*[:=]?[ \t]*"
        rf"[\"'`„“”*]*({_LABEL})(?![\w\-]|\.\w)"
    ),
)
_VERSION = re.compile(r"(?i)^v?\d+(?:[a-z]\d*)?$")
_SEPARATORS = re.compile(r"[-_.\s]+")
# an address of the own network written with other separators ("10-0-0-12"): the redaction layer
# knows the dotted form
_LAN_ADDRESS = re.compile(
    r"(?<![\d.])(?:10(?:[-_]\d{1,3}){3}|192[-_]168(?:[-_]\d{1,3}){2}"
    r"|172[-_](?:1[6-9]|2\d|3[01])(?:[-_]\d{1,3}){2})(?!\d)"
)


def _flat(name: str) -> str:
    return _SEPARATORS.sub("", name).lower()


def is_name(name: str) -> bool:
    """Does this word name one machine of the person, rather than a kind of machine, a version or
    public software?"""
    flat = _flat(name)
    return (
        len(flat) >= MIN_NAME
        and any(c.isalpha() for c in flat)
        and not _VERSION.match(flat)
        and flat not in GENERIC
        and flat not in SOFTWARE
    )


def _distinct(name: str) -> bool:
    return "-" in name or any(c.isdigit() for c in name)


def hosts_in(text: str, domains: Iterable[str] = ()) -> set[str]:
    """The host names ``text`` writes in a place where only a host stands, in lower case."""
    zones = [*PRIVATE_TLDS, *(d.strip().lower().strip(".") for d in domains if d.strip())]
    ends = "|".join(re.escape(z) for z in sorted(set(zones), key=lambda z: (-len(z), z)))
    own = re.compile(rf"(?i)(?<![\w.\-])((?:{_LABEL}\.)+)(?:{ends})(?![\w\-])")
    found = {label for m in own.finditer(text) for label in m.group(1).split(".") if label}
    for place in _HOST_PLACES:
        found |= {m.group(1) for m in place.finditer(text)}
    for place in _LOOSE_PLACES:
        found |= {m.group(1) for m in place.finditer(text) if _distinct(m.group(1))}
    return {f.lower() for f in found if is_name(f)}


def machine_names(raw: Any, nodes: Iterable[str]) -> set[str]:
    """The machines behind the nodes as people call them: keys and display names."""
    mapping = machines.load(raw)
    out = {mapping.assign.get(n) or machines.default_key(n) for n in nodes}
    for m in mapping.machines.values():
        out |= {m.key, m.name}
    return {n for n in out if is_name(n)}


def plain(text: str) -> str:
    """``text`` without the ways to write a name so that a comparison misses it: percent-encoding,
    look-alike characters, invisible ones."""
    for _ in range(3):
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    text = unicodedata.normalize("NFKC", text)
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def named(text: str, hosts: Iterable[str]) -> bool:
    """Does ``text`` name one of ``hosts``, with whatever separators and next to whatever sign?"""
    for host in hosts:
        parts = [re.escape(p) for p in _SEPARATORS.split(host) if p]
        if len(_flat(host)) < MIN_NAME or not parts:
            continue
        pattern = r"(?<![^\W_])" + r"[-_.+\s]*".join(parts) + r"(?![^\W_])"
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


def lan_address(text: str) -> bool:
    return _LAN_ADDRESS.search(text) is not None


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


class ResultHosts:
    """The hosts the results of one person name, kept per person and read on: a web call looks
    only at the results filed since the last one."""

    # rows become visible at their commit, later than their time: the newest ones are read again
    OVERLAP = timedelta(minutes=10)

    def __init__(self, domains: Iterable[str] = ()) -> None:
        self.domains = tuple(domains)
        self._known: dict[uuid.UUID, tuple[datetime | None, set[str]]] = {}

    async def of(self, db: AsyncSession, user_id: uuid.UUID) -> set[str]:
        since, known = self._known.get(user_id, (None, set()))
        query = select(ProjectNode.created_at, ProjectNode.payload).where(
            ProjectNode.user_id == user_id, ProjectNode.message_type.in_(RESULT_TYPES)
        )
        if since is not None:
            query = query.where(ProjectNode.created_at > since - self.OVERLAP)
        found = set(known)
        for created, payload in (await db.execute(query)).all():
            for text in _strings(payload):
                found |= hosts_in(text, self.domains)
            since = created if since is None else max(since, created)
        self._known[user_id] = (since, found)
        return found


async def read(db: AsyncSession, results: ResultHosts, user_id: uuid.UUID | None) -> set[str]:
    """The names besides the nodes' own: the machines, and what this person's results name."""
    nodes = list(await db.scalars(select(Node.name)))
    out = machine_names(await get_hub_setting(db, machines.SETTING_KEY), nodes)
    if user_id is not None:
        learned = await results.of(db, user_id)
        if learned:  # a container's name is software, also where a result wrote it as a host
            items = {_flat(n) for n in await db.scalars(select(InventoryItem.name).distinct())}
            out |= {n for n in learned if _flat(n) not in items}
    return out
