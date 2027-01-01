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
underscore, spelled out, encoded. A word that is no name of its own (``laptop``, ``server``) or the
name of public software (``jellyfin.lan``, a container of the inventory) is left out: refusing it
would end every search about that software and protect nothing.
"""

from __future__ import annotations

import base64
import binascii
import html
import re
import unicodedata
import uuid
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import unquote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import machines, tool_groups
from topcoat_hub.chat_store import get_hub_setting
from topcoat_hub.models import InventoryItem, Message, Node, Order, ProjectNode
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
    config fritz default cluster svc pod service services metadata settings hosts jail
    macbook iphone ipad raspberrypi alpha beta next canary stable edge nightly snapshot"""
GENERIC = frozenset(_GENERIC.split())
# self-hosted software that is often its own host name; public, so a search may name it
_SOFTWARE = """adguard audiobookshelf authelia authentik bazarr bitwarden caddy calibre
    calibreweb emby esphome forgejo frigate gitea gitlab grafana guacamole homeassistant homarr
    homepage immich influxdb jackett jellyfin jellyseerr keycloak kuma lidarr llamaserver loki
    mariadb mosquitto mqtt mysql navidrome nextcloud nginx nginxproxymanager nodered ollama
    openwebui opnsense overseerr paperless paperlessngx pfsense photoprism pihole plex portainer
    postgres postgresql prometheus prowlarr qbittorrent qdrant radarr redis sabnzbd searxng
    sonarr syncthing tautulli topcoat traefik transmission uptimekuma vaultwarden vikunja
    watchtower wireguard zigbee2mqtt google amazonaws azure compose dockercompose
    octopi macbookpro macbookair"""
SOFTWARE = frozenset(_SOFTWARE.split())
# hardware and models a sentence puts behind "PC" or "machine" ("this PC i9-14900K runs hot")
_PRODUCT = re.compile(
    r"(?i)^(?:core)?i[3579](?:\d{3,5}[a-z]{0,2})?$|^(?:rtx|gtx|rx|ryzen|epyc|xeon|ddr|pcie?|usb|sata|"
    r"nvme|cuda|rocm|x86|x64|amd64|arm64|aarch64|armv|qwen|llama|gemma|mistral|deepseek|phi|gpt|"
    r"python|m[1-5](?:pro|max|ultra)?$)[a-z0-9]*$"
)
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?"
# where only a host stands, whatever it is called
_HOST_PLACES = (
    re.compile(rf"(?<![\w@/\-])[\w.\-]{{1,64}}@({_LABEL})(?![\w\-]|\.\w)"),  # root@pve1
    re.compile(rf"(?<![\\\w])\\\\({_LABEL})\\"),  # \\nas7\share
)
# where a container or a word of the sentence can stand too: only a name with a digit or a hyphen
_LOOSE_PLACES = (
    re.compile(rf"(?i)\b[a-z][a-z0-9+.\-]{{0,15}}://({_LABEL})(?=[:/\s]|$)"),
    re.compile(
        rf"(?i)\b(?:host(?:name)?|machine|computer|rechner|maschine|pc)\b[ \t]*[:=]?[ \t]*"
        rf"[\"'`„“”*]*({_LABEL})(?![\w\-]|\.\w)"
    ),
)
_EVIDENCE = re.compile(r"#E\d")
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


def _own_citation(text: str, m: re.Match[str]) -> bool:
    """``knowledge.read@knowledge#E3``: how the hub writes the source of one of its own views
    (message_result), not a user at a machine. A server's citation keeps naming the server."""
    if not _EVIDENCE.match(text, m.end(1)):
        return False
    capability, _, view = m.group().partition("@")
    view = view.lower()
    if "." not in capability:
        return False
    return view in tool_groups.HUB_VIEWS or capability.split(".")[0].lower() == view


def hosts_in(text: str, domains: Iterable[str] = ()) -> set[str]:
    """The host names ``text`` writes in a place where only a host stands, in lower case."""
    zones = [*PRIVATE_TLDS, *(d.strip().lower().strip(".") for d in domains if d.strip())]
    ends = "|".join(re.escape(z) for z in sorted(set(zones), key=lambda z: (-len(z), z)))
    own = re.compile(rf"(?i)(?<![\w.\-])((?:{_LABEL}\.)+)(?:{ends})(?![\w\-]|\.\w)")
    found = {label for m in own.finditer(text) for label in m.group(1).split(".") if label}
    for place in _HOST_PLACES:
        found |= {m.group(1) for m in place.finditer(text) if not _own_citation(text, m)}
    for place in _LOOSE_PLACES:
        found |= {
            m.group(1)
            for m in place.finditer(text)
            if _distinct(m.group(1)) and not _PRODUCT.match(_flat(m.group(1)))
        }
    return {f.lower() for f in found if is_name(f)}


def machine_names(raw: Any, nodes: Iterable[str]) -> set[str]:
    """The machines behind the nodes as people call them: keys and display names."""
    mapping = machines.load(raw)
    out = {mapping.assign.get(n) or machines.default_key(n) for n in nodes}
    for m in mapping.machines.values():
        out |= {m.key, m.name}
    return {n for n in out if is_name(n)}


_DOT_IN_BRACKETS = re.compile(r"[\[({]\s*\.\s*[\])}]")  # 10[.]0[.]0[.]7
_SPELLED = re.compile(r"(?<![^\W_])[^\W_](?:[-_.+\s][^\W_]){2,}(?![^\W_])")  # p-v-e-1
_ENCODED = re.compile(r"(?<![A-Za-z0-9+/_\-])[A-Za-z0-9+/_\-]{4,}={0,2}")
MAX_DECODES = 20  # layers of percent-encoding or entities; each one shortens the text


def _decoded(token: str) -> str:
    """What a word says when it is hex or base64 of plain text, else nothing."""
    raw = token.rstrip("=")
    for read in (
        bytes.fromhex,
        lambda t: base64.b64decode(t + "=" * (-len(t) % 4), altchars=b"-_", validate=True),
        lambda t: base64.b64decode(t + "=" * (-len(t) % 4), validate=True),
    ):
        try:
            said = read(raw).decode()
        except (ValueError, binascii.Error):
            continue
        if len(said) >= MIN_NAME and said.isprintable():
            return said
    return ""


def plain(text: str) -> str:
    """``text`` without the ways to write a name so that a comparison misses it: percent-encoding,
    entities, look-alike characters, invisible ones; behind it what its spelled-out (``p-v-e-1``),
    hex and base64 words say. It finds the usual ways to write a name, not a cipher."""
    for _ in range(MAX_DECODES):
        decoded = html.unescape(unquote(text))
        if decoded == text:
            break
        text = decoded
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = _DOT_IN_BRACKETS.sub(".", text)
    more = [re.sub(r"[-_.+\s]", "", m.group()) for m in _SPELLED.finditer(text)]
    more += [said for m in _ENCODED.finditer(text) if (said := _decoded(m.group()))]
    return " ".join([text, *more])


# where a name may be written apart: at its own separators, and between letters and digits
# ("pve 1", as a spoken question is written down)
_APART = re.compile(r"[-_.\s]+|(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")


def named(text: str, hosts: Iterable[str]) -> bool:
    """Does ``text`` name one of ``hosts``, with whatever separators and next to whatever sign?"""
    for host in hosts:
        parts = [re.escape(p) for p in _APART.split(host) if p]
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
    only at the results filed since the last one. The answers in the conversations that handed the
    orders on count too: a report stays there when its result was deleted."""

    # rows become visible at their commit, later than their time: the newest ones are read again
    OVERLAP = timedelta(minutes=10)

    def __init__(self, domains: Iterable[str] = ()) -> None:
        self.domains = tuple(domains)
        self._known: dict[uuid.UUID, tuple[datetime | None, set[str]]] = {}

    async def of(self, db: AsyncSession, user_id: uuid.UUID) -> set[str]:
        since, known = self._known.get(user_id, (None, set()))
        results = select(ProjectNode.created_at, ProjectNode.payload).where(
            ProjectNode.user_id == user_id, ProjectNode.message_type.in_(RESULT_TYPES)
        )
        asked_from = select(Order.conversation_id).where(
            Order.user_id == user_id, Order.conversation_id.is_not(None)
        )
        answers = select(Message.created_at, Message.content).where(
            Message.user_id == user_id,
            Message.role == "assistant",
            Message.conversation_id.in_(asked_from),
        )
        if since is not None:
            results = results.where(ProjectNode.created_at > since - self.OVERLAP)
            answers = answers.where(Message.created_at > since - self.OVERLAP)
        found = set(known)
        newest = since
        for query in (results, answers):
            for created, said in (await db.execute(query)).all():
                for text in _strings(said):
                    found |= hosts_in(text, self.domains)
                newest = created if newest is None else max(newest, created)
        self._known[user_id] = (newest, found)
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
