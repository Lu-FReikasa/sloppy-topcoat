"""Write docs/SETTINGS.md, the reference of every hub setting, from ``config.py``.

Each field of ``Settings`` becomes a row: its environment variable, type, default and the comment
written above it (or after it on the same line). Fields that ``config.py`` keeps together (no blank
line between them) share one table, so a comment that speaks for a group stays next to all of it.

    uv run python scripts/settings_reference.py            # rewrite docs/SETTINGS.md
    uv run python scripts/settings_reference.py --check    # fail when the file is out of date

The hub's tests run the check, so a new setting without a regenerated reference fails CI.
"""

import ast
import io
import re
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
CONFIG = HUB / "src" / "topcoat_hub" / "config.py"
REFERENCE = HUB.parent / "docs" / "SETTINGS.md"
PREFIX = "TOPCOAT_"

HEADER = """# Hub settings

Generated from `hub/src/topcoat_hub/config.py` by `hub/scripts/settings_reference.py`; do not
edit by hand (run the script after changing a setting, the hub's tests fail until the file
matches).

Every setting is an environment variable with the prefix `TOPCOAT_` (or a line in the hub's `.env`).
Settings that `config.py` keeps together share a table. `<repo>` is the checkout (or the image's
application directory); an empty path or string means the feature it names is off unless the text
says otherwise.
"""


@dataclass(frozen=True)
class Field:
    name: str
    type: str
    default: str
    text: str


def _comments(source: str) -> dict[int, str]:
    """Comment text by line number (1-based), without the ``#``."""
    found: dict[int, str] = {}
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            found[tok.start[0]] = tok.string.lstrip("#").strip()
    return found


_ARITHMETIC = {
    ast.Mult: lambda a, b: a * b,
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
}


def _number(node: ast.expr) -> float:
    """Arithmetic on number literals (``15 * 60``), without eval; anything else is a ValueError."""
    if isinstance(node, ast.BinOp) and type(node.op) in _ARITHMETIC:
        return _ARITHMETIC[type(node.op)](_number(node.left), _number(node.right))
    value = ast.literal_eval(node)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(node)
    return value


def _default(node: ast.expr | None, source: str) -> str:
    if node is None:
        return "required"
    try:
        value = _number(node) if isinstance(node, ast.BinOp) else ast.literal_eval(node)
    except ValueError:  # anything else (REPO_ROOT / "proto") is shown as written
        text = ast.get_source_segment(source, node) or ""
        return text.replace('REPO_ROOT / "', "<repo>/").replace('" / "', "/").rstrip('"')
    if value is None:
        return "unset"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, str):
        return value if value else '""'
    return repr(value)


def parse(source: str) -> list[list[Field]]:
    """The fields of ``Settings`` in source order, in groups split by blank lines."""
    comments = _comments(source)
    lines = source.splitlines()
    tree = ast.parse(source)
    settings = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Settings")
    groups: list[list[Field]] = []
    last_end = settings.lineno
    for stmt in settings.body:
        if not isinstance(stmt, ast.AnnAssign) or not isinstance(stmt.target, ast.Name):
            last_end = stmt.end_lineno or stmt.lineno
            continue
        above: list[str] = []
        line = stmt.lineno - 1
        while line > last_end and line in comments and lines[line - 1].lstrip().startswith("#"):
            above.insert(0, comments[line])
            line -= 1
        blank = any(not lines[i - 1].strip() for i in range(last_end + 1, line + 1))
        if blank or not groups:
            groups.append([])
        inline = comments.get(stmt.end_lineno or stmt.lineno, "")
        if inline.startswith("noqa"):
            inline = ""
        text = " ".join([*above, inline]).strip()
        groups[-1].append(
            Field(
                name=stmt.target.id,
                type=ast.get_source_segment(source, stmt.annotation) or "",
                default=_default(stmt.value, source),
                text=text,
            )
        )
        last_end = stmt.end_lineno or stmt.lineno
    return [g for g in groups if g]


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


_CODE_SPAN = re.compile(r"(`+)(.+?)\1")


def _prose(text: str) -> str:
    """A comment as table text: ``<iss>`` would be read as an HTML tag and vanish, ``*.key, *.pem``
    as emphasis. Code spans keep their text (only ``|`` is escaped there, as GFM tables need)."""
    parts: list[str] = []
    start = 0
    for span in _CODE_SPAN.finditer(text):
        parts.append(_plain(text[start : span.start()]))
        parts.append(_cell(span.group(0)))
        start = span.end()
    parts.append(_plain(text[start:]))
    return "".join(parts)


def _plain(text: str) -> str:
    return _cell(text).replace("<", "&lt;").replace(">", "&gt;").replace("*", "\\*")


def render(groups: list[list[Field]]) -> str:
    out = [HEADER]
    for group in groups:
        out.append("| variable | type | default | meaning |\n|---|---|---|---|")
        for f in group:
            name = f"`{PREFIX}{f.name.upper()}`"
            out.append(f"| {name} | `{_cell(f.type)}` | `{_cell(f.default)}` | {_prose(f.text)} |")
        out.append("")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    text = render(parse(CONFIG.read_text(encoding="utf-8")))
    if "--check" in argv:
        current = (
            REFERENCE.read_text(encoding="utf-8").replace("\r\n", "\n")
            if REFERENCE.exists()
            else ""
        )
        if current != text:
            print(
                f"{REFERENCE} is out of date: run hub/scripts/settings_reference.py",
                file=sys.stderr,
            )
            return 1
        return 0
    REFERENCE.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
