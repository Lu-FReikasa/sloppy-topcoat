"""The report of ``issue_check`` as an object, shown as Markdown by the hub (X2 step 2).

The program asked for German Markdown with fixed headings ("## Ursache", "## Rückfrage") and the hub
looked for "## Rückfrage" to tell a question from a diagnosis. The answer is now the form
``issue_report`` (proto/agents/outputs): English keys and one English enum (``confidence``), the
prose in the person's language. The hub renders the sections with its own headings. An answer
that is no such object (a server that refused the form and a model that wrote Markdown anyway)
stays as it was written.
"""

from __future__ import annotations

from typing import Any

from topcoat_hub.json_repair import repair_json_object

DIAGNOSIS = "diagnosis"
QUESTION = "question"
CONFIDENCE = ("high", "medium", "low")
LABELS: dict[str, dict[str, str]] = {
    "de": {
        "cause": "Ursache",
        "evidence": "Belege",
        "affected": "Betroffen",
        "confidence": "Sicherheit",
        "fix_sketch": "Fix-Skizze",
        "test": "Test",
        "read": "Gelesen",
        "ask": "Rückfrage",
        "high": "hoch",
        "medium": "mittel",
        "low": "niedrig",
        "none": "(keine Angabe)",
    },
    "en": {
        "cause": "Cause",
        "evidence": "Evidence",
        "affected": "Affected",
        "confidence": "Confidence",
        "fix_sketch": "Fix sketch",
        "test": "Test",
        "read": "Read",
        "ask": "Question",
        "high": "high",
        "medium": "medium",
        "low": "low",
        "none": "(not given)",
    },
}


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _object(text: str) -> dict[str, Any] | None:
    # the first object anywhere: a model without the form may write a line before it or fence it;
    # Markdown of the old form has none with these keys (a quoted ``{...}`` is no report)
    obj = repair_json_object(text)
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get(DIAGNOSIS), dict) or isinstance(obj.get(QUESTION), dict):
        return obj
    return None


def render(text: str, language: str = "de") -> tuple[str, bool] | None:
    """The report as Markdown and whether it asks the person; None when ``text`` is no report
    object (it is then shown as it came). A diagnosis wins over a question when both came."""
    obj = _object(text)
    if obj is None:
        return None
    say = LABELS.get(language, LABELS["en"])

    def s(part: dict[str, Any], key: str) -> str:
        return str(part.get(key) or "").strip() or say["none"]

    found = obj.get(DIAGNOSIS)
    if isinstance(found, dict):
        places = [e for e in found.get("evidence") or [] if isinstance(e, dict)]
        evidence = "\n".join(
            f"- `{str(e.get('place') or '').strip()}`: {_one_line(e.get('quote'))}" for e in places
        )
        level = str(found.get("confidence") or "").strip().casefold()
        sure = say.get(level, say["none"]) if level in CONFIDENCE else say["none"]
        parts = [
            f"## {say['cause']}\n{s(found, 'cause')}",
            f"## {say['evidence']}\n{evidence or '-'}",
            f"## {say['affected']}\n{s(found, 'affected')}",
            f"## {say['confidence']}\n{sure}: {s(found, 'confidence_why')}",
            f"## {say['fix_sketch']}\n{s(found, 'fix_sketch')}",
            f"## {say['test']}\n{s(found, 'test')}",
        ]
        return "\n\n".join(parts), False
    asked = obj[QUESTION]
    return f"## {say['read']}\n{s(asked, 'read')}\n\n## {say['ask']}\n{s(asked, 'ask')}", True
