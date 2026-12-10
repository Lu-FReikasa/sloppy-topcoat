"""The answer of a research run is put in shape before the schema check
(live refusals 2026-11-04..06)."""

import jsonschema

from topcoat_hub.message_tools import normalise_dev_send, normalise_send, schema_for


def _valid(doc: dict) -> None:
    jsonschema.validate(doc, schema_for("research"))


def test_coverage_true_text_and_list_become_objects() -> None:
    doc = normalise_send(
        {
            "kind": "result",
            "summary": "s",
            "coverage": {"a": True, "b": "only partly", "c": ["x", "y"], "d": {"tag": "live"}},
        }
    )
    assert doc["coverage"] == {
        "a": {},
        "b": {"note": "only partly"},
        "c": {"note": "x; y"},
        "d": {"note": "tag: live"},
    }
    _valid(doc)


def test_coverage_as_a_list_of_points() -> None:
    doc = normalise_send({"kind": "result", "summary": "s", "coverage": ["Optionen", "Filter"]})
    assert doc["coverage"] == {"Optionen": {}, "Filter": {}}
    _valid(doc)


def test_claims_with_extra_keys_or_as_strings() -> None:
    doc = normalise_send(
        {
            "kind": "result",
            "summary": "s",
            "claims": [
                {"claim": "A", "evidence": ["E1"], "tag": "live"},
                "B",
                {"claim": "C", "evidence": "E2, E3"},
            ],
            "open_points": "one point",
        }
    )
    assert doc["claims"] == [
        {"claim": "A", "evidence": ["E1"]},
        {"claim": "B", "evidence": []},
        {"claim": "C", "evidence": ["E2", "E3"]},
    ]
    assert doc["open_points"] == ["one point"]
    _valid(doc)


def test_a_claim_under_another_name_is_taken() -> None:
    # gpt-oss wrote {"text": ..., "evidence": [...]} (live 2026-12-05: eight refusals in a row)
    doc = normalise_send(
        {
            "kind": "result",
            "summary": "s",
            "claims": [
                {"text": "A", "evidence": ["E1"]},
                {"statement": "B", "evidence": "E2"},
                {"claim": "C", "text": "not this", "evidence": []},
            ],
        }
    )
    assert doc["claims"] == [
        {"claim": "A", "evidence": ["E1"]},
        {"claim": "B", "evidence": ["E2"]},
        {"claim": "C", "evidence": []},
    ]
    _valid(doc)


def test_unreadable_values_stay_and_are_refused() -> None:
    doc = normalise_send({"kind": "result", "summary": "s", "claims": [42]})
    assert doc["claims"] == [42]


def test_claims_under_other_keys_are_read() -> None:
    doc = normalise_send(
        {
            "kind": "result",
            "summary": "s",
            "claims": [
                {"statement": "A", "refs": ["E1"]},
                {"text": "B", "evidence": "E2"},
                {"E3": "C"},
                {"finding": "D", "tag": "live", "sources": "E4, E5"},
            ],
        }
    )
    assert doc["claims"] == [
        {"claim": "A", "evidence": ["E1"]},
        {"claim": "B", "evidence": ["E2"]},
        {"claim": "C", "evidence": ["E3"]},
        {"claim": "D", "evidence": ["E4", "E5"]},
    ]
    jsonschema.validate(doc, schema_for("admin"))


def test_findings_of_a_finish_are_the_claims() -> None:
    doc = normalise_send(
        {
            "kind": "result",
            "summary": "s",
            "findings": [{"claim": "A", "tag": "live", "evidence": ["E1"], "quote": "x"}],
        }
    )
    assert "findings" not in doc and doc["claims"] == [{"claim": "A", "evidence": ["E1"]}]
    jsonschema.validate(doc, schema_for("admin"))


def test_a_claim_without_text_is_refused_with_where_and_the_shape() -> None:
    from topcoat_hub.message_tools import _refusal

    doc = normalise_send({"kind": "result", "summary": "s", "claims": [{"evidence": ["E1"]}]})
    try:
        jsonschema.validate(doc, schema_for("admin"))
    except jsonschema.ValidationError as exc:
        text = _refusal(exc)
    else:
        raise AssertionError("a claim without text was accepted")
    assert text.startswith("claims/0: 'claim' is a required property")
    assert '{"claim": "<one statement>", "evidence": ["E1"]}' in text


def test_marks_under_other_keys_keep_only_the_marks() -> None:
    doc = normalise_send(
        {
            "kind": "result",
            "summary": "s",
            "claims": [
                {"statement": "A", "sources": ["[E1]", "E2 docker.ps", "E1"]},
                {"text": "B", "refs": ["https://example.lan/x"]},
                {"fact": "C", "ref": 3},
            ],
        }
    )
    assert doc["claims"] == [
        {"claim": "A", "evidence": ["E1", "E2"]},
        {"claim": "B", "evidence": []},
        {"claim": "C", "evidence": []},
    ]
    jsonschema.validate(doc, schema_for("admin"))


def test_dev_findings_written_like_a_diagnosis_pass_the_schema() -> None:
    """Live 2026-12-10 (Qwen4, the split-model copy): a dev result's findings carried the
    diagnosis keys tag and evidence; the run spent its last tool calls guessing key names."""
    doc = normalise_dev_send(
        {
            "kind": "result",
            "summary": "s",
            "findings": [
                {
                    "claim": "ModelFile refuses split models",
                    "evidence": ["E5", "E6"],
                    "tag": "live",
                },
                {"claim": "The hub tracks one size", "tag": "assumption", "evidence": []},
                {"statement": "Tests exist", "refs": "E13", "path": "node/x_test.go"},
                "A plain finding",
            ],
        }
    )
    assert doc["findings"] == [
        {"claim": "ModelFile refuses split models (E5, E6)"},
        {"claim": "Assumption: The hub tracks one size"},
        {"claim": "Tests exist (E13)", "path": "node/x_test.go"},
        {"claim": "A plain finding"},
    ]
    jsonschema.validate(doc, schema_for("dev"))
