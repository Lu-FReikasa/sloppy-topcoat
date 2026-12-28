"""A step outside hub/ is not given the hub's conventions and code rules."""

from topcoat_hub import interfaces

ROOT = (
    "# Guide\n\n## Conventions (hub)\n- a module logs with `log`\n\n"
    "## Code rules (checked: `hub/src/topcoat_hub/code_rules.py`)\n- 60 lines\n\n"
    "## Don'ts\n- no real host names\n"
)


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: ROOT if p == "AGENTS.md" else None for p in paths}


async def test_a_web_step_gets_no_hub_rules() -> None:
    rules = await interfaces.house_rules("web/src/talk/idleScenes.ts", read)
    assert "no real host names" in rules
    assert "60 lines" not in rules and "logs with" not in rules


async def test_a_hub_step_keeps_them() -> None:
    rules = await interfaces.house_rules("hub/src/topcoat_hub/x.py", read)
    assert "60 lines" in rules and "logs with" in rules
