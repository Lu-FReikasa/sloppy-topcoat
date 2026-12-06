"""The typed services (services.py) name exactly what create_app builds (tech debt review 2, 06)."""

from fastapi.testclient import TestClient

from topcoat_hub.services import Services, services_of

# built only when their setting is on (main.py), so a running test hub may lack them
OPTIONAL = {"retention", "stuck", "handovers", "project_tick"}


def test_every_service_of_the_app_is_typed_and_every_typed_one_exists(client: TestClient) -> None:
    state = services_of(client.app)
    assert isinstance(state, Services)
    built = set(state._state)  # what the wire_* functions set
    typed = set(Services.__annotations__)
    assert built - typed == set(), "give these a type in services.py"
    assert typed - built - OPTIONAL == set(), "services.py names services the hub no longer builds"
