"""The short name of an Akte, and how an entry is named with it ("TC 1.1").

Every Akte gets one when it is made (the person may change or clear it in its settings); without
one, its title names its entries, as before."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from typing import Any

_UMLAUTS = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "ss", "Ä": "A", "Ö": "O", "Ü": "U"})


def akte_name(project: Any) -> str:
    """What stands before an entry's number."""
    return str(project.identifier or project.title)


def suggest(title: str, taken: Collection[str]) -> str:
    """The initials of the words, or the first three letters of a single one; free among
    ``taken``."""
    plain = unicodedata.normalize("NFKD", title.translate(_UMLAUTS))
    words = re.findall(r"[A-Za-z0-9]+", plain.encode("ascii", "ignore").decode())
    if not words:
        base = "A"
    elif len(words) == 1:
        base = words[0][:3]
    else:
        base = "".join(w[0] for w in words)[:4]
    base = base.upper()
    name, n = base, 1
    while name in taken:
        n += 1
        name = f"{base}{n}"
    return name
