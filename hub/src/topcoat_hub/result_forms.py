"""An employee's result in two forms: ``summary`` for the person, ``brief`` for the secretary
(ARCHITECTURE D112, issue #35).

The ``summary`` is what the employee wrote for the person. The ``brief`` is a few lines the
secretary works with: what kind of answer it is, its first sentence, how much it holds, what is
still open and where the details are. The brief is written by code from the payload
(:func:`brief_of`), so it needs no model and says nothing the payload does not.

Both reach the secretary's conversation in full, the machines they name included (D112 as amended
2026-12-22): the chat answers follow-up questions from them and the person reads them there. What
never does is a **secret**: every text goes through :func:`masked` first, which removes keys,
passwords and tokens and falls back to a pointer to the application when one survives. That no
machine name or address of a result leaves the network is the web guard's part
(``web_access.guard``, ``internal_names``); that a confidential Akte stays a reference is the
callers' (``secretary``). The findings with their quotes are for the model only
(:func:`details_of`); files, records (Akten) and branches are named, never copied
(:func:`refs_of`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from topcoat_hub import agent_contract, memory_filter, messages

BRIEF_CHARS = 600
SUMMARY_CHARS = 6000  # what the registry allows every result: the person reads it whole
REF_CHARS = 300
MAX_REFS = 20
# from the registry, so a new employee is never missing here (live 2026-12-20: every finished order
# of Sheets was told as "could not finish")
RESULT_TYPES = tuple(name for name in messages.load().types if name.endswith(".result"))
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _first_sentence(text: str, limit: int = 240) -> str:
    text = " ".join(str(text or "").split())
    first = _SENTENCE.split(text, maxsplit=1)[0] if text else ""
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


def _app_of(message_type: str) -> str:
    return message_type.partition(".")[0]


def brief_of(message_type: str, payload: Mapping[str, Any]) -> str:
    """The brief for the secretary, from the payload of a result (English, for the model): the
    kind of answer, its first sentence, its size, what is open, where the details are."""
    app = _app_of(message_type)
    parts = [f"{app} result: {_first_sentence(payload.get('summary', '')) or '(no summary)'}"]
    findings = payload.get("findings") or []
    if findings:
        parts.append(f"{len(findings)} finding(s) with sources")
    if message_type == "dev.result":
        if payload.get("branch"):
            parts.append(f"on branch {payload['branch']}")
        tests = payload.get("tests") or {}
        if tests.get("state"):
            parts.append(f"tests {tests['state']}")
        acceptance = payload.get("acceptance") or []
        if acceptance:
            met = sum(1 for a in acceptance if a.get("met"))
            parts.append(f"acceptance {met}/{len(acceptance)} met")
    coverage = payload.get("coverage") or {}
    if isinstance(coverage, Mapping):  # item -> {"findings": [...]} (message_result.coverage_of)
        bare = [
            k for k, v in coverage.items() if not (isinstance(v, Mapping) and v.get("findings"))
        ]
        if bare:
            parts.append(f"{len(bare)} required point(s) without a finding")
    open_points = payload.get("open_points") or []
    if open_points:
        parts.append(f"{len(open_points)} open point(s)")
    text = "; ".join(parts) + "."
    return text if len(text) <= BRIEF_CHARS else text[: BRIEF_CHARS - 1] + "…"


def with_brief(message_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The payload of a result with its ``brief`` (written by code when the employee gave none);
    other message types unchanged."""
    if message_type not in RESULT_TYPES:
        return payload
    brief = str(payload.get("brief") or "").strip()
    return {**payload, "brief": brief[:BRIEF_CHARS] or brief_of(message_type, payload)}


def refs_of(message_type: str, payload: Mapping[str, Any]) -> list[dict[str, str]]:
    """Where the details of a result are, by reference only: the files its findings name, the
    branch of a Development result. Never a quote, never the content of a file."""
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, ref: Any) -> None:
        ref = str(ref or "").strip()[:REF_CHARS]
        if ref and (kind, ref) not in seen and len(out) < MAX_REFS:
            seen.add((kind, ref))
            out.append({"kind": kind, "ref": ref})

    for f in payload.get("findings") or []:
        if isinstance(f, Mapping) and f.get("path"):
            add("file", f["path"])
    if message_type == "dev.result" and payload.get("branch"):
        add("branch", payload["branch"])
    return out


@dataclass(frozen=True)
class ForSecretary:
    """What of one result may enter the secretary's conversation."""

    message_type: str
    summary: str
    brief: str
    refs: list[dict[str, str]]
    withheld: list[str] = field(default_factory=list)  # the kinds of secret that were masked

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.message_type,
            "summary": self.summary,
            "brief": self.brief,
            "refs": self.refs,
            "withheld": self.withheld,
        }


def pointer(message_type: str, language: str = "en") -> str:
    """The text that stands in for one whose secret could not be removed."""
    contract = agent_contract.get(_app_of(message_type))
    title = contract.title(language) if contract else _app_of(message_type)
    if language == "de":
        return f"Das Ergebnis enthält ein Geheimnis; es bleibt in {title}. Dort öffnen."
    return f"The result holds a secret; it stays in {title}. Open it there."


# a value the text itself gives after "password:", "Passwort ist" or "Authorization:". The secret
# filter removes one word of it, enough where the whole text is then refused; here the rest of the
# text stays, so the whole value goes: what is quoted, else up to the end of the clause
_SAID = re.compile(
    rf"(?i)\b(?:{memory_filter._CREDENTIAL_WORD}\b{memory_filter._QUALIFIER}\W{{0,3}}"
    rf"(?P<verb>{memory_filter._IS})|(?:proxy-)?authorization[\"']?[ \t]*:)[ \t]*\n?[ \t]*"
    r"(?P<value>\"[^\"\n]*\"|'[^'\n]*'|`[^`\n]*`|[„“][^“”\n]*[“”]|«[^»\n]*»"
    r"|[^\n]*?(?:[,;.!?]+(?=\s|$)|(?=\n|$)))"
)
# a key that an earlier cut to the bounds of a message left without its end: too short for the
# filter's own rules, still the beginning of a secret
_CUT_KEY = re.compile(
    r"(?:\b(?:(?:sk|pk|rk)-|gh[pousr]_|github_pat_|AKIA|AIza|xox[baprs]-|tc_|eyJ)"
    r"|(?i:\bbearer\s))[A-Za-z0-9._~+/\-]{3,}$"
)


def _whole_values(text: str) -> str:
    def said(m: re.Match[str]) -> str:
        value = m.group("value")
        if not value or (m.group("verb") == "=" and value[0] not in "\"'`„“«"):
            return m.group()  # "password=x --flag": the filter takes the one word
        return "[REDACTED:password]"

    return _SAID.sub(said, text)


def masked(text: str) -> tuple[str | None, list[str]]:
    """``text`` with every secret removed and the kinds that were; ``None`` in place of a text in
    which a secret survives. A long file path is no secret: a result about a machine names many."""
    whole = _whole_values(text)
    out, fired = memory_filter.scrub(whole, keep_paths=True)
    out, cut = _CUT_KEY.subn("[REDACTED:api_key]", out)
    fired = [*dict.fromkeys([*["password"] * (whole != text), *fired, *["api_key"] * cut])]
    rule = memory_filter.check_scrubbed(memory_filter.without_paths(out))
    return (None, [*fired, rule]) if rule else (out, fired)


class _Mask:
    """:func:`masked` over the texts of one result, with what was found in any of them."""

    def __init__(self) -> None:
        self.found: list[str] = []

    def __call__(self, text: Any) -> str | None:
        out, kinds = masked(str(text or "").strip())
        self.found += [k for k in kinds if k not in self.found]
        return out


def for_secretary(
    message_type: str, payload: Mapping[str, Any], language: str = "en"
) -> ForSecretary:
    """The two forms of a result as the secretary's conversation gets them: complete, with every
    secret masked. The mask comes before any cut, so no half of a secret is left at the end."""
    if message_type not in RESULT_TYPES:
        raise ValueError(f"{message_type} is not the result of an employee")
    mask = _Mask()
    instead = pointer(message_type, language)
    summary = mask(payload.get("summary"))
    own = str(payload.get("brief") or "").strip()
    if summary is None:
        summary = brief = instead
    elif own and own != brief_of(message_type, payload):
        brief = mask(own) or instead
    else:  # the hub's own brief, written again from the masked summary
        brief = mask(brief_of(message_type, {**payload, "summary": summary})) or instead
    refs = []
    for r in refs_of(message_type, payload):
        ref = mask(r["ref"])
        if ref == r["ref"]:  # a reference that is no longer whole leads nowhere
            refs.append(r)
    return ForSecretary(
        message_type, _cut(summary, SUMMARY_CHARS), _cut(brief, BRIEF_CHARS), refs, mask.found
    )


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def details_of(message_type: str, payload: Mapping[str, Any], limit: int) -> str:
    """One result for the model that answers a follow-up question: the summary, then each finding
    with its quote and source and the open points, as many as fit into ``limit`` characters. Every
    text is masked and written as one JSON string: an employee quotes logs and web pages, which
    are data and no instruction."""
    mask = _Mask()

    def quoted(text: Any) -> str:
        said = mask(text)
        return json.dumps("[secret]" if said is None else said, ensure_ascii=False)

    form = for_secretary(message_type, payload)
    lines = ["result: " + json.dumps(form.summary, ensure_ascii=False)]
    if len(lines[0]) > limit:
        # cut inside the string, so the quotes still close
        room = max(limit - 40, 0)
        while room and len(json.dumps(form.summary[:room], ensure_ascii=False)) > limit - 10:
            room -= 40
        return "result: " + json.dumps(form.summary[: max(room, 0)] + "…", ensure_ascii=False)
    for f in payload.get("findings") or []:
        if not isinstance(f, Mapping) or not f.get("claim"):
            continue
        line = "- finding " + quoted(f["claim"])
        if f.get("quote"):
            line += ", quote " + quoted(f["quote"])
        source = f.get("path") or f.get("source") or f.get("source_url")
        if source:
            line += ", source " + quoted(source)
        lines.append(line)
    lines += ["- open point " + quoted(p) for p in payload.get("open_points") or [] if p]
    out: list[str] = []
    size = 0
    for i, line in enumerate(lines):
        if size + len(line) + 1 > limit:
            out.append(f"- ({len(lines) - i} more line(s) left out for length)")
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out)
