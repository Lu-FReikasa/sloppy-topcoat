"""#240: a model asked for with a run (``/iterate`` with ``model``, a measuring run) runs the rounds
of the program too, not only the outer run; the policy's pick no longer decides them."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

from topcoat_hub.blocks import builtin
from topcoat_hub.blocks.program import ROLE_BLOCKS, with_roles
from topcoat_hub.project_runs import RunService, asked_roles

ASKED = "qwen3-coder@geonosis"


def picks(program: dict[str, Any]) -> dict[str, list[Any]]:
    """The pick of every role block, by its role."""
    found: dict[str, list[Any]] = {}

    def walk(blocks: list[dict[str, Any]]) -> None:
        for b in blocks:
            if b.get("b") in ROLE_BLOCKS and isinstance(b.get("role"), str):
                found.setdefault(b["role"], []).append(b.get("pick"))
            for key in ("stack", "then", "else"):
                if isinstance(b.get(key), list):
                    walk(b[key])
            for lane in b.get("lanes", []) if isinstance(b.get("lanes"), list) else []:
                walk(lane)

    walk(program.get("stack") or [])
    return found


def test_the_asked_model_takes_every_round_role_but_the_reviewer_and_the_named_ones() -> None:
    for name in ("issue_area", "investigate_round", "review_plan", "fix_step"):
        program = builtin.PROGRAMS[name]
        got = picks(with_roles(program, asked_roles(program, {"judge": "small@node-b"}, ASKED)))
        assert got, name
        for role, ps in got.items():
            if role == "reviewer":
                assert all(p != {"fixed": ASKED} for p in ps), name
            elif role == "judge":
                assert ps == [{"fixed": "small@node-b"}] * len(ps), name
            else:
                assert ps == [{"fixed": ASKED}] * len(ps), (name, role)


def test_without_an_asked_model_the_roles_stay_as_the_task_names_them() -> None:
    program = builtin.PROGRAMS["investigate_round"]
    assert asked_roles(program, {"planner": "x"}, None) == {"planner": "x"}
    assert asked_roles(program, {}, "") == {}


def test_the_rounds_of_a_run_ask_its_model_whatever_the_policy_picks() -> None:
    """The asker the investigation and the fix steps use: each round's program goes out with the
    run's model fixed, so the policy's pick of the block is not used."""
    started: list[dict[str, Any]] = []

    class Blocks:
        def programs(self) -> dict[str, dict[str, Any]]:
            return builtin.PROGRAMS

        def start(self, user: Any, program: dict[str, Any], inputs: dict[str, Any]) -> Any:
            started.append(program)

            async def done() -> None:
                return None

            result = SimpleNamespace(status="ok", vars={"draft": "{}"}, authors={"draft": ASKED})
            return SimpleNamespace(task=asyncio.ensure_future(done()), result=result)

    svc = object.__new__(RunService)
    svc.blocks = Blocks()

    async def user(_uid: uuid.UUID) -> Any:
        return SimpleNamespace(uuid=_uid, is_admin=True)

    svc._user = user  # type: ignore[method-assign]
    node = SimpleNamespace(body="", run={"program": "issue_investigate"})

    async def go() -> tuple[str, str]:
        ask = await svc._asker(uuid.uuid4(), node, ASKED)  # type: ignore[arg-type]
        return await ask("investigate_round", {})

    _, model = asyncio.run(go())
    assert model == ASKED
    assert started and all(
        ps == [{"fixed": ASKED}] * len(ps)
        for role, ps in picks(started[0]).items()
        if role != "reviewer"
    )


def test_a_probe_whose_agent_found_no_place_is_not_an_answer() -> None:
    """A2-03: the probe's agent block ends with no_place and, being ``on_fail: empty``, leaves the
    run ok with an empty draft; the asker hands NO_PLACE back so the round asks it again instead
    of filing "(keine Antwort)". An empty draft without that note stays an empty answer."""
    from topcoat_hub.issue_investigation import NO_PLACE

    notes: list[str] = []

    class Blocks:
        def programs(self) -> dict[str, dict[str, Any]]:
            return builtin.PROGRAMS

        def start(self, user: Any, program: dict[str, Any], inputs: dict[str, Any]) -> Any:
            async def done() -> None:
                return None

            result = SimpleNamespace(status="ok", vars={"draft": ""}, authors={}, notes=list(notes))
            return SimpleNamespace(task=asyncio.ensure_future(done()), result=result)

    svc = object.__new__(RunService)
    svc.blocks = Blocks()

    async def user(_uid: uuid.UUID) -> Any:
        return SimpleNamespace(uuid=_uid, is_admin=True)

    svc._user = user  # type: ignore[method-assign]
    node = SimpleNamespace(body="", run={"program": "issue_investigate"})

    async def go(name: str) -> str:
        ask = await svc._asker(uuid.uuid4(), node)  # type: ignore[arg-type]
        return (await ask(name, {"task": "t", "question": "q"}))[0]

    assert asyncio.run(go("probe_dev")) == ""
    notes.append("0: no_place: the person's agent runs stayed full for 900 s")
    assert asyncio.run(go("probe_dev")) == NO_PLACE
    assert asyncio.run(go("probe_admin")) == NO_PLACE
    assert asyncio.run(go("investigate_round")) == ""  # only probes are asked again
