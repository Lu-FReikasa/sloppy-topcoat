"""The interface sheet of a fix step (interfaces.py) and the static mend after the steps
(fix_steps.settle_static): a step sees the attributes of its class and the signatures of the hub
names it uses, and a fault a type checker would name is mended in the same round."""

import json
from typing import Any

import pytest

from topcoat_hub import fix_repair, interfaces
from topcoat_hub import fix_steps as fs

SERVICE = "hub/src/topcoat_hub/svc.py"
ERRORS = "hub/src/topcoat_hub/errs.py"

ERRS = (
    "class ToolError(Exception):\n"
    '    """A tool that failed."""\n\n'
    "    def __init__(self, code: int, message: str) -> None:\n"
    "        super().__init__(message)\n"
    "        self.code = code\n"
    "        self.message = message\n\n\n"
    "def parse(text: str, *, strict: bool = False) -> str:\n"
    '    """Read a text."""\n'
    "    return text\n"
)
SVC = (
    "from topcoat_hub import errs\n"
    "from topcoat_hub.errs import (\n"
    "    ToolError,\n"
    "    parse,\n"
    ")\n\n\n"
    "class FixService:\n"
    "    def __init__(self, tools, settings) -> None:\n"
    "        self.tools = tools\n"
    "        self.settings = settings\n"
    "        self.waker = None\n"
    + "".join(f"\n    def helper_{i}(self) -> int:\n        return {i}\n" for i in range(40))
    + "\n    async def wake(self, node: str) -> int:\n"
    "        if not node:\n"
    "            raise ToolError(400, 'no node')\n"
    "        return parse(node)\n"
)
LIVE = {SERVICE: SVC, ERRORS: ERRS}


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: LIVE.get(p) for p in paths}


def test_a_class_outline_names_every_bound_attribute_and_method() -> None:
    got = interfaces.class_outline(SVC, "FixService")
    assert got is not None
    for name in ("self.tools", "self.settings", "self.waker"):
        assert name in got
    assert "async def wake(self, node: str) -> int" in got
    assert "def __init__(self, tools, settings) -> None" in got
    # the constructor of an exception, with its real parameters
    err = interfaces.outline(ERRS, "ToolError")
    assert err is not None and "def __init__(self, code: int, message: str)" in err
    fn = interfaces.outline(ERRS, "parse")
    assert fn is not None and "def parse(text: str, *, strict: bool=False) -> str" in fn
    assert interfaces.outline(ERRS, "nothing") is None


def test_hub_imports_read_imports_over_several_lines() -> None:
    got = interfaces.hub_imports(SVC)
    assert got["ToolError"] == (ERRORS, "ToolError")
    assert got["parse"] == (ERRORS, "parse")
    assert got["errs"] == (ERRORS, None)
    used = interfaces.used_hub_names("errs.parse(x); ToolError(1, 'a')", got)
    assert [u[0] for u in used] == ["errs.parse", "ToolError"]


@pytest.mark.asyncio
async def test_a_step_deep_in_a_class_sees_its_init_and_the_names_it_uses() -> None:
    """Live 2026-12-12 (2.53): a method 800 lines below ``__init__`` invented
    ``self._node_service``; 2.54 built ``ToolError("...")`` without code and message."""
    line = SVC.splitlines().index("    async def wake(self, node: str) -> int:")
    shown = "\n".join(SVC.splitlines()[line:])
    sheet = await interfaces.sheet(SERVICE, SVC, line, "wake the node", shown, read)
    assert "The class this step works in" in sheet and "self.waker" in sheet
    assert "### ToolError (hub/src/topcoat_hub/errs.py)" in sheet
    assert "def __init__(self, code: int, message: str)" in sheet
    assert "### parse" in sheet
    # nothing to show for a file that is no Python
    assert await interfaces.sheet("web/src/x.ts", "x", 0, "", "", read) == ""


@pytest.mark.asyncio
async def test_a_new_files_step_resolves_names_by_the_plans_imports() -> None:
    imports = fs.plan_imports({SERVICE: SVC})
    text = fs._imports_only(imports)
    sheet = await interfaces.sheet(
        "hub/src/topcoat_hub/new.py", text, None, "raise ToolError on a bad id", "", read
    )
    assert "def __init__(self, code: int, message: str)" in sheet


@pytest.mark.asyncio
async def test_a_name_the_module_lacks_shows_what_the_module_offers() -> None:
    """Live 2026-12-15 (2.56): ``from topcoat_hub.errs import transpose``; the mend saw nothing of
    the module and kept the name."""
    text = "from topcoat_hub.errs import transpose\n\n\ndef f(x):\n    return transpose(x)\n"
    sheet = await interfaces.sheet(
        "hub/src/topcoat_hub/new.py", text, 4, "fix the import", text, read
    )
    assert "has no transpose; it offers" in sheet
    assert "class ToolError(Exception):" in sheet and "def parse(" in sheet
    assert "def __init__(self, code: int, message: str)" in sheet


@pytest.mark.asyncio
async def test_a_repair_of_a_missing_name_sees_what_the_module_offers() -> None:
    failure = "hub/src/topcoat_hub/new.py:5: topcoat_hub.errs has no transpose"
    got = await fix_repair.module_offers(failure, {}, read)
    assert "hub/src/topcoat_hub/errs.py has no transpose; it offers" in got
    assert "class ToolError(Exception):" in got
    assert await fix_repair.module_offers("1 failed", {}, read) == ""


def test_a_repair_sees_a_long_class_by_its_outline() -> None:
    got = fix_repair.definition_of(SERVICE, SVC, "FixService")
    assert got is not None and "outline" in got
    assert "self.waker" in got and "async def wake" in got


class Asker:
    def __init__(self, answers: list[str]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, name: str, inputs: dict[str, Any]) -> tuple[str, str]:
        self.calls.append((name, inputs))
        return self.answers.pop(0), f"model-{len(self.calls)}"


def _edit(old: str, new: str) -> str:
    return json.dumps({"edits": [{"path": SERVICE, "old": old, "new": new}], "files": []})


PLAN = json.dumps(
    {
        "summary": "wake by the waker",
        "steps": [
            {
                "path": SERVICE,
                "symbol": "FixService.wake",
                "do": "ask the waker first",
            }
        ],
        "test": {"path": "hub/tests/test_svc_wake.py", "do": "the waker is asked"},
    }
)
TEST_FILE = json.dumps(
    {
        "edits": [],
        "files": [{"path": "hub/tests/test_svc_wake.py", "content": "def test(): pass\n"}],
    }
)


@pytest.mark.asyncio
async def test_an_invented_attribute_is_mended_in_the_same_round() -> None:
    """The step writes ``self._node_service``; the static check after the steps names it, one
    run of ``fix_step`` mends it with the class outline in view, and no workshop round is lost."""
    invented = _edit(
        "        return parse(node)",
        "        await self._node_service.wake(node)\n        return parse(node)",
    )
    mend = json.dumps(
        {
            "edits": [
                {
                    "path": SERVICE,
                    "old": "        await self._node_service.wake(node)\n",
                    "new": "        await self.waker(node)\n",
                }
            ],
            "files": [],
        }
    )
    # the step is asked again for the unknown attribute and keeps it
    asker = Asker([invented, invented, mend, TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", PLAN, "p")
    assert out.failed == ""
    # the step itself saw the class's attributes
    assert "self.waker" in asker.calls[0][1]["code"]
    # the mend was told the fault and saw the outline
    assert "no attribute _node_service" in asker.calls[1][1]["hint"]
    name, inputs = asker.calls[2]
    assert name == "fix_step" and "FixService has no attribute _node_service" in inputs["step"]
    assert "self.waker" in inputs["code"]
    assert any("Nachbesserung" in line and "ok" in line for line in out.log)
    from topcoat_hub import issue_fixes as fx

    _, problems, after = fx.check_edits(out.edits, dict(LIVE))
    assert problems == [] and "self.waker(node)" in (after[SERVICE] or "")
    assert "_node_service" not in (after[SERVICE] or "")


@pytest.mark.asyncio
async def test_a_mend_that_fixes_nothing_is_left_out() -> None:
    invented = _edit(
        "        return parse(node)",
        "        await self._node_service.wake(node)\n        return parse(node)",
    )
    same = json.dumps(
        {
            "edits": [
                {
                    "path": SERVICE,
                    "old": "        await self._node_service.wake(node)\n",
                    "new": "        await self._node_service.wake(node, 1)\n",
                }
            ],
            "files": [],
        }
    )
    asker = Asker([invented, invented, same, TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", PLAN, "p")
    assert out.failed == "" and len(out.edits) == 1  # the step's edit, not the mend
    assert any("behob nichts" in line for line in out.log)


@pytest.mark.asyncio
async def test_clean_steps_ask_for_no_mend() -> None:
    good = _edit(
        "        return parse(node)",
        "        if self.waker:\n            await self.waker(node)\n        return parse(node)",
    )
    asker = Asker([good, TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", PLAN, "p")
    assert out.failed == "" and [c[0] for c in asker.calls] == ["fix_step", "fix_step"]
    assert not any("Statische Prüfung" in line for line in out.log)


@pytest.mark.asyncio
async def test_a_swallowed_broad_except_is_mended_in_the_same_round() -> None:
    """Code rule 7 (code_rules): a step that adds ``except Exception: pass`` is asked in the same
    round to log, re-raise or say on the line why swallowing is right."""
    swallow = _edit(
        "        return parse(node)",
        "        try:\n            await self.waker(node)\n        except Exception:\n"
        "            pass\n        return parse(node)",
    )
    mend = json.dumps(
        {
            "edits": [
                {
                    "path": SERVICE,
                    "old": "        except Exception:\n",
                    "new": "        except Exception:  # an unwoken node is read as it is\n",
                }
            ],
            "files": [],
        }
    )
    asker = Asker([swallow, mend, TEST_FILE])
    out = await fs.run_steps(asker, read, "Frage", PLAN, "p")
    assert out.failed == ""
    name, inputs = asker.calls[1]
    assert name == "fix_step" and "broad 'except'" in inputs["step"]
    assert any("Nachbesserung" in line and "ok" in line for line in out.log)


def test_house_rules_apply_from_the_nearest_folder_up_to_the_root() -> None:
    assert interfaces.agents_paths("hub/src/x.py") == [
        "hub/src/AGENTS.md",
        "hub/AGENTS.md",
        "AGENTS.md",
    ]
    text = "# T\nintro\n## The parts\nlayout\n## Don'ts\n- no hosts\n## Before you are done\n- lint"
    assert interfaces.agents_rules(text) == "## Don'ts\n- no hosts"


@pytest.mark.asyncio
async def test_a_step_sees_the_house_rules_of_its_folder() -> None:
    rules = {
        "AGENTS.md": "# Root\n## Don'ts\n- never hard-wire a node name\n",
        "hub/src/topcoat_hub/AGENTS.md": "# Hub\n## Rules\n- log with log\n",
    }

    async def read_with_rules(paths: list[str]) -> dict[str, str | None]:
        got = await read([p for p in paths if p not in rules])
        return {**got, **{p: rules[p] for p in paths if p in rules}}

    good = _edit("        return parse(node)", "        return parse(node)  # read as is")
    asker = Asker([good, TEST_FILE])
    out = await fs.run_steps(asker, read_with_rules, "Frage", PLAN, "p")
    assert out.failed == ""
    code = asker.calls[0][1]["code"]
    assert "House rules (hub/src/topcoat_hub/AGENTS.md)" in code and "log with log" in code
    assert code.index("log with log") < code.index("never hard-wire a node name")
