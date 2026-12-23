"""The missing texts of a handbook page, drafted from the code (handbook_describe.py): what the
model gets to read, which sentences stand, and that the result is a draft of one text file that a
person starts and rolls out."""

import json
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, TEST_DB_URL
from tests.test_fix_steps import StepBlocks
from tests.test_issue_fixes import settled
from tests.users import make_user
from topcoat_hub import gui_map, handbook, topcoat_self
from topcoat_hub import handbook_describe as hd
from topcoat_hub import issue_fixes as fx
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.models import AgentTask
from topcoat_hub.project_events import PERSON
from topcoat_hub.project_runs import RunError, RunService
from topcoat_hub.project_store import ProjectStore

COMPONENT = """import { useState } from "react";

export function Box({ api, id }: Props) {
  const { t } = useTranslation();
  const purge = async () => {
    if (await askConfirm(t("box.sure"))) await api.boxDelete(id);
  };
  return (
    <button type="button" onClick={() => void purge()}>
      {t("box.delete")}
    </button>
  );
}
"""
CODE_FILES = {
    "web/src/box/Box.tsx": COMPONENT,
    "web/src/box/Box.test.tsx": 'click(t("box.delete"));\n',
    "web/src/box/Sort.tsx": "const name = t(`box.sort.${by}`);\n",
    hd.CLIENT: """export class ApiClient {
  boxDelete(id: string): Promise<void> {
    return this.request("DELETE", `/api/boxes/${encodeURIComponent(id)}/trash?now=1`);
  }
}
""",
    "hub/src/topcoat_hub/api/sheets.py": '@router.delete("/{sheet_id}/trash")\nasync def no():\n',
    "hub/src/topcoat_hub/api/boxes.py": (
        '@router.delete("/{box_id}/trash", status_code=204)\nasync def trash_box():\n'
        '    """Gone after 30 days."""\n'
    ),
}


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: CODE_FILES.get(p) for p in paths}


async def search(pattern: str, where: str) -> list[str]:
    return [p for p, text in CODE_FILES.items() if p.startswith(where) and re.search(pattern, text)]


@pytest.mark.asyncio
async def test_the_model_reads_the_component_the_request_and_the_hubs_route() -> None:
    code = await hd.code_of("box.delete", read, search)
    assert "Box.tsx" in code and "Box.test.tsx" not in code
    assert "askConfirm" in code  # the handler the button calls
    assert "boxDelete" in code and "Gone after 30 days." in code
    assert "sheets.py" not in code  # an address that only ends the same
    # a key the code puts together, and one that stands nowhere
    assert "Sort.tsx" in await hd.code_of("box.sort.name", read, search)
    assert await hd.code_of("gone.key", read, search) == ""


def control(key: str, en: str) -> dict[str, Any]:
    return {"key": key, "kind": "button", "en": en, "de": f"{en} (de)"}


@pytest.mark.parametrize(
    ("en", "de", "why"),
    [
        ("Deletes the box.", "", "language"),
        ("x" * 201, "Löscht die Kiste.", "201 characters"),
        ("Deletes {{title}}.", "Löscht die Kiste.", "double braces"),
        ("Deletes the `box`.", "Löscht die Kiste.", "markup"),
        ("Deletes it.", "Deletes it.", "English one"),
        ("Delete.", "Löscht die Kiste.", "repeats the name"),
    ],
)
def test_a_text_that_does_not_fit_the_page_is_refused(en: str, de: str, why: str) -> None:
    assert why in (hd.fault(control("box.delete", "Delete"), en, de) or "")


def test_a_text_that_fits_may_name_the_assistant() -> None:
    en, de = "Lets {{assistantName}} delete it.", "Lässt {{assistantName}} sie löschen."
    assert hd.fault(control("box.delete", "Delete"), en, de) is None


VIEW = {
    "id": "page.box",
    "en": "Boxes",
    "de": "Kisten",
    "controls": [
        control("box.delete", "Delete"),
        control("box.sort.name", "Name"),
        control("box.close", "Close"),
        control("gone.key", "Lost"),
    ],
}


def page(label: str = "Remove") -> str:
    """A page whose sentence was written for another name of the button."""
    entry = {
        "key": "box.delete",
        "label": {"en": label, "de": f"{label} (de)"},
        "en": "Old.",
        "de": "Alt.",
    }
    doc = {
        "view": "page.box",
        "about": {"en": "Your boxes.", "de": "Deine Kisten."},
        "groups": [
            {"title": {"en": "One", "de": "Eins"}, "controls": [entry]},
            {
                "title": {"en": "Two", "de": "Zwei"},
                "controls": [
                    {"key": "x", "label": {"en": "X", "de": "X"}, "en": "Ä.", "de": "Ö."},
                ],
            },
        ],
        "left_out": {"box.close": "obvious"},
    }
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def written(*rows: tuple[str, str, int]) -> str:
    return json.dumps(
        {
            "controls": [
                {"key": k, "shown": bool(en), "en": en, "de": en and f"{en} (de)", "group": g}
                for k, en, g in rows
            ]
        }
    )


def looked(**ok: str) -> str:
    return json.dumps(
        {"controls": [{"key": k.replace("__", "."), "ok": not w, "why": w} for k, w in ok.items()]}
    )


class Ask:
    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, name: str, inputs: dict[str, Any]) -> tuple[str, str]:
        self.asked.append((name, inputs))
        return self.answers.pop(0), "model"


@pytest.mark.asyncio
async def test_new_and_renamed_controls_get_their_text_and_nothing_else_changes() -> None:
    ask = Ask(
        written(("box.delete", "Deletes the box.", 1), ("box.sort.name", "Sorts by name.", 2)),
        looked(box__delete="", box__sort__name=""),
    )
    out = await hd.describe(ask, read, search, VIEW, page())
    assert out.written == ["box.delete", "box.sort.name"]
    assert out.left == [("gone.key", "its place in the code was not found")]
    assert "box.close" not in ask.asked[0][1]["controls"]  # left out on purpose
    before, after = json.loads(page()), json.loads(out.text or "")
    entry = before["groups"][0]["controls"][0]
    entry |= {"label": {"en": "Delete", "de": "Delete (de)"}}
    entry |= {"en": "Deletes the box.", "de": "Deletes the box. (de)"}
    before["groups"][1]["controls"].append(
        {
            "key": "box.sort.name",
            "label": {"en": "Name", "de": "Name (de)"},
            "en": "Sorts by name.",
            "de": "Sorts by name. (de)",
        }
    )
    assert after == before
    assert handbook.undescribed(handbook.Source.model_validate(after), VIEW) == [
        VIEW["controls"][3]  # type: ignore[index]
    ]


@pytest.mark.asyncio
async def test_a_refused_text_is_written_once_more_and_then_left_open() -> None:
    ask = Ask(
        written(("box.delete", "Deletes all boxes.", 1), ("box.sort.name", "", 1)),
        looked(box__delete="the code deletes one box"),
        written(("box.delete", "Deletes every box.", 1)),
        looked(),  # no verdict is no yes
    )
    out = await hd.describe(ask, read, search, VIEW, page(), "A person said: shorter.")
    assert out.text is None and out.written == []
    assert dict(out.left) == {
        "gone.key": "its place in the code was not found",
        "box.sort.name": "the code does not show what it does",
        "box.delete": "the second look did not confirm it",
    }
    again = ask.asked[2][1]
    assert "the code deletes one box" in again["hint"] and "shorter" in again["hint"]
    assert "box.sort.name" not in again["controls"]  # no guess is asked for
    assert "no draft" in hd.report(out, VIEW, "en")


@pytest.mark.asyncio
async def test_a_run_takes_a_part_of_a_long_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hd, "MAX_CONTROLS", 1)
    ask = Ask(written(("box.delete", "Deletes the box.", 1)), looked(box__delete=""))
    out = await hd.describe(ask, read, search, VIEW, page())
    assert out.written == ["box.delete"] and out.waiting == 2
    assert "2 more" in hd.report(out, VIEW, "en")


def test_a_long_page_becomes_one_small_edit_per_text() -> None:
    """The workshop takes at most 64 KB an edit; the page of Settings has more than twice that."""
    keys = [f"box.k{n}" for n in range(500)]
    controls = {k: control(k, f"Name {k}") for k in (*keys, "box.new")}
    doc = json.loads(page())
    said = {"en": "Says something. " * 8, "de": "Sagt etwas. " * 8}
    doc["groups"][0]["controls"] = [
        {"key": k, "label": {"en": "Old", "de": "Alt"}, **said} for k in keys
    ]
    versions = [json.dumps(doc, ensure_ascii=False, indent=2) + "\n"]
    new = [keys[0], *keys[100:120], keys[-1], "box.new"]
    for key in new:
        sentence = hd.Sentence(f"Does {key}.", f"Macht {key}.", 1)
        versions.append(hd.with_sentences(versions[-1], controls, {key: sentence}))
    path = hd.path_of("page.box")
    edits = fx.stepwise_edits(path, versions)
    assert len(edits) == len(new) and max(len(e["old"]) + len(e["new"]) for e in edits) < 2000
    # held one after the other, as the workshop applies them
    _, problems, after = fx.check_edits(edits, {path: versions[0]})
    assert problems == [] and after[path] == versions[-1]
    assert hd.MAX_CONTROLS <= fx.MAX_EDITS


# --- the run and the click -----------------------------------------------------------------------

SHEETS = hd.path_of("page.sheets")
KEY = "sheets.trash.restore"


def stale_page() -> str:
    """The page of Sheets, one text of it written for an older name."""
    doc = json.loads((topcoat_self.PROTO_ROOT / "ui/handbook/page.sheets.json").read_text("utf-8"))
    entry = next(e for g in doc["groups"] for e in g["controls"] if e["key"] == KEY)
    entry["label"]["en"] = "An older name"
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


class Workshop:
    """The live code: the stale page, and a component with the control."""

    node = uuid.uuid4()
    texts: ClassVar = {SHEETS: stale_page(), "web/src/x.tsx": f'<button>{{t("{KEY}")}}</button>\n'}

    async def proposable_tools(self, caller: Any) -> list[dict[str, Any]]:
        return [{"capability": "repo.edit", "node_id": str(self.node)}]

    async def invoke(self, caller: Any, node: Any, cap: str, data: dict[str, Any]) -> Any:
        if cap == "repo.search":
            hit = re.search(data["query"], self.texts["web/src/x.tsx"])
            found = "web/src/x.tsx:1: x" if hit and data["path"] == hd.WEB else ""
            return {"ok": True, "output": {"text": found}}
        text = self.texts.get(data.get("path", "")) if cap == "repo.read" else None
        if text is None:
            return {"ok": False, "error": {"message": "not a file of this repository"}}
        return {"ok": True, "output": {"text": text.rstrip("\n"), "end_line": 9999}}


async def run_with(
    client: TestClient, *answers: str
) -> tuple[fx.FixService, uuid.UUID, str, list[str], bool]:
    sm = client.app.state.sessionmaker  # type: ignore[attr-defined]
    store = ProjectStore(sm)
    project = await store.create_project(USER, title=f"Handbook {uuid.uuid4().hex[:6]}")
    issue = await store.create_node(
        USER, project.id, kind="task", title="Texts", body="Art: issue\n",
        fields={"run": hd.run_for("page.sheets")},
    )  # fmt: skip
    runs = RunService(sm, SimpleNamespace(), PERSON)
    runs.fixes = service = fx.FixService(sm, Workshop(), SimpleNamespace(fix_spool_dir=""))
    runs.blocks = StepBlocks(list(answers))
    task_id = uuid.uuid4()
    async with sm() as db:
        db.add(
            AgentTask(
                id=task_id, user_id=USER, prompt="p", title="t", status="done",
                diagnosis={"program": "issue_handbook"},
            )
        )  # fmt: skip
        await db.commit()
    await runs._store.set_run(USER, issue.id, status="in_progress", task_id=task_id, reason="x")
    text, problems, drafted = await runs._handbook(USER, task_id)
    await settled(service)
    return service, issue.id, text, problems, drafted


@pytest.mark.asyncio
async def test_the_run_leaves_a_draft_of_the_one_text_file_for_the_persons_click(
    client: TestClient,
) -> None:
    service, issue, text, problems, drafted = await run_with(
        client,
        written((KEY, "Brings the sheet back with its history.", 1)),
        looked(sheets__trash__restore=""),
    )
    assert problems == [] and drafted and "wartet auf" in text
    [fix] = await service.of_issue(USER, issue)
    assert fix.state == "draft" and fix.files == []
    [edit] = fix.edits
    assert edit["path"] == SHEETS
    assert "An older name" in edit["old"] and "Brings the sheet back" in edit["new"]
    assert len(edit["old"].splitlines()) < 10  # the changed lines, not the file
    # its own test runs before the whole suite
    assert fx.quick_tests(fix.edits, fix.files) == ([], ["hub/tests/test_handbook.py"])

    # a red draft of texts goes to the person: no repair writes code for it
    started: list[Any] = []

    async def start_node(*args: Any, **kwargs: Any) -> None:
        started.append(kwargs)

    service.runs = SimpleNamespace(start_node=start_node)
    await service.refuse_draft(fix.id, "the tests ended failed")
    await service.next_draft(await service.get(USER, fix.id), "the tests ended failed")
    assert started == []
    # and "it does not work" starts the same program again
    assert await service.last_program(USER, issue) == "issue_handbook"


@pytest.mark.asyncio
async def test_without_a_sure_text_there_is_no_draft(client: TestClient) -> None:
    service, issue, text, problems, drafted = await run_with(client, written((KEY, "", 1)))
    assert not drafted and problems == [] and "no draft" in text
    assert await service.of_issue(USER, issue) == []


@pytest.mark.asyncio
async def test_no_model_is_a_failed_run_and_says_nothing_about_the_code(client: TestClient) -> None:
    down = "(the run of handbook_describe failed: no node has the model)"
    service, issue, text, problems, drafted = await run_with(client, down, down)
    assert drafted and "no node has the model" in problems[0] and "no node has" in text
    assert await service.of_issue(USER, issue) == []
    # an answer out of form, then a good one: the code was looked at
    _, _, _, problems, drafted = await run_with(client, "Sure!", written((KEY, "", 1)))
    assert problems == [] and not drafted


@pytest.mark.asyncio
async def test_a_task_with_this_program_starts_for_an_admin_only(client: TestClient) -> None:
    sm = client.app.state.sessionmaker  # type: ignore[attr-defined]
    guest, _ = make_user(TEST_DB_URL, "handbook-guest")
    runs = RunService(sm, SimpleNamespace(), PERSON)
    runs.blocks = blocks = StepBlocks([])
    store = ProjectStore(sm)
    project = await store.create_project(guest, title="Mine")
    task = await store.create_node(
        guest, project.id, kind="task", title="Texts", body="Art: issue\n",
        fields={"run": hd.run_for("page.sheets")},
    )  # fmt: skip
    with pytest.raises(RunError, match="administrator"):
        await runs.start_node(guest, task.id)
    assert blocks.started == []


def test_two_clicks_at_once_file_one_issue(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = handbook.Source.model_validate_json(stale_page())
    monkeypatch.setattr(handbook, "load", lambda root: {"page.sheets": stale})
    runs = client.app.state.project_runs  # type: ignore[attr-defined]

    async def start_node(user_id: uuid.UUID, node_id: uuid.UUID) -> None:
        await runs._store.set_run(user_id, node_id, status="in_progress", task_id=None)

    monkeypatch.setattr(runs, "start_node", start_node)
    assert client.post("/api/project/projects", headers=AUTH, json={"title": "Topcoat"}).is_success
    at = "/api/handbook/page.sheets/describe"
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: client.post(at, headers=AUTH), range(4)))
    assert [a.status_code for a in answers] == [200] * 4
    assert len({a.json()["task"] for a in answers}) == 1


def test_an_admin_asks_for_the_missing_texts_with_a_click(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = handbook.Source.model_validate_json(stale_page())
    full = handbook.load(topcoat_self.PROTO_ROOT)["page.wiki"]
    monkeypatch.setattr(handbook, "load", lambda root: {"page.sheets": stale, "page.wiki": full})
    started: list[uuid.UUID] = []

    async def start_node(user_id: uuid.UUID, node_id: uuid.UUID) -> None:
        started.append(node_id)

    monkeypatch.setattr(client.app.state.project_runs, "start_node", start_node)  # type: ignore[attr-defined]
    _, key_of_an_admin = make_user(TEST_DB_URL, "other-admin", role="admin")
    _, guest = make_user(TEST_DB_URL, "guest")
    at = "/api/handbook/page.sheets/describe?language=de"
    for headers in (key_of_an_admin, guest):
        assert client.post(at, headers=headers).status_code == 403
        listed = client.get("/api/handbook", headers=headers).json()["pages"]
        assert {p["open"] for p in listed} <= {None}
    shown = client.get("/api/handbook/page.sheets", headers=key_of_an_admin).json()
    assert shown["undescribed"] and shown["can_describe"] is False and shown["issue"] is None
    listed = client.get("/api/handbook", headers=AUTH).json()["pages"]
    assert {p["view"]: p["open"] for p in listed} == {"page.sheets": 1, "page.wiki": 0}

    # issues need the project they are filed in
    refused = client.post(at, headers=AUTH)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "no_issue_project")
    made = client.post("/api/project/projects", headers=AUTH, json={"title": "Topcoat"})
    assert made.is_success
    issue = client.post(at, headers=AUTH).json()
    assert issue["state"] == "running" and started == [uuid.UUID(issue["task"])]
    nodes = client.get(f"/api/project/projects/{issue['project']}", headers=AUTH).json()["nodes"]
    [task] = [n for n in nodes if n["id"] == issue["task"]]
    assert task["title"] == "Handbuch: Bedienelemente von „Sheets“ beschreiben"

    # the fake start left it open: the page shows the issue, and the next click uses it again
    assert client.get("/api/handbook/page.sheets", headers=AUTH).json()["issue"] == {
        **issue,
        "state": "open",
    }
    assert client.post(at, headers=AUTH).json()["task"] == issue["task"] and len(started) == 2
    done = client.post("/api/handbook/page.wiki/describe", headers=AUTH)
    assert done.json()["detail"]["code"] == "all_described"


@pytest.mark.asyncio
async def test_an_issue_that_runs_or_has_a_draft_is_not_started_again(client: TestClient) -> None:
    service, issue, *_ = await run_with(
        client,
        written((KEY, "Brings the sheet back with its history.", 1)),
        looked(sheets__trash__restore=""),
    )
    sm = client.app.state.sessionmaker  # type: ignore[attr-defined]
    found = await hd.open_issue(sm, USER, "page.sheets")
    assert found is not None and (found[0].id, found[1]) == (issue, "running")
    store = ProjectStore(sm)
    node = await store.get_node(USER, issue)
    await store.update_node(USER, issue, revision=node.revision, status="in_review")
    found = await hd.open_issue(sm, USER, "page.sheets")
    assert found is not None and found[1] == "draft"
    [fix] = await service.of_issue(USER, issue)
    await service.discard(USER, fix.id)
    found = await hd.open_issue(sm, USER, "page.sheets")
    assert found is not None and found[1] == "open"
    # another window's, and another person's
    assert await hd.open_issue(sm, USER, "page.wiki") is None
    assert await hd.open_issue(sm, uuid.uuid4(), "page.sheets") is None
    # nothing can be started in a closed case or in one in the trash: the next click files anew
    project = await store.get_project(USER, node.project_id)
    await store.close_project(USER, project.id, revision=project.revision, reason="over")
    assert await hd.open_issue(sm, USER, "page.sheets") is None


def test_every_window_with_a_page_is_in_the_map() -> None:
    """The program looks its window up by the file the issue names."""
    gui = gui_map.load(topcoat_self.PROTO_ROOT)
    for view in handbook.load(topcoat_self.PROTO_ROOT):
        assert hd.view_of(hd.run_for(view)["files"]) == view and view in gui.views
