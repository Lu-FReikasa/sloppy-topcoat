"""The static checks of a draft (draft_checks.py) on the faults of the live drafts of 2026-12-10."""

from __future__ import annotations

import time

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


def test_unused_python_imports_are_taken_out() -> None:
    text = (
        "from typing import Any\n"
        "import json, re\n"
        "from tests.conftest import AUTH, TEST_DB_URL\n\n\n"
        "def test_x():\n    assert json.dumps(TEST_DB_URL)\n"
    )
    fixed, dropped = dc.without_unused_imports("hub/tests/test_x.py", text)
    assert dropped == ["AUTH", "Any", "re"]
    assert fixed.startswith("import json\nfrom tests.conftest import TEST_DB_URL\n")
    assert dc.unused_imports("hub/tests/test_x.py", fixed) == []
    compile(fixed, "x", "exec")


def test_a_name_only_in_a_docstring_or_comment_is_unused() -> None:
    """Live 2.56: ``chords`` stood only in a docstring; ruff F401 failed the gate."""
    text = (
        '"""Edits of a sheet."""\n\n'
        "from topcoat_hub.sheets import chordpro, chords\n"
        "from typing import TYPE_CHECKING\n"
        "import json  # json is mentioned here only\n\n"
        "if TYPE_CHECKING:\n    from x import Y\n\n"
        "def f(s: 'Y') -> str:\n"
        '    """Shift all chords of ``s``."""\n'
        "    return chordpro.parse(s).chords\n"
    )
    assert dc.unused_imports("hub/src/topcoat_hub/x.py", text) == [
        "hub/src/topcoat_hub/x.py:3: chords is imported but never used",
        "hub/src/topcoat_hub/x.py:5: json is imported but never used",
    ]
    fixed, dropped = dc.without_unused_imports("hub/src/topcoat_hub/x.py", text)
    assert sorted(dropped) == ["chords", "json"]
    assert "from topcoat_hub.sheets import chordpro\n" in fixed
    assert "from x import Y" in fixed  # a quoted annotation uses it


def test_unused_ts_imports_are_taken_out() -> None:
    text = (
        'import { describe, expect, it, vi } from "vitest";\n'
        'import { render, screen } from "@testing-library/react";\n'
        'import type { WorkCard } from "../types";\n'
        'import React from "react";\n'
        "describe('x', () => it('y', () => expect(render).toBeTruthy()));\n"
    )
    fixed, dropped = dc.without_unused_imports("web/src/chat/X.test.tsx", text)
    assert dropped == ["React", "WorkCard", "screen", "vi"]
    assert fixed.splitlines()[:2] == [
        'import { describe, expect, it } from "vitest";',
        'import { render } from "@testing-library/react";',
    ]
    assert "WorkCard" not in fixed and "React" not in fixed
    assert dc.unused_imports("web/src/chat/X.test.tsx", fixed) == []


@pytest.mark.asyncio
async def test_a_submodule_imported_from_its_package_is_no_problem() -> None:
    """Live 2026-12-11, 2.37: ``from topcoat_hub import clock`` was refused (clock is a module)."""
    read = _reader(
        {
            "hub/src/topcoat_hub/__init__.py": '"""Topcoat."""\n',
            "hub/src/topcoat_hub/clock.py": "def now():\n    pass\n",
        }
    )
    text = "from topcoat_hub import clock, nothing_here\n\nclock.now()\nnothing_here()\n"
    found = await dc.import_problems({"hub/src/topcoat_hub/api/gui.py": text}, read)
    assert found == ["hub/src/topcoat_hub/api/gui.py:1: topcoat_hub has no nothing_here"]


def test_what_the_workshop_reads_as_a_secret_is_named_before_the_commit() -> None:
    """Live 2026-12-11, 2.32: a test's ``auth=AUTH`` made the workshop keep nothing of the draft.
    The rules mirror node/internal/tools/mask.go (inlinePair, secretkey.Is, harmlessValue)."""
    flagged = dc.secret_lookalikes(
        "hub/tests/test_x.py",
        ["    r = client.get(url, auth=AUTH)", 'json={"apiToken": "abc"}', "headers=AUTH"],
    )
    assert len(flagged) == 2 and "auth=AUTH" in flagged[0] and "apiToken" in flagged[1]
    assert dc.secret_lookalikes("x.py", ['password="${DB}"', "author = x", "passed = 1"]) == []
    # only what the draft adds counts: the live file's own lines are committed already
    before = "token = load()\n"
    assert dc.file_problems("hub/src/topcoat_hub/x.py", before + "A = 1\n", before=before) == []


# --- attributes and keyword arguments (live drafts of 2.34 and 2.37, 2026-12-11) -----------------

MODELS = (
    "from sqlalchemy.orm import DeclarativeBase, Mapped\n"
    "class Base(DeclarativeBase):\n"
    "    pass\n"
    "class NodeEvent(Base):\n"
    '    __tablename__ = "node_events"\n'
    "    id: Mapped[int]\n"
    "    node_id: Mapped[str]\n"
    "    kind: Mapped[str]\n"
    "    ts: Mapped[str]\n"
)
VIEWS = (
    "def node_summary(node, inv, connected, latest_release=None):\n"
    "    return {}\n"
    "def loose(**kw):\n"
    "    return kw\n"
)
LIVE = {"hub/src/topcoat_hub/models.py": MODELS, "hub/src/topcoat_hub/views.py": VIEWS}


@pytest.mark.asyncio
async def test_an_attribute_a_method_reads_that_its_class_never_sets_is_named() -> None:
    before = (
        "class RunService:\n"
        "    def __init__(self, store):\n"
        "        self._store = store\n"
        "    async def run(self):\n"
        "        return self._store\n"
    )
    after = before + "    async def review(self):\n        return await self._gateway.ask()\n"
    path = "hub/src/topcoat_hub/project_runs.py"
    found = await dc.attribute_problems({path: after}, _reader({}), {path: before})
    assert found == [f"{path}:7: RunService has no attribute _gateway"]


@pytest.mark.asyncio
async def test_a_column_and_a_keyword_the_hub_does_not_have_are_named_with_the_near_ones() -> None:
    gui = (
        "from topcoat_hub.models import NodeEvent\n"
        "from topcoat_hub.views import node_summary\n"
        "def nodes(rows):\n"
        "    order = NodeEvent.created_at.desc()\n"
        "    ok = NodeEvent.ts.desc(), NodeEvent.node_id, NodeEvent.__table__\n"
        "    return [node_summary(n, i, True, latest_release=None, wakerable=True)\n"
        "            for n, i in rows]\n"
    )
    path = "hub/src/topcoat_hub/api/gui.py"
    found = await dc.attribute_problems({path: gui}, _reader(LIVE), {path: None})
    # each names the file that defines it: the next plan reads that file's places (2.37 needed a
    # new parameter in views.py, which no plan had shown)
    assert found == [
        f"{path}:4: NodeEvent has no attribute created_at; NodeEvent has: id, kind, node_id, ts"
        " (defined in hub/src/topcoat_hub/models.py)",
        f"{path}:6: node_summary() takes no keyword argument wakerable"
        " (it takes: connected, inv, latest_release, node)"
        " (defined in hub/src/topcoat_hub/views.py)",
    ]


@pytest.mark.asyncio
async def test_what_cannot_be_told_is_left_to_the_workshop() -> None:
    text = (
        "from pydantic import BaseModel\n"
        "from topcoat_hub.views import loose\n"
        "from topcoat_hub import views\n"
        "class Shape(BaseModel):\n"  # a base it cannot read: anything may come from there
        "    def f(self):\n"
        "        return self.model_dump()\n"
        "class Lazy:\n"
        "    def __getattr__(self, name):\n"
        "        return name\n"
        "    def g(self):\n"
        "        return self.anything\n"
        "class Plain:\n"
        "    size = 1\n"
        "    def __init__(self):\n"
        "        self.a, self.b = 1, 2\n"
        "    def h(self):\n"
        "        return self.a + self.b + self.size + self.h.__name__ + self.__class__.__name__\n"
        "    @classmethod\n"
        "    def make(cls):\n"
        "        return cls.size\n"
        "x = loose(anything=1)\n"  # **kwargs
        "y = views.node_summary(1, 2, True, latest_release=None)\n"
    )
    path = "hub/src/topcoat_hub/x.py"
    assert await dc.attribute_problems({path: text}, _reader(LIVE), {path: None}) == []


@pytest.mark.asyncio
async def test_a_fault_the_live_code_already_has_is_not_the_draft_s() -> None:
    before = "class A:\n    def f(self):\n        return self.missing\n"
    after = before + "    def g(self):\n        return 1\n"
    path = "hub/src/topcoat_hub/a.py"
    assert await dc.attribute_problems({path: after}, _reader({}), {path: before}) == []


@pytest.mark.asyncio
async def test_draft_problems_include_the_attribute_check() -> None:
    path = "hub/src/topcoat_hub/api/gui.py"
    text = "from topcoat_hub.models import NodeEvent\nX = NodeEvent.type\n"
    found = await dc.draft_problems({path: text}, _reader(LIVE), before={path: None})
    assert (
        f"{path}:2: NodeEvent has no attribute type; NodeEvent has: id, kind, node_id, ts"
        " (defined in hub/src/topcoat_hub/models.py)" in found
    )


@pytest.mark.asyncio
async def test_the_self_of_a_class_nested_in_a_method_is_its_own() -> None:
    text = (
        "from http.server import BaseHTTPRequestHandler\n"
        "class FakeGitHub:\n"
        "    def __init__(self):\n"
        "        self.requests = []\n"
        "        class Handler(BaseHTTPRequestHandler):\n"
        "            def do_GET(self):\n"
        "                self.send_response(200, message=None)\n"
        "                return self.path\n"
        "    def seen(self):\n"
        "        return self.requests, self.missing\n"
    )
    path = "hub/tests/test_x.py"
    found = await dc.attribute_problems({path: text}, _reader({}), {path: None})
    assert found == [f"{path}:10: FakeGitHub has no attribute missing"]


@pytest.mark.asyncio
async def test_a_file_with_a_value_the_node_masked_is_still_checked() -> None:
    """Live 2026-12-11, 2.34: repo.read gave line 2727 of project_runs.py as
    ``secret = «masked:password»`` (tools.Mask). The file did not parse, so the attribute check
    passed over it and ``self._gateway`` reached the workshop three times; the planner saw none of
    the file's names either."""
    from topcoat_hub import code_symbols, module_cards

    before = (
        "class RunService:\n"
        "    def __init__(self, store):\n"
        "        self._store = store\n"
        "    def check(self, d):\n"
        "        secret = \u00abmasked:password\u00bb\n"
        "        return secret\n"
    )
    after = before + "    async def review(self):\n        return await self._gateway.ask()\n"
    path = "hub/src/topcoat_hub/project_runs.py"
    found = await dc.attribute_problems({path: after}, _reader({}), {path: before})
    assert found == [f"{path}:8: RunService has no attribute _gateway"]
    names = [s.name for s in code_symbols.symbols(path, before)]
    assert "RunService.check" in names
    assert module_cards.card(path, before)[0].startswith("class RunService")


PLAN_MODULE = {
    "hub/src/topcoat_hub/fix_plans.py": (
        "from dataclasses import dataclass, field\n\n\n"
        "@dataclass\nclass Plan:\n    summary: str\n    steps: list[str]\n    test_path: str\n"
        "    test_do: str\n    notes: list[str] = field(default_factory=list)\n"
    )
}


@pytest.mark.asyncio
async def test_a_dataclass_of_the_hub_built_with_wrong_fields_is_named() -> None:
    """Live 2026-12-11 (2.48): five drafts built fix_steps.Plan without test_path and test_do, or
    with a field test it does not have; each was found only by a workshop run."""
    path = "hub/tests/test_new_symbol.py"
    text = (
        "from topcoat_hub.fix_plans import Plan\n\n\n"
        "def test_a():\n    assert Plan('s', [])\n\n\n"
        "def test_b():\n    assert Plan(summary='s', steps=[], test='t')\n\n\n"
        "def test_c():\n    assert Plan('s', [], 'p', 'd', notes=['x'])\n"
    )
    found = await dc.attribute_problems({path: text}, _reader(PLAN_MODULE), {path: None})
    assert len(found) == 2
    assert found[0].startswith(
        f"{path}:5: Plan(...) misses the required field(s) test_path, test_do"
    )
    assert "its fields: summary, steps, test_path, test_do, notes=…" in found[0]
    assert "(defined in hub/src/topcoat_hub/fix_plans.py)" in found[0]
    assert found[1].startswith(f"{path}:9: Plan(...) has no field test")


def test_a_dataclass_the_check_cannot_tell_is_left_alone() -> None:
    import ast

    own_init = ast.parse("@dataclass\nclass A:\n    a: int\n    def __init__(self): ...\n")
    based = ast.parse("@dataclass\nclass B(Base):\n    a: int\n")
    plain = ast.parse("class C:\n    a: int\n")
    for tree in (own_init, based, plain):
        assert dc._dataclass_fields(tree.body[0]) is None  # type: ignore[arg-type]


def test_spaces_at_line_ends_and_unused_unpacked_names_are_mended() -> None:
    text = (
        "def test_x():\n    \n    subs, parsed = split()  \n    assert parsed\n"
        "    for key, value in pairs():\n        print(value)\n"
    )
    clean, notes = dc.tidy("hub/tests/test_x.py", text)
    assert "    \n" not in clean and "split()  " not in clean
    assert "_subs, parsed = split()" in clean and "for _key, value in" in clean
    assert any("unused unpacked names" in n for n in notes)
    assert dc.tidy("docs/x.md", "a  \n") == ("a  \n", [])


def test_a_name_of_a_new_module_gets_its_import() -> None:
    new = {
        "path": "hub/src/topcoat_hub/sheet_tools.py",
        "content": "SHEETS_ID = 1\n\n\nclass SheetTools:\n    pass\n",
    }
    old = "from topcoat_hub.wiki_tools import WikiTools\n"
    after = {
        "hub/src/topcoat_hub/service.py": (
            "import uuid\n\n" + old + "\nx = (uuid, WikiTools, SheetTools(), SHEETS_ID)\n"
        )
    }
    edit = {"path": "hub/src/topcoat_hub/service.py", "old": "x = 1", "new": "x = 2"}
    edits, changed, notes = dc.add_missing_imports([edit], [new], after)
    text = changed["hub/src/topcoat_hub/service.py"]
    assert (
        "import uuid\n\nfrom topcoat_hub.sheet_tools import SHEETS_ID, SheetTools\n" + old in text
    )
    assert notes == ["hub/src/topcoat_hub/service.py: import of SHEETS_ID, SheetTools added"]
    assert after["hub/src/topcoat_hub/service.py"].replace(edits[1]["old"], edits[1]["new"]) == text


def test_nothing_is_imported_that_is_bound_already() -> None:
    new = {"path": "hub/src/topcoat_hub/tools_x.py", "content": "def helper():\n    pass\n"}
    after = {"hub/src/topcoat_hub/a.py": "import os\n\n\ndef f(helper):\n    return helper(os)\n"}
    edit = {"path": "hub/src/topcoat_hub/a.py", "old": "a", "new": "b"}
    assert dc.add_missing_imports([edit], [new], after) == ([edit], {}, [])


def test_a_raise_in_except_gets_its_cause() -> None:
    text = (
        "def f(x):\n    try:\n        int(x)\n    except ValueError:\n"
        "        raise KeyError('ü')\n    except TypeError as exc:\n        if x:\n"
        "            raise KeyError(\n                x\n            )\n        raise\n"
    )
    done, count = dc.with_raise_causes("a.py", text)
    assert count == 2
    assert "raise KeyError('ü') from None\n" in done
    assert "            ) from exc\n        raise\n" in done


def test_a_new_service_that_nothing_builds_is_named() -> None:
    path = "hub/src/topcoat_hub/sheet_tools.py"
    service = "class SheetTools:\n    def __init__(self, sm):\n        self.sm = sm\n"
    typed = (
        "from topcoat_hub.sheet_tools import SheetTools\n\n\n"
        "def adapter(sheets: SheetTools | None = None) -> None:\n    pass\n"
    )
    files = {path: service, "hub/src/topcoat_hub/a.py": typed}
    [problem] = dc.unwired_problems(files, {path})
    assert "SheetTools is never constructed" in problem
    files["hub/src/topcoat_hub/main.py"] = "x = adapter(SheetTools(None))\n"
    assert dc.unwired_problems(files, {path}) == []


def test_new_name_problems_names_what_the_draft_added_only() -> None:
    """Live 2026-12-16: 2.58 used ``logger`` undefined, 2.56 left ``parse`` imported unused; an
    undefined name or unused import the file had before is not the draft's."""
    before = "import os\nfrom a import old\n\n\ndef f():\n    return legacy\n"
    after = (
        "import os\nfrom a import old\nfrom b import parse\n\n\ndef f():\n"
        "    logger.info('x')\n    return legacy, os\n"
    )
    found = dc.new_name_problems("hub/src/topcoat_hub/x.py", after, before)
    assert found == [
        "hub/src/topcoat_hub/x.py:7: name logger is not defined (no import or definition): the "
        "hub's modules log with log = logging.getLogger(__name__), write log",
        "hub/src/topcoat_hub/x.py:3: parse is imported but never used",
    ]
    assert dc.new_name_problems("hub/src/topcoat_hub/x.py", before, before) == []
    # a new file: everything counts
    assert dc.new_name_problems("hub/src/topcoat_hub/y.py", "x = nope\n", None) == [
        "hub/src/topcoat_hub/y.py:1: name nope is not defined (no import or definition)"
    ]


def test_a_new_web_file_nothing_imports_is_named_one_that_is_imported_is_not() -> None:
    """Live 2026-12-16 (2.58): a new ChatMessage.tsx no step wired in; knip refused the draft."""
    orphan = "web/src/components/ChatMessage.tsx"
    used = "web/src/components/RetryButton.tsx"
    files = {
        orphan: "export function ChatMessage() { return null; }\n",
        used: "export function RetryButton() { return null; }\n",
        "web/src/talk/TalkPage.tsx": 'import { RetryButton } from "../components/RetryButton";\n',
        "hub/src/topcoat_hub/x.py": "y = 1\n",
    }
    new = {orphan, used, "hub/src/topcoat_hub/x.py"}
    assert dc.unimported_web_files(files, new) == [orphan]
    test = "web/src/components/ChatMessage.test.tsx"  # nothing imports a test
    assert dc.unimported_web_files({**files, test: ""}, new | {test}) == [orphan]
    # an import with an extension, a lazy import and a re-export count too
    for line in (
        'import { ChatMessage } from "./ChatMessage.tsx";',
        'const M = lazy(() => import("../components/ChatMessage"));',
        "export { ChatMessage } from './components/ChatMessage';",
    ):
        assert dc.unimported_web_files({**files, "web/src/a.tsx": line}, new) == []


def test_a_name_another_file_of_the_draft_imports_from_the_hub_is_imported_too() -> None:
    """Live 2026-12-16 (2.58): api/chat.py used GatewayError, pipeline.py of the same draft
    imported it from topcoat_hub.gateway; four repair rounds ended red on F821."""
    chat = "hub/src/topcoat_hub/api/chat.py"
    pipe = "hub/src/topcoat_hub/chat_engine/pipeline.py"
    chat_after = (
        "import json\n\nfrom topcoat_hub.gateway import split_model\n\n\n"
        "def f():\n    try:\n        return json.dumps(split_model('m'))\n"
        "    except GatewayError:\n        return None\n"
    )
    pipe_after = (
        "from topcoat_hub.gateway import GatewayError, Upstream\n\n\nX = (GatewayError, Upstream)\n"
    )
    edits = [
        {"path": chat, "old": "a", "new": "b"},
        {"path": pipe, "old": "c", "new": "d"},
    ]
    out, changed, notes = dc.add_missing_imports(edits, [], {chat: chat_after, pipe: pipe_after})
    # joined into the file's own import of that module, not a second line
    assert "from topcoat_hub.gateway import GatewayError, split_model\n" in changed[chat]
    assert changed[chat].count("from topcoat_hub.gateway") == 1
    assert pipe not in changed and notes == [f"{chat}: import of GatewayError added"]
    assert len(out) == 3
    # a name two hub modules of the draft offer is not guessed
    other = "hub/src/topcoat_hub/x.py"
    errors = "from topcoat_hub.errors import GatewayError\n"
    two = {chat: chat_after, pipe: pipe_after, other: errors}
    edits3 = [*edits, {"path": other, "old": "e", "new": "f"}]
    _, changed, _ = dc.add_missing_imports(edits3, [], two)
    assert chat not in changed


async def test_the_last_check_names_what_ruff_refuses_across_the_whole_draft() -> None:
    """Live 2026-12-16: a draft built on an earlier one used GatewayError without importing it;
    its own steps had nothing to do, so the checks after the steps saw nothing, and the workshop's
    ruff refused it seven minutes later. The last check reads the whole draft."""
    path = "hub/src/topcoat_hub/api/x.py"
    before = "def f(x):\n    return x\n"
    text = (
        "def f(x):\n"
        "    try:\n"
        "        return x\n"
        "    except GatewayError:\n"
        "        return None\n"
        "\n\n"
        "def g(items):\n"
        "    for item in items:\n"
        "        print('x')\n"
    )
    found = await dc.draft_problems({path: text}, _reader({}), before={path: before})
    assert any(
        "name GatewayError is not defined" in p and "from topcoat_hub.gateway import" in p
        for p in found
    )
    assert any("loop variable item is not used" in p for p in found)


async def test_a_fault_the_live_file_had_is_not_the_drafts() -> None:
    path = "hub/src/topcoat_hub/x.py"
    before = "def f():\n    return missing\n"
    text = "def f():\n    return missing\n\n\ndef g():\n    return 1\n"
    found = await dc.draft_problems({path: text}, _reader({}), before={path: before})
    assert not any("missing" in p for p in found)


def test_ambiguous_characters_go_where_they_cannot_change_the_code() -> None:
    """Live 2026-12-15/16: en dashes copied from German text failed RUF001-003 ten times."""
    path = "hub/src/topcoat_hub/x.py"
    text = (
        '"""Pages 5\u20139, 3\u00d7 a day."""\n'
        "# it\u2019s the parent\u2019s row\n"
        "NOTE = 'it\u2019s'\n"
        "DASH = 'a \u2013 b'  # noqa: RUF001\n"
        "EM = 'a \u2014 b \u201equote\u201c'\n"
    )
    assert dc.mechanical(path, text) == (
        '"""Pages 5-9, 3x a day."""\n'
        "# it's the parent's row\n"
        "NOTE = 'it\u2019s'\n"  # a quote in a string could end it: left to the model
        "DASH = 'a \u2013 b'  # noqa: RUF001\n"
        "EM = 'a \u2014 b \u201equote\u201c'\n"  # not ambiguous for ruff
    )
    # other files keep their characters, only the line ends are cleaned
    assert dc.mechanical("web/src/de.json", '"a": "5\u20139"  \n') == '"a": "5\u20139"\n'
    tidied, notes = dc.tidy(path, '"""A \u2013 b."""\n')
    assert tidied == '"""A - b."""\n' and notes


CHORDPRO = (
    "from dataclasses import dataclass, field\n\n\n"
    "@dataclass\nclass Sheet:\n    title: str = ''\n    artist: str = ''\n\n\n"
    "def parse(text: str) -> Sheet:\n    return Sheet()\n\n\n"
    "def write(sheet: Sheet, view: str = 'sounding') -> str:\n    return ''\n\n\n"
    "def kind_of(label: str) -> str | None:\n    return None\n"
)
SHEETS = {"hub/src/topcoat_hub/sheets/chordpro.py": CHORDPRO}


async def test_a_name_that_does_not_exist_is_answered_with_what_does() -> None:
    """Live 2026-12-18 (2.56): the draft guessed Sheet.from_chordpro, then
    chords.transpose_chordpro, then read parse and render without import; each mend guessed again.
    The findings now say what exists: the functions that give or take a Sheet, the module's
    functions, and the import of a name the file meant."""
    path = "hub/src/topcoat_hub/sheets/edits.py"
    text = (
        "from topcoat_hub.sheets.chordpro import Sheet, transpose_chordpro\n\n\n"
        "def apply(source: str) -> str:\n"
        "    sheet = Sheet.from_chordpro(source)\n"
        "    sheet = parse(source)\n"
        "    return transpose_chordpro(sheet)\n"
    )
    found = await dc.draft_problems({path: text}, _reader(SHEETS), before={path: None})
    attr = next(p for p in found if "has no attribute from_chordpro" in p)
    assert "parse(text: str) -> Sheet" in attr and "write(sheet: Sheet" in attr
    assert "Sheet has: artist, title" in attr
    missing = next(p for p in found if "has no transpose_chordpro" in p)
    assert "it has: parse(text: str) -> Sheet" in missing and "kind_of(label: str)" in missing
    undefined = next(p for p in found if "name parse is not defined" in p)
    assert "from topcoat_hub.sheets.chordpro import parse" in undefined


def test_a_close_name_is_offered_before_the_whole_list() -> None:
    assert dc.offered_instead(CHORDPRO, "parse_text") == "; it has: parse(text: str) -> Sheet"
    assert dc.offered_instead("x = (", "a") == ""


def test_a_missing_function_is_answered_with_the_method_that_does_it() -> None:
    """Live 2026-12-18 (2.56): ``transpose_chord`` from chords.py, which has ``Chord.transpose``
    and ``parse_chord(text) -> Chord``; offered only parse_chord, the mend did not find it."""
    chords = (
        "class Key:\n    def transpose(self, semitones: int) -> 'Key':\n        return self\n\n\n"
        "class Chord:\n"
        "    def transpose(self, semitones: int) -> 'Chord':\n        return self\n\n"
        "    def _spell(self) -> str:\n        return ''\n\n\n"
        "def parse_chord(text: str, german: bool = False) -> Chord | None:\n    return None\n"
    )
    offered = dc.offered_instead(chords, "transpose_chord")
    assert offered.startswith(
        "; it has: Chord.transpose(self, semitones: int) -> 'Chord' (a Chord comes from "
        "parse_chord(text: str, german: bool=False) -> Chord | None)"
    )
    assert "Key.transpose" not in offered  # one word fewer in common
    assert "parse_chord(text: str, german: bool=False) -> Chord | None" in offered
    assert dc.methods_for(dc.parse_python(chords), {}, "transpose_chord") == []


def test_a_syntax_error_says_its_line() -> None:
    path = "hub/src/topcoat_hub/x.py"
    [problem] = dc.syntax_problems(path, "def f():\n    return (1,\n\nx = ]\n")
    assert problem.startswith(f"{path}:")
    assert "syntax error" in problem and "(the line: " in problem


@pytest.mark.asyncio
async def test_a_package_the_gui_does_not_list_is_refused() -> None:
    """Live 2.87: a Vue hook in the React GUI passed every step and failed only in the workshop."""
    read = _reader(
        {"web/package.json": '{"dependencies": {"react": "1"}, "devDependencies": {"vitest": "1"}}'}
    )
    text = (
        'import { ref, onMounted } from "vue";\n'
        'import { useState } from "react";\n'
        'import { jsx } from "react/jsx-runtime";\n'
        'import { readFileSync } from "node:fs";\n'
        'import "some-styles/base.css";\n'
        'export { debounce } from "@scope/tools/debounce";\n'
        'const later = () => import("lazy-thing");\n'
    )
    path = "web/src/shell/useNotice.ts"
    found = await dc.import_problems({path: text}, read)
    assert [p.split(": ", 1)[0] for p in found] == [f"{path}:{n}" for n in (1, 5, 6, 7)]
    assert "'vue'" in found[0] and "React" in found[0] and "@scope/tools" in found[2]
    assert await dc.package_problems(path, text, read) == found


@pytest.mark.asyncio
async def test_a_package_the_draft_adds_or_an_unread_package_list_is_no_problem() -> None:
    text = 'import dayjs from "dayjs";\n'
    added = {"web/src/a.ts": text, "web/package.json": '{"dependencies": {"dayjs": "1"}}'}
    assert await dc.import_problems(added, _reader({})) == []

    async def unread(paths: list[str]) -> dict[str, str | None]:
        return {}

    assert await dc.import_problems({"web/src/a.ts": text}, unread) == []


@pytest.mark.asyncio
async def test_a_hub_module_that_does_not_exist_is_refused() -> None:
    """Live 2.85: the draft's test imported topcoat_hub.settings, which is not there."""
    read = _reader(
        {
            "hub/src/topcoat_hub/__init__.py": "",
            "hub/src/topcoat_hub/config.py": "class Settings:\n    pass\n",
        }
    )
    test = (
        "from topcoat_hub.settings import Settings\n"
        "import topcoat_hub.config\n"
        "import topcoat_hub.nowhere\n"
        "import fastapi\n"
    )
    found = await dc.import_problems({"hub/tests/test_new.py": test}, read)
    assert sorted(found) == [
        "hub/tests/test_new.py:1: there is no module 'topcoat_hub.settings'",
        "hub/tests/test_new.py:3: there is no module 'topcoat_hub.nowhere'",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        'import { createHash } from "crypto";\nimport { readFile } from "fs/promises";\n',
        'export const Hint = () => (\n  <p>\n    Copied from "Inbox"\n  </p>\n);\n',
        'export const LIMIT = 5 // taken from "vue"\n',
        '/*\nimport { ref } from "vue";\n*/\n',
        '/**\n * Like import("vue") elsewhere\n */\n',
        'const code = `\nimport { ref } from "vue";\n`;\n',
    ],
)
async def test_text_that_names_no_package_of_the_gui_is_no_import(text: str) -> None:
    """Node's own modules, and "from" in a component's text, a comment or a template literal."""
    read = _reader({"web/package.json": '{"dependencies": {"react": "1"}}'})
    assert await dc.package_problems("web/src/a.tsx", text, read) == []


@pytest.mark.asyncio
async def test_every_form_of_an_import_is_seen_past_comments() -> None:
    read = _reader({"web/package.json": '{"dependencies": {"react": "1"}}'})
    text = (
        'import{a}from "one";\n'
        'import B, * as C from "two";\n'
        "import {\n  d, // it's here\n  type E,\n} from 'three';\n"
        'export * from "four"; // from "react"\n'
        'export type { F } from "five";\n'
        'type G = import("six").G;\n'
    )
    found = await dc.package_problems("web/src/a.ts", text, read)
    assert [p.split(" here")[0] for p in found] == [
        f"web/src/a.ts:{line}: there is no package '{name}'"
        for line, name in [
            (1, "one"),
            (2, "two"),
            (6, "three"),
            (7, "four"),
            (8, "five"),
            (9, "six"),
        ]
    ]


@pytest.mark.asyncio
async def test_an_import_that_may_fail_is_not_refused() -> None:
    read = _reader({"hub/src/topcoat_hub/__init__.py": ""})
    text = (
        "try:\n    import topcoat_hub.gone\nexcept ImportError:\n    pass\n"
        "with pytest.raises(ModuleNotFoundError):\n    import topcoat_hub.gone\n"
        "try:\n    import topcoat_hub.away\nexcept ValueError:\n    pass\n"
    )
    assert await dc.missing_modules({"hub/tests/test_new.py": text}, read) == [
        "hub/tests/test_new.py:8: there is no module 'topcoat_hub.away'"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("second", [{"hub/src/topcoat_hub/config.py": "X = 1\n"}, {}])
async def test_a_read_that_fails_once_calls_no_module_missing(
    second: dict[str, str | None],
) -> None:
    """The live reader answers None for a failed call as it does for a file that is not there."""
    calls = 0

    async def read(paths: list[str]) -> dict[str, str | None]:
        nonlocal calls
        calls += 1
        if calls > 1:
            return second
        return {p: "" if p.endswith("/__init__.py") and "config" not in p else None for p in paths}

    test = {"hub/tests/test_new.py": "import topcoat_hub.config\n"}
    assert await dc.missing_modules(test, read) == []


@pytest.mark.asyncio
async def test_a_runaway_answer_is_searched_quickly() -> None:
    read = _reader({"web/package.json": "{}"})
    start = time.monotonic()
    for text in ("import a\n" * 8000, "/* " * 20000):  # each took seconds
        assert await dc.package_problems("web/src/a.ts", text, read) == []
    assert time.monotonic() - start < 3


def test_a_conflict_marker_the_draft_adds_is_refused() -> None:
    """Live 2026-12-29: markers of an edit block ended up in idleScenes.ts and only tsc saw it."""
    before = "const a = 1;\n"
    text = "const a = 1;\n=======\nconst b = 2;\n>>>>>>> NEW\n"
    found = dc.file_problems("web/src/a.ts", text, before=before)
    assert [p.split(": ", 1)[0] for p in found] == ["web/src/a.ts:2", "web/src/a.ts:4"]
    assert dc.file_problems("docs/a.md", "Titel\n=======\n") == []
    assert dc.file_problems("web/src/a.ts", text, before=text) == []
