"""A brief for Claude (B1, claude_brief.py): fixed sections, ready only when the open questions are
empty and every place resolves on the live code; one click files it as an iteration."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from topcoat_hub import claude_brief as cb
from topcoat_hub.blocks import builtin
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.project_store import ProjectStore

LIVE = {
    "hub/src/topcoat_hub/x.py": "\n".join(f"line {n}" for n in range(1, 41)) + "\n",
    "web/src/chat/Chat.tsx": "a\nb\nc\n",
    "hub/src/topcoat_hub/gone.py": None,
}


def brief(**over: str) -> str:
    parts = {
        "Goal": "The chat keeps its scroll position.",
        "Today vs wanted": "Today it jumps to the top (conversation c-12, message m-3).",
        "Places": "- `hub/src/topcoat_hub/x.py:12` the handler\n- hub/src/topcoat_hub/x.py:30-40",
        "Acceptance": "- after a reload the same message is in view",
        "Tests to add": "- hub/tests/test_x.py: the handler keeps the anchor",
        "Mockup": "none",
        "Decisions taken": "- keep the anchor per conversation",
        "Open questions": "none",
        "Security notes": "touches none of the baseline rules",
    }
    parts.update(over)
    return "# Brief for Claude: Scroll\n\n" + "\n\n".join(
        f"## {k}\n\n{v}" for k, v in parts.items() if v is not None
    )


def test_a_whole_brief_with_resolving_places_is_ready() -> None:
    out = cb.check(brief(), LIVE)
    assert out.ready, out.problems
    assert [(p.path, p.line, p.end) for p in out.places] == [
        ("hub/src/topcoat_hub/x.py", 12, 12),
        ("hub/src/topcoat_hub/x.py", 30, 40),
    ]
    assert cb.paths(brief()) == ["hub/src/topcoat_hub/x.py"]


def test_open_questions_keep_it_from_ready() -> None:
    out = cb.check(brief(**{"Open questions": "- which store keeps the anchor?"}), LIVE)
    assert not out.ready and any("open questions" in p for p in out.problems)
    # "keine" and a dash list say there is nothing
    assert cb.check(brief(**{"Open questions": "- keine"}), LIVE).ready


def test_places_that_do_not_resolve_are_named() -> None:
    text = brief(
        Places="- hub/src/topcoat_hub/x.py:41\n- hub/src/topcoat_hub/gone.py:3\n"
        "- hub/src/topcoat_hub/unread.py:1\n- ../etc/passwd.txt:1"
    )
    out = cb.check(text, LIVE)
    by_path = {p.path: p.problem for p in out.places}
    assert by_path["hub/src/topcoat_hub/x.py"] == "the file has 40 lines"
    assert by_path["hub/src/topcoat_hub/gone.py"] == "no such file on the live code"
    assert "could not be read" in by_path["hub/src/topcoat_hub/unread.py"]
    assert by_path["../etc/passwd.txt"] == "not a path in the repository"
    assert len(out.problems) == 4
    assert "../etc/passwd.txt" not in cb.paths(text)  # never read


def test_missing_empty_and_double_sections() -> None:
    dropped: dict[str, Any] = {"Security notes": None}
    text = brief(Goal="", **dropped) + "\n\n## Goal\n\nagain"
    problems = cb.check(text, LIVE).problems
    assert 'the section "Security notes" is missing' in problems
    assert 'the section "Goal" stands twice' in problems
    assert 'the section "Places" is empty' not in problems
    assert cb.check(brief(Places="the handler"), LIVE).problems == [
        '"Places" names no place as path:line'
    ]


def test_a_gui_change_names_its_strings_in_both_languages() -> None:
    gui = brief(Places="- web/src/chat/Chat.tsx:2")
    assert any("en and de" in p for p in cb.check(gui, LIVE).problems)
    named = brief(
        Places="- web/src/chat/Chat.tsx:2",
        Acceptance='- button "Keep" (en) / "Behalten" (de)',
    )
    assert cb.check(named, LIVE).ready


def test_crlf_and_a_fenced_draft_are_normalized() -> None:
    drafted = "```markdown\r\n## Goal\r\n\r\nX\r\n```"
    text = cb.normalized(drafted, "Scroll  keeps")
    assert text.startswith("# Brief for Claude: Scroll keeps\n\n## Goal\n\nX")
    assert "\r" not in text and "## Security notes" in text  # missing sections added empty
    assert cb.sections(brief().replace("\n", "\r\n"))[0]["goal"] == (
        "The chat keeps its scroll position."
    )


def test_the_newest_brief_is_read_without_the_run_reference() -> None:
    bodies = [
        "**Stand:** done\n\nno brief here",
        f"**Stand:** x\n\n{cb.TITLE}: A\n\n## Goal\n\nG\n\n_Lauf: {uuid.uuid4()}_",
        f"{cb.TITLE}: older",
    ]
    assert cb.newest(bodies) == f"{cb.TITLE}: A\n\n## Goal\n\nG\n"
    assert cb.newest(["nothing"]) is None


def test_the_program_reads_only() -> None:
    """The brief's program reads the live code and writes text: no tool that changes anything."""
    program = builtin.PROGRAMS["issue_brief"]

    def tools(stack: list[dict[str, Any]]) -> set[str]:
        out: set[str] = set()
        for block in stack:
            if block.get("b") == "tool":
                out.add(block["capability"])
            out |= tools(block.get("stack") or [])
        return out

    assert tools(program["stack"]) == {"repo.search", "repo.read"}


@pytest.mark.asyncio
async def test_the_person_copies_a_ready_brief_and_it_is_filed(client: TestClient) -> None:
    from tests.conftest import AUTH

    sm = client.app.state.sessionmaker
    store = ProjectStore(sm)
    project = await store.create_project(USER, title=f"Brief {uuid.uuid4().hex[:6]}")
    issue = await store.create_node(
        USER,
        project.id,
        kind="task",
        title="Scroll",
        body="Art: issue\n",
        fields={
            "run": {"application": "dev", "program": "issue_investigate", "result": ["Diagnose"]}
        },
    )
    plain = await store.create_node(USER, project.id, kind="task", title="Kein Issue", body="x")
    runs = client.app.state.project_runs

    async def read_live(user_id: Any, paths: list[str]) -> dict[str, str | None]:
        return {p: LIVE[p] for p in paths if p in LIVE}

    runs.fixes = SimpleNamespace(read_live=read_live)
    base = f"/api/project/nodes/{issue.id}/brief"
    r = client.get(base, headers=AUTH)
    assert r.status_code == 200 and r.json()["text"].startswith("# Brief for Claude: Scroll\n")
    # the check changes nothing and names the problems
    r = client.post(f"{base}/check", json={"text": brief(Mockup="")}, headers=AUTH)
    assert r.status_code == 200 and r.json()["ready"] is True  # an empty mockup is fine
    open_q = brief(**{"Open questions": "- which store?"})
    r = client.post(f"{base}/check", json={"text": open_q}, headers=AUTH)
    assert r.json()["ready"] is False and r.json()["places"][0]["ok"] is True
    # not ready: refused, nothing filed
    r = client.post(base, json={"text": open_q}, headers=AUTH)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "brief_not_ready"
    # ready: filed as the issue's newest iteration and read back as its brief
    r = client.post(base, json={"text": brief()}, headers=AUTH)
    assert r.status_code == 201, r.text
    assert r.json()["ready"] is True and r.json()["report"]
    r = client.get(base, headers=AUTH)
    assert r.json()["text"] == cb.normalized(brief(), "Scroll")
    r = client.get(f"/api/project/nodes/{issue.id}/iterations", headers=AUTH)
    assert [i["feedback"] for i in r.json()["iterations"]] == ["brief for Claude copied"]
    # only an issue has a brief
    r = client.get(f"/api/project/nodes/{plain.id}/brief", headers=AUTH)
    assert r.status_code == 409
