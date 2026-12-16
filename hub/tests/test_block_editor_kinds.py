"""The block editor (web/src/blocks/edit.ts, KINDS) offers the fields the hub's checker accepts
(blocks/program.py, CATALOGUE): a field the engine takes and the editor does not list is one a
person cannot set (#593: for_each lacked collect, into and append). What the editor leaves out on
purpose is listed here, so a new field of the hub is a decision for the editor, not an accident."""

import re
from pathlib import Path

from topcoat_hub.blocks.program import CATALOGUE

EDIT_TS = Path(__file__).resolve().parents[2] / "web" / "src" / "blocks" / "edit.ts"

# kinds the editor does not offer yet (built-in programs use them; written by hand or by the hub)
NOT_IN_EDITOR = {"pool", "join", "tool", "choose", "ranges", "pieces", "quotes_in"}
# optional fields of offered kinds that the editor does not show yet
FIELDS_NOT_IN_EDITOR = {
    "ask": {"think", "role", "on_fail", "schema", "max_items"},
    "agent": {"on_fail", "role"},
    "check": {"think", "lint", "decides", "max_tokens"},
    "revise": {"think", "max_tokens", "schema"},
    "compare": {"think"},
    "file_report": {"sources"},
}


def editor_kinds() -> dict[str, tuple[set[str], set[str]]]:
    text = EDIT_TS.read_text(encoding="utf-8")
    table = text.split("export const KINDS", 1)[1].split("\n};", 1)[0]
    out: dict[str, tuple[set[str], set[str]]] = {}
    for kind, required, optional in re.findall(
        r"^\s*(\w+): \{ required: \[([^\]]*)\], optional: \[([^\]]*)\] \},?\s*$", table, re.M
    ):
        out[kind] = (set(re.findall(r'"(\w+)"', required)), set(re.findall(r'"(\w+)"', optional)))
    return out


def test_the_editor_offers_every_kind_and_field_of_the_hub_but_the_listed_ones() -> None:
    editor = editor_kinds()
    assert len(editor) >= 10  # the table was read
    assert set(editor) == set(CATALOGUE) - NOT_IN_EDITOR
    for kind, (required, optional) in editor.items():
        hub_required, hub_optional = CATALOGUE[kind]
        assert required == set(hub_required), kind
        assert optional == set(hub_optional) - FIELDS_NOT_IN_EDITOR.get(kind, set()), kind


def test_for_each_offers_collect_into_and_append() -> None:
    _, optional = editor_kinds()["for_each"]
    assert {"collect", "into", "append", "max_parallel"} <= optional
