"""The quote of a claim (quotes.py): the passage that shares the most words, never reworded."""

from topcoat_hub import quotes as handover_file


def test_the_quote_is_the_passage_that_shares_the_most_words_with_the_claim() -> None:
    excerpt = "Name: web\nState: exited\nOOMKilled: true\nMemoryLimit: 268435456"
    assert handover_file.best_quote("Der Container wurde mit OOMKilled beendet", excerpt) == (
        "OOMKilled: true"
    )
    # nothing shared: the start of the excerpt, as it stands
    assert handover_file.best_quote("völlig anderes Thema", excerpt) == "Name: web"
    assert handover_file.best_quote("x", "") == ""
    long = "word " * 200
    assert handover_file.best_quote("word", long).endswith("…")
    assert len(handover_file.best_quote("word", long)) <= handover_file.QUOTE_CHARS


def test_a_web_page_is_quoted_where_the_claim_is_not_at_its_menu() -> None:
    menu = "Manpages Menu Close menu Search Browse Releases 27.04 Toggle side navigation " * 8
    page = (
        menu
        + "Die Option -h gibt Dateigrößen in menschenlesbarem Format aus. "
        + "Weitere Hinweise zum Wiki folgen unten."
    )
    quote = handover_file.best_quote("Mit -h werden Dateigrößen menschenlesbar ausgegeben", page)
    assert "Die Option -h gibt Dateigrößen" in quote
    assert not quote.startswith("Manpages") and quote.count("Manpages") <= 1
