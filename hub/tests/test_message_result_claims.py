"""Development's reading answers are checked against their evidence like research (2.30)."""

from types import SimpleNamespace

from topcoat_hub.message_result import claims_from_findings, dev_findings, findings_of


def test_claims_from_findings_extracts_marks():
    findings = [
        {"claim": "transfer.go:207 uses ErrModelNotFound (E11, E13)"},
    ]
    claims = claims_from_findings(findings)
    assert len(claims) == 1
    assert claims[0]["evidence"] == ["E11", "E13"]
    assert "E11" not in claims[0]["claim"]
    assert "E13" not in claims[0]["claim"]
    assert "transfer.go:207" in claims[0]["claim"]


def test_findings_of_produces_quote():
    evidence = [
        SimpleNamespace(
            ref="E17",
            excerpt="node/internal/agent/transfer.go:207:\tcase "
            "errors.Is(err, runner.ErrUnknownModel), "
            "errors.Is(err, runner.ErrSplitModel):",
            source={},
        )
    ]
    claims = [{"claim": "transfer.go uses ErrUnknownModel", "evidence": ["E17"]}]
    findings, open_points = findings_of(claims, evidence)
    assert len(findings) == 1
    assert findings[0]["quote"] != ""
    assert "ErrUnknownModel" in findings[0]["quote"]
    assert open_points == []


def test_claim_with_unknown_mark_lands_in_open_points():
    evidence = []
    claims = [{"claim": "something is wrong", "evidence": ["E99"]}]
    findings, open_points = findings_of(claims, evidence)
    assert findings == []
    assert len(open_points) == 1
    assert open_points == ["Not backed by evidence: something is wrong"]


def test_a_dev_finding_keeps_only_what_dev_result_allows_and_names_the_file_read() -> None:
    rows = [
        SimpleNamespace(
            ref="E3",
            excerpt="hub/x.py: lines 1-2 of 2\nA = 1\nB = 2",
            source={"capability": "repo.read", "node": "dev-node", "input": {"path": "hub/x.py"}},
        )
    ]
    found, _ = findings_of([{"claim": "B is 2", "evidence": ["E3"]}], rows)
    [item] = dev_findings(found, rows)
    assert set(item) == {"claim", "quote", "path"}
    assert item["path"] == "hub/x.py" and item["quote"] in rows[0].excerpt
