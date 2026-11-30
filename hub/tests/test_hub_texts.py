"""Texts the hub makes reach the GUI as codes it words in the person's language (audit G02)."""

import json
from pathlib import Path
from types import SimpleNamespace

from topcoat_hub import live_settings, model_resolver, research_chat

WEB_I18N = Path(__file__).resolve().parents[2] / "web" / "src" / "i18n"


def test_every_live_setting_has_its_text_in_both_catalogues() -> None:
    keys = {p.key for p in live_settings.PARAMS}
    for lang in ("en", "de"):
        texts = json.loads((WEB_I18N / f"{lang}.json").read_text("utf-8"))["params"]["text"]
        assert sorted(keys - set(texts)) == [], lang


def test_a_known_research_failure_has_a_code_and_others_stay_text() -> None:
    assert research_chat.failure_code(
        "agent failed: no valid action from the model 3 times in a row"
    ) == ("no_valid_action", {"n": "3"})
    assert research_chat.failure_code(
        "the model's answer was cut off at the output limit 2 times in a row (too long)"
    ) == ("cut_off", {"n": "2"})
    assert research_chat.failure_code("something else") is None
    assert research_chat.failure_code(None) is None


def test_the_progress_line_names_the_block_in_the_persons_language() -> None:
    steps = [{"event": "step", "state": "start", "path": "[0]", "b": "agent"}]
    run = SimpleNamespace(result=SimpleNamespace(steps=steps), program={"stack": [{}, {}]})
    assert research_chat.progress_line(run, "de").endswith("Jetzt: Recherche")
    assert research_chat.progress_line(run, "en").endswith("Now: research")


def test_a_resolver_reason_names_its_row_or_the_house_models() -> None:
    assert model_resolver._why("first_free", "the row chat of the table", node="node-a") == {
        "why": "first_free",
        "why_args": {"node": "node-a", "row": "chat"},
    }
    assert model_resolver._why("first_listed", model_resolver.HOUSE_WHERE) == {
        "why": "first_listed_house",
        "why_args": {},
    }
