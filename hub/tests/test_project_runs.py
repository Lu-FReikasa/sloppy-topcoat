"""Runs of project tasks and batches (PPH-04, plan of 2026-11-08, S2 and S4).

Scope: a task names its application and its result form; a result fits its form only when it has a
row per checklist item and a value in every column; a finished run sets its node to in_review or
blocked by that check, never by the model's word; a batch runs its tasks in order and stops at the
first one that does not fit, at the limit of runs, or at the person's stop; a chat run is not
touched by any of this."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from topcoat_hub import decompose, vorhaben
from topcoat_hub.agent_prompts import Finish, check_findings
from topcoat_hub.gateway import configured_slots
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.models import AgentEvidence, AgentTask, ProjectNode
from topcoat_hub.node_policy import AppRow, NodePolicy
from topcoat_hub.project_check import SecondLookResult
from topcoat_hub.project_results import result_problem, with_evidence
from topcoat_hub.project_runs import (
    OUTCOME_TEXT,
    RunError,
    batch_places,
    check_right,
    run_prompt,
)
from topcoat_hub.project_store import ProjectStore

# a free agent run: a Development task with a checklist would else be checklist_check
FORM_BODY = "- [ ] first\n- [ ] second\n"
FORM_RUN = {"application": "dev", "program": "free", "result": ["Artikel", "Befund"]}


class TestRules:
    def test_an_administration_task_runs_only_for_an_administrator(self) -> None:
        check_right("admin", is_admin=True)  # no error
        check_right("research", is_admin=False)  # no error: only admin is restricted
        with pytest.raises(RunError, match="only for an administrator"):
            check_right("admin", is_admin=False)

    def test_a_result_needs_a_row_per_item_with_every_column(self) -> None:
        columns = ["Artikel", "Befund"]
        good = [{"Artikel": "a", "Befund": "stimmt"}, {"artikel": "b", "befund": "falsch"}]
        assert result_problem(columns, good, items=2) is None
        assert "no table" in (result_problem(columns, None, items=2) or "")
        assert "2 items" in (result_problem(columns, good[:1], items=2) or "")
        gap = [{"Artikel": "a", "Befund": ""}, {"Artikel": "b", "Befund": "x"}]
        assert "row 1 has no value for Befund" in (result_problem(columns, gap, items=2) or "")
        assert "not an object" in (result_problem(columns, ["text", good[0]], items=0) or "")

    def test_a_column_written_with_underscores_or_with_its_place_still_fits(self) -> None:
        # a small model writes Wiki_Aussage and Beleg_Pfad for "Wiki-Aussage | Beleg (Pfad/Zeile)"
        columns = ["Wiki-Aussage", "Beleg (Pfad/Zeile)"]
        row = {"Wiki_Aussage": "Neue Looks in look.ts", "Beleg_Pfad": "akte.md: Zeile 10 (E2)"}
        assert result_problem(columns, [row], items=1, evidence={"E2"}) is None
        # the form gets one evidence column, not a second one next to "Beleg (Pfad/Zeile)"
        assert with_evidence(columns) == columns
        assert with_evidence(["Wiki-Aussage"]) == ["Wiki-Aussage", "Beleg"]
        # a column named with its hint in brackets is matched by its name alone
        hinted = [
            "Wiki-Aussage",
            "Beleg (Pfad/Zeile)",
            "Ergebnis (stimmt / falsch / nicht prüfbar)",
        ]
        full = {"Wiki-Aussage": "x", "Beleg": "E2, Zeile 11", "Ergebnis": "stimmt"}
        assert result_problem(hinted, [full], items=1, evidence={"E2"}) is None
        # a row whose reads are not the run's own is still refused
        bad = {"Wiki_Aussage": "x", "Beleg_Pfad": "akte.md: Zeile 10"}
        assert "no evidence" in (result_problem(columns, [bad], items=1, evidence={"E2"}) or "")

    def test_the_prompt_names_the_form_and_the_rows_needed(self) -> None:
        prompt = run_prompt("Looks", FORM_BODY, ["Artikel", "Befund"], items=2)
        assert "Artikel | Befund" in prompt
        assert "The checklist has 2 item(s)" in prompt
        assert FORM_BODY in prompt

    def test_a_run_in_entwicklung_is_told_how_to_find_its_way(self) -> None:
        # live 2026-11-17: a survey guessed src/web/gui/…, never read the wiki, answered in English
        from topcoat_hub.project_runs import DEV_ORIENTATION

        body = "- [ ] Werkzeuge im Chat prüfen"
        dev = run_prompt("Chat Code lesen", body, ["Ergebnis"], items=1, target="dev")
        assert DEV_ORIENTATION in dev and "wiki.list" in dev
        assert "in German, the language of the task" in dev
        assert "sentences.\nsentences" not in dev  # the doubled line is gone
        assert DEV_ORIENTATION not in run_prompt("x", body, ["Ergebnis"], items=1, target="project")

    def test_code_work_gets_the_larger_frame_of_a_task(self) -> None:
        from topcoat_hub.agent_loop import Limits
        from topcoat_hub.config import Settings
        from topcoat_hub.project_runs import task_limits

        settings = Settings.model_construct(
            task_max_tool_calls=60,
            task_max_turns=90,
            task_time_budget_seconds=2700.0,
            task_context_chars=160000,
            task_observation_chars=8000,
        )
        base = Limits()
        dev = task_limits(settings, base, "dev")
        assert dev is not None
        assert (dev.max_tool_calls, dev.context_chars, dev.observation_chars) == (60, 160000, 8000)
        assert task_limits(settings, base, "research") is None  # Research has its own frame

    def test_a_row_must_name_a_read_the_run_kept(self) -> None:
        columns = ["Artikel", "Beleg"]
        kept = {"E1"}
        ok = [{"Artikel": "a", "Beleg": "E1"}]
        assert result_problem(columns, ok, items=1, evidence=kept) is None
        invented = [{"Artikel": "a", "Beleg": "E9"}]
        assert "no evidence" in (result_problem(columns, invented, items=1, evidence=kept) or "")
        bare = [{"Artikel": "a", "Beleg": "trust me"}]
        assert "no evidence" in (result_problem(columns, bare, items=1, evidence=kept) or "")

        assert with_evidence(["Artikel"]) == ["Artikel", "Beleg"]
        assert with_evidence(["Artikel", "beleg"]) == ["Artikel", "beleg"]

    def test_a_finish_table_reaches_the_diagnosis(self) -> None:
        rows = [{"Artikel": "a", "Befund": "stimmt"}]
        diagnosis = check_findings(Finish("ok", [], "", table=rows), {})
        assert diagnosis["table"] == rows
        assert "table" not in check_findings(Finish("ok", [], ""), {})


# --- the flow, through the hub's own store and routes ---------------------------------------------


class FakeLook:
    """Stands in for the second look: it confirms every row unless told otherwise."""

    def __init__(self, ok: bool = True, reason: str = "every row is supported") -> None:
        self.ok = ok
        self.reason = reason
        self.calls = 0

    async def check(
        self, question: str, table: Any, excerpts: Any, model: Any, reviewer: Any = None
    ) -> Any:
        self.calls += 1
        return SecondLookResult(self.ok, self.reason, "node-amd")


class FakeAgents:
    """Stands in for the agent service: a start writes a real task row and returns it."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.started: list[dict[str, Any]] = []
        self.refuse = False

    async def start(self, user: Any, prompt: str, model: Any, **kw: Any) -> Any:
        if self.refuse:
            raise RuntimeError("the queue refused")
        task_id = uuid.uuid4()
        async with self.client.app.state.sessionmaker() as db:
            db.add(
                AgentTask(
                    id=task_id,
                    user_id=USER,
                    prompt=prompt,
                    title="run",
                    via="gui",
                    status="running",
                    origin=kw.get("origin", "tasks"),
                    application=kw.get("application"),
                )
            )
            await db.commit()
        self.started.append({"id": task_id, "prompt": prompt, "model": model, **kw})
        return SimpleNamespace(id=task_id)


async def _set_finish(client: TestClient, task_id: uuid.UUID, table: Any, status: str) -> None:
    """The run ends with ``table``; each row names E1, a read the run kept."""
    rows = None
    if table is not None:
        rows = [{"Beleg": "E1", **r} if "Beleg" not in r else dict(r) for r in table]
    async with client.app.state.sessionmaker() as db:
        task = await db.get(AgentTask, task_id)
        task.status = status
        task.diagnosis = {"table": rows} if rows is not None else {}
        if rows is not None:
            db.add(
                AgentEvidence(
                    task_id=task_id,
                    user_id=USER,
                    ref="E1",
                    tag="web",
                    source={},
                    excerpt="a kept read",
                    bytes=12,
                )
            )
        await db.commit()


@pytest.fixture
def world(client: TestClient) -> Any:
    store = ProjectStore(client.app.state.sessionmaker)
    return store


@pytest.fixture(autouse=True)
def two_places(client: TestClient) -> Any:
    """No node is connected in the test hub: the batch gets two places, as two one-slot nodes."""
    asked: list[set[str]] = []

    async def places(targets: set[str]) -> int:
        asked.append(set(targets))
        return 2

    client.app.state.project_runs.places = places
    return asked


# --- how many runs at once: the slots of the rows' nodes ------------------------------------------


def _view(
    name: str,
    models: dict[str, bool],
    *,
    connected: bool = True,
    slots: int = 0,
    configured: dict[str, int] | None = None,
) -> Any:
    return SimpleNamespace(
        name=name,
        connected=connected,
        models=models,
        slots=lambda: slots or None,
        configured_parallel=configured or {},
    )


def test_a_node_with_nothing_loaded_counts_the_slots_its_config_names() -> None:
    policy = NodePolicy(applications={"dev": AppRow(nodes=("pc",))})
    idle = _view(
        "pc", {"Qwen3.5-9B-Q4_K_M": False, "gemma-4-26B": False}, configured={"gemma-4-26B": 2}
    )
    assert batch_places([idle], policy, {"dev"}) == 2
    # once a model is loaded, its real slots count (here it came up with one)
    loaded = _view("pc", {"Qwen3.5-9B-Q4_K_M": True}, slots=1, configured={"gemma-4-26B": 2})
    assert batch_places([loaded], policy, {"dev"}) == 1


def test_configured_slots_follow_the_nodes_own_rule() -> None:
    models = [{"name": "a"}, {"name": "b"}, {"name": "c"}]
    config = {"runner": {"n_parallel": 2, "model_n_parallel": {"a": 3, "c": 1}}}
    # per model first, else the node's default; one slot is the runner's default and not listed
    assert configured_slots(config, models) == {"a": 3, "b": 2}
    assert configured_slots({}, models) == {}
    assert configured_slots(None, models) == {}


def test_places_are_the_slots_of_the_connected_nodes_the_rows_name() -> None:
    policy = NodePolicy(
        applications={
            "dev": AppRow(nodes=("geo", "pc")),
            "research": AppRow(nodes=("geo", "laptop")),
        }
    )
    views = [
        _view("geo", {"Qwen3.5-9B-Q4_K_M": True}, slots=2),
        _view("pc", {"gemma-4-26B-A4B-it-UD-Q2_K_XL": False}),  # nothing loaded: one place
        _view("laptop", {"Qwen3.5-4B-Q4_K_M": False}, connected=False),
        _view("other", {"Qwen3.5-9B-Q4_K_M": True}, slots=4),  # in no row of these tasks
    ]
    assert batch_places(views, policy, {"dev"}) == 3
    assert batch_places(views, policy, {"research"}) == 2  # the laptop is not connected
    assert batch_places(views, policy, {"dev", "research"}) == 3  # a node counts once


def test_a_row_without_nodes_counts_every_chat_node_but_no_embedding_node() -> None:
    policy = NodePolicy(applications={"dev": AppRow(models=("x",))})
    views = [
        _view("geo", {"Qwen3.5-9B-Q4_K_M": True}, slots=2),
        _view("embed", {"bge-m3-q8_0": True}),
        _view("empty", {}),
    ]
    assert batch_places(views, policy, {"dev"}) == 2
    assert batch_places(views, NodePolicy(), set()) == 2


async def _project_with_tasks(store: ProjectStore, n: int) -> tuple[uuid.UUID, list[uuid.UUID]]:
    project = await store.create_project(USER, title=f"Runs {uuid.uuid4().hex[:10]}")
    ids = []
    for i in range(n):
        node = await store.create_node(
            USER,
            project.id,
            kind="task",
            title=f"Article {i}",
            body=FORM_BODY,
            fields={"run": FORM_RUN},
        )
        ids.append(node.id)
    return project.id, ids


async def _node(client: TestClient, node_id: uuid.UUID) -> ProjectNode:
    async with client.app.state.sessionmaker() as db:
        return await db.scalar(select(ProjectNode).where(ProjectNode.id == node_id))


@pytest.mark.asyncio
async def test_independent_tasks_run_on_both_nodes_and_a_bad_result_stops_the_batch(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook()
    project_id, (first, second) = await _project_with_tasks(world, 2)

    batch = await runs.create_batch(USER, project_id, [first, second], max_runs=2)
    # two places, two runs; node and model are the gateway's choice from the row of the task's
    # application, so the batch names neither
    assert [s["model"] for s in fake.started] == [None, None]
    assert [s["application"] for s in fake.started] == ["dev", "dev"]
    # the run reads the project's results: the agents start it marked when one of them carries
    # screen text (D131, #456)
    assert [s["project_id"] for s in fake.started] == [project_id, project_id]
    assert batch.status == "active" and batch.runs == 2
    assert (await _node(client, first)).status == "in_progress"
    assert (await _node(client, second)).status == "in_progress"

    task1 = fake.started[0]["id"]
    await _set_finish(
        client, task1, [{"Artikel": "a", "Befund": "ok"}, {"Artikel": "b", "Befund": "ok"}], "done"
    )
    await runs.on_task_event(USER, task1, "done")
    assert (await _node(client, first)).status == "in_review"
    assert (await _node(client, second)).status == "in_progress"  # the other run goes on
    assert len(fake.started) == 2

    task2 = fake.started[1]["id"]
    await _set_finish(client, task2, [{"Artikel": "a"}, {"Artikel": "b"}], "done")
    await runs.on_task_event(USER, task2, "done")
    assert (await _node(client, second)).status == "blocked"
    stopped = (await runs.batches(USER, project_id))[0]
    assert stopped.status == "stopped" and "blocked" in (stopped.stop_reason or "")
    assert len(fake.started) == 2


@pytest.mark.asyncio
async def test_a_batch_runs_as_many_tasks_as_there_are_places_and_fills_a_freed_one(
    client: TestClient, world: ProjectStore, two_places: list[set[str]]
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook()
    project_id, ids = await _project_with_tasks(world, 3)

    await runs.create_batch(USER, project_id, ids, max_runs=5)
    assert len(fake.started) == 2  # two places: the third task waits
    assert two_places[-1] == {"dev"}  # the places asked for are those of the tasks' application
    assert (await _node(client, ids[2])).status == "todo"

    first = fake.started[0]["id"]
    await _set_finish(
        client, first, [{"Artikel": "a", "Befund": "ok"}, {"Artikel": "b", "Befund": "ok"}], "done"
    )
    await runs.on_task_event(USER, first, "done")
    assert len(fake.started) == 3  # the freed place takes the waiting task
    assert (await _node(client, ids[2])).status == "in_progress"


@pytest.mark.asyncio
async def test_an_end_heard_twice_at_once_is_judged_once(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake

    class SlowLook(FakeLook):
        async def check(self, *a: Any) -> Any:
            await asyncio.sleep(0.05)  # the second look takes a while: both ends arrive meanwhile
            return await super().check(*a)

    look = SlowLook()
    runs.second_look = look
    project_id, ids = await _project_with_tasks(world, 1)
    await runs.create_batch(USER, project_id, ids, max_runs=1)
    task = fake.started[0]["id"]
    await _set_finish(
        client, task, [{"Artikel": "a", "Befund": "ok"}, {"Artikel": "b", "Befund": "ok"}], "done"
    )
    # the run's own event and a dispatch that finds the run over, at the same time
    await asyncio.gather(runs.on_task_event(USER, task, "done"), runs.kick_all())
    assert look.calls == 1
    assert (await _node(client, ids[0])).status == "in_review"


@pytest.mark.asyncio
async def test_with_no_place_nothing_starts_and_the_batch_waits(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake

    async def none(targets: set[str]) -> int:
        return 0  # no node of the row is connected

    runs.places = none
    project_id, ids = await _project_with_tasks(world, 1)
    batch = await runs.create_batch(USER, project_id, ids, max_runs=2)
    assert fake.started == [] and batch.status == "active"  # a node that connects kicks it


@pytest.mark.asyncio
async def test_the_limit_of_runs_and_the_persons_stop_end_a_batch(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook()
    project_id, (a, b) = await _project_with_tasks(world, 2)
    await runs.create_batch(USER, project_id, [a, b], max_runs=1)
    assert len(fake.started) == 1  # the limit of one run: the second task does not start
    task = fake.started[0]["id"]
    await _set_finish(
        client, task, [{"Artikel": "a", "Befund": "ok"}, {"Artikel": "x", "Befund": "ok"}], "done"
    )
    await runs.on_task_event(USER, task, "done")
    assert len(fake.started) == 1
    done = (await runs.batches(USER, project_id))[0]
    assert done.status == "stopped" and "limit" in (done.stop_reason or "")

    project2, (c, d) = await _project_with_tasks(world, 2)
    batch2 = await runs.create_batch(USER, project2, [c, d], max_runs=5)
    await runs.stop_batch(USER, batch2.id)
    assert (await runs.batches(USER, project2))[0].status == "stopped"


@pytest.mark.asyncio
async def test_a_task_without_a_form_does_not_start(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    runs._agents = FakeAgents(client)
    project = await world.create_project(USER, title="No form")
    node = await world.create_node(USER, project.id, kind="task", title="Plain", body="just text")
    with pytest.raises(RunError):
        await runs.start_node(USER, node.id)
    assert (await _node(client, node.id)).status == "todo"


@pytest.mark.asyncio
async def test_a_chat_run_is_not_touched(client: TestClient, world: ProjectStore) -> None:
    runs = client.app.state.project_runs
    runs._agents = FakeAgents(client)
    await runs.on_task_event(USER, uuid.uuid4(), "done")  # a task that belongs to no node


@pytest.mark.asyncio
async def test_a_run_without_its_table_is_asked_once_more(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook()
    project_id, (a,) = await _project_with_tasks(world, 1)
    batch = await runs.create_batch(USER, project_id, [a], max_runs=1)

    first = fake.started[0]["id"]
    await _set_finish(client, first, None, "done")  # no table at all
    await runs.on_task_event(USER, first, "done")
    assert len(fake.started) == 2  # asked once more
    assert fake.started[1]["prompt"].startswith("[retry]")
    node = await _node(client, a)
    assert node.status == "in_progress" and node.task_id == fake.started[1]["id"]

    second = fake.started[1]["id"]
    await _set_finish(client, second, None, "done")  # still no table: the node is blocked
    await runs.on_task_event(USER, second, "done")
    assert (await _node(client, a)).status == "blocked"
    assert len(fake.started) == 2
    assert (await runs.batches(USER, project_id))[0].status == "stopped"
    assert batch.id
    # the project agent can say why (live 2026-11-10: "why is 2.1 blocked?" had no answer)
    from topcoat_hub.project_read_tools import run_read

    got = await run_read(
        ProjectStore(client.app.state.sessionmaker), USER, "project.node.get",
        {"node_id": str(a)}, zone="UTC",
    )  # fmt: skip
    change = got["last_status_change"]
    assert change["to"] == "blocked" and change["by"] == "system"
    assert change["reason"] == "the result has no table" and change["run"] == str(second)


@pytest.mark.asyncio
async def test_a_result_the_second_look_does_not_confirm_stays_out_of_review(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook(ok=False, reason="row 1 not supported by the cited reads")
    project_id, (a,) = await _project_with_tasks(world, 1)
    await runs.create_batch(USER, project_id, [a], max_runs=1)
    task = fake.started[0]["id"]
    await _set_finish(
        client, task, [{"Artikel": "a", "Befund": "ok"}, {"Artikel": "b", "Befund": "ok"}], "done"
    )
    await runs.on_task_event(USER, task, "done")
    assert (await _node(client, a)).status == "blocked"
    assert runs.second_look.calls == 1


@pytest.mark.asyncio
async def test_without_a_second_look_nothing_is_reviewed(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = None
    project_id, (a,) = await _project_with_tasks(world, 1)
    await runs.create_batch(USER, project_id, [a], max_runs=1)
    task = fake.started[0]["id"]
    await _set_finish(
        client, task, [{"Artikel": "a", "Befund": "ok"}, {"Artikel": "b", "Befund": "ok"}], "done"
    )
    await runs.on_task_event(USER, task, "done")
    assert (await _node(client, a)).status == "blocked"


@pytest.mark.asyncio
async def test_a_task_waits_for_its_blocker_and_starts_when_the_blocker_is_in_review(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook()
    project_id, (first, second) = await _project_with_tasks(world, 2)
    await world.add_relation(USER, second, first, "blocked_by")

    await runs.create_batch(USER, project_id, [first, second], max_runs=2)
    assert len(fake.started) == 1  # the second task is blocked by the first: it waits
    assert (await _node(client, second)).status == "todo"

    task1 = fake.started[0]["id"]
    await _set_finish(
        client, task1, [{"Artikel": "a", "Befund": "ok"}, {"Artikel": "b", "Befund": "ok"}], "done"
    )
    await runs.on_task_event(USER, task1, "done")
    assert len(fake.started) == 2  # the blocker is in review: the second one starts now
    assert (await _node(client, second)).status == "in_progress"


@pytest.mark.asyncio
async def test_a_blocked_task_holds_back_only_its_dependants_and_the_batch_goes_on(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook()
    project_id, (a, b, c) = await _project_with_tasks(world, 3)
    await world.add_relation(USER, c, a, "blocked_by")  # c waits for a
    await runs.create_batch(USER, project_id, [a, b, c], max_runs=3)
    assert len(fake.started) == 2  # a and b run; c waits for a

    task_a = fake.started[0]["id"]
    await _set_finish(client, task_a, [{"Artikel": "x"}], "done")  # misses the form: blocked
    await runs.on_task_event(USER, task_a, "done")
    assert (await _node(client, a)).status == "blocked"
    assert (await _batch_status(client, project_id)) == "active"  # the batch goes on

    task_b = fake.started[1]["id"]
    await _set_finish(
        client, task_b, [{"Artikel": "a", "Befund": "ok"}, {"Artikel": "b", "Befund": "ok"}], "done"
    )
    await runs.on_task_event(USER, task_b, "done")
    assert (await _node(client, c)).status == "todo"  # still held back by the blocked a


@pytest.mark.asyncio
async def test_approving_a_blocked_task_again_puts_it_back_in_the_queue(
    client: TestClient, world: ProjectStore
) -> None:
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook()
    project_id, (a,) = await _project_with_tasks(world, 1)
    await runs.create_batch(USER, project_id, [a], max_runs=2)
    task_a = fake.started[0]["id"]
    await _set_finish(client, task_a, [{"Artikel": "x"}], "done")
    await runs.on_task_event(USER, task_a, "done")
    assert (await _node(client, a)).status == "blocked"

    await runs.create_batch(USER, project_id, [a], max_runs=2)  # approved again
    assert len(fake.started) == 2
    assert (await _node(client, a)).status == "in_progress"


async def _batch_status(client: TestClient, project_id: uuid.UUID) -> str:
    runs = client.app.state.project_runs
    return (await runs.batches(USER, project_id))[0].status


@pytest.mark.asyncio
async def test_the_result_of_a_run_is_filed_below_its_task(
    client: TestClient, world: ProjectStore
) -> None:
    """Live 2026-11-14: task 1.5 stood at "in review" and its result table was only in the agent
    run, which no page of the project shows."""
    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook()
    project_id, (first,) = await _project_with_tasks(world, 1)
    await runs.create_batch(USER, project_id, [first], max_runs=1)
    task = fake.started[0]["id"]
    await _set_finish(
        client, task, [{"Artikel": "a", "Befund": "ok"}, {"Artikel": "b", "Befund": "x|y"}], "done"
    )
    await runs.on_task_event(USER, task, "done")
    async with client.app.state.sessionmaker() as db:
        reports = list(
            await db.scalars(
                select(ProjectNode).where(
                    ProjectNode.parent_id == first, ProjectNode.kind == "report"
                )
            )
        )
    assert len(reports) == 1 and reports[0].title.startswith("Ergebnis: ")
    body = reports[0].body
    assert "wartet auf Prüfung" in body and "| Artikel | Befund |" in body
    assert r"x\|y" in body  # a pipe in a value does not break the table
    assert str(task) in body
    await runs.on_task_event(USER, task, "done")  # heard twice: still one report
    async with client.app.state.sessionmaker() as db:
        again = await db.scalars(
            select(ProjectNode).where(ProjectNode.parent_id == first, ProjectNode.kind == "report")
        )
        assert len(list(again)) == 1


def test_a_run_that_left_nothing_files_nothing() -> None:
    from topcoat_hub.project_results import result_document

    assert result_document({}, "blocked", "no table", "t") == ""
    text = result_document({"summary": "Kurz.", "next": "1.6 starten"}, "blocked", "", "t")
    assert text.startswith("**Stand:** blockiert") and "Nächster Schritt" in text


@pytest.mark.asyncio
async def test_a_task_gets_the_results_of_the_tasks_it_depends_on(
    client: TestClient, world: ProjectStore
) -> None:
    """Issue 2.3 (live 2026-11-18): a task split across applications (Verwaltung sees the
    machines, Research reads the web) left the task that needs both to look it all up again."""
    runs = client.app.state.project_runs
    runs._agents = FakeAgents(client)
    project = await world.create_project(USER, title=f"Deps {uuid.uuid4().hex[:8]}")
    admin_body = "- [ ] Modelle auf node-amd?"
    admin_run = {"run": {"application": "admin", "result": ["Frage", "Antwort"]}}
    done = await world.create_node(
        USER, project.id, kind="task", title="Modelle der Rechner", body=admin_body,
        fields=admin_run,
    )  # fmt: skip
    await world.create_node(
        USER, project.id, kind="report", title="Ergebnis", body="node-amd: gpt-oss-20b",
        report_kind="document",
        parent_id=done.id,
    )  # fmt: skip
    done = await world.update_node(USER, done.id, revision=done.revision, status="done")
    open_one = await world.create_node(
        USER, project.id, kind="task", title="Offen", body=admin_body, fields=admin_run
    )
    later = await world.create_node(
        USER, project.id, kind="task", title="Planen", body=FORM_BODY,
        fields={"run": FORM_RUN}, depends_on=[done.id, open_one.id],
    )  # fmt: skip
    await runs.start_node(USER, later.id)  # a batch would wait; a single start does not
    prompt = runs._agents.started[-1]["prompt"]
    assert "Results of the tasks this one depends on" in prompt
    assert "Modelle der Rechner\nnode-amd: gpt-oss-20b" in prompt and "Offen" not in prompt


def test_blocker_results_keep_only_finished_tasks_with_a_result_and_cut_long_ones() -> None:
    from topcoat_hub.project_runs import blocker_results

    def task(n: str, status: str) -> Any:
        return SimpleNamespace(id=uuid.uuid4(), number=n, title=f"T{n}", status=status)

    def result(parent: Any, body: str) -> Any:
        return SimpleNamespace(
            parent_id=parent.id, kind="report", trashed_at=None, iteration=1, created_at=None,
            body=body,
        )  # fmt: skip

    a, b, c = task("1", "done"), task("2", "todo"), task("3", "in_review")
    text = blocker_results([(a, [result(a, "x" * 5000)]), (b, [result(b, "no")]), (c, [])])
    assert text.endswith("x" * 3000) and "x" * 3001 not in text
    assert "T2" not in text and "T3" not in text
    assert blocker_results([]) == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("report", "status", "said"),
    [
        # #262: an issue program says how it ended; the research report's "checked" says nothing
        ({"outcome": "plan_checked"}, "in_review", "a second look by another model confirmed"),
        ({"outcome": "plan_unreviewed"}, "in_review", "gave no clear yes"),
        ({"outcome": "plan_disputed"}, "in_review", "read both views"),
        ({"outcome": "solved_confirmed"}, "in_review", "already solved"),
        ({"outcome": "plan_refused"}, "in_review", "its last plan was refused"),
        ({"outcome": "fix_drafted"}, "in_review", "fix draft written"),
        ({"checked": True}, "in_review", "checked by another model and revised"),
        ({"checked": False}, "in_review", "the last check still found issues"),
    ],
)
async def test_the_status_line_follows_the_programs_own_outcome(
    client: TestClient, report: dict[str, Any], status: str, said: str
) -> None:
    task_id = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(
            AgentTask(
                id=task_id, user_id=USER, prompt="p", title="t", status="done",
                diagnosis={"program": "issue_investigate", "report": {"text": "x", **report}},
            )
        )  # fmt: skip
        await db.commit()
    node = SimpleNamespace(body="")
    got = await client.app.state.project_runs._verdict(USER, node, task_id, "done")
    assert got[0] == status and said in got[1]


@pytest.mark.asyncio
async def test_a_failed_run_says_why_in_the_status_line(client: TestClient) -> None:
    # #263: "the run ended without a result (failed)" named neither model, node nor state
    task_id = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(
            AgentTask(
                id=task_id, user_id=USER, prompt="p", title="t", status="failed",
                error="m@node-amd: model 'm' is not on any node (model_not_found)",
            )
        )  # fmt: skip
        await db.commit()
    got = await client.app.state.project_runs._verdict(
        USER, SimpleNamespace(body=""), task_id, "failed"
    )
    assert got[0] == "blocked" and "m@node-amd" in got[1] and "model_not_found" in got[1]


@pytest.mark.asyncio
async def test_a_run_names_its_result_its_follow_ups_and_what_served_it(
    client: TestClient, world: ProjectStore
) -> None:
    """#264: a script reads its own run, not "the newest result of the node"."""
    from datetime import UTC, datetime, timedelta

    from tests.conftest import AUTH
    from topcoat_hub.models import JobRecord

    runs = client.app.state.project_runs
    _project_id, (task_node,) = await _project_with_tasks(world, 1)
    node = await _node(client, task_node)
    first, retry, probe = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    t0 = datetime.now(UTC)
    async with client.app.state.sessionmaker() as db:
        db.add(
            AgentTask(
                id=first,
                user_id=USER,
                prompt="p",
                title="t",
                status="failed",
                error="m@node-amd: no room (model_unavailable)",
                model="m@node-amd",
            )
        )
        await db.flush()
        db.add(
            AgentTask(
                id=retry,
                user_id=USER,
                prompt="p",
                title="t",
                status="done",
                parent_run_id=first,
                diagnosis={
                    "program": "issue_investigate",
                    "report": {"text": "Bericht", "outcome": "plan_checked"},
                },
            )
        )
        await db.flush()
        db.add(
            AgentTask(
                id=probe, user_id=USER, prompt="p", title="probe", status="done", parent_id=retry
            )
        )
        db.add(
            JobRecord(
                created_at=t0,
                started_at=t0,
                finished_at=t0 + timedelta(seconds=4),
                user_id=USER,
                task_id=probe,
                work="agent",
                requested="m@node-amd",
                chosen_model="m",
                chosen_node="node-amd",
            )
        )
        db.add(
            JobRecord(
                created_at=t0,
                started_at=t0,
                finished_at=t0 + timedelta(seconds=2),
                user_id=USER,
                task_id=retry,
                work="block",
                requested="r",
                chosen_model="r",
                chosen_node="node-nvidia",
            )
        )
        await db.commit()  # fmt: skip
    # the failed run files a result all the same, naming the run and why
    await runs._file_result(USER, node, first, "blocked", "the run ended without a result")
    await runs._file_result(USER, node, retry, "in_review", "plan checked")

    got = client.get(f"/api/project/runs/{first}", headers=AUTH).json()
    assert got["status"] == "failed" and got["result"] is not None
    assert [c["id"] for c in got["chain"]] == [str(retry)]
    follow = got["chain"][0]
    assert follow["parent_run_id"] == str(first) and follow["outcome"] == "plan_checked"
    assert follow["result"]["id"] != got["result"]["id"]
    async with client.app.state.sessionmaker() as db:
        failed_result = await db.get(ProjectNode, uuid.UUID(got["result"]["id"]))
    assert "model_unavailable" in failed_result.body and failed_result.run_id == first
    used = {(u["work"], u["model"], u["node"]) for u in got["used"]}
    assert used == {("agent", "m", "node-amd"), ("block", "r", "node-nvidia")}
    assert got["seconds_by_work"] == {"agent": 4.0, "block": 2.0}
    assert client.get(f"/api/project/runs/{uuid.uuid4()}", headers=AUTH).status_code == 404


@pytest.mark.asyncio
async def test_a_run_that_left_nothing_does_not_hide_the_last_real_result(
    client: TestClient, world: ProjectStore
) -> None:
    """#264 review: the note a failed run files is no version to continue, no plan to carry out,
    and another person's run is no run of ours."""
    from topcoat_hub.models import User
    from topcoat_hub.project_iterations import IterationStore

    runs = client.app.state.project_runs
    _project_id, (task_node,) = await _project_with_tasks(world, 1)
    node = await _node(client, task_node)
    plan = {"summary": "fix it", "steps": []}
    drafted, failed, foreign, someone = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(User(id=someone, name=f"someone-{someone.hex[:8]}", role="user"))
        db.add(
            AgentTask(
                id=drafted,
                user_id=USER,
                prompt="p",
                title="t",
                status="done",
                diagnosis={
                    "program": "issue_investigate",
                    "report": {"text": "Plan", "plan": plan, "outcome": "plan_checked"},
                },
            )
        )
        db.add(AgentTask(id=failed, user_id=USER, prompt="p", title="t", status="failed"))
        await db.flush()
        db.add(AgentTask(id=foreign, user_id=someone, prompt="p", title="t", status="done"))
        await db.commit()
    await runs._file_result(USER, node, drafted, "in_review", "plan checked")
    assert await runs.issue_plan(USER, task_node) == plan
    # "Plan umsetzen" fails before it made anything (a busy node): the run files its note...
    await runs._file_result(USER, node, failed, "blocked", "the run ended without a result")
    async with client.app.state.sessionmaker() as db:
        notes = list(
            await db.scalars(select(ProjectNode).where(ProjectNode.run_id.in_([drafted, failed])))
        )
    kinds = {n.run_id: n.report_kind for n in notes}
    assert kinds == {drafted: "document", failed: "note"}
    # ...and the plan is still there to try again, and the next version continues the plan
    assert await runs.issue_plan(USER, task_node) == plan
    _task, note = await IterationStore(client.app.state.sessionmaker).begin(
        USER, task_node, based_on=None, feedback="again", keep=False
    )
    planned = next(n for n in notes if n.run_id == drafted)
    assert note["based_on"] == str(planned.id)
    with pytest.raises(RunError):
        await runs.run_record(USER, foreign)


@pytest.mark.parametrize(
    ("text", "outcome", "said"),
    [
        ("## Ursache\nx\n\n## Belege\n- `hub/a.py:1`: y", "diagnosis", "diagnosis written"),
        ("## Gelesen\nhub/a.py\n\n## Rückfrage\nWelches Fenster?", "question_for_person",
         "the report asks you a question"),
        # the form issue_report (X2 step 2): the hub renders it and reads the outcome from it
        ('{"diagnosis": {"cause": "x", "evidence": [{"place": "hub/a.py:1", "quote": "y"}], '
         '"affected": "a", "confidence": "high", "confidence_why": "w", "fix_sketch": "f", '
         '"test": "t"}}', "diagnosis", "diagnosis written"),
        ('{"question": {"read": "hub/a.py", "ask": "Welches Fenster?"}}', "question_for_person",
         "the report asks you a question"),
    ],
)  # fmt: skip
async def test_an_issue_check_files_its_outcome_and_the_status_line_says_it(
    client: TestClient, text: str, outcome: str, said: str
) -> None:
    """#262 end to end: the program's draft goes through _finish_report, which writes the outcome
    the status line then reads (no check block, so ``checked`` stays false)."""
    task_id = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(AgentTask(id=task_id, user_id=USER, prompt="p", title="t", status="running",
                         diagnosis={"program": "issue_check"}))  # fmt: skip
        await db.commit()
    runs = client.app.state.project_runs
    result = SimpleNamespace(
        vars={"draft": text}, notes=[], status="ok", error=None, filed=[], authors={}
    )
    await runs._finish_report(USER, task_id, "issue_check", result)
    async with client.app.state.sessionmaker() as db:
        task = await db.get(AgentTask, task_id)
    report = task.diagnosis["report"]
    assert task.status == "done" and report["outcome"] == outcome and not report["checked"]
    assert report["text"].startswith(("## Ursache", "## Gelesen"))  # Markdown, not the object
    got = await runs._verdict(USER, SimpleNamespace(body=""), task_id, "done")
    assert got == ("in_review", OUTCOME_TEXT[outcome]) and said in got[1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failed", "outcome", "event", "verdict"),
    [
        ([], "outside", "done", ("in_review", OUTCOME_TEXT["outside"])),
        (["nach 6 Runden kein Bericht"], "no_report", "failed",
         ("blocked", "the run ended without a result (failed): nach 6 Runden kein Bericht")),
    ],
)  # fmt: skip
async def test_the_end_of_an_investigation_says_what_it_found_and_never_ok(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    failed: list[str],
    outcome: str,
    event: str,
    verdict: tuple[str, str],
) -> None:
    """#984: "the run ended without a result (failed): ok" for a cause outside the pipeline."""
    task_id = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(AgentTask(id=task_id, user_id=USER, prompt="p", title="t", status="running",
                         diagnosis={"program": "issue_investigate"}))  # fmt: skip
        await db.commit()
    runs = client.app.state.project_runs

    async def investigated(*_: Any) -> Any:
        return "**Untersuchung**", None, failed, None, None, outcome

    monkeypatch.setattr(runs, "_investigate", investigated)
    result = SimpleNamespace(
        vars={"draft": "start"}, notes=[], status="ok", error=None, filed=[], authors={}
    )
    await runs._finish_report(USER, task_id, "issue_investigate", result)
    async with client.app.state.sessionmaker() as db:
        task = await db.get(AgentTask, task_id)
    assert task.status == event and task.error != "ok"
    assert await runs._verdict(USER, SimpleNamespace(body=""), task_id, event) == verdict


@pytest.mark.asyncio
async def test_a_sub_task_of_a_large_task_that_lies_outside_goes_to_the_person(
    client: TestClient,
) -> None:
    """#984 review: "in review" without a fix reads as running in a large task and holds back its
    other writers, but no draft ever follows an investigation that ended outside."""
    task_id = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(AgentTask(id=task_id, user_id=USER, prompt="p", title="t", status="done",
                         diagnosis={"program": "issue_investigate",
                                    "report": {"text": "x", "outcome": "outside"}}))  # fmt: skip
        await db.commit()
    sub = decompose.Subtask(id="s1", title="A", goal="g", layer="api", files=["hub/a.py"])
    node = SimpleNamespace(id=uuid.uuid4(), title="A", body=vorhaben.body_of(sub, "2"))
    got = await client.app.state.project_runs._verdict(USER, node, task_id, "done")
    assert got == ("blocked", OUTCOME_TEXT["outside"])


@pytest.mark.asyncio
async def test_a_persona_run_files_a_draft_plug_in_with_the_figure_its_task_gives(
    client: TestClient, world: ProjectStore
) -> None:
    """#57 end to end: persona_design's draft goes through _finish_report, which makes the draft
    persona plug-in with the figure from the slot of the task (a fake image here)."""
    import json

    from tests.test_persona_design import LAYERS, PERSONA

    project = await world.create_project(USER, title=f"Persona {uuid.uuid4().hex[:10]}")
    body = f"Ein ruhiger Lotse.\n\n```figure\n{json.dumps(LAYERS)}\n```"
    node = await world.create_node(USER, project.id, kind="task", title="Persona Lotse", body=body)
    task_id = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(AgentTask(id=task_id, user_id=USER, prompt="p", title="t", status="running",
                         diagnosis={"program": "persona_design"}))  # fmt: skip
        row = await db.get(ProjectNode, node.id)
        row.task_id = task_id
        await db.commit()
    runs = client.app.state.project_runs
    result = SimpleNamespace(
        vars={"draft": json.dumps(PERSONA), "sample": "Läuft.\n\nRunning."},
        notes=[], status="ok", error=None, filed=[], authors={},
    )  # fmt: skip
    await runs._finish_report(USER, task_id, "persona_design", result)
    async with client.app.state.sessionmaker() as db:
        task = await db.get(AgentTask, task_id)
    text = task.diagnosis["report"]["text"]
    assert text.startswith("# Persona-Entwurf: Lotse") and "## Probeantwort" in text
    manifest = json.loads(text.split("```json\n", 1)[1].split("\n```", 1)[0])
    assert manifest["id"] == "persona-lotse" and manifest["persona"]["figure"] == LAYERS


@pytest.mark.asyncio
async def test_the_batch_routes_answer_the_batch_its_tasks_and_the_stop(
    client: TestClient, world: ProjectStore
) -> None:
    """The person's batch through the API: created, listed, read with its tasks, stopped; a check
    of open issues in a project without any starts nothing."""
    from tests.conftest import AUTH

    runs = client.app.state.project_runs
    fake = FakeAgents(client)
    runs._agents = fake
    runs.second_look = FakeLook()
    project_id, ids = await _project_with_tasks(world, 2)

    created = client.post(
        f"/api/project/projects/{project_id}/batches",
        headers=AUTH,
        json={"node_ids": [str(i) for i in ids], "max_runs": 2},
    )
    assert created.status_code == 201
    batch = created.json()
    assert batch["node_ids"] == [str(i) for i in ids] and batch["status"] == "active"
    listed = client.get(f"/api/project/projects/{project_id}/batches", headers=AUTH).json()
    assert [b["id"] for b in listed["batches"]] == [batch["id"]]

    detail = client.get(f"/api/project/batches/{batch['id']}", headers=AUTH).json()
    assert [t["node_id"] for t in detail["tasks"]] == [str(i) for i in ids]
    first = detail["tasks"][0]
    assert first["status"] == "in_progress" and first["application"] == "dev"
    assert "class" in first and "class_" not in first  # the key keeps its name

    stopped = client.post(f"/api/project/batches/{batch['id']}/stop", headers=AUTH).json()
    assert stopped["id"] == batch["id"] and stopped["status"] == "stopped"

    none = client.post(
        "/api/project/issues/check-open", headers=AUTH, json={"project_id": str(project_id)}
    )
    assert none.status_code == 201 and none.json() == {"batch": None, "count": 0}
