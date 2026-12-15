"""passages.py (2.61): a long text cut without loss, and only quotes that stand in the piece."""

import json

from topcoat_hub.passages import as_text, split, verified


def _answer(*quotes: str, why: str = "passt") -> str:
    return json.dumps([{"quote": q, "why": why} for q in quotes])


def test_split_is_lossless_and_numbers_the_lines_of_each_piece() -> None:
    text = "".join(f"Zeile {i:02d}\n" for i in range(1, 31))  # 30 lines of 9 characters
    pieces = split(text, size=100)
    assert "".join(p for _, p in pieces) == text
    assert all(len(p) <= 100 for _, p in pieces)
    assert [line for line, _ in pieces] == [1, 12, 23]  # 11 whole lines per piece
    for line, piece in pieces:
        assert piece.startswith(f"Zeile {line:02d}")


def test_split_cuts_at_the_latest_good_place() -> None:
    para = "a" * 40 + "\n\n"
    rest = "## Kopf\n" + "b" * 20 + "\n" + "c" * 20
    pieces = split(para + rest, size=80)
    assert pieces == [(1, para), (3, rest)]  # before the heading, not after a later line break
    assert split("", 50) == [] and split("kurz", 50) == [(1, "kurz")]
    hard = split("x" * 25, size=10)
    assert [p for _, p in hard] == ["x" * 10, "x" * 10, "x" * 5]


def test_verified_keeps_only_what_stands_in_the_piece() -> None:
    piece = "Erste Zeile.\nDer Node   node-amd\nschläft seit 22 Uhr.\nLetzte Zeile."
    found = verified(
        _answer(
            "Letzte Zeile.",
            "Der Node node-amd schläft seit 22 Uhr",  # other whitespace
            "Der Node node-nvidia schläft",  # invented
            "kurz",  # too short
            "…Letzte Zeile.",  # the same place again
        ),
        piece,
        first_line=40,
    )
    assert found == [
        {"quote": "Der Node   node-amd\nschläft seit 22 Uhr", "why": "passt", "line": 41},
        {"quote": "Letzte Zeile.", "why": "passt", "line": 43},
    ]


def test_verified_strips_marks_and_reads_fenced_answers() -> None:
    piece = "Das Programm findet die Stellen wörtlich."
    for quote in ("…findet die Stellen…", "„findet die Stellen“", "«...findet die Stellen»"):
        [hit] = verified(_answer(quote), piece)
        assert hit["quote"] == "findet die Stellen"
    fenced = "```json\n" + _answer("Das Programm findet", why="x" * 500) + "\n```"
    [hit] = verified(fenced, piece)
    assert hit["line"] == 1 and len(hit["why"]) == 300
    assert verified("kein json", piece) == []
    assert verified('["Das Programm findet"]', piece) == []  # not objects
    assert verified("{}", piece) == []


def test_as_text_writes_one_line_per_passage() -> None:
    found = [
        {"quote": "Erste\nZweite", "why": "Grund", "line": 3},
        {"quote": "Ohne Grund hier", "why": "", "line": 7},
    ]
    assert as_text(found) == "Zeile 3: «Erste / Zweite» – Grund\nZeile 7: «Ohne Grund hier»"  # noqa: RUF001
    assert as_text([]) == ""
