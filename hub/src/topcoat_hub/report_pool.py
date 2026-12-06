"""One report from the evidence of several tasks of one run (#354 step 2, D136).

A block program that splits a research into parts (``for_each ... into`` with agent blocks that
file no report of their own) ends with one report. This module pools what the parts found: every
part task keeps its own evidence rows ``E1``, ``E2`` ... (numbered per task), so two parts both
have an ``E1``. The pool gives the run one source list ``S1``, ``S2`` ... :

* a page read by several parts is one source (de-duplicated by its URL, without the fragment); a
  search by its capability and query; any other tool call by capability, node and input. Their
  excerpts are kept side by side, so a quote of either part is still found literally;
* the parts' findings and their texts are rewritten from E-ids to S-ids;
* the rows the report tools wrote (``research.report.*``, node ``messages``) are no evidence.

Nothing here reads the database or asks a model: the hub's port (``blocks/service.py``) loads the
part tasks of the person and the report is built by :mod:`topcoat_hub.report_doc` as for one task.
Provenance stays per task: pooling copies what a part read, it never makes a URL fetchable.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

PART_CHARS = 12_000  # what the writers see of one part's text
SOURCE_EXCERPT_CHARS = 240  # what the writers see of one source
SOURCES_SHOWN = 80  # at most this many sources in the writers' list
EXCERPT_JOIN = "\n…\n"
_REFS = re.compile(r"[\[(]\s*(E\d{1,4}(?:\s*[,;]\s*E\d{1,4})*)\s*[\])]")
# an S-mark in brackets, as the pool writes it ("[S1]", "[S2, S5]"); a bare "S3" in prose is no mark
# a mark may name a range: "[S1-S3]" or "[S2-S4, S7]" (an en dash too) cites each source in it
_S_ONE = r"S\d{1,4}(?:\s*[-\u2013]\s*S?\d{1,4})?"
_S_REFS = re.compile(rf"\[\s*({_S_ONE}(?:\s*[,;]\s*{_S_ONE})*)\s*\]")
_S_RANGE_MAX = 50  # a range wider than this is a typo, not a citation

LABELS = {
    "de": {
        "part": "Teil {n}",
        "part_failed": "Teil {n}: ohne Ergebnis (der Teil ist gescheitert oder fand nichts)",
        "sources": "Quellen (zitiere sie als [S1], [S2] …)",
        "search": "Suche",
        "limit_failed": "Teil {n} der Recherche brachte kein Ergebnis",
        "limit_stopped": "Teil {n} der Recherche endete vorzeitig ({reason})",
        "cut": "[… gekürzt]",
    },
    "en": {
        "part": "Part {n}",
        "part_failed": "Part {n}: no result (the part failed or found nothing)",
        "sources": "Sources (cite them as [S1], [S2] …)",
        "search": "search",
        "limit_failed": "Part {n} of the research gave no result",
        "limit_stopped": "Part {n} of the research ended early ({reason})",
        "cut": "[… cut]",
    },
}


@dataclass
class PartTask:
    """What one agent task of a part left behind (loaded by the hub, scoped to the person)."""

    task_id: str
    evidence: Sequence[Any]  # rows with .ref .tag .source .excerpt
    findings: Sequence[Mapping[str, Any]] = ()  # {"claim", "evidence": [E…], "tag"}
    failed: Sequence[Mapping[str, Any]] = ()  # calls that gave nothing
    calls: Sequence[Mapping[str, Any]] = ()  # report_service.call_log of the task
    models: Sequence[Mapping[str, Any]] = ()  # {model, node, work, calls, ms, tokens}
    started_at: datetime | None = None
    finished_at: datetime | None = None
    steps: int = 0
    tool_calls: int = 0
    stop_reason: str | None = None


@dataclass
class Part:
    """One round of the loop: the text it gathered and the tasks that worked on it."""

    text: str
    tasks: Sequence[PartTask] = ()


@dataclass
class PooledRow:
    """A source of the pool, shaped like an evidence row (``report_doc`` reads it as one)."""

    ref: str
    tag: str
    source: dict[str, Any]
    excerpt: str


@dataclass
class Pool:
    rows: list[PooledRow] = field(default_factory=list)
    claims: list[dict[str, Any]] = field(default_factory=list)  # evidence as S-ids, with "part"
    texts: list[str] = field(default_factory=list)  # each part's text, marks as S-ids
    part_sources: list[list[str]] = field(default_factory=list)  # each part's S-ids, as read
    failed: list[dict[str, Any]] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    models: list[dict[str, Any]] = field(default_factory=list)
    task_ids: list[str] = field(default_factory=list)
    parts: int = 0
    parts_failed: list[int] = field(default_factory=list)  # 1-based
    parts_stopped: list[tuple[int, str]] = field(default_factory=list)  # (part, stop reason)
    duplicate_reads: int = 0  # reads of a source another part (or the same) had read already
    started_at: datetime | None = None
    finished_at: datetime | None = None
    steps: int = 0
    tool_calls: int = 0

    def meta(self) -> dict[str, Any]:
        """What the report's metadata keeps about the pool (for the measurement of #354)."""
        return {
            "parts": self.parts,
            "parts_failed": list(self.parts_failed),
            "duplicate_reads": self.duplicate_reads,
            "tasks": list(self.task_ids),
            "pooled_sources": len(self.rows),
        }

    def limits(self, language: str) -> list[str]:
        """The lines of the box "Limits of this research" that only the pool knows."""
        t = LABELS.get(language, LABELS["en"])
        out = [t["limit_failed"].format(n=n) for n in self.parts_failed]
        out += [t["limit_stopped"].format(n=n, reason=r) for n, r in self.parts_stopped]
        return out


def _is_report_tool(source: Mapping[str, Any]) -> bool:
    capability = str(source.get("capability") or "")
    return source.get("node") == "messages" or capability.startswith("research.report.")


def source_key(source: Mapping[str, Any]) -> tuple[str, ...]:
    """What makes two reads the same source: the page's URL (without its fragment), a search's
    query, or a tool call's capability, node and input."""
    capability = str(source.get("capability") or "")
    given = source.get("input")
    given = given if isinstance(given, Mapping) else {}
    url = source.get("url") or given.get("url")
    if isinstance(url, str) and url.strip():
        return ("url", url.strip().split("#", 1)[0])
    if "search" in capability:
        return ("search", capability, " ".join(str(given.get("query") or "").lower().split()))
    return (
        "tool",
        capability,
        str(source.get("node") or ""),
        json.dumps(dict(given), sort_keys=True, default=str),
    )


def _rewrite(text: str, mapping: Mapping[str, str]) -> str:
    """The E-marks of a text as S-marks, written ``[S1, S2]``; a mark the mapping does not know
    stays as it was (the report then names it as evidence not found in the run)."""

    def one(match: re.Match[str]) -> str:
        refs = [r.strip() for r in re.split(r"[,;]", match.group(1))]
        if not all(r in mapping for r in refs):
            return match.group(0)
        return "[" + ", ".join(dict.fromkeys(mapping[r] for r in refs)) + "]"

    return _REFS.sub(one, text)


def pool_parts(parts: Sequence[Part]) -> Pool:
    """The pool of the parts, in their order: one numbered source list, the findings and texts
    rewritten to it, and what the parts cost together."""
    pool = Pool(parts=len(parts))
    by_key: dict[tuple[str, ...], PooledRow] = {}
    models: dict[tuple[str, str, str], dict[str, Any]] = {}
    for n, part in enumerate(parts, 1):
        maps: list[dict[str, str]] = []
        read: list[str] = []
        pool.part_sources.append(read)
        for task in part.tasks:
            pool.task_ids.append(task.task_id)
            mapping: dict[str, str] = {}
            for row in task.evidence:
                source = dict(row.source or {})
                if _is_report_tool(source):
                    continue
                key = source_key(source)
                excerpt = row.excerpt or ""
                pooled = by_key.get(key)
                if pooled is None:
                    pooled = PooledRow(f"S{len(pool.rows) + 1}", row.tag, source, excerpt)
                    by_key[key] = pooled
                    pool.rows.append(pooled)
                else:
                    pool.duplicate_reads += 1
                    if excerpt.strip() and excerpt not in pooled.excerpt.split(EXCERPT_JOIN):
                        joined = [pooled.excerpt] if pooled.excerpt else []
                        pooled.excerpt = EXCERPT_JOIN.join([*joined, excerpt])
                mapping[row.ref] = pooled.ref
                if pooled.ref not in read:
                    read.append(pooled.ref)
            maps.append(mapping)
            for f in task.findings:
                if not isinstance(f, Mapping) or not str(f.get("claim") or "").strip():
                    continue
                refs = [mapping[r] for r in f.get("evidence") or [] if r in mapping]
                pool.claims.append(
                    {
                        "claim": str(f["claim"]),
                        "evidence": list(dict.fromkeys(refs)),
                        "tag": f.get("tag", ""),
                        "part": n,
                    }
                )
            pool.failed.extend(dict(c) for c in task.failed)
            pool.calls.extend(dict(c) for c in task.calls)
            for m in task.models:
                key3 = (str(m.get("model", "")), str(m.get("node", "")), str(m.get("work", "")))
                sums = models.setdefault(key3, {"calls": 0, "ms": 0, "tokens": 0})
                for k in ("calls", "ms", "tokens"):
                    sums[k] += int(m.get(k) or 0)
            pool.steps += task.steps
            pool.tool_calls += task.tool_calls
            if task.started_at and (pool.started_at is None or task.started_at < pool.started_at):
                pool.started_at = task.started_at
            if task.finished_at and (
                pool.finished_at is None or task.finished_at > pool.finished_at
            ):
                pool.finished_at = task.finished_at
            if task.stop_reason:
                pool.parts_stopped.append((n, task.stop_reason))
        # a round that ran several tasks: a mark of its text is rewritten only where it means the
        # same source in all of them (E1 of one task is not E1 of another)
        text_map: dict[str, str] = {}
        if maps:
            shared = set(maps[0]).intersection(*maps[1:])
            text_map = {r: maps[0][r] for r in shared if all(m[r] == maps[0][r] for m in maps)}
        text = (part.text or "").strip()
        if not text:
            pool.parts_failed.append(n)
        pool.texts.append(_rewrite(text, text_map))
    pool.models = [
        {"model": m, "node": nd, "work": w, **v, "tokens": v["tokens"] or None}
        for (m, nd, w), v in sorted(models.items(), key=lambda kv: -kv[1]["ms"])
    ]
    return pool


def _label(row: PooledRow, t: Mapping[str, str]) -> str:
    source = row.source
    given = source.get("input")
    given = given if isinstance(given, Mapping) else {}
    url = source.get("url") or given.get("url")
    if isinstance(url, str) and url:
        return url
    capability = str(source.get("capability") or "tool")
    query = str(given.get("query") or given.get("path") or "")
    name = t["search"] if "search" in capability else capability
    return f"{name}: {query}" if query else name


def _part(n: int, text: str, t: Mapping[str, str]) -> list[str]:
    if len(text) > PART_CHARS:
        text = text[:PART_CHARS] + "\n" + t["cut"]
    return [f"{t['part'].format(n=n)}:", text, ""]


def _sources(rows: Sequence[PooledRow], t: Mapping[str, str]) -> list[str]:
    if not rows:
        return []
    out = [t["sources"] + ":"]
    for row in rows[:SOURCES_SHOWN]:
        first = row.excerpt.split(EXCERPT_JOIN, 1)[0]
        excerpt = " ".join(first.split())[:SOURCE_EXCERPT_CHARS]
        out.append(f"{row.ref}: {_label(row, t)}" + (f" | {excerpt}" if excerpt else ""))
    return out


def _span(ref: str) -> list[int]:
    """The source numbers one item of a mark names: "S3" -> [3], "S2-S4" -> [2, 3, 4]; a range
    that runs backwards or wider than :data:`_S_RANGE_MAX` names its first source only."""
    first, _, last = re.sub(r"[S\s]", "", ref).replace("\u2013", "-").partition("-")
    low = int(first)
    high = int(last) if last else low
    return list(range(low, high + 1)) if low <= high <= low + _S_RANGE_MAX else [low]


def expand_ranges(text: str) -> str:
    """A writer's range marks written out ("[S2-S4]" -> "[S2, S3, S4]"), so the report numbers
    every source of the range (report_doc reads single marks only)."""

    def one(match: re.Match[str]) -> str:
        refs = [n for ref in re.split(r"[,;]", match.group(1)) for n in _span(ref)]
        return "[" + ", ".join(f"S{n}" for n in dict.fromkeys(refs)) + "]"

    return _S_REFS.sub(one, text or "")


def _cited(texts: Sequence[str], claims: Sequence[Mapping[str, Any]]) -> set[int]:
    cited = {
        n
        for text in texts
        for group in _S_REFS.findall(text)
        for ref in re.split(r"[,;]", group)
        for n in _span(ref)
    }
    return cited | {int(r[1:]) for c in claims for r in c["evidence"]}


def pooled_text(pool: Pool, language: str = "en") -> str:
    """What the writers of the report read: each part's findings (marks as S-ids) and the list
    of the sources they cite, each with a short excerpt. The writers cite [S#]; they never fetch."""
    t = LABELS.get(language, LABELS["en"])
    out: list[str] = []
    for n, text in enumerate(pool.texts, 1):
        out += _part(n, text, t) if text else [t["part_failed"].format(n=n), ""]
    cited = _cited(pool.texts, pool.claims)
    out += _sources([r for r in pool.rows if int(r.ref[1:]) in cited] or pool.rows, t)
    return "\n".join(out).strip()


def part_texts(pool: Pool, language: str = "en") -> list[str]:
    """Each part that found something as its own writer reads it (#354 step 3): its findings
    (marks as S-ids, the run's one numbering) and the sources it cites, or else the sources it
    read. A part without a text is left out: no chapter is written from nothing."""
    t = LABELS.get(language, LABELS["en"])
    by_ref = {r.ref: r for r in pool.rows}
    out: list[str] = []
    for n, text in enumerate(pool.texts, 1):
        if not text:
            continue
        cited = _cited([text], [c for c in pool.claims if c.get("part") == n])
        own = pool.part_sources[n - 1] if n <= len(pool.part_sources) else []
        refs = [f"S{i}" for i in sorted(cited)] or own
        rows = [by_ref[r] for r in refs if r in by_ref]
        out.append("\n".join([*_part(n, text, t), *_sources(rows, t)]).strip())
    return out


_H1 = re.compile(r"^#\s+\S")
_H2 = re.compile(r"^##\s+(.+?)\s*#*\s*$")
_FOREWORD = re.compile(r"^\s*(vorwort|vorbemerkung|preface|foreword)\s*$", re.IGNORECASE)


def sections_of(draft: str, fallback_title: str) -> list[tuple[str, str]]:
    """The draft a writer made, as the sections of a report: its ``## `` chapters, and what stands
    before the first one (or a chapter called Foreword/Vorwort) as the foreword. A document title
    (``# …``) is dropped: the report has its own. A draft without chapters is one chapter."""
    head: list[str] = []
    chapters: list[tuple[str, list[str]]] = []
    in_fence = False
    for line in (draft or "").splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        heading = None if in_fence else _H2.match(line)
        if heading:
            chapters.append((heading.group(1).strip(), []))
        elif chapters:
            chapters[-1][1].append(line)
        elif not (not in_fence and _H1.match(line)):
            head.append(line)
    before = "\n".join(head).strip()
    if not chapters:
        return [(fallback_title or "Report", before)] if before else []
    foreword = [before] if before else []
    body: list[tuple[str, str]] = []
    for title, lines in chapters:
        text = "\n".join(lines).strip()
        if _FOREWORD.match(title):
            foreword.append(text)
        else:
            body.append((title, text))
    joined = "\n\n".join(x for x in foreword if x)
    return ([("Foreword", joined)] if joined else []) + body
