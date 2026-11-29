"""The places of a person's block programs follow the live setting (2026-11-29: two lanes of a
measuring run, each with three questions at once, were refused at the fixed three)."""

import uuid
from types import SimpleNamespace

from topcoat_hub.blocks.service import MAX_ACTIVE_PER_USER, BlockService

USER = uuid.uuid4()


def service(places: int | None) -> BlockService:
    settings = (
        SimpleNamespace()
        if places is None
        else SimpleNamespace(programs_max_active_per_user=places)
    )
    svc = BlockService(gateway=None, agents=None, sessionmaker=None, settings=settings)  # type: ignore[arg-type]
    for _ in range(4):  # four runs of this person going
        svc._runs[uuid.uuid4()] = SimpleNamespace(user_id=USER, finished=False)  # type: ignore[assignment]
    return svc


def test_the_places_follow_the_setting_and_default_to_three() -> None:
    assert MAX_ACTIVE_PER_USER == 3
    assert not service(None).has_room(USER)
    assert not service(4).has_room(USER)
    assert service(8).has_room(USER)
    assert service(8).has_room(uuid.uuid4())  # another person's runs do not count
