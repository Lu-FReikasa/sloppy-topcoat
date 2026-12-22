"""The worker of the node's extra voices (node/internal/voice/extra/worker.py): what it does to the
text and the loudness, without the engines."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

WORKER = Path(__file__).resolve().parents[2] / "node/internal/voice/extra/worker.py"


@pytest.fixture(scope="module")
def worker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("voice_worker", WORKER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def loudness(*seconds: float) -> list[float]:
    """Speech and silence in turns, 50 values per second."""
    return [0.1 if i % 2 == 0 else 0.0 for i, s in enumerate(seconds) for _ in range(round(s * 50))]


def test_a_repeated_sentence_is_said_once(worker: ModuleType) -> None:
    text = "Soll ich den Reboot heute Nacht einplanen?"
    assert worker.one_saying(loudness(2.4, 1.8, 2.3, 1.4, 2.2), len(text)) == [(0, 120)]


def test_a_pause_after_the_first_word_loses_nothing(worker: ModuleType) -> None:
    text = "Hallo, wie geht es dir?"
    assert worker.one_saying(loudness(0.4, 2.0, 0.8, 1.5, 0.4, 2.0, 0.8), len(text)) == [
        (0, 20),
        (120, 160),
    ]


def test_pauses_of_a_sentence_and_silence_stay(worker: ModuleType) -> None:
    assert worker.one_saying(loudness(0.7, 0.8, 1.1), 32) == [(0, 130)]
    assert worker.one_saying(loudness(0.0, 1.0), 5) == []


def test_sentences_are_split_but_not_at_abbreviations(worker: ModuleType) -> None:
    assert worker.sentences("Das Backup ist da. Alles gut! 3 Dienste laufen.") == [
        "Das Backup ist da.",
        "Alles gut!",
        "3 Dienste laufen.",
    ]
    whole = "Am 18. Dezember kam z. B. Dr. Muster vorbei."
    assert worker.sentences(whole) == [whole]
    assert worker.sentences("Hr. Muster ist da.") == ["Hr. Muster ist da."]
    assert worker.sentences("Die Hauptstr. 5 ist es.") == ["Die Hauptstr. 5 ist es."]
