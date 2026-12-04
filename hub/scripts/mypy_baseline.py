"""Run mypy on the hub and fail only on errors that are not in the baseline.

The hub got its type check late (tech debt review 1, finding 03): the errors that existed then are
listed in ``mypy-baseline.txt`` as ``path: [code] message``, without line numbers, so that moving
code does not count as a new error. An error is new when its (path, code, message) occurs more
often than the baseline lists it. Line numbers inside a message ("already defined on line 249") are
written as ``line N`` for the same reason, and Windows paths with ``/``.

    uv run python scripts/mypy_baseline.py            # check (CI, make lint)
    uv run python scripts/mypy_baseline.py --update   # rewrite the baseline after fixing errors

Fixing a listed error never fails the check; the script says how many listed errors are gone so
that the baseline can shrink with ``--update``. Do not add errors to the baseline by hand.
"""

import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
BASELINE = HUB / "mypy-baseline.txt"
ERROR = re.compile(
    r"^(?P<path>[^:]+):\d+(?::\d+)?: error: (?P<msg>.*?)\s+\[(?P<code>[a-z0-9-]+)\]$"
)
LINE_IN_MESSAGE = re.compile(r"\bline \d+\b")


def run_mypy() -> tuple[int, list[str]]:
    done = subprocess.run(
        [sys.executable, "-m", "mypy"], cwd=HUB, capture_output=True, text=True, check=False
    )
    return done.returncode, (done.stdout + done.stderr).splitlines()


def key(line: str) -> str | None:
    m = ERROR.match(line.strip())
    if m is None:
        return None
    path = m["path"].replace("\\", "/")
    msg = LINE_IN_MESSAGE.sub("line N", m["msg"])
    return f"{path}: [{m['code']}] {msg}"


def main(argv: list[str]) -> int:
    code, lines = run_mypy()
    errors = [(line, k) for line in lines if (k := key(line)) is not None]
    # an error line the pattern cannot read must not slip past the check unseen
    unread = [line for line in lines if ": error:" in line and key(line) is None]
    if code not in (0, 1) or (code == 1 and not errors) or unread:
        print("\n".join(lines))
        print(f"mypy did not run cleanly (exit {code})", file=sys.stderr)
        return 2
    found = Counter(k for _, k in errors)
    if "--update" in argv:
        BASELINE.write_text("".join(f"{k}\n" for k in sorted(found.elements())), encoding="utf-8")
        print(f"mypy baseline: {sum(found.values())} errors written to {BASELINE.name}")
        return 0
    listed = Counter(
        line for line in BASELINE.read_text(encoding="utf-8").splitlines() if line.strip()
    )
    new = found - listed
    gone = sum((listed - found).values())
    if new:
        left = Counter(new)
        print("mypy: new errors (not in mypy-baseline.txt):")
        for line, k in errors:
            if left[k] > 0:  # with repeats of one key, which one is new cannot be told
                left[k] -= 1
                print(f"  {line}")
        return 1
    note = f"; {gone} listed errors are gone, run with --update" if gone else ""
    print(f"mypy: no new errors ({sum(found.values())} known{note})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
