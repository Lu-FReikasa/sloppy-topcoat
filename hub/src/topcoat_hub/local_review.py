"""A local review step (B3, local-first workflow, docs/WORKFLOW-LOCAL.md).

A read-only run over a fix's diff and the issue's brief (claude_brief.py): the hub's own checks
below look at the added lines for what the security baseline of CLAUDE.md forbids and for strings
missing in one of the catalogues; a local model (program ``issue_review``) then holds the diff
against the brief's acceptance. The outcome is a list of findings with ``path:line`` and a verdict,
filed as an iteration of the issue. Nothing here changes code.

It pre-filters. A change that touches the security baseline still goes to Claude: the checks here
are patterns over added lines, they cannot prove a change safe, only point at places to look at.

Everything here is a pure function."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Any

MAX_DIFF_CHARS = 30000
MAX_FINDINGS = 40
EN, DE = "web/src/i18n/en.json", "web/src/i18n/de.json"


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    text: str
    by: str = "hub"  # "hub" (a check below) or "model" (the review run)

    def view(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Added:
    path: str
    line: int
    text: str


def added_lines(diff: str) -> list[Added]:
    """The lines a unified diff adds, with their file and line number in the new file. Inside a
    hunk the lines are counted by its header, so an added line that itself starts with ``++ `` (a
    diff in a test fixture or a doc) is not read as the next file's header."""
    out: list[Added] = []
    path = ""
    line = 0
    old_left = new_left = 0  # lines of the current hunk still to come
    for raw in diff.replace("\r\n", "\n").split("\n"):
        if old_left > 0 or new_left > 0:
            if raw.startswith("+"):
                if path:
                    out.append(Added(path, line, raw[1:]))
                line += 1
                new_left -= 1
            elif raw.startswith("-"):
                old_left -= 1
            elif raw.startswith("\\"):
                pass  # "\ No newline at end of file"
            else:  # a context line (an empty one may have lost its space)
                line += 1
                old_left -= 1
                new_left -= 1
            continue
        if raw.startswith("+++ "):
            target = raw[4:].split("\t", 1)[0].strip()
            path = "" if target == "/dev/null" else target.removeprefix("b/")
            continue
        m = re.match(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", raw)
        if m:
            old_left = int(m.group(1)) if m.group(1) is not None else 1
            line = int(m.group(2))
            new_left = int(m.group(3)) if m.group(3) is not None else 1
    return out


def _test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{path}"
        or name.startswith("test_")
        or name.endswith(("_test.go", ".test.ts", ".test.tsx"))
    )


# (rule, the files it looks at, the pattern of an added line, what to check)
RULES: tuple[tuple[str, re.Pattern[str], re.Pattern[str], str], ...] = (
    (
        "no_shell",
        re.compile(r"^(node|hub/src)/"),
        re.compile(
            r"exec\.Command(Context)?\(|os/exec|\bsubprocess\.|os\.system\(|shell\s*=\s*True|"
            r"create_subprocess_(exec|shell)"
        ),
        "runs a process: nodes run only named, schema-validated actions from the whitelist, never "
        "a generic shell",
    ),
    (
        "no_listening_port",
        re.compile(r"^(node|hub/src|deploy)/"),
        re.compile(r"net\.Listen|ListenAndServe|ListenTCP|\b0\.0\.0\.0\b|\bbind\(\s*\(\s*[\"']"),
        "opens a listener: nodes open no network-reachable port (only D51's single-use socket); "
        "a local listener is a socket with file permissions or authenticates every request",
    ),
    (
        "no_new_outbound",
        re.compile(r"^(node|hub/src)/"),
        re.compile(
            r"https?://(?!127\.0\.0\.1|localhost|hub\.example\.lan|10\.0\.0\.)|\bhttpx\.|"
            r"\brequests\.|urllib\.request|http\.(Get|Post)\(|\bfetch\(\s*[\"'`]https?:"
        ),
        "a new outbound path: data leaves the network only through the web.* tools; every new "
        "path needs a decision first",
    ),
    (
        "no_external_llm",
        re.compile(r"."),
        re.compile(
            r"api\.openai\.com|api\.anthropic\.com|generativelanguage\.googleapis|"
            r"\bimport (openai|anthropic)\b|from (openai|anthropic) import"
        ),
        "an external LLM API: the hub calls none (D33); a new one needs a decision and the "
        "redaction layer",
    ),
    (
        "person_click",
        re.compile(r"^hub/src/topcoat_hub/api/"),
        re.compile(r"@router\.(post|put|patch|delete)\("),
        "a state-changing route: is it the person's click (person_user, D15/D83), or may an API "
        "key that an agent holds call it?",
    ),
)
_SELECT = re.compile(r"\bselect\(\s*[A-Z]\w*")
_STRING_KEY = re.compile(r'^\s*"([^"]+)"\s*:\s*"')


def hub_findings(diff: str) -> list[Finding]:
    """The hub's own checks over the added lines (tests left out): the baseline patterns, a new
    query without ``user_id`` near it, and strings added to one catalogue but not the other."""
    added = added_lines(diff)
    out: list[Finding] = []
    for a in added:
        if _test(a.path) or a.text.lstrip().startswith(("#", "//", "*", "/*")):
            continue  # tests and comments: a URL in a comment is no outbound path
        for rule, where, pattern, text in RULES:
            if where.search(a.path) and pattern.search(a.text):
                out.append(Finding(a.path, a.line, rule, text))
    # a query of a person's rows names user_id: a select( in hub code with no user_id on the lines
    # the diff adds around it (the hunk's added lines) is a place to look at
    by_path: dict[str, list[Added]] = {}
    for a in added:
        by_path.setdefault(a.path, []).append(a)
    for path, lines in by_path.items():
        if not path.startswith("hub/src/") or _test(path):
            continue
        for i, a in enumerate(lines):
            if not _SELECT.search(a.text):
                continue
            near = " ".join(x.text for x in lines[max(0, i - 3) : i + 8])
            if "user_id" not in near:
                out.append(
                    Finding(
                        path,
                        a.line,
                        "user_id_scope",
                        "a new query with no user_id next to it: every row of a person is "
                        "scoped by user_id",
                    )
                )
    out += string_findings(added)
    return out[:MAX_FINDINGS]


def string_findings(added: list[Added]) -> list[Finding]:
    """A key added to en.json but not de.json (or the other way round)."""
    keys: dict[str, dict[str, int]] = {EN: {}, DE: {}}
    for a in added:
        if a.path in keys:
            m = _STRING_KEY.match(a.text)
            if m:
                keys[a.path][m.group(1)] = a.line
    out: list[Finding] = []
    for have, other, lang in ((EN, DE, "German"), (DE, EN, "English")):
        for key, line in keys[have].items():
            if key not in keys[other]:
                out.append(
                    Finding(
                        have,
                        line,
                        "strings_en_de",
                        f'the string "{key}" is added here but not to {other} ({lang} missing)',
                    )
                )
    return out


def material(brief: str, diff: str, found: list[Finding]) -> tuple[str, bool]:
    """What the review run reads: the brief, the diff (cut at MAX_DIFF_CHARS) and the hub's
    findings. Returns the text and whether the diff was cut."""
    cut = len(diff) > MAX_DIFF_CHARS
    shown = diff[:MAX_DIFF_CHARS] + ("\n[... the diff is cut here]" if cut else "")
    hub = "\n".join(f"- {f.path}:{f.line} [{f.rule}] {f.text}" for f in found) or "- none"
    return (
        "## The brief\n\n"
        + (brief.strip() or "(no brief: hold the diff against the issue text above)")
        + "\n\n## The diff\n\n```diff\n"
        + shown
        + "\n```\n\n## What the hub's own checks found\n\n"
        + hub
    ), cut


def parse(text: str) -> tuple[str, list[Finding]]:
    """The review run's answer: ``{"verdict": "pass"|"changes", "findings": [{path, line, text}]}``.
    An answer that is no such object gives verdict "unclear" and no findings of the model."""
    raw = text.strip()
    fence = re.search(r"```(?:json)?\n(.*?)\n```", raw, re.S)
    if fence:
        raw = fence.group(1)
    start, end = raw.find("{"), raw.rfind("}")
    try:
        doc = json.loads(raw[start : end + 1]) if start >= 0 else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        return "unclear", []
    verdict = str(doc.get("verdict") or "").strip().lower()
    verdict = verdict if verdict in ("pass", "changes") else "unclear"
    out: list[Finding] = []
    for f in doc.get("findings") or []:
        if not isinstance(f, dict) or not str(f.get("text") or "").strip():
            continue
        try:
            line = int(f.get("line") or 0)
        except (TypeError, ValueError):
            line = 0
        out.append(
            Finding(
                str(f.get("path") or "")[:300],
                max(line, 0),
                str(f.get("rule") or "acceptance")[:40],
                str(f["text"]).strip()[:1000],
                by="model",
            )
        )
    return verdict, out[:MAX_FINDINGS]


def verdict_of(model: str, hub: list[Finding], found: list[Finding]) -> str:
    """``changes`` when the hub or the model found something, ``pass`` only when the model said so
    and nothing was found, else ``unclear``."""
    if hub or found:
        return "changes"
    return "pass" if model == "pass" else "unclear"


def report(verdict: str, hub: list[Finding], found: list[Finding], cut: bool) -> str:
    """The review as the issue's result (Markdown)."""
    head = {
        "pass": "pass: nothing found against the brief or the baseline",
        "changes": "changes needed: see the findings",
        "unclear": "unclear: the review run gave no clear answer; read the diff yourself",
    }[verdict]

    def rows(items: list[Finding]) -> str:
        return "\n".join(f"- `{f.path}:{f.line}` [{f.rule}] {f.text}" for f in items) or "- none"

    parts = [
        f"## Local review\n\n**Verdict:** {head}",
        "### Findings of the hub's checks\n\n" + rows(hub),
        "### Findings of the review run\n\n" + rows(found),
        "_A local pre-filter, read-only. A change that touches the security baseline still goes "
        "to Claude._",
    ]
    if cut:
        parts.insert(1, "_The diff was longer than the review reads: its end was not reviewed._")
    return "\n\n".join(parts)
