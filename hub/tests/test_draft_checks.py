"""The static checks of a draft (draft_checks.py) on the faults of the live drafts of 2026-12-10."""

from __future__ import annotations

import pytest

from topcoat_hub import draft_checks as dc


def _reader(texts: dict[str, str]):
    asked: list[list[str]] = []

    async def read(paths: list[str]) -> dict[str, str | None]:
        asked.append(paths)
        return {p: texts.get(p) for p in paths}

    read.asked = asked  # type: ignore[attr-defined]
    return read


def test_unused_imports_are_named_with_their_line() -> None:
    ts = (
        'import type { ProjectMessageInfo, ProjectNode } from "./types";\n'
        'import { render, screen } from "@testing-library/react";\n'
        "export const f = (n: ProjectNode) => render(n);\n"
    )
    found = dc.unused_imports("web/src/project/ListView.tsx", ts)
    assert found == [
        "web/src/project/ListView.tsx:1: ProjectMessageInfo is imported but never used",
        "web/src/project/ListView.tsx:2: screen is imported but never used",
    ]
    py = "from __future__ import annotations\nimport re\nimport json\n\nX = json.dumps({})\n"
    assert dc.unused_imports("hub/src/topcoat_hub/x.py", py) == [
        "hub/src/topcoat_hub/x.py:2: re is imported but never used"
    ]
    assert dc.unused_imports("hub/src/topcoat_hub/__init__.py", "import re\n") == []


def test_a_key_twice_in_a_catalogue_and_broken_python_are_found() -> None:
    twice = '{"project": {"messageStates": {"a": "x"}, "messageStates": {"b": "y"}}}'
    [problem] = dc.syntax_problems("web/src/i18n/en.json", twice)
    assert "messageStates" in problem and "twice" in problem
    [problem] = dc.syntax_problems("hub/src/topcoat_hub/x.py", "def f(:\n    pass\n")
    assert problem.startswith("hub/src/topcoat_hub/x.py:1: syntax error")
    assert dc.syntax_problems("web/src/i18n/en.json", '{"a": {"b": 1}, "c": {"b": 2}}') == []


def test_a_new_test_that_reads_source_text_is_refused() -> None:
    text = (
        "def test_no_button():\n"
        '    src = (REPO / "web/src/chat/WorkCards.tsx").read_text()\n'
        '    assert "talkDirectly" not in src\n'
    )
    path = "hub/tests/test_workcards_no_talk_directly.py"
    assert dc.source_text_tests(path, text)
    assert dc.file_problems(path, text, new=False) == []  # an existing test may have a reason
    assert any("source code as text" in p for p in dc.file_problems(path, text, new=True))


@pytest.mark.asyncio
async def test_a_fake_imported_from_the_module_under_test_is_refused() -> None:
    """Live 2.32: ``from topcoat_hub.issue_fixes import FakeTools`` (it is in the test file)."""
    read = _reader(
        {
            "hub/src/topcoat_hub/issue_fixes.py": "class FixService:\n    pass\n\nMAX = 1\n",
            "hub/tests/test_issue_fixes.py": "class FakeTools:\n    pass\n",
        }
    )
    test = (
        "from topcoat_hub.issue_fixes import FakeTools, FixService, MAX\n"
        "from tests.test_issue_fixes import FakeTools as Fake\n"
        "def test_x():\n    assert FakeTools and FixService and MAX and Fake\n"
    )
    [problem] = await dc.import_problems({"hub/tests/test_new.py": test}, read)
    assert problem.startswith("hub/tests/test_new.py:1: topcoat_hub.issue_fixes has no FakeTools")
    assert "test file" in problem


@pytest.mark.asyncio
async def test_a_name_the_gui_module_does_not_export_is_refused() -> None:
    """Live 2.29: the test imported ``label`` from ./ListView, which declared it without export."""
    read = _reader(
        {
            "web/src/project/ListView.tsx": (
                "function label() {}\nexport function ListView() {}\n"
                "const x = 1;\nexport { x as shown };\n"
            ),
            "web/src/project/types.ts": "export type ProjectNode = { id: string };\n",
            "web/src/project/all.ts": 'export * from "./types";\n',
        }
    )
    test = (
        'import { label, ListView, shown } from "./ListView";\n'
        'import type { ProjectNode } from "./types";\n'
        'import { Anything } from "./all";\n'
        'import { x } from "./gone";\n'
    )
    found = await dc.import_problems({"web/src/project/ListView.test.tsx": test}, read)
    assert found == [
        "web/src/project/ListView.test.tsx:1: ./ListView does not export label",
        "web/src/project/ListView.test.tsx:4: there is no module './gone'",
    ]


@pytest.mark.asyncio
async def test_the_draft_s_own_version_of_a_module_counts() -> None:
    read = _reader({"web/src/project/ListView.tsx": "function label() {}\n"})
    files = {
        "web/src/project/ListView.tsx": "export function label() {}\n",
        "web/src/project/ListView.test.tsx": 'import { label } from "./ListView";\nlabel();\n',
    }
    assert await dc.import_problems(files, read) == []


@pytest.mark.asyncio
async def test_the_catalogues_must_keep_the_same_keys() -> None:
    read = _reader({"web/src/i18n/de.json": '{"a": {"b": "x"}}'})
    files = {"web/src/i18n/en.json": '{"a": {"b": "x", "c": "y"}}'}
    [problem] = await dc.catalogue_problems(files, read)
    assert problem.startswith("web/src/i18n/de.json lacks 1 key(s)") and "a.c" in problem
    assert await dc.catalogue_problems({"hub/x.py": ""}, read) == []


@pytest.mark.asyncio
async def test_a_clean_draft_has_no_problems() -> None:
    read = _reader({"hub/src/topcoat_hub/x.py": "def f(a, b):\n    return a + b\n"})
    files = {
        "hub/src/topcoat_hub/x.py": "def f(a, b):\n    return a - b\n",
        "hub/tests/test_x.py": "from topcoat_hub.x import f\n\ndef test_f():\n    assert f(2, 1)\n",
    }
    assert await dc.draft_problems(files, read, {"hub/tests/test_x.py"}) == []
