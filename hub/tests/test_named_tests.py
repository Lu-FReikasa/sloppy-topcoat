"""The test an issue calls red runs on the live code before anybody plans a fix (named_tests.py,
#980): green ends the investigation as solved, red is its first finding, anything unclear changes
nothing. Nothing is written and no branch is changed for it."""

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from tests.test_issue_investigation import Asker, read, report
from topcoat_hub import issue_investigation as ii
from topcoat_hub import named_tests as nt
from topcoat_hub.issue_fixes import WEB_MARK, FixError
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.project_runs import RunService

NAME = "test_a_limit_ends_the_run"
FILE = "hub/tests/test_agent.py"
# DF8's task text (issue #557), the case this was built for
DF8 = (
    "Weiter geht nicht\n\nWenn ein Lauf abgeschnitten wurde und ich gleich danach auf „Weiter“ "
    "klicke, kommt manchmal 409 `not_resumable`. In der CI ist deswegen "
    f"`tests/test_agent.py::{NAME}` einmal rot geworden; der zweite Versuch war grün. Bitte die "
    "Ursache im Dienst beheben, nicht im Test. Ein Lauf, der wirklich noch läuft, soll weiter "
    "409 bekommen."
)
ONCE = f"`{FILE}::{NAME}` fails since the last merge."
LIVE = {FILE: f"async def {NAME}(client):\n    pass\n\n\ndef test_other():\n    pass\n"}


async def live(paths: list[str]) -> dict[str, str | None]:
    return {p: LIVE.get(p) for p in paths}


class Shop:
    """The workshop as far as a run of a live test uses it."""

    def __init__(self, *ends: tuple[str, str], **status: Any) -> None:
        self.ends = list(ends)
        self.status = {"clean": True, "branch": "topcoat/live", "head": "abc123", **status}
        self.calls: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        self.refuse = False
        self._lock = asyncio.Lock()
        self.tools = SimpleNamespace(invoke=self.invoke)

    async def _live_node(self, caller: Any) -> uuid.UUID:
        return uuid.uuid4()

    async def _read(self, caller: Any, node: Any, cap: str, data: dict[str, Any]) -> Any:
        self.calls.append((cap, data, {}))
        return dict(self.status) if cap == "repo.status" else {}

    async def invoke(
        self, caller: Any, node: Any, cap: str, data: dict[str, Any], **marked: Any
    ) -> Any:
        assert self._lock.locked()  # no fix moves the workshop while the copy is made
        self.calls.append((cap, data, marked))
        if self.refuse:
            return {"ok": False, "error": {"message": "2 test runs are already going on"}}
        return {"ok": True, "output": {"job_id": "j"}}

    async def _wait_job(self, caller: Any, node: Any, job: str) -> dict[str, Any]:
        assert not self._lock.locked()
        state, log = self.ends.pop(0)
        return {"running": False, "state": state, "log": log}


GREEN = ("passed", "....\n2 passed in 3.1s")
RED = ("failed", f"F.\nFAILED tests/test_agent.py::{NAME} - assert 409 == 200\n1 failed, 1 passed")


def test_only_a_test_the_text_calls_red_counts() -> None:
    assert nt.red_names(DF8) == ([FILE], [NAME])
    assert nt.red_names(ONCE) == ([FILE], [NAME])
    # the name and the file in two sentences
    assert nt.red_names(f"See {FILE}. There {NAME} is flaky.") == ([FILE], [NAME])
    for text in (
        f"In CI schlägt `{FILE}::{NAME}` fehl.",
        f"FAILED {FILE}::{NAME} - assert 1 == 2",
        f"Red test: `{FILE}::{NAME}`",
        f"{FILE}::{NAME} failed once and passed on the second run.",
        f"When I run {FILE}::{NAME} it fails.",
    ):
        assert nt.red_names(text) == ([FILE], [NAME]), text
    # a list: all of them count, or a green rest would stand for the red one
    assert nt.red_names(f"`{FILE}::{NAME}`, `{FILE}::test_other` fail.")[1] == [NAME, "test_other"]
    for text in (
        f"Copy the setup of `{FILE}::{NAME}`.",  # a pattern
        f"`{FILE}::{NAME}` must not fail afterwards.",  # a condition for the fix
        f"`{FILE}::{NAME}` darf nicht rot werden.",
        f"The run fails with 409. Add a case next to `{NAME}` in {FILE}.",
        "test_failed_runs_are_red in a name is no claim",
        # something else fails; the test is green and would "solve" the issue
        f"`{FILE}::{NAME}` is green although the save fails with 500.",
        f"`{FILE}::{NAME}` passes, but the button is broken.",
        f"`{FILE}::{NAME}` doesn't catch that the save fails.",
        f"`{FILE}::{NAME}` ist grün, obwohl das Speichern fehlschlägt.",
        f"The save fails with 500 (see {FILE}::{NAME} for the setup).",
        f"`{FILE}::{NAME}` is no longer red, the page is still empty.",
        f"Der neue Test `{FILE}::{NAME}` soll ohne den Fix rot sein.",
    ):
        assert nt.red_names(text)[1] == [], text


@pytest.mark.asyncio
async def test_a_flaky_test_runs_several_times_on_the_live_code_and_nothing_is_written() -> None:
    shop = Shop(GREEN, GREEN, GREEN)
    got = await nt.run_named(shop, USER, DF8, live)
    assert got is not None and (got.state, got.runs, got.commit) == ("green", 3, "abc123")
    assert got.tests == [f"tests/test_agent.py::{NAME}"]
    assert {c[0] for c in shop.calls} == {"repo.status", "repo.test_start"}
    assert shop.calls[1][1]["path"] == "tests/test_agent.py"  # the node takes a file, no ::name
    # one red run among them decides; a test that is not called flaky runs once
    got = await nt.run_named(Shop(GREEN, RED), USER, DF8, live)
    assert got is not None and (got.state, got.runs) == ("red", 2) and "409 == 200" in got.output
    got = await nt.run_named(Shop(GREEN), USER, ONCE, live)
    assert got is not None and (got.state, got.runs) == ("green", 1)


@pytest.mark.asyncio
async def test_a_run_that_says_nothing_about_the_named_test_concludes_nothing() -> None:
    unclear = [
        ("passed", "2 passed, 1 skipped in 3s"),  # the named one may be the skipped one
        ("passed", ""),
        ("failed", "FAILED tests/test_agent.py::test_other - boom\n1 failed, 1 passed"),
        ("failed", f"FAILED tests/test_agent.py::{NAME}_twice - boom\n1 failed"),
        ("failed", "=== hub gate: ruff, mypy\nsrc/x.py:1:1: F401"),  # the gate, no test ran
        ("failed", f"{WEB_MARK}\nFAILED tests/test_agent.py::{NAME}"),
        ("timed_out", ""),
    ]
    for end in unclear:
        got = await nt.run_named(Shop(end), USER, ONCE, live)
        assert got is not None and got.state == "", end
    # the workshop holds other code, or takes no run
    for shop in (Shop(GREEN, clean=False), Shop(GREEN, branch="topcoat/fix-7")):
        got = await nt.run_named(shop, USER, ONCE, live)
        assert got is not None and got.state == "" and [c[0] for c in shop.calls] == ["repo.status"]
    shop = Shop(GREEN)
    shop.refuse = True
    got = await nt.run_named(shop, USER, ONCE, live)
    assert got is not None and got.state == "" and "already going on" in got.output


@pytest.mark.asyncio
async def test_a_test_that_is_not_in_the_live_code_is_not_run() -> None:
    shop = Shop(GREEN)
    text = f"`{FILE}::{NAME}` and `{FILE}::test_gone` fail."
    assert await nt.run_named(shop, USER, text, live) is None and shop.calls == []


@pytest.mark.asyncio
async def test_a_marked_projects_run_carries_the_mark() -> None:
    shop = Shop(GREEN)
    await nt.run_named(shop, USER, ONCE, live, offline=True)
    assert shop.calls[-1][2] == {"offline": True}


# --- in the investigation ------------------------------------------------------------------------


def runner(shop: Shop) -> nt.RunNamed:
    async def named(text: str) -> nt.Named | None:
        return await nt.run_named(shop, USER, text, live)

    return named


@pytest.mark.asyncio
async def test_a_green_named_test_ends_the_investigation_as_solved_without_a_plan() -> None:
    asker = Asker({})  # no model is asked at all
    inv = await ii.investigate(asker, read, ONCE, "", named=runner(Shop(GREEN)))
    assert inv.solved and inv.outcome == "solved_unreviewed" and inv.failed == ""
    assert inv.plan is None and inv.draft is None and asker.calls == []
    assert inv.text.startswith("**Schon gelöst:**") and "2 passed" in inv.text


@pytest.mark.asyncio
async def test_green_runs_of_a_flaky_test_are_a_finding_and_no_end() -> None:
    # a race passes three times on code that still has the fault (DF5 has DF8's text)
    asker = Asker({"investigate_round": [report()]})
    inv = await ii.investigate(asker, read, DF8, "", named=runner(Shop(GREEN, GREEN, GREEN)))
    assert not inv.solved and inv.plan is not None
    findings = asker.calls[0][1]["findings"]
    assert "3-mal grün" in findings and "kein Beweis" in findings
    # however the issue says "now and then"
    for how in ("fails occasionally", "failed once in CI", "fails randomly", "ist selten rot"):
        got = await nt.run_named(Shop(GREEN, GREEN, GREEN), USER, f"`{FILE}::{NAME}` {how}.", live)
        assert got is not None and got.flaky and got.runs == 3, how


@pytest.mark.asyncio
async def test_a_red_named_test_is_the_first_finding() -> None:
    asker = Asker({"investigate_round": [report()]})
    inv = await ii.investigate(asker, read, ONCE, "", named=runner(Shop(RED)))
    assert inv.plan is not None and not inv.solved
    assert "auf dem heutigen Code: rot" in asker.calls[0][1]["findings"]
    assert "assert 409 == 200" in asker.calls[0][1]["findings"]


@pytest.mark.asyncio
async def test_an_unclear_or_broken_run_leaves_the_investigation_as_it_was() -> None:
    async def broken(text: str) -> nt.Named | None:
        raise FixError(503, "node_asleep", "asleep")

    for named in (runner(Shop(("passed", "1 skipped"))), broken):
        asker = Asker({"investigate_round": [report()]})
        inv = await ii.investigate(asker, read, ONCE, "", named=named)
        assert inv.plan is not None
        assert "auf dem heutigen Code: rot" not in asker.calls[0][1]["findings"]


@pytest.mark.asyncio
async def test_what_must_stay_true_goes_into_the_order_of_the_drafts_test() -> None:
    # live (DF8): the draft took away the 409 its own report said a running task still gets
    doc = json.loads(report())
    doc["report"]["checks"] = [
        "Weiter klappt sofort nach einem abgeschnittenen Lauf",
        "Ein laufender Lauf bekommt weiterhin 409",
        "Ein laufender Lauf bekommt weiterhin 409",
    ]
    inv = await ii.investigate(Asker({"investigate_round": [json.dumps(doc)]}), read, "F", "")
    assert inv.plan is not None
    do = inv.plan["test"]["do"]
    assert do.startswith("empty is refused\nAlso assert what must stay true")
    assert do.count("weiterhin 409") == 1 and "Weiter klappt" not in do
    # written again after a refused plan, it does not grow
    raw = {"test": {"do": do}}
    ii.keep_true(doc["report"], raw)
    assert raw["test"]["do"] == do
    # a test that exists already is not written: nobody would read the order
    there: dict[str, Any] = {"test": {"do": "the list test covers it", "covered": True}}
    ii.keep_true(doc["report"], there)
    assert there["test"]["do"] == "the list test covers it"


@pytest.mark.asyncio
async def test_only_an_issues_first_investigation_runs_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """A person who asks again after "solved" is not answered with the same green test."""
    asked: list[bool] = []

    async def investigate(*_: Any, named: Any = None, **__: Any) -> ii.Investigation:
        asked.append(named is not None)
        return ii.Investigation(text="t", outcome="no_report")

    monkeypatch.setattr(ii, "investigate", investigate)
    node = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), title="T", body="B")

    class Db:
        async def __aenter__(self) -> "Db":
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        async def scalar(self, _: Any) -> Any:
            return node

    async def nothing(*_: Any) -> Any:
        return ""

    async def no_wiki(*_: Any) -> tuple[str, bool]:
        return "", False

    async def no_runner(*_: Any) -> None:
        return None

    for before in ("", "**Schon gelöst:** der Test ist grün"):

        async def previous(*_: Any, before: str = before) -> tuple[str, None]:
            return before, None

        svc = object.__new__(RunService)
        svc._sessionmaker = Db  # type: ignore[assignment]
        svc.fixes, svc.blocks, svc._step_questions = object(), SimpleNamespace(), {}
        svc._previous_investigation = previous  # type: ignore[method-assign]
        svc._wiki_for = no_wiki  # type: ignore[method-assign]
        svc._asker = svc._model_of = nothing  # type: ignore[method-assign]
        svc._try_runner = no_runner  # type: ignore[method-assign]
        await svc._investigate(USER, uuid.uuid4(), "start")
    assert asked == [True, False]
