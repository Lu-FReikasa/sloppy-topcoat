"""The lead's own searches in an issue's investigation (``"find"`` of a round's answer): the hub
searches the live code and gives all hits, without a model. Measured 2026-12-29 on 14 old probe
questions: searching for given names found 21 of 54 places a large model had relied on, a small
model collecting the same goals found 4."""

from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

# (pattern, path or "") -> the output of ``repo.search``; None when no search is possible
Search = Callable[[str, str], Awaitable[dict[str, Any] | None]]

MAX_FINDS = 5  # searches of one round
MAX_HITS = 40  # more hits: the pattern is too broad, the files are named instead
LINE_CHARS = 160
PER_FILE = 20  # ``repo.search`` returns at most this many hits of one file


def wanted(doc: dict[str, Any]) -> list[tuple[str, str]]:
    """The searches a round's answer asks for, as ``(pattern, path)``."""
    found = doc.get("find")
    out = [
        (str(f.get("pattern") or "").strip(), str(f.get("path") or "").strip())
        for f in (found if isinstance(found, list) else [])
        if isinstance(f, dict)
    ]
    return list(dict.fromkeys(f for f in out if f[0]))[:MAX_FINDS]


def shown(pattern: str, path: str) -> str:
    return f"`{pattern}`" + (f" in {path}" if path else "")


def hits_text(out: dict[str, Any] | None) -> str:
    """What the lead reads about one search: every hit, or why the pattern has to change."""
    if out is None:
        return "Die Suche war nicht möglich (keine Werkstatt, oder kein gültiges Muster)."
    lines = [ln for ln in str(out.get("text") or "").splitlines() if ln.strip()]
    if not lines:
        return "0 Treffer. Prüfe Schreibweise und Pfad oder suche nach einem anderen Namen."
    files = Counter(ln.split(":", 1)[0] for ln in lines)
    if out.get("more") or len(lines) > MAX_HITS:
        listed = "\n".join(f"{name}: {n}" for name, n in files.most_common(20))
        return (
            f"Zu breit: mehr als {MAX_HITS} Treffer. Muster enger fassen oder eine Datei "
            f"angeben. Treffer je Datei:\n{listed}"
        )
    cut = [f"{name}: nur die ersten {PER_FILE}" for name, n in files.items() if n >= PER_FILE]
    return "\n".join([*(ln[:LINE_CHARS] for ln in lines), *cut])
