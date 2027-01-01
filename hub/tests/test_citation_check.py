"""The check without a model does not take out sentences their source carries."""

import pytest

from topcoat_hub import citation_check, report_doc


def test_two_words_with_a_slash_are_no_path() -> None:
    results = {"E1": "Manche Kreise und Städte bieten eine Online-Beantragung an."}
    said = "Einige Kreise/Städte bieten eine Online-Beantragung an [E1]."
    assert citation_check.unbacked(said, results) == []


@pytest.mark.parametrize(
    "source", ["bis zum 02. Dezember 2025", "bis 2. Dezember 2025", "2025-12-02", "2 December 2025"]
)
def test_a_date_is_found_however_the_source_writes_it(source: str) -> None:
    assert citation_check.unbacked("Stand ist der 02.12.2025 [E1].", {"E1": source}) == []


def test_another_date_is_not_found() -> None:
    said = "Stand ist der 02.12.2025 [E1]."
    assert citation_check.unbacked(said, {"E1": "bis zum 3. Dezember 2025"}) != []


def test_a_sentence_on_a_page_kept_only_in_part_stays() -> None:
    removed: list[str] = []
    said = "Die Gebühr beträgt 25,30 Euro [E1]."
    text, lost = report_doc._without_unbacked(said, {"E1": "Anfang der Seite\n[… cut]"}, removed)
    assert (text, lost, removed) == (said, False, [])
    assert report_doc._without_unbacked(said, {"E1": "Ganze Seite."}, removed)[1]
