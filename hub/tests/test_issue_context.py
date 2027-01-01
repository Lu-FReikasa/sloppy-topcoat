"""A filed issue says only what is attached to it (live 2027-01-01)."""

import json
from types import SimpleNamespace
from typing import Any

from topcoat_hub import chat_images, issue_writer, project_issues
from topcoat_hub.chat_engine import answer


def _answer(body: str) -> str:
    task = SimpleNamespace(number="1.2", title="T", body=body)
    return project_issues.filed_answer("de", task, "Topcoat", [], True)


def test_the_answer_names_the_hub_log_only_when_there_is_one() -> None:
    assert "Hub-Log" in _answer("Text\nHub-Log 12:00 warning")
    assert "Hub-Log" not in _answer("Text")
    assert "Bild" not in _answer("Text")
    assert "Bild hängt nicht am Issue" in _answer(f"Text\n\n{project_issues.NO_IMAGE}")


def test_the_words_for_an_image_do_not_become_part_of_the_issue() -> None:
    said = f"Knopf fehlt.\n{chat_images.HIDDEN_LINE}"
    assert chat_images.without_images(said) == ("Knopf fehlt.", True)
    assert chat_images.without_images("Knopf fehlt.") == ("Knopf fehlt.", False)


def test_what_was_handed_on_ends_its_own_lines() -> None:
    say = {"goal": "Ziel", "scope": "Umfang"}
    shown = answer._brief_lines(say, {"scope": "Deine Server"}) + " Ich sage dir Bescheid."
    assert "Deine Server\n\n" in shown


class _Gateway:
    def __init__(self, content: str) -> None:
        self.content = content

    async def call(self, *_a: Any, **_k: Any) -> Any:
        return {"choices": [{"message": {"content": self.content}}]}


async def test_the_model_words_the_issue_and_a_useless_answer_files_the_words_alone() -> None:
    good = json.dumps({"title": "Rauch steigt daneben.", "description": "Er beginnt zu früh."})
    written = await issue_writer.write(_Gateway(good), "m", "der Rauch …")
    assert written == issue_writer.Written("Rauch steigt daneben", "Er beginnt zu früh.")
    assert await issue_writer.write(_Gateway("keine Lust"), "m", "x") is None


def test_an_attached_image_is_named_in_the_answer() -> None:
    assert "Bild hängt am Issue" in _answer("![Bild](/api/reports/images/abc)")
