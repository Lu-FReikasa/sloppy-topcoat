"""Ruff's safe fixes in a fix draft (ruff_fix.py, #983)."""

import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_issue_fixes import FakeTools, _service
from topcoat_hub import ruff_fix
from topcoat_hub.models import DEV_ADMIN_ID as USER

HUB = Path(__file__).resolve().parents[1]
TEST = "hub/tests/test_new.py"
MESSY = (
    "from topcoat_hub import tools\nimport os\nimport pytest\n\n\n"
    "def test_x():\n    x = {'a':1}   \n    \n    assert os.name and tools and pytest and x\n"
)
CLEAN = (
    "import os\n\nimport pytest\n\nfrom topcoat_hub import tools\n\n\n"
    'def test_x():\n    x = {"a": 1}\n\n    assert os.name and tools and pytest and x\n'
)


def test_the_settings_are_the_repositorys() -> None:
    ruff = tomllib.loads((HUB / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]
    assert ruff["line-length"] == ruff_fix.LINE_LENGTH
    assert ruff["target-version"] == ruff_fix.TARGET
    assert set(ruff["lint"]["select"]) == set(ruff_fix.SELECT)
    assert set(ruff["lint"]["ignore"]) == set(ruff_fix.IGNORE)


@pytest.mark.asyncio
async def test_whitespace_import_order_and_format_are_mended_and_nothing_unsafe() -> None:
    assert await ruff_fix.fixed(TEST, MESSY) == CLEAN
    # a file of the repository is left as it is: the settings are those the lint runs with
    for path in ("src/topcoat_hub/issue_fixes.py", "tests/test_issue_fixes.py"):
        text = (HUB / path).read_text(encoding="utf-8")
        assert await ruff_fix.fixed(f"hub/{path}", text) == text
    # a finding without a safe fix stays for the gate to name
    left = "def f():\n    unused = g()\n"
    assert await ruff_fix.fixed("hub/src/topcoat_hub/x.py", left) == left
    for path, text in (("web/src/a.ts", "let a  = 1"), (TEST, "def broken(:\n"), (TEST, "")):
        assert await ruff_fix.fixed(path, text) == text


@pytest.mark.asyncio
async def test_without_ruff_or_with_a_ruff_that_hangs_the_text_stays(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    slow = tmp_path / "ruff"
    slow.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    slow.chmod(0o755)
    monkeypatch.setattr(ruff_fix, "TIMEOUT", 0.2)
    for binary in (None, str(slow)):
        monkeypatch.setattr(ruff_fix, "_binary", lambda b=binary: b)
        assert await ruff_fix.fixed(TEST, MESSY) == MESSY


class Live(FakeTools):
    """A workshop whose live code is ``files``."""

    def __init__(self, files: dict[str, str]) -> None:
        super().__init__()
        self.files = files

    async def invoke(self, caller: Any, node: Any, cap: str, data: dict[str, Any]) -> Any:
        if cap != "repo.read":
            return await super().invoke(caller, node, cap, data)
        text = self.files.get(data["path"])
        if text is None:
            return {"ok": False, "error": {"message": "no such file"}}
        # like the node: the lines of the file, without the last line break
        return {"ok": True, "output": {"text": text.removesuffix("\n")}}


@pytest.mark.asyncio
async def test_a_draft_is_mended_before_its_edits_are_shown(client: TestClient) -> None:
    good, untidy = "hub/src/topcoat_hub/good.py", "hub/src/topcoat_hub/untidy.py"
    live = {
        good: '"""Good."""\n\n\ndef one():\n    return 1\n\n\ndef two():\n    return 2\n',
        untidy: "def one():\n    return   1\n\n\ndef two():\n    return 2\n",
    }
    service = _service(client, Live(live))
    edits = [
        {"path": p, "old": "    return 2\n", "new": "    a = {'b':2}\n    return a\n"}
        for p in (good, untidy)
    ]
    new = [{"path": TEST, "content": MESSY}]
    out, problems = await service.verify(USER, edits, new)
    assert problems == []
    assert new[0]["content"] == CLEAN
    # the edited file gets one more edit; the one that was untidy before is not reformatted
    assert [e["path"] for e in out] == [good, untidy, good]
    text = live[good]
    for e in (e for e in out if e["path"] == good):
        assert text.count(e["old"]) == 1
        text = text.replace(e["old"], e["new"])
    assert text == live[good].replace("    return 2\n", '    a = {"b": 2}\n    return a\n')
