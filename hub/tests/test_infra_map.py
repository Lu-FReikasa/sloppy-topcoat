"""The infrastructure map (D154): several sources joined by MAC, conclusions marked, contradictions
told; the hub keeps the last good read of each source and never turns a failed one into nothing."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, TEST_DB_URL
from tests.fakenode import FakeNode, eventually, pair, tools_inventory
from tests.users import make_user
from topcoat_hub import infra_map, infra_map_service, machines
from topcoat_hub.infra_map import NodeFacts, mac_of

SWITCH, AP = "AA-BB-CC-DD-EE-01", "AA-BB-CC-DD-EE-02"

TOPOLOGY: dict[str, Any] = {
    "devices": [
        {"mac": SWITCH, "name": "Core", "type": "switch", "clients": 4},
        {
            "mac": AP,
            "name": "AP Living",
            "type": "ap",
            "uplink": {"mac": SWITCH, "port": 8, "speed_mbit": 1000},
        },
    ],
    "networks": [{"name": "Default", "vlan": 1}, {"name": "Servers", "vlan": 30}],
    "profiles": [{"name": "Trunk", "native_vlan": 1, "tagged_vlans": [30, 20]}],
    "ports": [{"switch": SWITCH, "port": 24, "name": "Port24", "profile": "Trunk"}],
    "notes": [],
}


def client_row(mac: str, port: int = 0, vid: int = 30, **kw: Any) -> dict[str, Any]:
    where = (
        {"switchName": "Core", "port": port} if port else {"wireless": True, "apName": "AP Living"}
    )
    return {"mac": mac, "vid": vid, "networkName": f"net{vid}", **where, **kw}


def build(
    clients: list[dict[str, Any]],
    setting: dict[str, Any] | None = None,
    nodes: list[NodeFacts] | None = None,
    topology: dict[str, Any] | None = TOPOLOGY,
) -> dict[str, Any]:
    facts = nodes or []
    view = machines.view(machines.parse(setting), [n.name for n in facts])
    out = infra_map.build([{"topology": topology, "clients": {"items": clients}}], view, facts)
    return {**out, "by": {e["id"]: e for e in out["entries"]}}


def test_cabling_ports_and_vlans_come_from_the_topology() -> None:
    m = build([client_row("11-22-33-44-55-66", 24, name="printer")])
    assert m["by"]["d:aa:bb:cc:dd:ee:02"]["links"][0]["to"] == "d:aa:bb:cc:dd:ee:01"
    assert m["by"]["d:aa:bb:cc:dd:ee:02"]["links"][0]["speed_mbit"] == 1000
    link = m["by"]["c:11:22:33:44:55:66"]["links"][0]
    assert (link["profile"], link["native_vlan"], link["tagged_vlans"]) == ("Trunk", 1, [20, 30])
    # a VLAN without a client is listed too; one the topology does not name gets the client's name
    assert [(n["vlan"], n["name"]) for n in m["networks"]] == [(1, "Default"), (30, "Servers")]


def test_a_node_is_its_client_by_mac_whatever_the_controller_calls_it() -> None:
    node = NodeFacts("tools-alpha", True, ["11:22:33:44:55:66"])
    m = build([client_row("11-22-33-44-55-66", 5, name="old name", ip="10.0.0.5")], nodes=[node])
    alpha = m["by"]["m:alpha"]
    assert alpha["ips"] == ["10.0.0.5"] and alpha["links"][0]["port"] == 5
    assert "c:11:22:33:44:55:66" not in m["by"]


def test_a_machine_without_a_known_card_is_found_by_its_name() -> None:
    node = NodeFacts("tools-alpha", True, [])
    m = build([client_row("11-22-33-44-55-66", 5, hostName="Alpha")], nodes=[node])
    assert m["by"]["m:alpha"]["links"][0]["port"] == 5


def test_a_vm_runs_on_the_machine_at_its_port_and_the_map_says_it_concluded_that() -> None:
    node = NodeFacts("tools-alpha", True, ["11:22:33:44:55:66"])
    m = build(
        [
            client_row("52-54-00-00-00-01", 24, name="web"),
            client_row("11-22-33-44-55-66", 24, name="alpha"),
        ],
        nodes=[node],
    )
    vm = m["by"]["c:52:54:00:00:00:01"]
    assert (vm["kind"], vm["host"], vm["inferred"]) == ("vm", "m:alpha", True)


def test_vms_at_a_port_without_a_known_machine_share_one_unnamed_host() -> None:
    m = build([client_row(f"BC-24-11-00-00-0{i}", 24, name=f"vm{i}") for i in (1, 2)])
    hosts = {e["host"] for e in m["entries"] if e["kind"] == "vm"}
    assert len(hosts) == 1
    host = m["by"][hosts.pop()]
    assert (host["kind"], host["name"], host["inferred"]) == ("host", "", True)
    # one ordinary client at the same port is that host
    m = build(
        [client_row("BC-24-11-00-00-01", 24), client_row("11-22-33-44-55-66", 24, name="pve")]
    )
    assert m["by"]["c:bc:24:11:00:00:01"]["host"] == "c:11:22:33:44:55:66"
    assert m["by"]["c:11:22:33:44:55:66"]["kind"] == "host"


def test_an_arranged_vm_names_the_host_of_the_others_at_its_port() -> None:
    setting = {"machines": [{"key": "big"}, {"key": "db", "kind": "vm", "host": "big"}]}
    m = build(
        [
            client_row("BC-24-11-00-00-01", 24, name="db"),
            client_row("BC-24-11-00-00-02", 24, name="other"),
        ],
        setting,
    )
    assert m["by"]["c:bc:24:11:00:00:02"]["host"] == "m:big"
    assert m["by"]["m:big"]["links"][0]["port"] == 24  # not seen itself, its vm is
    assert m["by"]["m:db"]["host"] == "m:big" and m["by"]["m:db"]["inferred"] is False


def test_a_vm_seen_at_another_port_than_its_host_is_a_warning() -> None:
    setting = {"machines": [{"key": "big"}, {"key": "db", "kind": "vm", "host": "big"}]}
    m = build(
        [
            client_row("11-22-33-44-55-66", 3, name="big"),
            client_row("BC-24-11-00-00-01", 24, name="db"),
        ],
        setting,
    )
    assert [(w["code"], w["name"], w["other"]) for w in m["warnings"]] == [
        ("vm_elsewhere", "db", "big")
    ]
    assert m["by"]["m:db"]["host"] == "m:big"  # what the admin said stays


def test_subnets_are_read_from_the_addresses_and_a_router_belongs_to_both() -> None:
    rows = [client_row(f"11-22-33-44-55-0{i}", ip=f"10.0.30.{i}") for i in (1, 2)]
    rows += [client_row(f"11-22-33-44-66-0{i}", ip=f"10.0.20.{i}", vid=20) for i in (1, 2, 3)]
    rows += [client_row("11-22-33-44-77-01", ip="10.0.50.1", vid=50)]  # one address proves nothing
    rows += [client_row("11-22-33-44-88-01", ip="10.0.20.254", vid=1, name="router")]
    m = build(rows)
    subnets = {n["vlan"]: n["subnet"] for n in m["networks"]}
    assert subnets == {1: None, 20: "10.0.20.0/24", 30: "10.0.30.0/24", 50: None}
    assert m["by"]["c:11:22:33:44:88:01"]["vlans"] == [1, 20]
    assert [w["code"] for w in m["warnings"]] == ["address_elsewhere"]


def test_a_cable_to_a_device_the_controller_does_not_list_is_shown() -> None:
    lone = {"mac": AP, "name": "AP", "type": "ap", "uplink": {"mac": "AA-BB-CC-DD-EE-09"}}
    m = build([], topology={"devices": [lone]})
    other = m["by"]["d:aa:bb:cc:dd:ee:09"]
    assert (other["online"], other["inferred"]) == (False, True)
    assert m["warnings"][0]["code"] == "uplink_unknown"


def test_a_second_tool_node_takes_no_client_off_its_switch() -> None:
    read = {
        "topology": TOPOLOGY,
        "clients": {"items": [client_row("11-22-33-44-55-66", 5, name="printer")]},
    }
    view = machines.view(machines.parse(None), [])
    alone = infra_map.build([read], view, [])
    assert [x["port"] for x in alone["entries"][-1]["links"]] == [5]
    # one that was never read, and one that reads the same controller
    assert infra_map.build([read, {}], view, [])["entries"] == alone["entries"]
    assert infra_map.build([read, read], view, [])["entries"] == alone["entries"]
    # another controller whose switch has the same name: each client hangs on its own
    other = {
        "topology": {"devices": [{"mac": "AA-BB-CC-DD-EE-11", "name": "Core", "type": "switch"}]},
        "clients": {"items": [client_row("11-22-33-44-55-77", 5)]},
    }
    by = {e["id"]: e for e in infra_map.build([read, other], view, [])["entries"]}
    assert by["c:11:22:33:44:55:66"]["links"][0]["to"] == "d:aa:bb:cc:dd:ee:01"
    assert by["c:11:22:33:44:55:77"]["links"][0]["to"] == "d:aa:bb:cc:dd:ee:11"


def test_a_device_that_calls_itself_like_a_machine_seen_by_its_card_stays_a_client() -> None:
    node = NodeFacts("tools-alpha", True, ["11:22:33:44:55:66"])
    rows = [client_row("11-22-33-44-55-66", 5), client_row("11-22-33-44-55-77", 9, name="alpha")]
    m = build(rows, nodes=[node])
    assert m["by"]["m:alpha"]["macs"] == ["11:22:33:44:55:66"]
    assert m["by"]["c:11:22:33:44:55:77"]["links"][0]["port"] == 9


def test_a_laptop_on_wifi_is_its_node() -> None:
    wired, wifi = "11:22:33:44:55:66", "11:22:33:44:55:77"
    network = [{"mac": wired, "kind": "ethernet"}, {"mac": wifi, "kind": "wifi"}, {"kind": "wifi"}]
    macs = infra_map.cards({"hardware": {"network": network}})
    assert macs == [wired, wifi] and infra_map.cards(None) == []
    m = build([client_row(wifi, name="phone")], nodes=[NodeFacts("node-alpha", True, macs)])
    assert m["by"]["m:alpha"]["links"][0]["wireless"] is True
    # a node that names only the idle card: the name still finds the machine
    m = build([client_row(wifi, name="alpha")], nodes=[NodeFacts("node-alpha", True, [wired])])
    assert m["by"]["m:alpha"]["macs"] == [wired, wifi]


def test_a_controller_that_runs_on_a_machine_leaves_it_its_place() -> None:
    mac = "11-22-33-44-55-66"
    ctl = {"mac": mac, "name": "Controller", "type": "Omada Controller"}
    node = NodeFacts("tools-alpha", True, [mac])
    topology = {"devices": [*TOPOLOGY["devices"], ctl]}
    m = build([client_row(mac, 5, ip="10.0.0.5")], nodes=[node], topology=topology)
    assert m["by"]["m:alpha"]["links"][0]["port"] == 5
    assert m["by"]["d:11:22:33:44:55:66"]["host"] == "m:alpha"
    # a machine without a node, found by its name
    setting = {"machines": [{"key": "nas", "name": "NAS"}]}
    m = build([client_row(mac, 5, name="nas")], setting, topology=topology)
    assert (m["by"]["m:nas"]["links"][0]["port"], m["by"]["m:nas"]["macs"]) == (5, [mac_of(mac)])
    assert m["by"]["d:11:22:33:44:55:66"]["host"] == "m:nas"
    # any other name leaves it an entry of its own
    m = build([client_row(mac, 5, name="oc200")], setting, topology=topology)
    assert m["by"]["d:11:22:33:44:55:66"]["links"][0]["port"] == 5


@pytest.mark.parametrize("junk", [None, {}, {"devices": "x", "ports": [1]}, {"devices": [{}]}])
def test_an_answer_of_another_shape_never_breaks_the_map(junk: Any) -> None:
    assert build([{"mac": 5}, {"mac": "11-22-33-44-55-66", "vid": "x"}], topology=junk)["entries"]


# --- the service ------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def no_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(infra_map_service, "READ_COOLDOWN_SECONDS", 0.0)


def omada_node(client: TestClient, connect: Any, *names: str) -> FakeNode:
    node_id, key = pair(client, "tools-alpha", role="tools")
    node = connect(node_id, key)
    node.inventory = tools_inventory(extra=names)
    for cap in node.inventory["capabilities"]:
        if cap["name"] in ("omada.clients", "omada.devices"):
            cap["input_schema"]["properties"]["limit"] = {"type": "integer"}
    node.capability_answers["omada.topology"] = TOPOLOGY
    node.capability_answers["omada.devices"] = {"items": [], "truncated": False}
    node.capability_answers["omada.clients"] = {
        "items": [client_row("11-22-33-44-55-66", 5, name="printer")],
        "truncated": False,
    }
    node.handshake()
    node.serve()

    def stored() -> None:
        assert client.get("/api/infra-map", headers=AUTH).json()["sources"]

    eventually(stored)
    return node


def refresh(client: TestClient) -> dict[str, Any]:
    r = client.post("/api/infra-map/refresh", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def states(m: dict[str, Any]) -> dict[str, str]:
    return {s["part"]: s["state"] for s in m["sources"]}


ALL = ("omada.topology", "omada.devices", "omada.clients")


def test_a_failed_read_keeps_the_last_map_and_says_so(client: TestClient, connect: Any) -> None:
    node = omada_node(client, connect, *ALL)
    first = refresh(client)
    assert states(first) == {"topology": "ok", "devices": "ok", "clients": "ok"}
    node.capability_answers["omada.clients"] = {
        "error": {"code": "capability_failed", "message": "controller down"}
    }
    again = refresh(client)
    assert states(again)["clients"] == "failed"
    assert next(s for s in again["sources"] if s["part"] == "clients")["error"] == "controller down"
    assert again["entries"] == first["entries"]


def test_an_older_node_build_gives_a_map_without_cabling(client: TestClient, connect: Any) -> None:
    omada_node(client, connect, "omada.devices", "omada.clients")
    m = refresh(client)
    assert states(m)["topology"] == "not_offered"
    assert any(e["name"] == "printer" for e in m["entries"])


def test_a_client_list_too_long_for_one_answer_is_asked_for_shorter(
    client: TestClient, connect: Any
) -> None:
    node = omada_node(client, connect, *ALL)
    full = node.capability_answers["omada.clients"]
    too_large = {"error": {"code": "capability_failed", "message": "larger than this node sends"}}
    node.capability_answers["omada.clients"] = lambda i: (
        too_large if i["limit"] == 200 else {**full, "truncated": True}
    )
    clients = next(s for s in refresh(client)["sources"] if s["part"] == "clients")
    assert (clients["state"], clients["truncated"]) == ("ok", True)


def test_only_an_admin_sees_the_map(client: TestClient) -> None:
    _, other = make_user(TEST_DB_URL, "someone")
    assert client.get("/api/infra-map", headers=other).status_code == 403
    assert client.post("/api/infra-map/refresh", headers=other).status_code == 403
