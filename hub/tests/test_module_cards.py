"""Module cards (module_cards.py) and the planner's view of what the named files use."""

from __future__ import annotations

import uuid
from types import SimpleNamespace as NS
from typing import Any

import pytest
from fastapi.testclient import TestClient

from topcoat_hub import module_cards as mc

VIEWS = (
    "MAX_NODES = 5\n"
    "def node_summary(node, inv: dict | None, connected, latest_release=None,"
    " *, wake: bool = False) -> dict:\n"
    "    return {}\n"
    "async def loose(a, /, b, *rest, **kw):\n"
    "    return kw\n"
)
MODELS = (
    "class Base:\n    pass\n"
    "class NodeEvent(Base):\n"
    '    __tablename__ = "node_events"\n'
    "    id: int\n"
    "    ts: str\n"
    "    def __init__(self, kind):\n"
    "        self.kind = kind\n"
    "    def age(self, now: float) -> float:\n"
    "        self.seen = now\n"
    "        return 0.0\n"
    "    @staticmethod\n"
    "    def make(kind):\n"
    "        return NodeEvent(kind)\n"
)


def test_a_signature_keeps_parameters_annotations_and_marks_defaults() -> None:
    import ast

    fn = ast.parse(VIEWS).body[1]
    assert isinstance(fn, ast.FunctionDef)
    assert mc.signature(fn) == (
        "def node_summary(node, inv: dict | None, connected, latest_release = …, *, "
        "wake: bool = …) -> dict"
    )
    odd = ast.parse(VIEWS).body[2]
    assert isinstance(odd, ast.AsyncFunctionDef)
    assert mc.signature(odd) == "async def loose(a, /, b, *rest, **kw)"


def test_a_card_lists_functions_classes_with_their_data_and_constants() -> None:
    card = mc.card("hub/src/topcoat_hub/models.py", MODELS + "LIMIT = 3\nname = 'x'\n")
    assert card[1] == "class NodeEvent(Base): attributes id, ts, kind, seen (no other attribute)"
    assert "  def NodeEvent.__init__(kind)" in card
    assert "  def NodeEvent.age(now: float) -> float" in card
    assert "  def NodeEvent.make(kind)" in card  # a static method keeps its first parameter
    assert card[-1] == "constant LIMIT" and "constant name" not in card
    assert mc.card("web/src/x.ts", "export const a = 1") == []
    assert mc.card("hub/x.py", "def broken(:\n") == []


def test_the_hub_names_a_file_uses_are_found_by_their_module() -> None:
    gui = (
        "from topcoat_hub.models import NodeEvent\n"
        "from topcoat_hub import views\n"
        "import topcoat_hub.clock as clock\n"
        "from fastapi import APIRouter\n"
        "def nodes(rows):\n"
        "    from topcoat_hub.project_base import get_node\n"
        "    return views.node_summary(rows), clock.now(), get_node\n"
    )
    assert mc.hub_uses("hub/src/topcoat_hub/api/gui.py", gui) == {
        "topcoat_hub.models": ["NodeEvent"],
        "topcoat_hub.project_base": ["get_node"],
        "topcoat_hub.views": ["node_summary"],
        "topcoat_hub.clock": ["now"],
    }
    assert mc.module_path("topcoat_hub.views") == "hub/src/topcoat_hub/views.py"
    assert mc.module_path("fastapi") is None


def test_the_helpers_a_test_imports_from_another_test_module_are_found() -> None:
    """Live 2026-12-20 (issue 2.77): the draft of a test invented its setup, because the helpers
    its file imports from tests.test_secretary were never shown."""
    test = (
        "from tests.test_secretary import _hand_on, _service\n"
        "from topcoat_hub.models import DEV_ADMIN_ID\n"
        "async def test_x(client):\n"
        "    handed, fake, conv = await _hand_on(client)\n"
    )
    assert mc.hub_uses("hub/tests/test_order_retry.py", test) == {
        "tests.test_secretary": ["_hand_on", "_service"],
        "topcoat_hub.models": ["DEV_ADMIN_ID"],
    }
    assert mc.module_path("tests.test_secretary") == "hub/tests/test_secretary.py"
    assert mc.module_path("tests") is None


def test_only_the_used_names_of_a_module_are_shown() -> None:
    shown = mc.lines_for("hub/src/topcoat_hub/views.py", VIEWS, ["node_summary", "gone"])
    assert shown == [
        "def node_summary(node, inv: dict | None, connected, latest_release = …, *, "
        "wake: bool = …) -> dict"
    ]
    assert mc.lines_for("hub/src/topcoat_hub/views.py", VIEWS, ["MAX_NODES"]) == [
        "constant MAX_NODES"
    ]


@pytest.mark.asyncio
async def test_the_planner_sees_what_the_named_files_use_from_other_modules(
    client: TestClient,
) -> None:
    """Live 2026-12-11, 2.37: the drafts called ``node_summary(wakerable=...)`` and read
    ``NodeEvent.created_at``; both are defined outside the file the issue names. The planner now
    gets their signature and columns; a refusal that names the defining file makes that file one
    of the named ones in the next run."""
    from topcoat_hub.project_events import PERSON
    from topcoat_hub.project_runs import RunService

    gui_path = "hub/src/topcoat_hub/api/gui.py"
    gui = (
        "from topcoat_hub.models import NodeEvent\n"
        "from topcoat_hub import views\n"
        "def nodes(rows):\n"
        "    return [views.node_summary(r, None, True) for r in rows], NodeEvent\n"
    )
    live = {
        gui_path: gui,
        "hub/src/topcoat_hub/views.py": VIEWS,
        "hub/src/topcoat_hub/models.py": MODELS,
    }
    asked: list[list[str]] = []

    async def read_live(user_id: Any, paths: list[str]) -> dict[str, str | None]:
        asked.append(list(paths))
        return {p: live.get(p) for p in paths}

    runs = RunService(client.app.state.sessionmaker, NS(), PERSON)
    runs.fixes = NS(read_live=read_live)
    node = NS(title="Wecken", body=f"Dateien: {gui_path}\n")
    shown = await runs._named_places(uuid.uuid4(), node)  # type: ignore[arg-type]
    assert "Was diese Dateien aus anderen Hub-Modulen benutzen" in shown
    assert "def node_summary(node, inv: dict | None, connected" in shown
    assert "class NodeEvent(Base): attributes id, ts, kind, seen" in shown
    assert "MAX_NODES" not in shown and "loose" not in shown  # only what is used

    feedback = (
        "Der Fix scheiterte: node_summary() takes no keyword argument wakerable "
        "(defined in hub/src/topcoat_hub/views.py)."
    )
    again = await runs._named_places(uuid.uuid4(), node, feedback)  # type: ignore[arg-type]
    places = again.split("## Was diese Dateien")[0]
    assert "hub/src/topcoat_hub/views.py:\n" in places and "function node_summary (lines" in places


def test_the_names_an_issue_calls_by_their_module_are_found() -> None:
    """Live 2026-12-20, 2.78: the issue said gateway.may_wake(); the draft used
    gateway.background_work, because only names the files used already had a card."""
    from topcoat_hub.project_runs import mentioned_names

    text = "nur wenn gateway.may_wake() wahr ist; self.row_model(avoid=...); Path.read_text()"
    assert mentioned_names(text) == {"hub/src/topcoat_hub/gateway.py": ["may_wake"]}


def test_a_place_the_issue_points_at_gives_the_planner_its_function() -> None:
    """Live 2026-12-20, 2.81: "build it like secretary.route (secretary.py:221)"; the planner saw
    the name only and read the gateway's answer as a string."""
    from topcoat_hub.project_runs import pattern_places, pattern_source

    text = "nach dem Muster von secretary.route (secretary.py:221) und chat_engine/answer.py:3"
    assert pattern_places(text) == [
        ("hub/src/topcoat_hub/secretary.py", 221),
        ("hub/src/topcoat_hub/chat_engine/answer.py", 3),
    ]
    code = (
        "import x\n\n\nasync def route(a):\n    data = await call(a)\n    return data['choices']\n"
    )
    shown = pattern_source("hub/src/topcoat_hub/secretary.py", code, 5)
    assert shown.startswith("async def route(a):") and "data['choices']" in shown
    assert pattern_source("hub/src/topcoat_hub/secretary.py", code, 1) == ""
