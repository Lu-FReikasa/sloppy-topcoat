"""The AGENTS.md files (house rules for code agents, shown to the local fix pipeline's steps by
interfaces.house_rules) stay short and name only real paths, so they do not go stale unseen."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILES = sorted(p for p in ROOT.rglob("AGENTS.md") if "node_modules" not in p.parts)
MAX_LINES = 80


def test_there_is_a_root_agents_md() -> None:
    assert (ROOT / "AGENTS.md").exists()


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_an_agents_md_is_short_and_names_real_paths(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    assert len(text.splitlines()) <= MAX_LINES
    named = [
        part
        for chunk in text.split("`")[1::2]
        for part in [chunk.strip()]
        if "/" in part
        and " " not in part
        and "<" not in part
        and part.endswith((".py", ".md", ".json", "/"))
    ]
    missing = [
        p
        for p in named
        if not (ROOT / p).exists()
        and not (path.parent / p).exists()
        and not (ROOT / "hub" / p).exists()
    ]
    assert missing == []
