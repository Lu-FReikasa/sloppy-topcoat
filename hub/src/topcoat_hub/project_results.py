"""The pure rules of a project task's result (split out of ``project_runs.py``, #611).

Whether a run's result table fits the task's form and cites what the run read, how the result reads
as a report, and the small parsers of a task's text. No database, no services: ``project_runs`` and
its readers import them from here.
"""

import json
import re
from collections.abc import Iterable
from typing import Any

from topcoat_hub import project_programs as programs
from topcoat_hub import report_class
from topcoat_hub.result_columns import SECTION, VERDICT, is_evidence, role_of, verdict_label
from topcoat_hub.ui import themes


def _key(name: str) -> str:
    """A column name as the form and the table compare it: no case; "_", "-" and spaces alike; a
    hint in brackets ("Ergebnis (stimmt / falsch)") does not count, the name is what matters."""
    bare = re.sub(r"\([^)]*\)", " ", name)
    return re.sub(r"[\s_\-]+", " ", bare).strip().casefold()


EVIDENCE = "Beleg"  # every result row names the reads that show it: a column of every form
_REF = re.compile(r"\bE\d+\b")
CITED_REF = _REF  # a read a result row cites (E1, E2 ...)
# the run a filed result names at its end ("_Lauf: <id>_", project_runs._file_result)
RUN_REF = re.compile(r"_Lauf: ([0-9a-f-]{36})_\s*$")


def _is_evidence(key: str) -> bool:
    """A column that names the reads of a row: "Beleg", "Beleg (Pfad/Zeile)", "Evidence" ..."""
    return is_evidence(key)


def with_evidence(columns: list[str]) -> list[str]:
    """The form plus the evidence column: no row of a result is accepted without a source. A form
    that already names one (any column that starts with Beleg) gets no second one."""
    if any(_is_evidence(_key(c)) for c in columns):
        return columns
    return [*columns, EVIDENCE]


def secret_problem(table: Any) -> str | None:
    """A result that holds a secret (password, key, token) does not go on to review: it waits for
    a person's approval (report_class.py). Sensitive facts (host names, addresses) pass."""
    if report_class.classify(json.dumps(table, ensure_ascii=False)) == report_class.CRITICAL:
        return "the result holds a secret: it waits for a person's approval, not for review"
    return None


def result_problem(
    columns: list[str], table: Any, items: int, evidence: set[str] | None = None
) -> str | None:
    """Why a result does not fit its form, or None when it fits.

    ``table`` is the list of rows the finish named (one dict per checked item). It fits when it has
    at least one row per checklist item of the task and every row carries a non-empty value for
    every column of the form (keys compared without case and extra spaces). ``evidence`` is the set
    of reference names (E1, E2 ...) of the reads this run kept with an excerpt: a row must name at
    least one of them, so a row without a source that the run actually read is refused."""
    if not isinstance(table, list) or not table:
        return "the result has no table"
    if items and len(table) < items:
        return f"the table has {len(table)} rows, the checklist has {items} items"
    if not columns:
        return None
    wanted = {_key(c): c for c in columns}
    for number, row in enumerate(table, start=1):
        if not isinstance(row, dict):
            return f"row {number} is not an object"
        have = {_key(str(k)): v for k, v in row.items()}
        missing = [
            wanted[k] for k in wanted if not _is_evidence(k) and not str(have.get(k) or "").strip()
        ]
        # the evidence columns: any of them may carry the reads, and it must name one the run kept
        evidence_cells = [str(v or "") for k, v in have.items() if _is_evidence(k)]
        if any(_is_evidence(k) for k in wanted) and not any(c.strip() for c in evidence_cells):
            missing += [wanted[k] for k in wanted if _is_evidence(k)]
        if missing:
            return f"row {number} has no value for {', '.join(missing)}"
        if evidence is not None:
            refs = set(_REF.findall(" ".join(evidence_cells)))
            if not refs & evidence:
                # said so that a person (and the project agent) can act on it: the run's result
                # table, not a file, is what failed (live 2026-11-10: the agent searched the notes
                # for "row 2 names no read" and stopped without progress)
                return (
                    f"result check: row {number} of the run's result table cites no evidence "
                    "(E1, E2 ...) the run actually read in its Beleg column, so the row is not "
                    "backed; start the task again for a new run"
                )
    return None


_FORM_LINE = re.compile(r"^\s*(Zielanwendung|Ergebnisform|Programm|Modus):.*$", re.M | re.I)


def report_question(title: str, body: str) -> str:
    """What a report program is asked: the task's title and text without the lines that only
    steer the run (application, result form); the checklist stays, as the points to cover."""
    text = _FORM_LINE.sub("", body or "").strip()
    points = re.sub(r"^\s*- \[[ xX]\]\s*", "- ", text, flags=re.M)
    return f"{title}\n\n{points}".strip()


def number_key(number: str) -> tuple[int, ...]:
    return tuple(int(p) if p.isdigit() else 0 for p in str(number).split("."))


def theme_result(text: str) -> tuple[str, list[str]]:
    """The theme a program wrote, as the text of its result (a JSON code block, which the GUI shows
    as a card to try), and what the hub's own check of the format finds wrong with it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return text, ["the answer holds no JSON document"]
    raw = text[start : end + 1]
    try:
        doc = json.loads(raw)
    except ValueError as exc:
        return f"```json\n{raw}\n```", [f"not valid JSON: {exc}"]
    doc, _ = themes.normalise(doc)  # the shapes small models write ("layout": "tile")
    problems = themes.theme_problems(doc)
    shown = f"```json\n{json.dumps(doc, ensure_ascii=False, indent=2)}\n```"
    # what the revisions left of the hub's lint stands under the theme (it is still drawn: the
    # pictures show what it costs)
    hints = [] if problems else themes.theme_lint(doc)
    if hints:
        shown += "\n\n## Hinweise\n\n" + "\n".join(f"- {h}" for h in hints)
    return shown, [str(p) for p in problems]


def report_summary(text: str) -> str:
    """The first paragraph of a report that is not a heading, for the task's summary."""
    for block in re.split(r"\n\s*\n", text or ""):
        line = block.strip()
        if line and not line.startswith(("#", "|", "---")):
            return " ".join(line.split())[:400]
    return ""


def _cell(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split()).replace("|", "\\|")


def _shown(column: str, value: Any, language: str) -> str:
    """A cell as the report shows it: a verdict as the hub's label, an old German one too; a
    documentation section as its heading (``purpose`` and ``Zweck`` show as Zweck in German)."""
    if role_of(column) == VERDICT:
        label = verdict_label(value, language)
        if label is not None:
            return label
    if role_of(column) == SECTION:
        return _cell(programs.section_label(programs.section_name(value), language))
    return _cell(value)


def result_document(
    diagnosis: dict[str, Any],
    status: str,
    reason: str,
    task_id: str,
    form: Iterable[str] = (),
    sources: Iterable[tuple[str, dict[str, Any], str]] = (),
    language: str = "de",
) -> str:
    """The result of a run as the text of a report: the verdict, the summary, the result table
    (its columns in the order of the task's ``Ergebnisform``), what stayed an assumption, where
    each cited read was made (``sources``: the run's kept reads, ref, source, excerpt) and which
    run it came from. A verdict shows as the hub's label in ``language`` (the report's other
    words are German). Empty when the run left nothing."""
    summary = str(diagnosis.get("summary") or "").strip()
    table = diagnosis.get("table") if isinstance(diagnosis.get("table"), list) else []
    rows = [r for r in table if isinstance(r, dict)]
    if not summary and not rows:
        return ""
    verdict = "wartet auf Prüfung" if status == "in_review" else "blockiert"
    parts = [f"**Stand:** {verdict}: {reason}" if reason else f"**Stand:** {verdict}"]
    if summary:
        parts.append(summary)
    if rows:
        found = list(dict.fromkeys(k for r in rows for k in r))
        columns = [c for c in form if c in found] + [c for c in found if c not in form]
        lines = [
            "| " + " | ".join(_cell(c) for c in columns) + " |",
            "|" + "---|" * len(columns),
            *(
                "| " + " | ".join(_shown(c, r.get(c), language) for c in columns) + " |"
                for r in rows
            ),
        ]
        parts.append("\n".join(lines))
    findings = [f for f in diagnosis.get("findings") or [] if isinstance(f, dict)]
    assumed = [str(f.get("claim") or "") for f in findings if f.get("tag") == "assumption"]
    if assumed:
        parts.append("**Nicht belegt:**\n" + "\n".join(f"- {c}" for c in assumed if c))
    if diagnosis.get("next"):
        parts.append(f"**Nächster Schritt:** {diagnosis['next']}")
    listed = source_lines(rows, sources)
    if listed:
        parts.append("**Quellen:**\n" + "\n".join(listed))
    parts.append(f"_Lauf: {task_id}_")
    return "\n\n".join(parts)


def source_lines(
    rows: list[dict[str, Any]], sources: Iterable[tuple[str, dict[str, Any], str]]
) -> list[str]:
    """One line per read the table cites, in the order of their numbers: where it was read (the
    file and lines as the read reported them). Live 2026-11-18: the result of 3.1.2 said only
    "E14, E9" - the person could not look them up and no later run could read what they meant."""
    cited = {
        ref
        for r in rows
        for k, v in r.items()
        if is_evidence(k)
        for ref in CITED_REF.findall(str(v))
    }
    out: list[tuple[int, str]] = []
    for ref, source, excerpt in sources:
        if ref not in cited:
            continue
        head = (excerpt or "").strip().split("\n", 1)[0].strip()
        given = (source or {}).get("input") or {}
        path = str(given.get("path") or "")
        # a file read names itself on its first line ("path: lines 160-361 of 762")
        where = head if path and head.startswith(path) else programs.where(source or {})
        capability = str((source or {}).get("capability") or "")
        tail = f" ({capability})" if capability and capability not in where else ""
        out.append((int(ref[1:]), f"- **{ref}** — `{where[:200]}`{tail}"))
    return [line for _, line in sorted(out)]
