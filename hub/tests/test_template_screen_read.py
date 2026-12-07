"""A template saved from a marked project carries the screen-read mark (D131, #472, option b):
the template keeps no pointer to its source, so it keeps a flag, and a project created from it
starts marked."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.test_screen_read_results import _call, _node_with_task, _project
from tests.test_screen_read_review_462 import _listed
from topcoat_hub import screen_reads
from topcoat_hub.models import DEV_ADMIN_ID


def _marked(client: TestClient, pid: uuid.UUID) -> bool:
    async def work(db: Any) -> bool:
        return await screen_reads.project_marked(db, DEV_ADMIN_ID, pid)

    return _call(client, work)


def test_a_project_made_from_a_template_of_a_marked_project_starts_marked(
    client: TestClient,
) -> None:
    from topcoat_hub.project_templates import TemplateStore

    templates = TemplateStore(client.app.state.sessionmaker)  # the person saves and creates
    marked = _project(client)
    _node_with_task(client, marked, "task_id", read=True)
    plain = _project(client)

    def save(pid: uuid.UUID) -> Any:
        name = f"T {uuid.uuid4().hex[:8]}"
        return client.portal.call(lambda: templates.save(DEV_ADMIN_ID, pid, name=name))

    def create(template_id: uuid.UUID) -> uuid.UUID:
        title = f"From {uuid.uuid4().hex[:6]}"
        return client.portal.call(
            lambda: templates.create_project(DEV_ADMIN_ID, template_id, title=title)
        )

    marked_template = save(marked)
    plain_template = save(plain)
    assert marked_template.screen_read and not plain_template.screen_read

    from_marked = create(marked_template.id)
    from_plain = create(plain_template.id)
    # every project.* read of it marks, and project.list too (it has the template's description)
    assert _marked(client, from_marked) and _listed(client, from_marked)
    assert not _marked(client, from_plain) and not _listed(client, from_plain)

    # the mark goes on: a template saved from it, and a copy of it
    again = save(from_marked)
    assert again.screen_read
    assert _marked(client, create(again.id))
    copy_title = f"Copy {uuid.uuid4().hex[:6]}"
    copy = client.portal.call(
        lambda: templates.duplicate(DEV_ADMIN_ID, from_marked, title=copy_title)
    )
    assert _marked(client, copy) and _listed(client, copy)


def test_a_marked_template_line_of_another_person_does_not_count(client: TestClient) -> None:
    from topcoat_hub.project_templates import TemplateStore

    templates = TemplateStore(client.app.state.sessionmaker)
    marked = _project(client)
    _node_with_task(client, marked, "task_id", read=True)
    name = f"T {uuid.uuid4().hex[:8]}"
    row = client.portal.call(lambda: templates.save(DEV_ADMIN_ID, marked, name=name))
    pid = client.portal.call(
        lambda: templates.create_project(DEV_ADMIN_ID, row.id, title="From the template")
    )

    async def other(db: Any) -> bool:
        return await screen_reads.from_marked_template(db, uuid.uuid4(), {pid})

    assert not _call(client, other)
