"""The "open this place" card (D139 item 4): Administration names a file, the lines and the lines
instead; the hub finds them with the person's own read, and the click only goes there."""

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.conftest import AUTH
from tests.fakenode import FakeNode, eventually, pair, tools_inventory
from tests.test_tools import set_config
from topcoat_hub import place_proposals as pp
from topcoat_hub.models import DEV_ADMIN_ID, AgentProposal, ToolCall
from topcoat_hub.proposals import content_hash
from topcoat_hub.tools import Caller

PATH = "/srv/web/config.yml"
FILE = "server:\r\n  port: 8080\r\n  host: web\r\n\r\ncache:\r\n  size: 10\r\n  host: web\r\n"


def caller(application: str | None = "admin", admin: bool = True) -> Caller:
    return Caller(DEV_ADMIN_ID, admin, "agent", application)


def call(client: TestClient, fn: Any, *args: Any, **kw: Any) -> Any:
    return client.portal.call(lambda: fn(*args, **kw))


@pytest.fixture
def reader(client: TestClient, connect) -> tuple[str, FakeNode]:
    """A connected node whose files the person may read, with one file in a saved folder."""
    node_id, key = pair(client, "node-amd", role="tools")
    node = connect(node_id, key)
    node.inventory = tools_inventory(files=True)
    number = {"type": "integer"}
    node.inventory["capabilities"].append(
        {
            "name": "files.read",
            "description": "files.read (test)",
            "read_only": True,
            "input_schema": {
                "type": "object",
                "additionalProperties": False,
                "required": ["path"],
                "properties": {"path": {"type": "string"}, "offset": number, "limit": number},
            },
        }
    )

    def read(args: dict[str, Any]) -> dict[str, Any]:
        if args["path"] != PATH:
            return {"error": {"code": "denied", "message": "not inside a folder released"}}
        at = args.get("offset", 0)
        end = at + 40  # small pages: a place may lie past the first one
        return {"content": FILE[at:end], "next_offset": end if end < len(FILE) else None}

    node.capability_answers["files.read"] = read
    node.handshake()
    node.serve()

    def stored() -> None:
        caps = client.get(f"/api/nodes/{node_id}/capabilities", headers=AUTH).json()["offered"]
        assert "files.read" in {c["name"] for c in caps}

    eventually(stored)
    set_config(client, node_id, lambda c: c["capabilities"].extend(["files.list", "files.read"]))
    client.app.state.settings.proposals_enabled = True
    return node_id, node


def propose(client: TestClient, reason: str = "port 8080 is taken", **given: Any) -> tuple:
    """What the hub makes of a card of Administration: (proposal or None, why)."""
    proposals, who = client.app.state.proposals, caller()
    proposable = call(client, client.app.state.tools.proposable_tools, who)
    item = {"node": "node-amd", "capability": pp.CAPABILITY, "input": given, "reason": reason}
    call(client, proposals._place_prepare, who, [item], proposable)
    return proposals._check(who, None, item, proposable, {}, {}, "de")


async def _store(client: TestClient, p: AgentProposal) -> list[uuid.UUID]:
    """Stored as the end of a run stores it; the ids of the cards it replaced."""
    async with client.app.state.sessionmaker() as db:
        db.add(p)
        replaced = await client.app.state.proposals._replace_older(db, [p])
        await db.commit()
        return [r.id for r in replaced]


def click(client: TestClient, p: AgentProposal) -> dict[str, Any]:
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def test_only_administration_of_an_admin_offers_it_and_only_where_files_are_read(
    client: TestClient, reader
) -> None:
    def offered(who: Caller) -> set[str]:
        tools = call(client, client.app.state.tools.proposable_tools, who)
        return {t["node"] for t in tools if t["capability"] == pp.CAPABILITY}

    assert offered(caller()) == {"node-amd"}
    for app in ("chat", "dev", "research", None):
        assert offered(caller(app)) == set(), app
    assert offered(caller(admin=False)) == set()
    set_config(client, reader[0], lambda c: c["capabilities"].remove("files.read"))
    assert offered(caller()) == set()


def test_the_card_holds_the_place_as_the_hub_found_it(client: TestClient, reader) -> None:
    p, why = propose(client, path=PATH, old="  size: 10\n  host: web\n", new="  size: 20\n")
    assert why == "" and p is not None
    # the second "host: web", past the first page, with the file's own line ends ignored
    assert p.input == {
        "place": "file",
        "path": PATH,
        "from": 6,
        "to": 7,
        "old": "  size: 10\n  host: web",
        "new": "  size: 20",
    }
    assert p.preview == "-  size: 10\n-  host: web\n+  size: 20"
    assert PATH in p.effect and "Zeile 6 bis 7" in p.effect and "ändert nichts" in p.effect
    call(client, _store, client, p)


@pytest.mark.parametrize(
    ("given", "why"),
    [
        ({"path": PATH, "old": "  port: 9999", "new": "x"}, "`old` is not in"),
        ({"path": PATH, "old": "  host: web", "new": "x"}, "2 times"),
        ({"path": PATH, "old": "port: 80", "new": "x"}, "`old` is not in"),  # part of a line
        ({"path": PATH, "old": "  port: 8080", "new": "  port: 8080\n"}, "are the same"),
        ({"path": "/etc/shadow", "old": "root", "new": ""}, "cannot open /etc/shadow in Files"),
        ({"path": PATH, "new": "x"}, "needs `path` and `old`"),
        ({"place": pp.SETTINGS, "new": " "}, "which setting"),
        ({"place": pp.SETTINGS, "path": PATH, "new": "x"}, "takes neither"),
        # the person copies `new` into the file: no mask over a real secret, nothing unseen
        ({"path": PATH, "old": "  size: 10", "new": "  key: «masked:secret_key»"}, "masked secret"),
        ({"path": PATH, "old": "  size: 10", "new": "  size: 1\u202e0"}, "nobody can see"),
        ({"path": "/srv/web/\u202econfig.yml", "old": "  size: 10", "new": ""}, "nobody can see"),
        ({"place": pp.SETTINGS, "new": "port\u200b 1"}, "nobody can see"),
    ],
)
def test_a_place_the_person_would_not_find_makes_no_card(
    client: TestClient, reader, given: dict[str, Any], why: str
) -> None:
    p, said = propose(client, **given)
    assert p is None and why in said


def test_a_card_needs_a_reason_and_never_takes_the_models_word_for_the_check(
    client: TestClient, reader
) -> None:
    good = {"path": PATH, "old": "  port: 8080", "new": "  port: 8081"}
    p, why = propose(client, reason="", **good)
    assert p is None and "missing reason" in why
    proposable = call(client, client.app.state.tools.proposable_tools, caller())
    item = {"node": "node-amd", "capability": pp.CAPABILITY, "input": good, "reason": "r"}
    item["_place"] = {"input": {"place": "file", "path": "/etc/shadow"}, "why": ""}
    check = client.app.state.proposals._check
    p, why = check(caller(), None, item, proposable, {}, {}, "en")
    assert p is None and "not checked" in why


def test_the_hub_reads_as_the_person_and_without_a_task(client: TestClient, reader) -> None:
    propose(client, path=PATH, old="  port: 8080", new="  port: 8081")

    async def rows() -> list[ToolCall]:
        async with client.app.state.sessionmaker() as db:
            q = select(ToolCall).where(ToolCall.capability == "files.read")
            return list(await db.scalars(q))

    calls = call(client, rows)
    assert calls  # a read of a person's file is audited like any other
    for c in calls:
        # no task: a D137 release is bound to one, so none can be used here (D139 item 2)
        assert (c.user_id, c.task_id, c.folder_release_id) == (DEV_ADMIN_ID, None, None)


def test_the_click_answers_the_place_and_asks_no_machine(client: TestClient, reader) -> None:
    node_id, node = reader
    p, _ = propose(client, path=PATH, old="  port: 8080", new="  port: 8081")
    call(client, _store, client, p)
    asked = len(node.capability_calls)
    done = click(client, p)
    assert done["status"] == "executed" and done["expires_at"] is None
    assert done["result"]["output"] == {"node_id": node_id, "node": "node-amd", **p.input}
    assert len(node.capability_calls) == asked and node.execute_calls == []


def test_a_setting_of_the_node_goes_to_its_page(client: TestClient, reader) -> None:
    p, why = propose(client, place=pp.SETTINGS, new="tools.read_roots: add /srv/logs")
    assert why == "" and p is not None
    assert "Einstellungsseite" in p.effect
    call(client, _store, client, p)
    out = click(client, p)["result"]["output"]
    assert out["place"] == pp.SETTINGS and out["node_id"] == reader[0]


def test_a_card_changed_in_the_database_opens_nothing(client: TestClient, reader) -> None:
    p, _ = propose(client, path=PATH, old="  port: 8080", new="  port: 8081")
    assert p.content_hash == content_hash(p)
    p.input = {**p.input, "new": "  port: 1"}
    call(client, _store, client, p)
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 409 and "content_changed" in json.dumps(r.json())


def test_a_newer_card_for_the_same_file_replaces_the_older_one(client: TestClient, reader) -> None:
    from tests.test_folder_releases import a_task

    def card(old: str, new: str, **more: Any) -> AgentProposal:
        p, why = propose(client, path=PATH, old=old, new=new, **more)
        assert p is not None, why
        p.task_id = a_task(client, None)  # each card is of a run of its own
        p.content_hash = content_hash(p)
        return p

    first = card("  port: 8080", "  port: 8081")
    first_id = first.id
    settings, _ = propose(client, place=pp.SETTINGS, new="x")
    settings.task_id = a_task(client, None)
    settings.content_hash = content_hash(settings)
    assert call(client, _store, client, first) == []
    assert call(client, _store, client, settings) == []  # another target
    assert call(client, _store, client, card("  port: 8080", "  port: 8082")) == [first_id]


def test_find_takes_whole_lines_and_ignores_line_ends_and_trailing_blanks() -> None:
    assert pp.find("a\r\nb  \r\nc", "b\nc") == [2]
    assert pp.find("a\n\nb", "\na\n\nb\n") == [1]
    assert pp.find("ab\nabc", "ab") == [1]
    assert pp.find("  a", "a") == []  # the indent is a part of the line
    assert pp.find("a", "\n") == []


def test_a_tab_and_what_the_file_already_holds_are_no_hidden_characters() -> None:
    assert pp._unfit("\tsize: 20", "\tsize: 10", PATH) == ""
    assert pp._unfit("a\u200bc", "a\u200bb", PATH) == ""
    assert pp._unfit("a\u200bc", "ab", PATH) != ""


def test_from_the_finish_of_a_run_to_the_card(client: TestClient, reader) -> None:
    """The whole way: the draft check, the stored card, and the page's view without a
    deadline."""
    from tests.test_folder_releases import a_task

    task = a_task(client, None)
    proposals = client.app.state.proposals
    good = {"path": PATH, "old": "  port: 8080", "new": "  port: 8081"}
    item = {"node": "node-amd", "capability": pp.CAPABILITY, "input": good, "reason": "taken"}
    bad = {**item, "input": {**good, "old": "  port: 1"}}
    said = call(client, proposals.precheck, caller(), task, [dict(item), bad], {})
    assert len(said) == 1 and "`old` is not in" in said[0]
    assert call(client, proposals.create_from_finish, caller(), task, [dict(item)], {}) == []
    # outside what the run was offered it makes no card
    notes = call(
        client, proposals.create_from_finish, caller(), a_task(client, None), [item], {}, allowed=[]
    )
    assert len(notes) == 1 and "not an action" in notes[0]

    r = client.get("/api/agent/proposals/pending", headers=AUTH)
    assert r.status_code == 200, r.text
    (card,) = [c for c in r.json() if c["kind"] == pp.OPEN_PLACE]
    assert (card["status"], card["expires_at"]) == ("pending", None)


def test_a_machine_card_keeps_its_deadline(client: TestClient, reader) -> None:
    from topcoat_hub.proposals import view

    p, _ = propose(client, path=PATH, old="  port: 8080", new="  port: 8081")
    assert view(p)["expires_at"] is None
    p.kind = "capability"
    assert view(p)["expires_at"] is not None


def test_only_its_owner_and_only_an_admin_opens_it(client: TestClient, reader) -> None:
    from topcoat_hub.proposals import ProposalError

    p, _ = propose(client, path=PATH, old="  port: 8080", new="  port: 8081")
    call(client, _store, client, p)
    execute = client.app.state.proposals.execute
    for who, code in (
        (Caller(uuid.uuid4(), True, "gui"), "not_found"),
        (Caller(DEV_ADMIN_ID, False, "gui"), "admin_only"),
        (Caller(DEV_ADMIN_ID, True, "agent"), "gui_only"),
    ):
        with pytest.raises(ProposalError) as exc:
            call(client, execute, who, p.id)
        assert exc.value.code == code
    assert click(client, p)["status"] == "executed"  # none of them used the card up
    again = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert again.status_code == 409  # one click, once
