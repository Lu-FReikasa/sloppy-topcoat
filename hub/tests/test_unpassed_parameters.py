"""A parameter the draft adds and no code passes: the change has no effect (live 2026-12-25, DF3:
``nodes`` was added to ``asks_about_abilities``, its one caller never passed it, and the draft's
own test was green because it set the parameter itself)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_issue_fixes import USER, _service
from tests.test_ruff_fix import Live
from topcoat_hub.draft_checks import NEVER_PASSED, unpassed_parameters

TOOLS = "hub/src/topcoat_hub/tools.py"
CALLER = "hub/src/topcoat_hub/answer.py"
TEST = "hub/tests/test_tools.py"
WAS = "def asks(text):\n    return text\n"
NOW = "def asks(text, nodes=None):\n    return text\n"


def found(now: str, caller: str = "", was: str = WAS) -> list[str]:
    files = {TOOLS: now, TEST: "asks('x', nodes={'a'})\n"}
    if caller:
        files[CALLER] = caller
    return unpassed_parameters(files, {TOOLS: was})


def test_a_new_parameter_only_the_test_passes_is_a_finding() -> None:
    (problem,) = found(NOW)
    assert problem.startswith(f"{TOOLS}:1: ") and "nodes" in problem and "asks" in problem


@pytest.mark.parametrize(
    "caller",
    [
        "asks(q, nodes=known)\n",
        "asks(q, known)\n",
        "asks(q, **kw)\n",
        "from topcoat_hub.tools import asks as a\na(q, nodes=known)\n",
        "run(asks)\n",  # handed on as a callback: who calls it is not seen
    ],
)
def test_a_parameter_that_may_be_passed_is_none(caller: str) -> None:
    assert found(NOW, caller) == []


@pytest.mark.parametrize(
    "now,was",
    [
        ("def asks(text, sleep=asyncio.sleep):\n    pass\n", WAS),  # a seam for tests
        ("@router.get('/x')\ndef asks(text, q=None):\n    pass\n", "@router.get('/x')\n" + WAS),
        ("def asks(text, nodes):\n    pass\n", WAS),  # required: a missing call fails loudly
        ("def other(a=None):\n    pass\n" + WAS, WAS),  # a new function
        ("class A(Base):\n    def f(self, a=None):\n        pass\n",
         "class A(Base):\n    def f(self):\n        pass\n"),  # an interface's method
        # unchanged calls still fill it: by place (a renamed parameter), or by any name (``**``)
        ("def asks(text, nodes=None):\n    pass\n", "def asks(text, node=None):\n    pass\n"),
        ("def asks(text, nodes=None):\n    pass\n", "def asks(*words):\n    pass\n"),
        ("def asks(text, nodes=None, **kw):\n    pass\n", "def asks(text, **kw):\n    pass\n"),
        # a dependency: FastAPI calls it and reads the parameter from the request
        ("def asks(text, q=Header(default=None)):\n    pass\n", WAS),
        ("def asks(text, q: Annotated[str, Query()] = ''):\n    pass\n", WAS),
    ],
)  # fmt: skip
def test_what_is_no_dead_parameter(now: str, was: str) -> None:
    assert found(now, was=was) == []


def test_a_constructor_is_called_by_its_class_name() -> None:
    was = "class A:\n    def __init__(self, x):\n        self.x = x\n"
    now = "class A:\n    def __init__(self, x, y=None):\n        self.x = x\n"
    assert found(now, was=was) != []
    assert found(now, "A(1, y=2)\n", was=was) == []
    assert found(now, "A(1, 2)\n", was=was) == []


def test_a_renamed_parameter_hides_no_added_one() -> None:
    was = "def asks(text, node=None):\n    pass\n"
    (problem,) = found("def asks(text, nodes=None, limit=5):\n    pass\n", was=was)
    assert "parameter limit of" in problem


def test_a_class_method_builds_its_class_with_cls() -> None:
    was = (
        "class A:\n    def __init__(self, x):\n        self.x = x\n\n"
        "    @classmethod\n    def of(cls, x):\n        return cls(x)\n"
    )
    now = was.replace("self, x)", "self, x, y=None)")
    assert found(now, was=was) != []
    assert found(now.replace("cls(x)", "cls(x, y=2)"), was=was) == []


class CutOff(Live):
    """The caller's file breaks off after its first part, so it counts as not read."""

    async def invoke(self, caller: Any, node: Any, cap: str, data: dict[str, Any]) -> Any:
        if cap == "repo.read" and data["path"] == CALLER and data["start_line"] == 1:
            return {"ok": True, "output": {"text": "x = 1", "end_line": 1, "more_after": True}}
        return await super().invoke(caller, node, cap, data)


@pytest.mark.asyncio
async def test_a_file_that_was_not_read_may_be_the_one_that_passes_it(client: TestClient) -> None:
    edits = [
        {"path": TOOLS, "old": "def asks(text):", "new": "def asks(text, nodes=None):"},
        {"path": CALLER, "old": "asks(q)", "new": "asks(q, nodes=1)"},
    ]
    service = _service(client, CutOff({TOOLS: WAS}))
    assert (await service.verify(USER, edits))[1] == []
    (problem,) = (await service.verify(USER, edits[:1]))[1]
    assert NEVER_PASSED in problem
