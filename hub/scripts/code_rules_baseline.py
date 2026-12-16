"""Check the hub's code against the three code rules of ``topcoat_hub.code_rules``, with a baseline.

The rules came late (2026-12-16), so the findings that existed then are listed in
``code-rules-baseline.txt`` as ``path: rule where`` (a long function also with ``(lines)``), without line
numbers, so that moving code does not count as new. New findings fail; a listed long function fails
again when it grew by more than ``GROWTH`` lines.

    uv run python scripts/code_rules_baseline.py            # check (CI, make lint)
    uv run python scripts/code_rules_baseline.py --update   # rewrite the baseline after fixing findings

Fixing a listed finding never fails the check; the script says how many are gone so the baseline can
shrink with ``--update``. Do not add findings to the baseline by hand: shorten the function, bound
the loop, or say in a comment on the line why it is right.
"""

import re
import sys
from collections import Counter
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HUB / "src"))

from topcoat_hub import code_rules  # noqa: E402

BASELINE = HUB / "code-rules-baseline.txt"
SRC = HUB / "src"
LINE = re.compile(r"^(?P<key>.+?)(?: \((?P<length>\d+)\))?$")


def scan() -> list[code_rules.Problem]:
    found: list[code_rules.Problem] = []
    for file in sorted(SRC.rglob("*.py")):
        path = file.relative_to(HUB).as_posix()
        found += code_rules.problems(path, file.read_text(encoding="utf-8"))
    return found


def entry(p: code_rules.Problem) -> str:
    return f"{p.key()} ({p.length})" if p.rule == "long-function" else p.key()


def read_baseline() -> tuple[Counter[str], dict[str, int]]:
    allowed: Counter[str] = Counter()
    lengths: dict[str, int] = {}
    if not BASELINE.exists():
        return allowed, lengths
    for raw in BASELINE.read_text(encoding="utf-8").splitlines():
        m = LINE.match(raw.strip())
        if m is None or not raw.strip():
            continue
        allowed[m["key"]] += 1
        if m["length"]:
            lengths[m["key"]] = int(m["length"])
    return allowed, lengths


def main(argv: list[str]) -> int:
    found = scan()
    if "--update" in argv:
        BASELINE.write_text("".join(f"{entry(p)}\n" for p in sorted(found, key=entry)), "utf-8")
        print(f"code rules baseline: {len(found)} findings written to {BASELINE.name}")
        return 0
    allowed, lengths = read_baseline()
    new = code_rules.over(found, allowed, lengths)
    gone = sum((allowed - Counter(p.key() for p in found)).values())
    for p in new:
        print(p.message())
    if gone:
        print(f"code rules: {gone} listed findings are gone; shrink the baseline with --update")
    if new:
        print(f"code rules: {len(new)} new findings (rules in src/topcoat_hub/code_rules.py)")
        return 1
    print(f"code rules: ok ({len(found)} listed findings remain)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
