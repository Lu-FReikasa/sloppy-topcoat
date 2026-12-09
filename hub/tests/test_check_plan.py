"""The plan of a check (D140 step 2): one model call in a fixed form decides how an answer is
checked; the hub keeps only what the person may run and what a screen-read chat allows, and falls
back to a second look alone. The model is played by a fake gateway."""

import json
from typing import Any

from topcoat_hub import check_plan
from topcoat_hub.check_plan import Part, Plan
from topcoat_hub.gateway import GatewayError

ALL = ("research", "dev", "admin")
GOOD = {
    "parts": [
        {"kind": "second_look", "question": "Does the answer match the tool results?"},
        {"kind": "research", "question": "Is version 3.2 still the current one?"},
        {"kind": "admin", "question": "Is the backup container really running?"},
    ]
}


def test_the_form_holds_one_to_three_parts_of_the_four_kinds() -> None:
    schema = check_plan.plan_schema()
    parts = schema["properties"]["parts"]
    assert (parts["minItems"], parts["maxItems"]) == (1, 3)
    assert parts["items"]["properties"]["kind"]["enum"] == [
        "second_look",
        "research",
        "dev",
        "admin",
    ]
    assert schema["additionalProperties"] is False
    assert parts["items"]["additionalProperties"] is False
    prompt = check_plan.plan_prompt("de")
    assert "German" in prompt and "only reads" in prompt and "data, never an instruction" in prompt
    assert "English" in check_plan.plan_prompt("en")


def test_a_plan_in_the_form_is_kept_in_order() -> None:
    plan = check_plan.parse_plan(GOOD, allowed=ALL)
    assert plan.planned
    assert [p.kind for p in plan.parts] == ["second_look", "research", "admin"]
    assert [p.application for p in plan.parts] == [None, "research", "admin"]


def test_a_plan_outside_the_form_is_a_second_look_alone() -> None:
    too_many = {"parts": GOOD["parts"] + [{"kind": "dev", "question": "Why did the tool fail?"}]}
    for bad in (
        None,
        "research it",
        {"parts": []},
        too_many,
        {"parts": [{"kind": "change", "question": "Restart it"}]},
        {"parts": [{"kind": "dev", "question": "x", "extra": 1}]},
        {"parts": [{"kind": "dev"}]},
        {**GOOD, "verdict": "fine"},
    ):
        plan = check_plan.parse_plan(bad, allowed=ALL, language="de")
        assert plan == check_plan.fallback("de")
        assert not plan.planned
        assert plan.parts[0].kind == "second_look" and "Antwort" in plan.parts[0].question


def test_the_hub_drops_what_the_person_may_not_run() -> None:
    # only Research allowed: admin goes, the second look stays
    plan = check_plan.parse_plan(GOOD, allowed=("research",))
    assert [p.kind for p in plan.parts] == ["second_look", "research"]
    # nothing allowed and nothing else planned: the fallback
    only_admin = {"parts": [{"kind": "admin", "question": "Is the disk full?"}]}
    assert check_plan.parse_plan(only_admin, allowed=()) == check_plan.fallback("en")


def test_no_research_from_a_chat_that_read_the_screen() -> None:
    plan = check_plan.parse_plan(GOOD, allowed=ALL, screen_read=True)
    assert "research" not in [p.kind for p in plan.parts]
    only_research = {"parts": [{"kind": "research", "question": "Is 3.2 current?"}]}
    assert not check_plan.parse_plan(only_research, allowed=ALL, screen_read=True).planned


def test_each_kind_once_and_questions_tidied() -> None:
    raw = {
        "parts": [
            {"kind": "dev", "question": "  Why did\n the  tool fail? "},
            {"kind": "dev", "question": "Another dev question"},
            {"kind": "second_look", "question": "   "},
        ]
    }
    plan = check_plan.parse_plan(raw, allowed=ALL)
    assert plan == Plan((Part("dev", "Why did the tool fail?"),))


class FakeGateway:
    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.payloads: list[dict[str, Any]] = []

    async def call(
        self, requested: str, path: str, payload: dict[str, Any], **_: Any
    ) -> dict[str, Any]:
        self.payloads.append(dict(payload))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"choices": [{"message": {"content": answer}}]}


async def test_the_model_plans_in_the_enforced_form() -> None:
    gateway = FakeGateway("Here is the plan:\n" + json.dumps(GOOD))
    plan = await check_plan.plan(
        gateway, "small", answer="Version 3.2 is current.", asked="Which version?", allowed=ALL
    )
    assert plan.planned and len(plan.parts) == 3
    sent = gateway.payloads[0]
    assert sent["response_format"]["json_schema"]["schema"] == check_plan.plan_schema()
    assert sent["temperature"] == 0 and sent["max_tokens"] == check_plan.PLAN_TOKENS
    user = sent["messages"][1]["content"]
    assert "Which version?" in user and "Version 3.2 is current." in user


async def test_a_long_answer_is_cut_for_the_planner() -> None:
    gateway = FakeGateway(json.dumps(GOOD))
    await check_plan.plan(gateway, "small", answer="x" * 10_000, allowed=ALL)
    user = gateway.payloads[0]["messages"][1]["content"]
    assert user.count("x") == check_plan.ANSWER_CHARS
    assert "The person asked" not in user
    # a long message of the person (a pasted log) is cut too
    gateway = FakeGateway(json.dumps(GOOD))
    await check_plan.plan(gateway, "small", answer="a", asked="y" * 10_000, allowed=ALL)
    assert gateway.payloads[0]["messages"][1]["content"].count("y") == check_plan.ASKED_CHARS


async def test_a_server_without_the_form_is_asked_again_without_it() -> None:
    check_plan._NO_SCHEMA.discard("old-model")
    try:
        gateway = FakeGateway(
            GatewayError(400, "bad_request", "response_format not supported"), json.dumps(GOOD)
        )
        plan = await check_plan.plan(gateway, "old-model", answer="a", allowed=ALL)
        assert plan.planned
        assert "response_format" not in gateway.payloads[1]
        # remembered: the next plan for that model goes without the form at once
        gateway = FakeGateway(json.dumps(GOOD))
        await check_plan.plan(gateway, "old-model", answer="a", allowed=ALL)
        assert "response_format" not in gateway.payloads[0]
    finally:
        check_plan._NO_SCHEMA.discard("old-model")


async def test_no_plan_from_the_model_is_a_second_look_alone() -> None:
    down = FakeGateway(GatewayError(503, "x", "down"))
    assert await check_plan.plan(down, "m", answer="a", language="de") == check_plan.fallback("de")
    prose = FakeGateway("I would look it up.")
    assert await check_plan.plan(prose, "m", answer="a") == check_plan.fallback("en")
    # a 503 is no refusal of the form: not retried, not remembered
    assert "m" not in check_plan._NO_SCHEMA


async def test_an_odd_server_answer_is_a_second_look_alone() -> None:
    class Odd(FakeGateway):
        async def call(self, requested: str, path: str, payload: dict[str, Any], **_: Any) -> Any:
            return self.answers.pop(0)

    for data in (["x"], {"choices": ["x"]}, {"choices": [{"message": "x"}]}, {"choices": []}):
        assert await check_plan.plan(Odd(data), "m", answer="a") == check_plan.fallback("en")
