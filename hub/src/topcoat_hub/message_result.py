"""A result message, written by code from stored evidence (PPH-05, 05b).

The agent that did the work says *what it found* (a claim, and which evidence marks show it) and
what it could not settle. Everything that can be checked is made here: the quote is a passage of the
stored excerpt, as it stands there; the source, its host and the time come from the evidence row;
the statistics come from the task. A mark that names no evidence row of the task is dropped and the
claim becomes an open point, so a result never cites a source the task did not see. Pure functions,
no model, no network.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from topcoat_hub import citation_check, stop_reasons
from topcoat_hub.handover_file import best_quote

QUOTE_CHARS = 2000
SUMMARY_CHARS = 60000  # a thorough report is a document (research_profile.py)
CLAIM_CHARS = 1000
DROPPED = "a proposal was dropped"  # how a note of ProposalService.create_from_finish starts


# why a task that ended badly did, for ``<app>.failure``
# a page's consent banner is no evidence (live 2026-12-31: one was quoted for a claim, and the
# report counted it as backed)
_CONSENT = re.compile(
    r"(?i)cookies?\b|cookie-|\bconsent\b|(?:akzeptier|zustimm|einwillig)\w*[^.!?]{0,80}"
    r"(?:datenschutz|verarbeit|dienste|web(?:site|seite))"
    r"|(?:datenschutz|verarbeit|dienste|web(?:site|seite))\w*[^.!?]{0,80}(?:akzeptier|zustimm|einwillig)"
)


def _without_consent(claim: str, excerpt: str) -> str:
    """``excerpt`` without the sentences of a consent banner, each rest a literal piece of it; a
    claim that is about cookies or consent keeps them."""
    if _CONSENT.search(claim):
        return excerpt
    pieces: list[str] = []
    for line in re.split(r"[\r\n]+|\\n", excerpt):  # a tool's JSON writes its line ends as \n
        run = ""
        for sentence in citation_check.sentences(line):
            if _CONSENT.search(sentence):
                pieces.append(run)
                run = ""
            else:
                run += sentence
        pieces.append(run)
    return "\n".join(p.strip() for p in pieces if p.strip())


# a page's navigation is no evidence either: one word, or two before a colon ("DirektZu:")
_LABEL = re.compile(r"\s*(?:\S+|\S+\s+\S+:)\s*")


def _literal(claim: str, excerpt: str) -> str:
    """A passage of the excerpt for the claim, never shortened with an ellipsis (a quote that is
    cut stays a literal start of the line, so the check can find it again)."""
    lines = _without_consent(claim, excerpt).split("\n")
    said = "\n".join(x for x in lines if not _LABEL.fullmatch(x))
    found = best_quote(claim, said, QUOTE_CHARS + 1)
    return found.removesuffix("…").strip()[:QUOTE_CHARS]


def _source(row: Any) -> dict[str, Any]:
    source: Mapping[str, Any] = row.source or {}
    url = source.get("url")
    if not isinstance(url, str) or not url:
        url = f"{source.get('capability', 'tool')}@{source.get('node', 'node')}#{row.ref}"
        host = ""
    else:
        host = urlsplit(url).netloc
    out = {"source_url": url[:2000], "retrieved_at": str(source.get("at") or "")[:40]}
    if host:
        out["source_host"] = host[:300]
    return out


def squash(text: str) -> str:
    """For comparing a quote with a stored excerpt, which may be a tool's JSON."""
    return " ".join(text.replace("\\n", " ").replace('\\"', '"').split()).lower()


def _quoted(claim: str, own: str, backing: Sequence[Any]) -> tuple[str, Any]:
    """``(quote, row)``: the run's own quote where a cited source holds it, else the passage of the
    cited sources that shares the most words with the claim; ``("", None)`` without one."""
    own = " ".join(own.split())[:QUOTE_CHARS]
    if own and (_CONSENT.search(claim) or not _CONSENT.search(own)):
        for row in backing:
            if squash(own) in squash(row.excerpt):
                return own, row
    words = set(re.findall(r"\w{4,}", claim.lower()))
    found = [(_literal(claim, row.excerpt), row) for row in backing]
    held = [(q, row) for q, row in found if q]
    if not held:
        return "", None
    # the first of the best: a tie stays with the source the claim names first
    quote, row = max(held, key=lambda f: len(words & set(re.findall(r"\w{4,}", f[0].lower()))))
    return quote, row


def findings_of(
    claims: Sequence[Mapping[str, Any]], evidence: Sequence[Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    """The findings for the claims, and the claims that could not be backed (as open points).

    ``claims`` are ``{"claim": str, "evidence": ["E1", ...]}``, optionally with the run's own
    ``quote`` and its ``tag``: what it calls an assumption gets no quote."""
    rows = {r.ref: r for r in evidence}
    findings: list[dict[str, Any]] = []
    open_points: list[str] = []
    for item in claims:
        claim = str(item.get("claim") or "").strip()[:CLAIM_CHARS]
        if not claim:
            continue
        cited = [rows[ref] for ref in item.get("evidence") or [] if ref in rows]
        backing = [r for r in cited if (r.excerpt or "").strip()]
        if item.get("tag") == "assumption":
            backing = []
        quote, row = _quoted(claim, str(item.get("quote") or ""), backing)
        if not quote:
            open_points.append(f"Not backed by evidence: {claim}")
            continue
        findings.append({"claim": claim, "quote": quote, **_source(row)})
    return findings, open_points


def claims_from_findings(findings: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Turn dev findings into claims with extracted evidence marks.

    Each finding's ``claim`` text is scanned for evidence marks (E1..E9999) using
    ``re.findall(r"\\bE\\d{1,4}\\b", claim)``.  The marks are stripped from the
    claim text and returned as a separate ``evidence`` list."""
    result: list[dict[str, Any]] = []
    for finding in findings:
        text = str(finding.get("claim") or "")
        marks = re.findall(r"\bE\d{1,4}\b", text)
        cleaned = re.sub(r"\bE\d{1,4}\b", "", text)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
        result.append({"claim": cleaned, "evidence": marks})
    return result


def dev_findings(
    findings: Sequence[Mapping[str, Any]], evidence: Sequence[Any]
) -> list[dict[str, Any]]:
    """Checked findings in the shape of a ``dev.result`` (claim, quote, path): the path is the
    file the backing tool call read (``source.input.path``), found again through the mark at the
    end of the finding's source (``repo.read@node#E3``)."""
    rows = {r.ref: r for r in evidence}
    out: list[dict[str, Any]] = []
    for f in findings:
        item: dict[str, Any] = {"claim": f["claim"], "quote": f["quote"][:QUOTE_CHARS]}
        row = rows.get(str(f.get("source_url") or "").rpartition("#")[2])
        source = (row.source or {}) if row is not None else {}
        path = (source.get("input") or {}).get("path")
        if isinstance(path, str) and path:
            item["path"] = path[:500]
        out.append(item)
    return out


def _bounded(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The payload cut to the bounds of its registry entry: a summary, a list and a list's strings
    no longer than the entry allows (live 2026-12-10: result_payload kept 60000 characters of
    summary and any number of open points, every ``*.result`` allows 6000 and 50 of 500; a long
    answer would have been refused as a whole)."""
    from topcoat_hub import messages

    props = (messages.get(name).payload or {}).get("properties") or {}
    for key, rule in props.items():
        value = payload.get(key)
        if isinstance(value, str) and isinstance(rule.get("maxLength"), int):
            limit = rule["maxLength"]
            if len(value) > limit:
                payload[key] = value[: limit - 1].rstrip() + "…"
        elif isinstance(value, list):
            if isinstance(rule.get("maxItems"), int):
                value = value[: rule["maxItems"]]
            item = rule.get("items") or {}
            if isinstance(item.get("maxLength"), int):
                n = item["maxLength"]
                value = [
                    v[: n - 1] + "…" if isinstance(v, str) and len(v) > n else v for v in value
                ]
            payload[key] = value
    return payload


def shaped_for(app: str, payload: dict[str, Any], evidence: Sequence[Any]) -> dict[str, Any]:
    """A result payload (:func:`result_payload`) in the registry's shape of ``<app>.result``:
    Administration and Development have their own finding and no coverage (live 2026-12-10, 2.30:
    a reading dev answer in the research shape would have been refused), and every app is cut to
    its entry's bounds. tests/test_result_contracts.py holds every app to its registry entry."""
    if app in ("admin", "sheets"):  # the registry's shape of an Administration finding
        payload["findings"] = [
            {"claim": f["claim"], "quote": f["quote"], "source": f["source_url"][:500]}
            for f in payload["findings"]
        ]
        payload.pop("coverage", None)
    elif app == "dev":  # a reading answer of Development (2.30): dev.result's finding
        payload["findings"] = dev_findings(payload["findings"], evidence)
        payload.pop("coverage", None)
    return _bounded(f"{app}.result", payload)


def stats_of(task: Any, findings: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """What the work cost, from the task and the findings (observation only, no limit)."""
    sources = {f["source_url"] for f in findings}
    hosts = {f["source_host"] for f in findings if f.get("source_host")}
    out: dict[str, Any] = {
        "sources": len(sources),
        "hosts": len(hosts),
        "steps": task.step_count,
        "tool_calls": task.tool_calls,
        "model": task.model,
    }
    for key, value in (
        ("queued_at", task.created_at),
        ("started_at", task.started_at),
        ("finished_at", task.finished_at),
    ):
        out[key] = value.isoformat() if value is not None else None
    return out


def coverage_of(
    must_cover: Sequence[str], told: Mapping[str, Any] | None, n_findings: int
) -> dict[str, Any]:
    """The coverage of the ``must_cover`` items as the agent says it, cut to what exists: an index
    that is no finding is dropped, and an item the agent did not mention is not invented."""
    out: dict[str, Any] = {}
    for item in must_cover:
        entry = (told or {}).get(item)
        if not isinstance(entry, Mapping):
            continue
        idx = [i for i in entry.get("findings") or [] if isinstance(i, int) and 0 <= i < n_findings]
        note = str(entry.get("note") or "")[:1000]
        out[item] = {"findings": idx, **({"note": note} if note else {})}
    return out


def result_payload(
    *,
    summary: str,
    claims: Sequence[Mapping[str, Any]],
    evidence: Sequence[Any],
    open_points: Sequence[str] = (),
    coverage: Mapping[str, Any] | None = None,
    must_cover: Sequence[str] = (),
    as_of: str = "",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The payload of a ``research.result`` and its findings."""
    findings, unbacked = findings_of(claims, evidence)
    payload: dict[str, Any] = {
        "summary": summary.strip()[:SUMMARY_CHARS] or "(no summary)",
        "findings": findings,
    }
    points = [str(p)[:500] for p in [*open_points, *unbacked]][:50]
    if points:
        payload["open_points"] = points
    covered = coverage_of(must_cover, coverage, len(findings))
    if covered:
        payload["coverage"] = covered
    if as_of:
        payload["as_of"] = as_of[:40]
    return payload, findings


def claims_of_diagnosis(task: Any) -> list[dict[str, Any]]:
    """The claims a finished task wrote itself (its diagnosis), for a result nobody sent."""
    out: list[dict[str, Any]] = []
    for f in (task.diagnosis or {}).get("findings") or []:
        if isinstance(f, dict) and f.get("claim"):
            out.append({"claim": f["claim"], "evidence": [r for r in f.get("evidence") or [] if r]})
    return out


def no_card_payload(task: Any) -> dict[str, Any]:
    """The failure of a Sheets order whose run ended without a change to click (D149): why the hub
    dropped the change, if it did, then the run's own summary."""
    diagnosis = task.diagnosis or {}
    dropped = [n for n in diagnosis.get("notes") or [] if str(n).startswith(DROPPED)]
    own = str(diagnosis.get("summary") or task.summary or "").strip()
    lines = ["No change to the sheet was prepared.", *dropped, own]
    return {"reason": "other", "retryable": False, "detail": "\n".join(filter(None, lines))[:4000]}


def failure_payload(task: Any) -> dict[str, Any]:
    reason = stop_reasons.category(task.stop_reason, bool(task.error))
    detail = (task.error or task.summary or "")[:4000]
    return {
        "reason": reason,
        "retryable": reason in ("node_away", "tool_errors"),
        **({"detail": detail} if detail else {}),
    }
