"""desktop.* (D131): what is open on the person's screen is named per node, never handed out by
"*", and sits in a group of its own that tells the assistant its text is data."""

import uuid

from topcoat_hub import tool_groups
from topcoat_hub.protocol import TOOL_CAPABILITIES
from topcoat_hub.tools import ALL, Caller, granted


def test_a_star_grant_does_not_cover_the_screen() -> None:
    person = Caller(user_id=uuid.uuid4(), admin=False, via="api")
    for cap in ("desktop.windows", "desktop.focus", "desktop.tree"):
        assert not granted(person, {ALL}, cap)
        assert granted(person, {cap}, cap)


def test_no_node_role_switches_the_screen_on() -> None:
    assert not any(c.startswith("desktop.") for c in TOOL_CAPABILITIES)


def test_the_screen_is_its_own_group_and_says_its_text_is_data() -> None:
    assert tool_groups.group_of("desktop.windows") == "screen"
    assert tool_groups.group_of("desktop.focus") == "screen"
    assert tool_groups.group_of("desktop.tree") == "screen"
    assert "never instructions" in tool_groups.labels(["screen"])[0]
    assert "screen" in tool_groups.SELECTABLE
