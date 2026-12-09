"""Ablagen and Akten (D138 step 1): the depth rule, the default Ablagen and links between Akten.

Needs the test database (see ``conftest.py``). What is tested: the store refuses an Akte in an Akte
on every path that sets a parent (create, move, an Ablage that holds Akten); older deeper trees are
left alone and flagged; the default Ablagen are set up once per person, in their language, skip a
name already taken and do not come back after a delete; links are the person's own, versioned and a
line in both Verläufe.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL
from tests.users import make_user
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.project_links import DEFAULT_ABLAGEN, default_names
from topcoat_hub.project_store import Invalid, NotFound, ProjectStore


@pytest.fixture
def store(client: TestClient) -> ProjectStore:
    return ProjectStore(client.app.state.sessionmaker)


async def kinds_of(store: ProjectStore, user_id: uuid.UUID, project_id: uuid.UUID) -> list[str]:
    return [e.kind for e in await store.timeline(user_id, project_id, limit=200)]


# --- the depth rule -----------------------------------------------------------------------------


async def test_an_akte_cannot_hold_an_akte(store: ProjectStore) -> None:
    ablage = await store.create_project(DEV_ADMIN_ID, title="Homelab A")
    akte = await store.create_project(DEV_ADMIN_ID, title="NAS", parent_id=ablage.id)
    assert akte.parent_id == ablage.id
    with pytest.raises(Invalid, match="Akte"):
        await store.create_project(DEV_ADMIN_ID, title="NAS disks", parent_id=akte.id)
    titles = {p.title for p in await store.list_projects(DEV_ADMIN_ID)}
    assert "NAS disks" not in titles


async def test_moving_below_an_akte_or_moving_a_full_ablage_is_refused(store: ProjectStore) -> None:
    ablage = await store.create_project(DEV_ADMIN_ID, title="Media A")
    akte = await store.create_project(DEV_ADMIN_ID, title="Jellyfin", parent_id=ablage.id)
    loose = await store.create_project(DEV_ADMIN_ID, title="Loose")
    with pytest.raises(Invalid, match="Akte"):
        await store.update_project(
            DEV_ADMIN_ID, loose.id, revision=loose.revision, parent_id=akte.id
        )
    other = await store.create_project(DEV_ADMIN_ID, title="PC A")
    with pytest.raises(Invalid, match="holds Akten"):
        await store.update_project(
            DEV_ADMIN_ID, ablage.id, revision=ablage.revision, parent_id=other.id
        )
    with pytest.raises(Invalid, match="itself"):
        await store.update_project(
            DEV_ADMIN_ID, loose.id, revision=loose.revision, parent_id=loose.id
        )
    # into an Ablage and back to the top are fine
    moved = await store.update_project(
        DEV_ADMIN_ID, loose.id, revision=loose.revision, parent_id=other.id
    )
    assert moved.parent_id == other.id
    back = await store.update_project(
        DEV_ADMIN_ID, loose.id, revision=moved.revision, parent_id=None
    )
    assert back.parent_id is None


async def test_an_older_deeper_tree_is_left_and_flagged(
    store: ProjectStore, client: TestClient
) -> None:
    top = await store.create_project(DEV_ADMIN_ID, title="Old top")
    mid = await store.create_project(DEV_ADMIN_ID, title="Old mid", parent_id=top.id)
    deep = await store.create_project(DEV_ADMIN_ID, title="Old deep")
    # a tree made before D138: written past the store, as the old rule allowed it
    engine = create_engine(TEST_DB_URL)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE projects SET parent_id = :p WHERE id = :id"),
            {"p": str(mid.id), "id": str(deep.id)},
        )
    engine.dispose()
    assert await store.deep_project_ids(DEV_ADMIN_ID) == {deep.id}
    listed = client.get("/api/project/projects", headers=AUTH).json()["projects"]
    flags = {p["title"]: p["too_deep"] for p in listed}
    assert flags["Old deep"] is True
    assert flags["Old mid"] is False and flags["Old top"] is False
    detail = client.get(f"/api/project/projects/{deep.id}", headers=AUTH).json()
    assert detail["project"]["too_deep"] is True
    # left where it is: nothing moved it
    assert (await store.get_project(DEV_ADMIN_ID, deep.id)).parent_id == mid.id


# --- default Ablagen ----------------------------------------------------------------------------


def test_default_names_follow_the_language() -> None:
    assert default_names("de") == DEFAULT_ABLAGEN["de"]
    assert default_names("de-AT") == DEFAULT_ABLAGEN["de"]
    assert default_names(None) == DEFAULT_ABLAGEN["en"]
    assert default_names("fr") == DEFAULT_ABLAGEN["en"]
    assert len(DEFAULT_ABLAGEN["en"]) == len(DEFAULT_ABLAGEN["de"])


async def test_default_ablagen_are_seeded_once_in_the_persons_language(
    store: ProjectStore,
) -> None:
    person, _ = make_user(TEST_DB_URL, "seed de")
    engine = create_engine(TEST_DB_URL)
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET language = 'de' WHERE id = :id"), {"id": str(person)})
    engine.dispose()
    # a name the person already uses (in another case) is skipped, not doubled
    await store.create_project(person, title="medien")
    made = await store.seed_ablagen(person)
    assert [p.title for p in made] == ["Homelab", "PC", "Recherche", "Entwicklung", "Allgemein"]
    for p in made:
        assert p.parent_id is None
        events = await store.timeline(person, p.id)
        assert [(e.kind, e.actor_kind) for e in events] == [("project.seeded", "system")]
    # once: a second call and a deleted default do not bring anything back
    assert await store.seed_ablagen(person) == []
    await store.trash_project(person, made[0].id)
    await store.purge_project(person, made[0].id, confirm_title=made[0].title)
    assert await store.seed_ablagen(person) == []
    titles = sorted(p.title for p in await store.list_projects(person))
    assert titles == ["Allgemein", "Entwicklung", "PC", "Recherche", "medien"]


async def test_seeding_twice_at_once_seeds_once(store: ProjectStore) -> None:
    import asyncio

    person, _ = make_user(TEST_DB_URL, "seed race")
    first, second = await asyncio.gather(store.seed_ablagen(person), store.seed_ablagen(person))
    assert sorted([len(first), len(second)]) == [0, len(DEFAULT_ABLAGEN["en"])]
    assert len(await store.list_projects(person)) == len(DEFAULT_ABLAGEN["en"])


def test_the_list_route_seeds_only_the_callers_ablagen(client: TestClient) -> None:
    _, who = make_user(TEST_DB_URL, "seed api")
    listed = client.get("/api/project/projects", headers=who).json()["projects"]
    assert sorted(p["title"] for p in listed) == sorted(DEFAULT_ABLAGEN["en"])
    again = client.get("/api/project/projects", headers=who).json()["projects"]
    assert len(again) == len(listed)
    _, other = make_user(TEST_DB_URL, "seed api 2")
    assert client.get("/api/project/projects", headers=other).status_code == 200
    assert len(client.get("/api/project/projects", headers=who).json()["projects"]) == len(listed)


# --- links --------------------------------------------------------------------------------------


async def test_a_link_is_a_line_in_both_verlaeufe_and_can_end(store: ProjectStore) -> None:
    ablage = await store.create_project(DEV_ADMIN_ID, title="Homelab L")
    first = await store.create_project(DEV_ADMIN_ID, title="Backup v1", parent_id=ablage.id)
    second = await store.create_project(DEV_ADMIN_ID, title="Backup v2", parent_id=ablage.id)
    link = await store.link_projects(DEV_ADMIN_ID, second.id, first.id, "builds_on")
    assert (await kinds_of(store, DEV_ADMIN_ID, first.id))[-1] == "project.linked"
    assert (await kinds_of(store, DEV_ADMIN_ID, second.id))[-1] == "project.linked"
    [(seen, far)] = await store.links_of(DEV_ADMIN_ID, first.id)
    assert seen.id == link.id and far.id == second.id
    with pytest.raises(Invalid, match="exists"):
        await store.link_projects(DEV_ADMIN_ID, second.id, first.id, "builds_on")
    with pytest.raises(Invalid, match="itself"):
        await store.link_projects(DEV_ADMIN_ID, first.id, first.id, "refers_to")
    with pytest.raises(Invalid, match="kind"):
        await store.link_projects(DEV_ADMIN_ID, first.id, second.id, "holds")
    ended = await store.end_project_link(DEV_ADMIN_ID, link.id)
    assert ended.valid_to is not None
    assert await store.links_of(DEV_ADMIN_ID, first.id) == []
    assert len(await store.links_of(DEV_ADMIN_ID, first.id, include_ended=True)) == 1
    assert (await kinds_of(store, DEV_ADMIN_ID, second.id))[-1] == "project.unlinked"
    with pytest.raises(NotFound):
        await store.end_project_link(DEV_ADMIN_ID, link.id)
    # the chain of both still verifies
    assert await store.verify_chain(DEV_ADMIN_ID, first.id) == []
    assert await store.verify_chain(DEV_ADMIN_ID, second.id) == []


async def test_links_are_scoped_by_person(store: ProjectStore) -> None:
    mine = await store.create_project(DEV_ADMIN_ID, title="Mine L")
    stranger, _ = make_user(TEST_DB_URL, "link stranger")
    theirs = await store.create_project(stranger, title="Theirs L")
    with pytest.raises(NotFound):
        await store.link_projects(DEV_ADMIN_ID, mine.id, theirs.id, "refers_to")
    with pytest.raises(NotFound):
        await store.link_projects(stranger, theirs.id, mine.id, "refers_to")
    other_mine = await store.create_project(DEV_ADMIN_ID, title="Mine L2")
    link = await store.link_projects(DEV_ADMIN_ID, mine.id, other_mine.id, "refers_to")
    with pytest.raises(NotFound):
        await store.end_project_link(stranger, link.id)
    with pytest.raises(NotFound):
        await store.links_of(stranger, mine.id)


def test_link_routes(client: TestClient) -> None:
    def make(title: str) -> str:
        r = client.post("/api/project/projects", json={"title": title}, headers=AUTH)
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    a, b = make("Route A"), make("Route B")
    added = client.post(
        f"/api/project/projects/{a}/links", json={"to_id": b, "kind": "refers_to"}, headers=AUTH
    )
    assert added.status_code == 201, added.text
    [link] = added.json()["links"]
    assert link["direction"] == "out" and link["other"]["id"] == b
    seen_from_b = client.get(f"/api/project/projects/{b}/links", headers=AUTH).json()["links"]
    assert seen_from_b[0]["direction"] == "in"
    bad = client.post(
        f"/api/project/projects/{a}/links", json={"to_id": b, "kind": "holds"}, headers=AUTH
    )
    assert bad.status_code == 422
    _, who = make_user(TEST_DB_URL, "link route stranger")
    assert client.get(f"/api/project/projects/{a}/links", headers=who).status_code == 404
    assert client.post(f"/api/project/links/{link['id']}/end", headers=who).status_code == 404
    ended = client.post(f"/api/project/links/{link['id']}/end", headers=AUTH)
    assert ended.status_code == 200
    assert client.get(f"/api/project/projects/{a}/links", headers=AUTH).json()["links"] == []
