"""The JSON forms a model's answer must have, enforced by the server (plan step 1.12, B4).

The hub asked for JSON in the prompt and repaired what came back (``json_repair``, a tolerant
reader); "the answer holds no JSON" was a common refusal of plans and verdicts. llama-server
turns a JSON schema in ``response_format`` into a grammar, so the answer cannot leave the form.
The schemas live in ``proto/agents/outputs/<name>.schema.json``; a block names one with its field
``schema`` (blocks/program.py), the ``check`` block uses ``check``. The tolerant reader stays as
the net for models that refuse the field (blocks/service.py remembers them).
"""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from topcoat_hub import result_columns
from topcoat_hub.config import REPO_ROOT

NAMES = (
    "plan_v2",
    "verdict",
    "check",
    "investigate",
    "area",
    "decompose",
    "theme",
    "row",
    "verdict_row",
    "terms",
    "places",
    "line_ranges",
    "doc_rows",
    "persona",
    "handbook",
    "handbook_check",
)
# the form built per run, not read from a file: one result row with exactly the task's columns
# (the program's text variable ``form``, "Datei | Befund | Beleg"); the column names are the
# person's words, so they are keys here, not a fixed English form (X2 step 2)
ROW = "row"
# the same row where the verdict column (result_columns: "Befund", "Verdict") holds one of the
# four verdict values (result_columns.VERDICTS); the other columns stay the person's prose
VERDICT_ROW = "verdict_row"
# the paragraphs of a documentation part: a list of such rows, each with the flag ABOUT_READING
# (a paragraph about the writer's reading, not the code, which the hub drops; it replaced the
# German regex project_programs._META, X2 step 2)
DOC_ROWS = "doc_rows"
ABOUT_READING = "about_reading"
PER_RUN = (ROW, VERDICT_ROW, DOC_ROWS)
ROW_COLUMNS = "form"
COLUMN_SEPARATOR = "|"
# a form that is a document of its own elsewhere in the protocol: a theme is the theme format the
# hub checks (proto/ui), one file for the GUI, the hub's check and the writer's answer (#43)
ELSEWHERE = {"theme": ("ui", "theme.schema.json")}
# the image sets TOPCOAT_PROTO_ROOT; main.py sets the configured root again
_PROTO: list[Path] = [Path(os.environ.get("TOPCOAT_PROTO_ROOT") or REPO_ROOT / "proto")]


def set_proto_root(root: Path) -> None:
    _PROTO[0] = Path(root)
    get.cache_clear()


def _root() -> Path:
    return _PROTO[0] / "agents" / "outputs"


@cache
def get(name: str) -> dict[str, Any] | None:
    """The schema ``name`` without its ``$``-keys (a grammar does not need them), or ``None`` when
    there is no such schema or its file is not there (the step then asks as before)."""
    if name not in NAMES or name in PER_RUN:  # a row's form is built per run (:func:`row`)
        return None
    path = (
        _PROTO[0].joinpath(*ELSEWHERE[name])
        if name in ELSEWHERE
        else _root() / f"{name}.schema.json"
    )
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {k: v for k, v in doc.items() if not k.startswith("$") and k != "title"}


def row(form: str, verdicts: bool = False) -> dict[str, Any] | None:
    """The form of one result row with the columns of ``form`` (``"a | b"``): every column a
    text, all of them required, nothing else. With ``verdicts`` a verdict column holds one of the
    verdict values. None when ``form`` names no column."""
    columns: list[str] = []
    for part in form.split(COLUMN_SEPARATOR):
        name = part.strip()
        if name and name not in columns:
            columns.append(name)
    if not columns:
        return None
    return {
        "type": "object",
        "properties": {c: _column(c, verdicts) for c in columns},
        "required": columns,
        "additionalProperties": False,
    }


def _column(name: str, verdicts: bool) -> dict[str, Any]:
    if verdicts and result_columns.role_of(name) == result_columns.VERDICT:
        return {"type": "string", "enum": list(result_columns.VERDICTS)}
    return {"type": "string"}


def doc_rows(form: str) -> dict[str, Any] | None:
    """The form of a list of paragraphs with the columns of ``form``, each with ABOUT_READING."""
    one = row(form)
    if one is None:
        return None
    item = {
        **one,
        "properties": {**one["properties"], ABOUT_READING: {"type": "boolean"}},
        "required": [*one["required"], ABOUT_READING],
    }
    return {"type": "array", "items": item}


def per_run(name: str, form: str) -> dict[str, Any] | None:
    """The per-run form ``name`` (one of PER_RUN) for the columns ``form``."""
    if name == DOC_ROWS:
        return doc_rows(form)
    return row(form, verdicts=name == VERDICT_ROW)


def response_format(name: str) -> dict[str, Any] | None:
    """The ``response_format`` of an OpenAI-style request that enforces ``name``."""
    schema = get(name)
    if schema is None:
        return None
    return {"type": "json_schema", "json_schema": {"name": name, "schema": schema}}
