"""The applications a task can run in come from ``proto/ui/applications.json`` (#614): every list
of them in the hub is that one, and a copy that drifts fails here."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from topcoat_hub import (
    app_catalogue,
    applications,
    project_plan,
    project_runs,
    project_scope,
    task_run,
    wiki_tools,
)


def test_the_task_targets_are_the_flagged_applications_of_the_file() -> None:
    assert applications.task_targets() == ("research", "dev", "admin", "project")
    assert applications.admin_only() == ("admin",)
    every = tuple(a.key for a in applications.load())
    assert "chat" in every and "chat" not in applications.task_targets()


def test_every_list_of_task_targets_is_the_one_from_the_file() -> None:
    targets = applications.task_targets()
    assert targets == project_runs.APPLICATIONS
    assert targets == task_run.APPLICATIONS
    assert targets == project_plan.APPLICATIONS
    assert applications.admin_only() == project_runs.ADMIN_ONLY
    assert tuple(key for key, _ in app_catalogue.TARGETS) == targets
    # what a project may grant stays per target here, but for exactly the task targets
    assert set(project_scope.TARGETS) == set(targets)
    assert project_plan.TASK_SCHEMA["properties"]["application"]["enum"] == list(targets)


def test_the_catalogue_calls_a_target_by_its_german_name_from_the_file() -> None:
    assert dict(app_catalogue.TARGETS) == {
        key: applications.get(key).name("de")  # type: ignore[union-attr]
        for key in applications.task_targets()
    }


@pytest.mark.chat_wiki  # the test hub takes the wiki off Chat for every other test
def test_the_wiki_belongs_to_every_application() -> None:
    assert all(wiki_tools.reads(a.key) for a in applications.load())
    assert not wiki_tools.reads(None)


@pytest.fixture
def other_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    ui = tmp_path / "ui"
    ui.mkdir()
    monkeypatch.setenv("TOPCOAT_PROTO_ROOT", str(tmp_path))
    applications.load.cache_clear()
    yield ui / "applications.json"
    applications.load.cache_clear()


def test_a_new_application_is_a_task_target_only_when_the_file_says_so(other_file: Path) -> None:
    def app(key: str, **flags: bool) -> dict[str, object]:
        return {"key": key, "accent": "#000000", "hue": 0, "name": {"en": key}, **flags}

    other_file.write_text(
        json.dumps(
            {
                "applications": [
                    app("chat"),
                    app("music", task_target=True),
                    app("admin", task_target=True, admin_only=True),
                ]
            }
        ),
        encoding="utf-8",
    )
    assert applications.task_targets() == ("music", "admin")
    assert applications.admin_only() == ("admin",)
