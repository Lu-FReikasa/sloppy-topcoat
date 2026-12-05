"""One report on the pooled evidence of several tasks of one run (#354 step 2, D136)."""

import uuid
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import TEST_DB_URL
from tests.users import make_user
from topcoat_hub.models import DEV_ADMIN_ID, AgentEvidence, AgentTask
from topcoat_hub.report_doc import ReportInput, build_document
from topcoat_hub.report_pool import Part, PartTask, pool_parts, pooled_text, sections_of
from topcoat_hub.report_store import ReportStore

PAGE_A = "https://docs.example.org/a"
PAGE_B = "https://docs.example.org/b"


def row(ref: str, url: str = "", excerpt: str = "", query: str = "", node: str = "") -> Any:
    if url:
        source = {"capability": "web.fetch", "node": node or "tools-a", "url": url}
    elif query:
        source = {"capability": "web.search", "node": "tools-a", "input": {"query": query}}
    else:
        source = {"capability": "research.report.section", "node": "messages"}
    return SimpleNamespace(ref=ref, tag="live", source=source, excerpt=excerpt)


def two_parts() -> list[Part]:
    first = PartTask(
        "t1",
        [
            row("E1", query="what is x"),
            row("E2", PAGE_A, "X was released in 2019 by the X project."),
            row("E3"),  # the report tool's own answer: no evidence
        ],
        findings=[{"claim": "X was released in 2019", "evidence": ["E2"], "tag": "fact"}],
        steps=4,
        tool_calls=2,
    )
    second = PartTask(
        "t2",
        [
            row("E1", PAGE_B, "Y replaced X in most setups."),
            # the same page as part 1's E2 (another fragment), read with another passage
            row("E2", PAGE_A + "#history", "The X project moved to version 2 in 2021."),
        ],
        findings=[
            {"claim": "X moved to version 2 in 2021", "evidence": ["E2"], "tag": "fact"},
            {"claim": "Y replaced X", "evidence": ["E1"], "tag": "fact"},
        ],
        steps=3,
        tool_calls=2,
        stop_reason="no_progress",
    )
    return [
        Part("X came out in 2019 [E2].\n\nFindings:\n- [fact] X was released (E2)", [first]),
        Part("Y replaced X (E1); version 2 came in 2021 [E2, E1].", [second]),
        Part("", []),  # a part that failed: no text, no task
    ]


def test_the_parts_share_one_numbered_source_list_without_doubles() -> None:
    pool = pool_parts(two_parts())
    assert [r.ref for r in pool.rows] == ["S1", "S2", "S3"]
    assert [r.source.get("url") for r in pool.rows] == [None, PAGE_A, PAGE_B]
    # the page both parts read is one source with both passages, and counted as a repeat
    assert "2019" in pool.rows[1].excerpt and "2021" in pool.rows[1].excerpt
    assert pool.duplicate_reads == 1
    # E2 of part 1 and E2 of part 2 are the same page; E1 of part 2 is another one
    assert [c["evidence"] for c in pool.claims] == [["S2"], ["S2"], ["S3"]]
    assert [c["part"] for c in pool.claims] == [1, 2, 2]
    assert pool.texts[0].startswith("X came out in 2019 [S2].")
    assert pool.texts[1] == "Y replaced X [S3]; version 2 came in 2021 [S2, S3]."
    assert pool.parts_failed == [3] and pool.parts_stopped == [(2, "no_progress")]
    assert (pool.steps, pool.tool_calls, pool.task_ids) == (7, 4, ["t1", "t2"])


def test_a_mark_that_means_different_sources_in_one_round_stays_unmapped() -> None:
    a = PartTask("a", [row("E1", PAGE_A, "a")])
    b = PartTask("b", [row("E1", PAGE_B, "b")])
    pool = pool_parts([Part("both said [E1]", [a, b])])
    assert pool.texts == ["both said [E1]"]  # never guessed: the report names it as not found


def test_the_writers_see_each_part_and_the_cited_sources() -> None:
    text = pooled_text(pool_parts(two_parts()), "en")
    assert "Part 1:" in text and "Part 2:" in text and "Part 3: no result" in text
    assert f"S2: {PAGE_A} | X was released in 2019" in text
    assert f"S3: {PAGE_B}" in text
    assert "S1:" not in text  # the search nobody cited is not listed for the writers
    assert "E1" not in text and "E2" not in text


def test_a_draft_becomes_foreword_and_chapters() -> None:
    draft = "# Title\n\nIntro text [S1].\n\n## 1. History\n\nOld [S2].\n\n## Vorwort\n\nMore.\n"
    assert sections_of(draft, "Q") == [
        ("Foreword", "Intro text [S1].\n\nMore."),
        ("1. History", "Old [S2]."),
    ]
    assert sections_of("Just one answer [S1].", "Q") == [("Q", "Just one answer [S1].")]
    assert sections_of("```\n## not a chapter\n```", "Q") == [("Q", "```\n## not a chapter\n```")]


def test_the_report_cites_pooled_sources_and_counts_the_backed_share() -> None:
    pool = pool_parts(two_parts())
    data = ReportInput(
        title="What is X",
        question="What is X?",
        language="en",
        depth="thorough",
        summary="",
        sections=sections_of("Intro.\n\n## History\n\nX began in 2019 [S2], Y came [S3].", "Q"),
        claims=[{"claim": c["claim"], "evidence": c["evidence"]} for c in pool.claims],
        evidence=pool.rows,
        extra_limits=pool.limits("en"),
    )
    body, meta = build_document(data)
    assert "X began in 2019 [1], Y came [2]." in body
    assert f"[1] {PAGE_A}" in body and f"[2] {PAGE_B}" in body
    assert meta["claims_backed"] == 3 and meta["claims_total"] == 3  # quotes of both parts hold
    assert "Part 3 of the research gave no result" in body
    assert "Part 2 of the research ended early (no_progress)" in body


# --- the hub's port: only the person's own tasks, one report -----------------------------------


async def _task(
    db: Any, user: uuid.UUID, rows: list[tuple[str, str, str]], claim: str
) -> uuid.UUID:
    task_id = uuid.uuid4()
    db.add(
        AgentTask(
            id=task_id,
            user_id=user,
            prompt="depth: default\nreport: none\nq",
            title="part",
            status="done",
            application="research",
            origin="block",
            diagnosis={"findings": [{"claim": claim, "evidence": [rows[0][0]], "tag": "fact"}]},
        )
    )
    await db.flush()  # the task before its evidence (foreign key)
    for ref, url, excerpt in rows:
        db.add(
            AgentEvidence(
                task_id=task_id,
                user_id=user,
                ref=ref,
                tag="live",
                source={"capability": "web.fetch", "node": "tools-a", "url": url},
                excerpt=excerpt,
            )
        )
    return task_id


def test_the_port_pools_only_the_persons_tasks_and_files_one_report(client: TestClient) -> None:
    from topcoat_hub.blocks.service import HubBlockPorts

    other, _ = make_user(TEST_DB_URL, f"other-{uuid.uuid4().hex[:6]}")
    sm = client.app.state.sessionmaker

    async def seed() -> list[uuid.UUID]:
        async with sm() as db:
            mine1 = await _task(db, DEV_ADMIN_ID, [("E1", PAGE_A, "A says 1.")], "A says 1")
            mine2 = await _task(db, DEV_ADMIN_ID, [("E1", PAGE_B, "B says 2.")], "B says 2")
            theirs = await _task(db, other, [("E1", "https://private.example.org/", "secret")], "s")
            await db.commit()
            return [mine1, mine2, theirs]

    mine1, mine2, theirs = client.portal.call(seed)
    user = SimpleNamespace(uuid=DEV_ADMIN_ID)
    ports = HubBlockPorts(None, None, sm, None, user)  # type: ignore[arg-type]

    async def go() -> tuple[str, Any, str | None]:
        text, pooled = await ports.pool_sources(
            ["one (E1)", "two (E1)", "three (E1)"],
            [[str(mine1)], [str(mine2)], [str(theirs)]],
        )
        rid = await ports.file_report(
            "What do A and B say?",
            "Intro.\n\n## Findings\n\nA says 1 [S1]. B says 2 [S2].",
            sources=pooled,
            author="m-writer@node-amd",
        )
        return text, pooled, rid

    text, pooled, rid = client.portal.call(go)
    assert "one [S1]" in text and "two [S2]" in text
    assert "private.example.org" not in text and "secret" not in text  # not the person's task
    assert pooled.task_ids == [str(mine1), str(mine2)]
    assert rid is not None

    async def look(store: ReportStore) -> Any:
        report = await store.get(uuid.UUID(rid))
        return report, await store.version(report.id, 1)

    async def read() -> Any:
        async with sm() as db:
            return await look(ReportStore(db, DEV_ADMIN_ID))

    report, version = client.portal.call(read)
    assert report.title == "What do A and B say"
    assert "A says 1 [1]. B says 2 [2]." in version.body
    assert f"[1] {PAGE_A}" in version.body and f"[2] {PAGE_B}" in version.body
    assert version.meta["claims_backed"] == 2 and version.meta["author_model"] == "m-writer"
    assert version.meta["pool"]["parts"] == 3 and version.meta["pool"]["parts_failed"] == []
    assert version.meta["pool"]["tasks"] == [str(mine1), str(mine2)]
