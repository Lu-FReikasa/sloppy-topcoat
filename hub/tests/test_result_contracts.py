"""Every app's result, built the way deliver_result builds it, fits its registry entry.

Live 2026-12-10 (issue 2.30): a reading answer of Development was routed through the research
path; the payload had research's finding shape, which dev.result refuses, and no test touched
that way. This holds every app of RESULT_OF to its own entry, at the edges of the bounds too, so
a new app or a changed schema shows here before it reaches a run."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from topcoat_hub import message_check, message_result, messages
from topcoat_hub.message_service import RESULT_OF

ROWS = [
    SimpleNamespace(
        ref="E1",
        excerpt="hub/q.py: lines 1-3 of 3\ndef hand(task):\n    return worker(task)",
        source={"capability": "repo.read", "node": "dev-node", "input": {"path": "hub/q.py"}},
    ),
    SimpleNamespace(
        ref="E2",
        excerpt="The backup tool keeps seven daily copies and four weekly ones.",
        source={"url": "https://docs.example.org/backup", "at": "2026-12-10T10:00:00Z"},
    ),
]


def _payload(app: str, *, big: bool) -> dict:
    n = 120 if big else 2
    claims = [
        {"claim": "hand() gives the task to a worker", "evidence": ["E1"]},
        {"claim": "the tool keeps seven daily copies", "evidence": ["E2"]},
        *({"claim": f"unbacked {i} " + "x" * 900, "evidence": ["E9"]} for i in range(n)),
    ]
    payload, _ = message_result.result_payload(
        summary=("A long summary. " * 2000) if big else "Short.",
        claims=claims,
        evidence=ROWS,
        open_points=["an open point " + "y" * 600] * (n // 2),
        coverage={"covered": ["queue"], "missing": []},
        must_cover=["queue"],
        as_of="2026-12-10",
    )
    payload = message_check.clean(payload)
    return message_result.shaped_for(app, payload, ROWS)


@pytest.mark.parametrize("app", sorted(RESULT_OF))
@pytest.mark.parametrize("big", [False, True], ids=["plain", "at-the-bounds"])
def test_every_result_fits_its_registry_entry(app: str, big: bool) -> None:
    name = RESULT_OF[app]
    spec = messages.get(name)
    payload = _payload(app, big=big)
    for receiver in spec.receivers:
        messages.validate(name, app, receiver, payload)  # raises on a payload it refuses
    assert payload["findings"], "the backed claims must stay findings"
