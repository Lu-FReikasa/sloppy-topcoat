"""A parameter the draft adds and no code passes: the change has no effect (live 2026-12-25, DF3:
``nodes`` was added to ``asks_about_abilities``, its one caller never passed it, and the draft's
own test was green because it set the parameter itself)."""

import pytest

from topcoat_hub.draft_checks import unpassed_parameters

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
