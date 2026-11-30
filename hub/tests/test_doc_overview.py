"""The documentation pages (2026-11-13): a Zweck paragraph only from a file's first lines, and an
introduction written from the confirmed Zweck paragraphs."""

import json

from topcoat_hub import project_programs as programs
from topcoat_hub import project_revise


def src(ref: str, start: int) -> programs.Source:
    return programs.Source(ref, "tool", "code", {"input": {"path": "a.py", "start_line": start}})


def test_a_purpose_from_later_lines_becomes_the_flow() -> None:
    table = [
        {"Abschnitt": "Zweck", "Text": "a.py speichert Läufe.", "Beleg": "E1"},
        {"Abschnitt": "Zweck", "Text": "Die Funktion x startet.", "Beleg": "E2"},
        {"Abschnitt": "Zweck", "Text": "Beides.", "Beleg": "E1, E2"},
        {"Abschnitt": "Ablauf", "Text": "Dann y.", "Beleg": "E2"},
    ]
    out = programs.purpose_from_start(table, [src("E1", 1), src("E2", 151)])
    # an old German section name is read as its key; a moved paragraph gets the key
    assert [r["Abschnitt"] for r in out] == ["Zweck", "flow", "Zweck", "Ablauf"]


def test_the_introduction_carries_the_sources_of_what_it_used() -> None:
    rows = [
        {"Abschnitt": "Zweck", "Text": "a.py speichert.", "Beleg": "E1"},
        {"Abschnitt": "Zweck", "Text": "b.py liest.", "Beleg": "E4"},
    ]
    answer = json.dumps(
        {
            "Text": "Der Teil speichert und liest. `a.py` und `b.py` teilen sich das.",
            "Aus": [1, 2, 9],
        }
    )
    row = project_revise.parse_overview(answer, rows, programs.OVERVIEW)
    assert row is not None and row["Abschnitt"] == "overview" and row["Beleg"] == "E1, E4"
    assert (
        project_revise.parse_overview(json.dumps({"Text": "x", "Aus": []}), rows, "Überblick")
        is None
    )
    assert programs.section_name("überblick") == "overview"
    assert programs.DOC_ORDER[0] == "overview"


def test_notes_as_a_term_of_the_code_stay() -> None:
    table = [
        {
            "Abschnitt": "Begriffe",
            "Text": "`REVIEW_KINDS` definiert die Arten von Review-Notizen.",
            "Beleg": "E1",
        },
        {
            "Abschnitt": "Ablauf",
            "Text": "Das Gedächtnis speichert Notizen. Mehr ist nicht ersichtlich.",
            "Beleg": "E1",
        },
    ]
    kept, removed = programs.tidy_doc_rows(table)
    assert kept[0]["Text"].startswith("`REVIEW_KINDS`")
    assert kept[1]["Text"] == "Das Gedächtnis speichert Notizen."
    assert [r["Aussage"] for r in removed] == ["Mehr ist nicht ersichtlich."]


def test_a_value_the_cited_code_does_not_show_leaves_the_page() -> None:
    code = "MAX_ESTIMATE = 60 * 24 * 366 * 5\nMAX_PENDING = 10_000\nLIMIT = 0.5"
    text = (
        "`MAX_ESTIMATE` begrenzt auf 3.153.600 Minuten. `MAX_PENDING` erlaubt 10.000 "
        "Einträge. `LIMIT` steht auf 0,5. Die Funktion läuft 12 Mal."
    )
    table = [
        {"Abschnitt": "Einstellungen", "Beleg": "E1", "Text": text},
        {"Abschnitt": "Einstellungen", "Beleg": "E2", "Text": "`BIG` ist 3.153.600."},
    ]
    kept, removed = programs.check_values(table, {"E1": code, "E2": "BIG = 3153600"})
    assert [r["Aussage"] for r in removed] == ["`MAX_ESTIMATE` begrenzt auf 3.153.600 Minuten."]
    assert "3.153.600" in removed[0]["Grund"]
    assert "10.000" in kept[0]["Text"] and "0,5" in kept[0]["Text"] and "12 Mal" in kept[0]["Text"]
    assert kept[1]["Text"] == "`BIG` ist 3.153.600."


def test_a_page_shows_section_labels_in_order_for_new_keys_and_old_names() -> None:
    """X2 step 2: a row holds the section's key; the page shows the hub's label, and a page with
    rows written before (German names) and after (keys) groups them under one heading."""
    table = [
        {"Abschnitt": "flow", "Text": "Dann y.", "Beleg": "E1"},
        {"Abschnitt": "Zweck", "Text": "a.py speichert.", "Beleg": "E1"},
        {"Abschnitt": "purpose", "Text": "b.py liest.", "Beleg": "E1"},
        {"Abschnitt": "overview", "Text": "Der Teil speichert.", "Beleg": "E1"},
    ]
    page = programs.render_document("t", table, [src("E1", 1)], [], "b1", "heute")
    assert page.index("## Überblick") < page.index("## Zweck") < page.index("## Ablauf")
    assert page.count("## Zweck") == 1 and "## purpose" not in page and "## flow" not in page
    assert programs.section_label("interplay", "en") == "Interplay"


def test_a_paragraph_the_writer_marks_as_about_the_reading_goes_and_the_regex_is_only_the_net() -> (
    None
):
    """X2 step 2: the form doc_rows carries about_reading per paragraph; the hub drops a marked
    one and keeps an unmarked one whole (the German pattern does not touch it). A paragraph
    without the flag, from a server that refused the form, still goes through the pattern."""
    import json

    from jsonschema import Draft202012Validator

    from topcoat_hub import output_schemas
    from topcoat_hub.blocks import builtin

    table = [
        {"Abschnitt": "purpose", "Text": "Die Zeilen zeigen nicht alles.", "Beleg": "E1",
         "about_reading": True},
        {"Abschnitt": "flow", "Text": "`x` ist nicht dokumentiert. Dann y.", "Beleg": "E1",
         "about_reading": False},
        {"Abschnitt": "limits", "Text": "`MAX` ist 6. Die Werte sind nicht ersichtlich.",
         "Beleg": "E2"},
    ]  # fmt: skip
    kept, removed = programs.tidy_doc_rows(table)
    assert [r["Text"] for r in kept] == ["`x` ist nicht dokumentiert. Dann y.", "`MAX` ist 6."]
    assert all("about_reading" not in r for r in kept)
    assert [r["Aussage"] for r in removed] == [
        "Die Zeilen zeigen nicht alles.",
        "Die Werte sind nicht ersichtlich.",
    ]
    form = output_schemas.per_run("doc_rows", "Abschnitt | Text | Beleg")
    assert form is not None
    rows = Draft202012Validator(form)
    assert rows.is_valid([{**table[0]}, {**table[1]}])
    assert not rows.is_valid([table[2]])  # the flag is required
    assert '"schema": "doc_rows"' in json.dumps(builtin.DOC_SECTION)
    # the flag survives the way from the model's list to the tidy step; an empty marked
    # paragraph leaves no empty entry in what was taken out
    answer = json.dumps([table[0], table[1], {**table[0], "Text": " "}], ensure_ascii=False)
    rows, _ = programs.expand_rows([answer], [[]])
    kept, removed = programs.tidy_doc_rows([r for r in rows if r is not None])
    assert [r["Text"] for r in kept] == ["`x` ist nicht dokumentiert. Dann y."]
    assert [r["Aussage"] for r in removed] == ["Die Zeilen zeigen nicht alles."]
    # the flag works the same with the person's English column names
    english = [
        {"Section": "Purpose", "Text": "Nicht ersichtlich.", "Evidence": "E1",
         "about_reading": True},
        {"Section": "flow", "Text": "`x` ist nicht dokumentiert.", "Evidence": "E1",
         "about_reading": False},
    ]  # fmt: skip
    kept, removed = programs.tidy_doc_rows(english)
    assert kept == [{"Section": "flow", "Text": "`x` ist nicht dokumentiert.", "Evidence": "E1"}]
    assert [r["Aussage"] for r in removed] == ["Nicht ersichtlich."]


def test_a_form_with_english_column_names_is_read_by_role() -> None:
    """A doc task whose form is "Section | Text | Evidence" (the person's words) goes through the
    same steps as "Abschnitt | Text | Beleg": no step reads a column by its German name."""
    table = [
        {"Section": "Purpose", "Text": "a.py speichert.", "Evidence": "E1"},
        {"Section": "purpose", "Text": "Später `run` tut x.", "Evidence": "E2"},
        {"Section": "Section: flow", "Text": "`go` läuft. `gibtsnicht` auch.", "Evidence": "E1"},
    ]
    kept, removed = programs.tidy_doc_rows(table)
    assert [r["Section"] for r in kept] == ["purpose", "purpose", "flow"]
    kept = programs.purpose_from_start(kept, [src("E1", 1), src("E2", 151)])
    assert [r["Section"] for r in kept] == ["purpose", "flow", "flow"]
    assert all(set(r) == {"Section", "Text", "Evidence"} for r in kept)
    kept, removed = programs.check_names(kept, {"E1": "def go(): pass", "E2": "def run(): ..."})
    assert kept[2]["Text"] == "`go` läuft." and "gibtsnicht" in removed[0]["Grund"]
    page = programs.render_document("t", kept, [src("E1", 1), src("E2", 151)], [], "b1", "heute")
    assert page.index("## Zweck") < page.index("## Ablauf")
    assert "a.py speichert. [E1]" in page and "`go` läuft. [E1]" in page
    flows = [r for r in kept if programs.section_of(r) == programs.FLOW]
    answer = json.dumps(
        {"paragraphs": [{"Text": "Später `run` tut x, und `go` läuft.", "Aus": [1, 2]}]}
    )
    ((row, idx),) = project_revise.parse_edit(answer, flows, programs.FLOW) or []
    assert idx == [0, 1]
    assert row == {
        "Section": "flow",
        "Text": "Später `run` tut x, und `go` läuft.",
        "Evidence": "E2, E1",
    }
    intro = project_revise.parse_overview(
        json.dumps({"Text": "Der Teil speichert.", "Aus": [1]}), kept[:1], programs.OVERVIEW
    )
    assert intro == {"Section": "overview", "Text": "Der Teil speichert.", "Evidence": "E1"}
