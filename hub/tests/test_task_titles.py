"""Titles of results name what was asked, never the hub's own prompt (task_titles.py)."""

import uuid

import pytest

from topcoat_hub import task_titles
from topcoat_hub.agent_store import title_of
from topcoat_hub.report_service import title_of as report_title_of
from topcoat_hub.research_chat import SUMMARY_NOTE

REQUEST = (
    "[request from assistant in the project Topcoat [web] 1.2]\nreply_to: n1\nchain: c1\n"
    "depth: thorough\n\nHow does paging work?\n\n**Questions**\n- why"
)
NOTE_DE = SUMMARY_NOTE["de"].format(title="Backups im Heimnetz", body="Text")
NOTE_EN = SUMMARY_NOTE["en"].format(title='The "best" backup', body="Text")


@pytest.mark.parametrize(
    ("prompt", "title"),
    [
        (REQUEST, "How does paging work?"),
        (
            "[order from project in the project Shop]\nreply_to: n\nchain: c\n\n"
            "fix on app, branch topcoat/x\n\nThe list loads twice\n\n**Acceptance**\n- once",
            "The list loads twice",
        ),
        (f"Ziel: {NOTE_DE}\nFrage: {NOTE_DE}\nZeitraum: 24h", "Backups im Heimnetz"),
        (f"Goal: {NOTE_EN}", 'The "best" backup'),
        # a request whose topic is itself a note of the hub
        (
            f"[request from assistant in the project A]\nreply_to: n\n\n{NOTE_DE}",
            "Backups im Heimnetz",
        ),
        ("Ziel: Speicher auf node-amd prüfen\nFrage: Wie voll?", "Speicher auf node-amd prüfen"),
        ("[project task: Seite [neu]]\nWork through the checklist", "Seite [neu]"),
        (f"[project {uuid.UUID(int=1)}: Haushalt]\nDigest\n\nPlan it", "Haushalt"),
        ("[request from assistant in the project Shop]\nreply_to: n", "Shop"),
        ("[planner run for the project Shop]\nPlan the frame\nReason: accepted", "Shop"),
        # what a person wrote stays, also with a bracket in front
        ("[Bug] The list loads twice", "[Bug] The list loads twice"),
        ("Check the disks", "Check the disks"),
    ],
)
def test_a_task_is_named_after_what_was_asked(prompt: str, title: str) -> None:
    assert title_of(prompt) == title


def test_a_report_is_named_after_the_question_not_the_note() -> None:
    assert report_title_of(f"Ziel: {NOTE_DE}", "x") == "Backups im Heimnetz"


def test_a_stored_title_is_made_again_from_the_prompt_only_when_it_is_the_hubs() -> None:
    cut = "[request from assistant in the project Topcoat [web] 1.2]"
    assert task_titles.shown(cut, REQUEST) == "How does paging work?"
    assert task_titles.shown(cut) == "Topcoat [web] 1.2"  # the task is gone: the project's name
    assert task_titles.shown("Ziel: [Message from the hub, not from the…", f"Ziel: {NOTE_EN}") == (
        'The "best" backup'
    )
    assert task_titles.shown("[Bug] The list", REQUEST) == "[Bug] The list"
