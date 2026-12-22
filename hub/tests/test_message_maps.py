"""RESULT_OF and FAILURE_OF are built from the registry, not hand-maintained."""

from topcoat_hub import messages, secretary
from topcoat_hub.message_service import FAILURE_OF, RESULT_OF


def test_every_secretary_target_has_result_and_failure_in_the_maps() -> None:
    for app in secretary.targets():
        assert app in RESULT_OF, f"{app} missing from RESULT_OF"
        assert app in FAILURE_OF, f"{app} missing from FAILURE_OF"
        result_name = RESULT_OF[app]
        failure_name = FAILURE_OF[app]
        messages.get(result_name)
        messages.get(failure_name)


def test_sheets_result_is_in_the_registry_driven_map() -> None:
    assert RESULT_OF["sheets"] == "sheets.result"
