"""``pytest --part 1/2``: run one share of the suite, so CI can run the shares side by side.

Each test function goes by its own name, not by its place in the list: every share works out the
same answer alone, whatever was collected, so no test runs twice and none is left out. All cases of
one parametrized test stay together.
"""

import re
from zlib import crc32


def parse(value: str) -> tuple[int, int]:
    """``"1/2"`` -> (1, 2). Raises ValueError for anything that is not a share."""
    match = re.fullmatch(r"([1-9]\d?)/([1-9]\d?)", value)
    if not match or int(match[1]) > int(match[2]):
        raise ValueError(f"--part {value}: expected a share like 1/2 or 2/2")
    return int(match[1]), int(match[2])


def part_of(nodeid: str, parts: int) -> int:
    """The share (1..parts) a test belongs to."""
    return crc32(nodeid.split("[", 1)[0].encode()) % parts + 1
