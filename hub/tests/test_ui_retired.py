"""A built-in workspace that is no longer offered is removed on start (ui.seeds.RETIRED_BUILTINS).

The inbox is the Overview of Start now, so its stored template must not stay in the program list,
and a workspace of an admin that lists the old page gets the new one."""

from topcoat_hub.models import UiTemplate
from topcoat_hub.ui.seeds import RETIRED_BUILTINS, SYSTEM_ID, ensure_builtin


async def test_a_retired_builtin_template_is_removed_and_nothing_else_is(client) -> None:
    sm = client.app.state.sessionmaker
    assert "inbox" in RETIRED_BUILTINS
    async with sm() as db:
        db.add(
            UiTemplate(
                key="inbox",
                owner_id=SYSTEM_ID,
                builtin=True,
                title="Inbox",
                icon="@",
                position=5,
                modules=["page.inbox"],
                agent={},
                rev=1,
                open=None,
            )
        )
        db.add(
            UiTemplate(
                key="mine",
                owner_id=SYSTEM_ID,
                builtin=False,
                title="Mine",
                icon="",
                position=90,
                modules=["page.inbox", "page.chat", "page.home"],
                agent={},
                rev=1,
                open=["page.inbox"],
            )
        )
        await db.commit()
    await ensure_builtin(sm)
    async with sm() as db:
        assert await db.get(UiTemplate, "inbox") is None
        assert await db.get(UiTemplate, "chat") is not None
        mine = await db.get(UiTemplate, "mine")
        assert mine.modules == ["page.home", "page.chat"]
        assert mine.open == ["page.home"]
