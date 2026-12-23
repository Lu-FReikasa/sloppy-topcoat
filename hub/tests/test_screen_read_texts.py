"""The screen-read mark on texts that a click or the person's scope writes (D131): a sheet's
version, a page of the infrastructure knowledge base and a page of the wiki keep it, and a run
that reads one is marked."""

import uuid
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select

from tests.conftest import AUTH, TEST_DB_URL, alembic_config
from tests.test_agent import finish, tool, use, wait_for
from tests.test_chat_tools import ask_with, world  # noqa: F401 - the fixture
from tests.test_kb_tools import page
from tests.test_screen_read_on_read import OTHER, _marked, _task_marked
from tests.test_screen_read_results import _call, _report
from tests.test_screen_reads import _start, a_screen_node
from tests.test_secretary import _brief_world, _chat
from tests.test_sheet_proposals import SONG, _add
from tests.test_wiki import another_document, document
from topcoat_hub import kb_proposals, screen_reads, sheet_proposals
from topcoat_hub.kb_store import KbStore
from topcoat_hub.kb_tools import KB_NODE_ID
from topcoat_hub.models import DEV_ADMIN_ID, KbPageVersion, ProjectNode, SheetVersionRow
from topcoat_hub.sheet_tools import SHEETS_NODE_ID
from topcoat_hub.sheets.store import By, SheetStore
from topcoat_hub.tools import Caller
from topcoat_hub.wiki_tools import WIKI_NODE_ID


@pytest.fixture(autouse=True)
def _proposals_on(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)


def _task(client: TestClient, *, marked: bool) -> uuid.UUID:
    """A finished run, marked or not."""
    from topcoat_hub.agent_store import AgentStore

    async def work(db: Any) -> uuid.UUID:
        scope = {screen_reads.SCOPE_KEY: True} if marked else None
        t = await AgentStore(db, DEV_ADMIN_ID).create_task("p", None, "gui", scope=scope)
        t.status = "done"
        return t.id

    return _call(client, work)


def _read(client: TestClient, app: str, node: uuid.UUID, capability: str, given: dict) -> bool:
    """The tool's real answer, and whether it marks the run that asked."""
    answer = client.portal.call(
        client.app.state.agents.tools.invoke,
        Caller(DEV_ADMIN_ID, True, "agent", app),
        node,
        capability,
        given,
    )
    assert answer["ok"] is True
    assert not _marked(client, capability, given, answer["output"], OTHER)  # only the owner's rows
    return _marked(client, capability, given, answer["output"])


def _propose(client: TestClient, app: str, prepare: str, item: dict, marked: bool) -> None:
    """A run, marked or not, proposes ``item``, and the person clicks its card."""
    proposals, who = client.app.state.proposals, Caller(DEV_ADMIN_ID, True, "agent", app)
    proposable = client.portal.call(client.app.state.tools.proposable_tools, who)
    client.portal.call(getattr(proposals, prepare), who, [item], proposable)
    task = _task(client, marked=marked)
    p, why = proposals._check(who, task, item, proposable, {}, {}, "en")
    assert why == "" and p is not None
    client.portal.call(_add, client, p)
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 200 and r.json()["status"] == "executed", r.text


# --- sheets --------------------------------------------------------------------------------------


def _sheet(client: TestClient, **by: Any) -> uuid.UUID:
    async def work(db: Any) -> uuid.UUID:
        return (await SheetStore(db, DEV_ADMIN_ID).create(SONG, by=By(**by))).id

    return _call(client, work)


def _change_sheet(client: TestClient, sheet: uuid.UUID, edits: list, *, marked: bool) -> None:
    item = {
        "node": "sheets",
        "capability": sheet_proposals.CAPABILITY,
        "input": {"id": str(sheet), "edits": edits},
        "reason": "asked for",
    }
    _propose(client, "chat", "_sheet_prepare", item, marked)


def _sheet_marks(client: TestClient, sheet: uuid.UUID) -> list[bool]:
    async def work(db: Any) -> list[bool]:
        rows = await db.scalars(
            select(SheetVersionRow.screen_read)
            .where(SheetVersionRow.sheet_id == sheet)
            .order_by(SheetVersionRow.number)
        )
        return list(rows)

    return _call(client, work)


def _reads_sheet(client: TestClient, sheet: uuid.UUID) -> bool:
    return _read(client, "chat", SHEETS_NODE_ID, "sheets.read", {"id": str(sheet)})


def _lists_sheets(client: TestClient) -> bool:
    return _read(client, "chat", SHEETS_NODE_ID, "sheets.list", {})


EM = [{"kind": "replace", "old": "[Am]Hallo", "new": "[Em]Hallo"}]


def test_a_sheet_keeps_the_mark_of_the_run_that_changed_it(client: TestClient) -> None:
    sheet = _sheet(client)
    _change_sheet(client, sheet, EM, marked=False)
    assert not _reads_sheet(client, sheet)
    _change_sheet(client, sheet, [{"kind": "capo", "capo": 2}], marked=True)
    assert _sheet_marks(client, sheet) == [False, False, True]
    assert _reads_sheet(client, sheet)


def test_a_change_by_hand_keeps_the_mark_and_a_restore_takes_that_of_its_version(
    client: TestClient,
) -> None:
    sheet = _sheet(client)
    _change_sheet(client, sheet, EM, marked=True)
    r = client.patch(f"/api/sheets/{sheet}", headers=AUTH, json={"capo": 3})
    assert r.status_code == 200, r.text
    assert _reads_sheet(client, sheet)

    def restore(number: int, base: int) -> None:
        r = client.post(
            f"/api/sheets/{sheet}/history/{number}/restore",
            headers=AUTH,
            json={"base_version": base},
        )
        assert r.status_code == 200, r.text

    restore(1, 3)
    assert not _reads_sheet(client, sheet)
    restore(2, 4)
    assert _reads_sheet(client, sheet)
    assert _sheet_marks(client, sheet) == [False, True, True, False, True]


def test_the_list_of_sheets_counts_a_marked_title_only(client: TestClient) -> None:
    sheet = _sheet(client)
    _change_sheet(client, sheet, EM, marked=True)
    assert not _lists_sheets(client)  # the title is the person's
    renamed = [{"kind": "replace", "old": "{title: Probe}", "new": "{title: Kontostand}"}]
    _change_sheet(client, sheet, renamed, marked=True)
    assert _lists_sheets(client)


def test_a_new_sheet_of_a_marked_writer_is_marked(client: TestClient) -> None:
    assert _reads_sheet(client, _sheet(client, author="agent", screen_read=True))
    assert not _reads_sheet(client, _sheet(client))


@pytest.mark.parametrize("marked", [True, False])
def test_an_order_written_from_a_marked_sheet_is_marked(
    client: TestClient,
    world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    marked: bool,
) -> None:
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.chat_engine import answer
    from topcoat_hub.order_brief import Prepared

    reads = answer._brief_material  # _brief_world puts a stand-in in its place
    brief = {"goal": "No extra text", "scope": "the sheet"}
    fake, _ = _brief_world(client, monkeypatch, Prepared(brief, ()))
    monkeypatch.setattr(answer, "_brief_material", reads)
    agents, queued = client.app.state.agents, fake.start

    async def start(user: Any, prompt: str, model: Any, **kw: Any) -> Any:
        if not (kw.get("scope") or {}).get("read_only"):
            return await queued(user, prompt, model, **kw)
        async with client.app.state.sessionmaker() as db:  # the chat's reading run: read the sheet
            task = await AgentStore(db, user.uuid).create_task(prompt, None, "chat")
            task.status, task.summary = "done", "The sheet has no capo."
            if marked:
                await screen_reads.mark_task(db, user.uuid, task.id)
            await db.commit()
            return task

    async def wait(user_id: uuid.UUID, task_id: uuid.UUID, _: float) -> Any:
        async with client.app.state.sessionmaker() as db:
            return await AgentStore(db, user_id).get(task_id)

    monkeypatch.setattr(agents, "start", start)
    monkeypatch.setattr(agents, "wait", wait)
    _, events, _ = ask_with(client, _chat(client), "Remove the extra text from Hold the Line")
    message = events[-1][1]["message"]
    assert "No extra text" in message["content"]
    assert message["screen_read"] is marked
    assert fake.calls[0].get("screen_read", False) is marked


# --- the infrastructure knowledge base -----------------------------------------------------------


def _write(client: TestClient, *pages: dict[str, Any]) -> None:
    r = client.post(
        "/api/kb/changes", headers=AUTH, json={"reason": "by hand", "pages": list(pages)}
    )
    assert r.status_code == 200, r.text


def _change_page(client: TestClient, name: str, text: str, *, marked: bool) -> None:
    item = {
        "node": "kb",
        "capability": kb_proposals.CAPABILITY,
        "input": {"name": name, "text": text},
        "reason": "seen live",
    }
    _propose(client, "admin", "_kb_prepare", item, marked)


def _reads_page(client: TestClient, capability: str, **given: str) -> bool:
    return _read(client, "admin", KB_NODE_ID, capability, given)


def _core(client: TestClient) -> str:
    async def work(db: Any) -> str:
        return await KbStore(db, DEV_ADMIN_ID).core()

    return _call(client, work)


def test_a_knowledge_base_page_keeps_the_mark_of_the_run_that_changed_it(
    client: TestClient,
) -> None:
    _write(
        client,
        {"text": page("node-store", "The array.", aliases="nas")},
        {"text": page("node-cloud", "The file cloud.", depends="node-store")},
    )
    _change_page(client, "node-cloud", page("node-cloud", "The cloud, port 1."), marked=False)
    assert not _reads_page(client, "kb.lookup", name="node-cloud")
    _change_page(client, "node-store", page("node-store", "The array, port 2."), marked=True)
    assert _reads_page(client, "kb.lookup", name="node-store")
    assert _reads_page(client, "kb.search", query="array")
    assert _reads_page(client, "kb.history", name="node-store")
    # the other page is read as before
    assert not _reads_page(client, "kb.lookup", name="node-cloud")
    assert not _reads_page(client, "kb.search", query="cloud")
    assert not _reads_page(client, "kb.history", name="node-cloud")


def test_the_task_that_reads_a_marked_page_keeps_the_mark(client: TestClient, connect) -> None:
    a_screen_node(client, connect)
    _write(client, {"text": page("node-a", "One.")}, {"text": page("node-b", "Two.")})
    _change_page(client, "node-a", page("node-a", "One, changed."), marked=True)
    for name, want in (("node-a", True), ("node-b", False)):
        use(client, tool("kb", "kb.lookup", name=name), finish("Read the page."))
        t = wait_for(client, _start(client, application="admin"), "done")
        assert _task_marked(client, t["id"]) is want


def test_an_import_keeps_the_mark_page_by_page(client: TestClient) -> None:
    _write(client, {"text": page("node-a", "One.")}, {"text": page("node-b", "Two.")})
    _change_page(client, "node-a", page("node-a", "One, changed."), marked=True)
    _write(client, {"text": page("node-a", "By hand.")}, {"text": page("node-b", "By hand.")})
    assert _reads_page(client, "kb.lookup", name="node-a")
    assert not _reads_page(client, "kb.lookup", name="node-b")


def test_a_restored_page_takes_the_mark_of_its_version_and_a_new_one_starts_without(
    client: TestClient,
) -> None:
    _write(client, {"text": page("node-a", "One.")})
    _change_page(client, "node-a", page("node-a", "Two."), marked=True)

    async def changes(db: Any) -> list[int]:
        rows = await db.scalars(select(KbPageVersion.change_id).order_by(KbPageVersion.number))
        return list(rows)

    first, second = _call(client, changes)

    def restore(change: int) -> None:
        r = client.post(f"/api/kb/changes/{change}/restore", headers=AUTH)
        assert r.status_code == 200, r.text

    restore(first)
    assert not _reads_page(client, "kb.lookup", name="node-a")
    assert _reads_page(client, "kb.history", name="node-a")  # the diffs still show it
    restore(second)
    assert _reads_page(client, "kb.lookup", name="node-a")
    _write(client, {"name": "node-a", "delete": True})
    _write(client, {"text": page("node-a", "Written anew.")})
    assert not _reads_page(client, "kb.lookup", name="node-a")


def test_the_core_only_names_a_marked_page(client: TestClient) -> None:
    _write(client, {"text": page("node-a", "One.")}, {"text": page("node-b", "Two.")})
    text = page("node-a", "One.").replace("— host", "— Kontostand 12")
    _change_page(client, "node-a", text, marked=True)
    core = _core(client)
    assert "Kontostand" not in core and "- node-b: host" in core
    assert "More pages (read by name): node-a" in core


def test_the_core_says_to_read_a_marked_rule_before_acting(client: TestClient) -> None:
    def rule(name: str, body: str) -> str:
        head = f"# Rule {name}\nname: {name} · kind: rule · verified: 2026-12-17 confirmed"
        return f"{head}\n\n{body}\n"

    _write(client, {"text": rule("rule-a", "Ask first.")}, {"text": rule("rule-b", "Dump first.")})
    _change_page(client, "rule-a", rule("rule-a", "Ask first, Kontostand 12."), marked=True)
    core = _core(client)
    assert "- rule-a: read this rule by name before you act" in core
    assert "Kontostand" not in core and "Dump first." in core and "More pages" not in core


# --- the wiki ------------------------------------------------------------------------------------


def _mark_node(client: TestClient, node_id: str) -> None:
    async def work(db: Any) -> None:
        node = await db.get(ProjectNode, uuid.UUID(node_id))
        node.stats = {**(node.stats or {}), screen_reads.SCOPE_KEY: True}

    _call(client, work)


def _take_over(client: TestClient, node_id: str) -> str:
    r = client.post(f"/api/project/nodes/{node_id}/wiki", headers=AUTH)
    assert r.status_code == 201, r.text
    return r.json()["path"]


def _reads_wiki(client: TestClient, capability: str, **given: str) -> bool:
    return _read(client, "project", WIKI_NODE_ID, capability, given)


def test_a_wiki_page_keeps_the_mark_of_the_document_it_was_taken_from(client: TestClient) -> None:
    doc, where = document(client)
    path = _take_over(client, doc)
    assert not _reads_wiki(client, "wiki.read", path=path)
    second = another_document(client, where, "# B12\n\nKontostand and paging.")
    _mark_node(client, second)
    _take_over(client, second)
    assert _reads_wiki(client, "wiki.read", path=path)
    assert _reads_wiki(client, "wiki.list", query="paging")  # an excerpt of its text
    assert not _reads_wiki(client, "wiki.list")  # its title is from before
    # the next version replaces the text
    _take_over(client, another_document(client, where, "# B12\n\nWritten from the code."))
    assert not _reads_wiki(client, "wiki.read", path=path)


def test_a_page_made_from_a_marked_document_counts_in_the_list_of_titles(
    client: TestClient,
) -> None:
    doc, _ = document(client)
    _mark_node(client, doc)
    _take_over(client, doc)
    assert _reads_wiki(client, "wiki.list")


@pytest.mark.parametrize("kind", ["report", "artifact"])
def test_a_document_of_the_ablage_brings_its_mark_into_the_wiki(
    client: TestClient, kind: str
) -> None:
    from topcoat_hub.artifact_store import ArtifactStore

    def made(marked: bool) -> uuid.UUID:
        task = _task(client, marked=marked)
        if kind == "report":
            return _report(client, task_id=task)

        async def work(db: Any) -> uuid.UUID:
            return (await ArtifactStore(db, DEV_ADMIN_ID).put_report(task, "Note", "Text")).id

        return _call(client, work)

    for marked in (True, False):
        r = client.post(f"/api/wiki/ablage/{kind}/{made(marked)}", headers=AUTH)
        assert r.status_code == 201, r.text
        assert _reads_wiki(client, "wiki.read", path=r.json()["path"]) is marked


@pytest.mark.parametrize("pooled", [True, False])
@pytest.mark.parametrize("marked", [True, False])
def test_a_report_a_block_program_files_keeps_the_mark_of_its_run(
    client: TestClient, marked: bool, pooled: bool
) -> None:
    from types import SimpleNamespace

    from topcoat_hub.blocks.service import HubBlockPorts
    from topcoat_hub.models import Report

    sm, person = client.app.state.sessionmaker, SimpleNamespace(uuid=DEV_ADMIN_ID)
    ports = HubBlockPorts(None, None, sm, None, person)  # type: ignore[arg-type]
    ports.screen_read = marked

    async def file() -> Any:
        # with the parts' sources as one list (_file_pooled) or without
        sources = (await ports.pool_sources(["one"], [[]]))[1] if pooled else None
        text = "# News\n\n## Result\n\nText."
        return await ports.file_report("What is new?", text, sources=sources)

    filed = client.portal.call(file)

    async def look(db: Any) -> bool:
        report = await db.get(Report, uuid.UUID(filed))
        return await screen_reads.report_marked(db, DEV_ADMIN_ID, report)

    assert _call(client, look) is marked
    r = client.post(f"/api/wiki/ablage/report/{filed}", headers=AUTH)
    assert r.status_code == 201, r.text
    assert _reads_wiki(client, "wiki.read", path=r.json()["path"]) is marked


@pytest.mark.parametrize("marked", [True, False])
def test_a_revision_keeps_the_mark_of_its_run(client: TestClient, marked: bool) -> None:
    from topcoat_hub import report_service
    from topcoat_hub.agent_store import AgentStore
    from topcoat_hub.models import Report

    first = _report(client, task_id=_task(client, marked=False))
    prompt = report_service.revision_prompt(
        report_id=first, version=1, title="Report", language="en", body="# A", comments=[]
    )

    async def work(db: Any) -> uuid.UUID:
        scope = {screen_reads.SCOPE_KEY: True} if marked else None
        t = await AgentStore(db, DEV_ADMIN_ID).create_task(
            prompt, None, "gui", application="research", scope=scope
        )
        t.status, t.summary = "done", "Written again."
        return t.id

    task = _call(client, work)
    client.portal.call(
        report_service.file_for_task, client.app.state.sessionmaker, DEV_ADMIN_ID, task
    )

    async def look(db: Any) -> tuple[int, bool]:
        report = await db.get(Report, first)
        return report.current_version, await screen_reads.report_marked(db, DEV_ADMIN_ID, report)

    assert _call(client, look) == (2, marked)


def test_a_marked_wiki_page_that_no_longer_fits_marks_nothing(client: TestClient) -> None:
    """The excerpt ends at the first paragraph without room: a page that is not in it does not
    count, also when the excerpt would go on without that page."""
    from topcoat_hub.issue_investigation import WIKI_CHARS

    def about(n: int, chars: int) -> str:
        return f"# B{n}\n\n" + "The file `wiki_store.py` " * (4 - n) + "x" * chars + "\n"

    for n, chars in ((1, WIKI_CHARS - 300), (2, 600), (3, 20)):
        doc, _ = document(client, body=about(n, chars), task=f"B{n} Wiki")
        if n == 2:
            _mark_node(client, doc)
        _take_over(client, doc)
    text, marked = client.portal.call(
        client.app.state.project_runs._wiki_for, DEV_ADMIN_ID, "see `wiki_store.py`"
    )
    assert "B1 Wiki" in text and "B2 Wiki" not in text and not marked


def test_a_project_run_that_quotes_a_marked_wiki_page_is_marked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs = client.app.state.project_runs
    doc, _ = document(client, body="# B1\n\nThe file `project_runs.py` starts the runs.\n")
    _mark_node(client, doc)
    _take_over(client, doc)
    plain, _ = document(
        client, body="# B2\n\nThe file `wiki_store.py` keeps the pages.\n", task="B2 Wiki"
    )
    _take_over(client, plain)

    def quoted(text: str) -> tuple[str, bool]:
        return client.portal.call(runs._wiki_for, DEV_ADMIN_ID, text)

    text, marked = quoted("see `project_runs.py`")
    assert "starts the runs" in text and marked
    text, marked = quoted("see `wiki_store.py`")
    assert "keeps the pages" in text and not marked
    assert quoted("nothing the wiki knows") == ("", False)

    # an investigation marks its task before it asks a program
    class Asked(Exception):
        pass

    async def asker(*_: Any) -> Any:
        raise Asked

    monkeypatch.setattr(runs, "_asker", asker)
    monkeypatch.setattr(runs, "fixes", object())
    monkeypatch.setattr(runs, "blocks", object())
    for name, want in (("project_runs.py", True), ("wiki_store.py", False)):
        task = _task(client, marked=False)
        issue, _ = document(client, body=f"see `{name}`", task=f"An issue about {name}")

        async def works(db: Any, issue: str = issue, task: uuid.UUID = task) -> None:
            (await db.get(ProjectNode, uuid.UUID(issue))).task_id = task

        _call(client, works)
        with pytest.raises(Asked):
            client.portal.call(runs._investigate, DEV_ADMIN_ID, task, "start")

        async def look(db: Any, task: uuid.UUID = task) -> bool:
            return await screen_reads.task_marked(db, DEV_ADMIN_ID, task)

        assert _call(client, look) is want


# --- the migration -------------------------------------------------------------------------------


def test_the_migration_adds_the_columns_and_takes_them_back(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)

    def there() -> list[bool]:
        return [
            "screen_read" in {c["name"] for c in inspect(engine).get_columns(t)}
            for t in ("sheet_versions", "kb_page_versions")
        ]

    try:
        assert there() == [True, True]
        command.downgrade(cfg, "rp10_reports_asked")
        assert there() == [False, False]
    finally:
        command.upgrade(cfg, "head")
        engine.dispose()
    assert there() == [True, True]
