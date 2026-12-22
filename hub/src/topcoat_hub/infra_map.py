"""The infrastructure map (D154): one picture from what several sources know.

A pure function from the last good reads to entries and networks. The sources are the Omada
controller (devices, cabling, clients, VLANs), the machines an admin arranged and the network cards
the nodes report. The MAC address joins them; a name only where no MAC does.

What the map concludes on its own is marked (``inferred``): a virtual machine by the address range
its hypervisor hands out, its host by the switch port both hang on, a subnet by the addresses in a
VLAN. Sources that contradict each other become a warning, never a silent choice."""

from __future__ import annotations

import ipaddress
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

# The address ranges hypervisors hand out to virtual network cards.
VM_PREFIXES = {
    "52:54:00": "QEMU/KVM",
    "bc:24:11": "Proxmox",
    "00:0c:29": "VMware",
    "00:50:56": "VMware",
    "00:15:5d": "Hyper-V",
    "08:00:27": "VirtualBox",
    "00:16:3e": "Xen",
}
CONTAINER_PREFIX = "02:42:"  # Docker's own networks (macvlan, ipvlan)
CONTROLLER = "omada controller"
DEVICE_KINDS = {"switch": "switch", "ap": "ap", "gateway": "gateway"}

Port = tuple[str, int]  # a switch's entry id and its port


def mac_of(value: Any) -> str | None:
    """``AA-BB-…`` as ``aa:bb:…``, or None when it is no MAC address."""
    if not isinstance(value, str):
        return None
    digits = value.replace("-", "").replace(":", "").lower()
    if len(digits) != 12 or any(c not in "0123456789abcdef" for c in digits):
        return None
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def _text(value: Any) -> str | None:
    return value.strip()[:120] or None if isinstance(value, str) else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _rows(output: Any, key: str) -> list[dict[str, Any]]:
    rows = output.get(key) if isinstance(output, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


@dataclass
class Entry:
    id: str
    kind: str  # switch | ap | gateway | controller | host | vm | container | client
    name: str
    online: bool | None = None  # None: no source says
    host: str | None = None  # the entry a virtual machine or a program runs on
    inferred: bool = False  # kind or host is the map's own conclusion
    model: str | None = None
    macs: list[str] = field(default_factory=list)
    ips: list[str] = field(default_factory=list)
    vlans: set[int] = field(default_factory=set)
    links: list[dict[str, Any]] = field(default_factory=list)
    nodes: list[str] = field(default_factory=list)  # Topcoat's services on it
    machine: str | None = None  # its key in the machines setting

    def view(self) -> dict[str, Any]:
        return {**self.__dict__, "vlans": sorted(self.vlans)}

    def ports(self) -> set[Port]:
        return {(x["to"], x["port"]) for x in self.links if x["port"] and not x["wireless"]}


def cards(inventory: Any) -> list[str]:
    """The MAC addresses of every network card a node reported, the wireless ones too."""
    hardware = inventory.get("hardware") if isinstance(inventory, dict) else None
    return [mac for i in _rows(hardware, "network") if (mac := mac_of(i.get("mac")))]


@dataclass(frozen=True)
class NodeFacts:
    name: str
    online: bool
    macs: list[str]


@dataclass
class _Build:
    entries: dict[str, Entry] = field(default_factory=dict)
    networks: dict[int, dict[str, Any]] = field(default_factory=dict)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    by_mac: dict[str, Entry] = field(default_factory=dict)
    # a device's name -> its entry; None when two devices share the name. One controller's names: a
    # client says only the name of its switch, so each tool node's read has its own
    device_names: dict[str, Entry | None] = field(default_factory=dict)
    ports: dict[Port, dict[str, Any]] = field(default_factory=dict)  # what the port carries

    def add(self, entry: Entry) -> Entry:
        self.entries[entry.id] = entry
        for mac in entry.macs:
            self.by_mac.setdefault(mac, entry)
        return entry

    def warn(self, code: str, entry: Entry, other: str | None = None) -> None:
        self.warnings.append({"code": code, "entry": entry.id, "name": entry.name, "other": other})

    def network(self, vlan: int, name: str | None) -> None:
        net = self.networks.setdefault(vlan, {"vlan": vlan, "name": None, "subnet": None})
        net["name"] = net["name"] or name

    def link(self, to: Entry, port: int | None, **more: Any) -> dict[str, Any]:
        carries = self.ports.get((to.id, port or 0), {})
        return {
            "to": to.id,
            "port": port,
            "wireless": False,
            "ssid": None,
            "speed_mbit": None,
            "profile": carries.get("profile"),
            "native_vlan": carries.get("native_vlan"),
            "tagged_vlans": carries.get("tagged_vlans", []),
            **more,
        }


def _devices(b: _Build, topology: Any, devices: Any) -> None:
    """The switches, access points and gateways, and what hangs on what."""
    for row in (*_rows(topology, "devices"), *_rows(devices, "items")):
        mac = mac_of(row.get("mac"))
        if mac is None:
            continue
        entry = b.by_mac.get(mac)
        if entry is None:
            kind = str(row.get("type") or "").lower()
            kind = "controller" if kind == CONTROLLER else DEVICE_KINDS.get(kind, "client")
            name = _text(row.get("name")) or mac
            entry = b.add(Entry(f"d:{mac}", kind, name, macs=[mac]))
        entry.model = entry.model or _text(row.get("model"))
        ip = _text(row.get("ip"))
        if ip and ip not in entry.ips:
            entry.ips.append(ip)
        status = _int(row.get("status"))  # only omada.devices says it: 0 is disconnected
        if status is not None:
            entry.online = status != 0
        elif entry.online is None:
            entry.online = True  # the topology lists what is connected


def _device_names(b: _Build, topology: Any, devices: Any) -> None:
    """The names this read's clients call its devices by."""
    b.device_names = {}
    for row in (*_rows(topology, "devices"), *_rows(devices, "items")):
        entry, name = b.by_mac.get(mac_of(row.get("mac")) or ""), _text(row.get("name"))
        if entry is None or name is None:
            continue
        key = name.casefold()
        b.device_names[key] = entry if b.device_names.get(key, entry) is entry else None


def _vlans(b: _Build, topology: Any) -> None:
    for net in _rows(topology, "networks"):
        vlan = _int(net.get("vlan"))
        if vlan:
            b.network(vlan, _text(net.get("name")))
    profiles = {p.get("name"): p for p in _rows(topology, "profiles")}
    for row in _rows(topology, "ports"):
        switch, port = b.by_mac.get(mac_of(row.get("switch")) or ""), _int(row.get("port"))
        profile = profiles.get(row.get("profile"))
        if switch is None or port is None or profile is None:
            continue
        tagged = profile.get("tagged_vlans")
        b.ports[(switch.id, port)] = {
            "profile": _text(profile.get("name")),
            "native_vlan": _int(profile.get("native_vlan")),
            "tagged_vlans": sorted(v for v in tagged if _int(v))
            if isinstance(tagged, list)
            else [],
        }


def _connect(entry: Entry, link: dict[str, Any]) -> None:
    """Add a link once: two tool nodes may read the same controller."""
    if link not in entry.links:
        entry.links.append(link)


def _uplinks(b: _Build, topology: Any) -> None:
    for row in _rows(topology, "devices"):
        entry, up = b.by_mac.get(mac_of(row.get("mac")) or ""), row.get("uplink")
        if entry is None or not isinstance(up, dict):
            continue
        mac = mac_of(up.get("mac"))
        if mac is None or mac in entry.macs:
            continue
        to = b.by_mac.get(mac)
        if to is None:  # the controller names the other end of a cable but does not list it
            to = b.add(Entry(f"d:{mac}", "switch", mac, online=False, inferred=True, macs=[mac]))
            b.warn("uplink_unknown", entry, mac)
        speed = _int(up.get("speed_mbit"))
        _connect(entry, b.link(to, _int(up.get("port")), speed_mbit=speed))


def _leave_card(b: _Build, mac: str, machine: Entry) -> None:
    """A controller with a machine's address is a program on it: the card is the machine's."""
    device = b.by_mac.get(mac)
    if device is not None and device.kind == "controller":
        device.host, device.inferred = machine.id, True
        b.by_mac[mac] = machine


def _machines(
    b: _Build, view: dict[str, Any], nodes: dict[str, NodeFacts], seen: set[str]
) -> dict[str, Entry]:
    """The arranged machines with the network cards of the nodes on them. Returns those with no
    card among the clients (``seen``: their MACs), by name (casefolded)."""
    names: dict[str, Entry] = {}
    for m in view["machines"]:
        on = [nodes[n] for n in m["nodes"] if n in nodes]
        entry = Entry(
            f"m:{m['key']}",
            "vm" if m["kind"] == "vm" else "host",
            m["name"],
            online=any(n.online for n in on) if on else None,
            host=f"m:{m['host']}" if m["host"] else None,
            macs=sorted({mac for n in on for x in n.macs if (mac := mac_of(x))}),
            nodes=[n.name for n in on],
            machine=m["key"],
        )
        for mac in entry.macs:
            _leave_card(b, mac, entry)
        b.add(entry)
        if not seen.intersection(entry.macs):  # one seen by its card is never found by a name too
            names[m["name"].casefold()] = names[m["key"]] = entry
    return names


def _kind_of(mac: str) -> str:
    if mac[:8] in VM_PREFIXES:
        return "vm"
    return "container" if mac.startswith(CONTAINER_PREFIX) else "client"


def _clients(b: _Build, clients: Any, machines: dict[str, Entry]) -> None:
    for row in _rows(clients, "items"):
        mac = mac_of(row.get("mac"))
        if mac is None:
            continue
        name = _text(row.get("name")) or _text(row.get("hostName")) or mac
        entry = b.by_mac.get(mac)
        if entry is None or entry.kind == "controller":
            # a machine without a node, or whose node does not report the card in use (a container
            # on a NAS, a card without Wake-on-LAN): by name
            called = [str(row.get(k) or "").casefold() for k in ("name", "hostName")]
            machine = next((machines[c] for c in called if c in machines), None)
            if machine is not None:
                _leave_card(b, mac, machine)
                machine.macs.append(mac)
                b.by_mac[mac] = entry = machine
        if entry is None:
            kind = _kind_of(mac)
            entry = b.add(Entry(f"c:{mac}", kind, name, inferred=kind != "client", macs=[mac]))
        entry.online = True
        ip, vlan = _text(row.get("ip")), _int(row.get("vid"))
        if ip and ip not in entry.ips:
            entry.ips.append(ip)
        if vlan:
            entry.vlans.add(vlan)
            b.network(vlan, _text(row.get("networkName")))
        wireless = row.get("wireless") is True
        at = _text(row.get("apName" if wireless else "switchName"))
        to = b.device_names.get(at.casefold()) if at else None
        if to is not None and to is not entry:
            port = None if wireless else _int(row.get("port"))
            _connect(entry, b.link(to, port, wireless=wireless, ssid=_text(row.get("ssid"))))


def _hosts_by_port(b: _Build) -> None:
    """Who runs on whom, where nobody said it: a virtual machine hangs on its host's switch port."""
    for e in b.entries.values():
        host = b.entries.get(e.host or "")
        if e.kind == "vm" and host is not None and not host.links and e.links:
            host.links = [dict(x) for x in e.links]  # the host itself is not seen, its vm is
            host.online = True
    at: dict[Port, set[str]] = {}
    for e in b.entries.values():
        for port in e.ports() if e.kind == "host" else ():
            at.setdefault(port, set()).add(e.id)
    guests = [e for e in b.entries.values() if e.kind in ("vm", "container", "controller")]
    for e in guests:
        if e.host is not None:
            seen = b.entries[e.host].ports()
            if e.ports() and seen and not e.ports() & seen:
                b.warn("vm_elsewhere", e, b.entries[e.host].name)
            continue
        for port in sorted(e.ports()):
            hosts = at.get(port, set())
            if not hosts and e.kind == "vm":
                hosts = at[port] = {_host_at(b, port).id}
            if len(hosts) == 1:
                e.host, e.inferred = next(iter(hosts)), True
                break


def _host_at(b: _Build, port: Port) -> Entry:
    """The unnamed host behind a port with virtual machines: the one ordinary client there, or an
    entry of its own."""
    plain = [e for e in b.entries.values() if e.kind == "client" and port in e.ports()]
    if len(plain) == 1:
        plain[0].kind, plain[0].inferred = "host", True
        return plain[0]
    switch = b.entries[port[0]]
    host = b.add(Entry(f"h:{port[0]}:{port[1]}", "host", "", online=True, inferred=True))
    host.links.append(b.link(switch, port[1]))
    return host


def _subnets(b: _Build) -> None:
    """A VLAN's subnet as its addresses show it: the /24 most of them are in, two at least. The
    controller knows subnets only where it is the router too."""
    prefixes: dict[int, Counter[str]] = {}
    for e in b.entries.values():
        if len(e.vlans) != 1:
            continue
        for ip in e.ips:
            try:
                net = str(ipaddress.IPv4Network(f"{ip}/24", strict=False))
            except ValueError:
                continue
            prefixes.setdefault(next(iter(e.vlans)), Counter())[net] += 1
    owner: dict[str, int] = {}
    for vlan, found in prefixes.items():
        net, n = found.most_common(1)[0]
        if n >= 2 and n * 2 > found.total():
            b.networks[vlan]["subnet"] = net
            owner[net] = vlan
    for e in list(b.entries.values()):
        for ip in e.ips:
            for net, vlan in owner.items():
                if e.vlans and vlan not in e.vlans and _inside(ip, net):
                    # a router, or a machine with several cards: the controller names one VLAN only
                    e.vlans.add(vlan)
                    b.warn("address_elsewhere", e, ip)


def _inside(ip: str, net: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(net)
    except ValueError:
        return False


def build(
    reads: list[dict[str, Any]], machines: dict[str, Any], nodes: list[NodeFacts]
) -> dict[str, Any]:
    """The map. ``reads``: per tool node the last good outputs (``topology``, ``devices``,
    ``clients``; each may be missing). ``machines``: :func:`topcoat_hub.machines.view`."""
    b = _Build()
    for read in reads:
        _devices(b, read.get("topology"), read.get("devices"))
        _vlans(b, read.get("topology"))
        _uplinks(b, read.get("topology"))
    macs = (mac_of(r.get("mac")) for read in reads for r in _rows(read.get("clients"), "items"))
    known = _machines(b, machines, {n.name: n for n in nodes}, {m for m in macs if m})
    for read in reads:
        _device_names(b, read.get("topology"), read.get("devices"))
        _clients(b, read.get("clients"), known)
    _hosts_by_port(b)
    _subnets(b)
    return {
        "entries": [e.view() for e in b.entries.values()],
        "networks": [b.networks[v] for v in sorted(b.networks)],
        "warnings": b.warnings,
    }
