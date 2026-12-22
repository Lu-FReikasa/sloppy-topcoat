"""The Akten routing hit-rate script (scripts/dev/akten_routing.py, issue #838): its cases, the
routing call it sends and its scoring, against a fake gateway (the live run is on a real hub)."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from topcoat_hub import secretary
from topcoat_hub.chat_engine.answer import SECRETARY_TURN_CHARS, SECRETARY_TURNS

DEV = Path(__file__).resolve().parents[2] / "scripts" / "dev"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("akten_routing", DEV / "akten_routing.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["akten_routing"] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


ar = _load()


class FakeGateway:
    """Answers each routing call by ``pick(message, open ids)`` -> (akte, ablage); records the
    bodies. ``refuse_schema``: a server that rejects ``response_format`` with 400."""

    def __init__(self, pick: Any, refuse_schema: bool = False, content: str | None = None) -> None:
        self.pick = pick
        self.refuse_schema = refuse_schema
        self.content = content
        self.bodies: list[dict[str, Any]] = []

    def chat(self, body: dict[str, Any]) -> dict[str, Any]:
        self.bodies.append(body)
        if self.refuse_schema and "response_format" in body:
            raise ar.HubError(400, "response_format not supported")
        text = body["messages"][1]["content"].split("Message:\n", 1)[1]
        system = body["messages"][0]["content"]
        open_ids = [
            line[2:].split(" (Ablage ", 1)[0]
            for line in system.split("Open Akten:", 1)[1].splitlines()
            if line.startswith("- ")
        ]
        akte, ablage = self.pick(text, open_ids)
        answer = {
            "needs": "nothing",
            "changes": False,
            "action": "answer",
            "to": "research",
            "topic": "x",
            "questions": [],
            "report_when_done": False,
            "akte": akte,
            "ablage": ablage,
            "akte_title": "Titel" if akte == ar.NEW else "",
        }
        content = self.content if self.content is not None else "ok " + json.dumps(answer)
        return {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 40},
        }


@pytest.fixture(scope="module")
def shipped() -> tuple[list[str], list[Any]]:
    return ar.load_cases([ar.CASES])


def _oracle(cases: list[Any]) -> dict[str, tuple[str, str]]:
    return {t.user: (t.gold, t.ablage or ar.NONE) for c in cases for t in c.turns}


def test_the_shipped_cases_hold_twenty_conversations_with_switches_returns_and_small_talk(
    shipped: tuple[list[str], list[Any]],
) -> None:
    ablagen, cases = shipped
    assert len(cases) >= 20 and set(ablagen) >= {"Homelab", "Allgemein"}
    golds = [t.gold for c in cases for t in c.turns]
    assert golds.count(ar.NEW) >= 10 and golds.count(ar.NONE) >= 20
    assert len({c.lang for c in cases}) == 2  # German and English
    gw = FakeGateway(lambda text, ids: _oracle(cases)[text])
    outcomes = [o for c in cases for o in ar.run_case(gw, "m", c, ablagen, False, set())]
    for case in cases:
        mine = [o for o in outcomes if o.case == case.id]
        assert any(o.switch for o in mine), case.id
    assert sum(o.back for o in outcomes) >= 20
    assert all(o.hit for o in outcomes)  # every gold label is a legal answer of its turn


def test_the_routing_call_is_the_secretarys_with_three_akte_fields(
    shipped: tuple[list[str], list[Any]],
) -> None:
    ablagen, cases = shipped
    akten = list(cases[0].open_at[0])
    form = ar.schema(akten, ablagen)
    base = secretary.routing_schema()
    assert form["properties"]["action"] == base["properties"]["action"]
    assert form["properties"]["akte"]["enum"] == [a.id for a in akten] + ["neu", "keine"]
    assert form["properties"]["ablage"]["enum"] == [*ablagen, "keine"]
    assert set(form["required"]) == set(base["required"]) | {"akte", "ablage", "akte_title"}
    assert "akte" not in secretary.routing_schema()["properties"]  # the hub's own form untouched
    text = ar.prompt(akten, ablagen)
    assert text.startswith(secretary.routing_prompt())
    assert f"- {akten[0].id} (Ablage {akten[0].ablage}): {akten[0].title}" in text
    assert akten[0].line not in text and akten[0].line in ar.prompt(akten, ablagen, lines=True)

    gw = FakeGateway(lambda text, ids: (ar.NONE, ar.NONE))
    ar.run_case(gw, "m@node-amd", cases[0], ablagen, False, set())
    body = gw.bodies[1]
    assert body["model"] == "m@node-amd" and body["temperature"] == 0
    assert body["max_tokens"] == secretary.ROUTE_TOKENS
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["response_format"]["json_schema"]["schema"]["required"][-1] == "akte_title"
    user = body["messages"][1]["content"]
    assert user.startswith("Conversation so far:\nuser: ")
    assert user.endswith("Message:\n" + cases[0].turns[1].user)
    assert "Conversation so far" not in gw.bodies[0]["messages"][1]["content"]


def test_history_is_cut_as_the_chat_cuts_it_for_the_routing_call() -> None:
    turns = tuple(
        ar.Turn(user=f"frage {n} " + "x" * 400, gold="keine", reply=f"antwort {n}")
        for n in range(5)
    )
    lines = ar.history(turns, 4).split("\n")
    assert len(lines) == SECRETARY_TURNS
    assert lines[0].startswith("user: frage 2") and lines[-1] == "assistant: antwort 3"
    assert len(lines[0]) == len("user: ") + SECRETARY_TURN_CHARS
    assert ar.history(turns, 0) == ""

    # the chat answers every turn: a turn without a scripted reply still takes its line
    bare = tuple(ar.Turn(user=f"frage {n}", gold="keine") for n in range(3))
    rows = [r for n in range(3) for r in (f"user: frage {n}", f"assistant: {ar.STAND_IN_REPLY}")]
    assert ar.history(bare, 3).split("\n") == rows[-SECRETARY_TURNS:]


def test_scoring_counts_hits_per_class_and_names_the_confusions(
    shipped: tuple[list[str], list[Any]],
) -> None:
    ablagen, cases = shipped
    oracle = _oracle(cases)

    def always_none(text: str, ids: list[str]) -> tuple[str, str]:
        return ar.NONE, ar.NONE

    result = ar.run(FakeGateway(always_none), ["lazy"], cases, ablagen)
    s = result["models"]["lazy"]["summary"]
    per = s["per_gold"]
    assert per["keine"]["rate"] == 1.0 and per["akte"]["hits"] == 0 and per["neu"]["hits"] == 0
    assert s["hits"] == per["keine"]["turns"] and s["turns"] == len(oracle)
    assert s["confusion"] == {
        "akte->keine": per["akte"]["turns"],
        "neu->keine": per["neu"]["turns"],
    }
    assert s["verdict"].startswith("< 75%") and s["small_talk_filed"] == 0

    def nearest(text: str, ids: list[str]) -> tuple[str, str]:
        gold, ablage = oracle[text]
        if gold == ar.NONE:
            return ids[0], ar.NONE  # small talk filed into the first Akte
        if gold == ar.NEW:
            return gold, "Allgemein"  # right call, wrong Ablage for most
        return gold, ablage

    s = ar.run(FakeGateway(nearest), ["eager"], cases, ablagen)["models"]["eager"]["summary"]
    assert s["small_talk_filed"] == s["per_gold"]["keine"]["turns"]
    assert s["per_gold"]["neu"]["rate"] == 1.0 and 0 < s["ablage"]["rate"] < 1
    assert s["prompt_tokens_mean"] == 900 and s["completion_tokens_mean"] == 40

    def swapped(text: str, ids: list[str]) -> tuple[str, str]:
        gold, ablage = oracle[text]
        if gold == "backup-nas":
            return "backup-pc", ar.NONE
        return gold, ablage

    s = ar.run(FakeGateway(swapped), ["mix"], cases, ablagen)["models"]["mix"]["summary"]
    assert s["confusion"] == {"akte->wrong akte": s["wrong_akte"]} and s["wrong_akte"] > 0
    assert s["verdict"].startswith(">= 75%")
    report = ar.report(
        "mix",
        s,
        [
            ar.Outcome(**o)
            for o in ar.run(FakeGateway(swapped), ["mix"], cases, ablagen)["models"]["mix"]["turns"]
        ],
    )
    assert "gold backup-nas, got backup-pc" in report


def test_a_server_that_refuses_the_form_is_asked_without_it_and_remembered(
    shipped: tuple[list[str], list[Any]],
) -> None:
    ablagen, cases = shipped
    oracle = _oracle(cases)
    gw = FakeGateway(lambda text, ids: oracle[text], refuse_schema=True)
    s = ar.run(gw, ["old"], cases[:2], ablagen)["models"]["old"]["summary"]
    assert s["rate"] == 1.0 and s["without_schema"] == s["turns"]
    with_form = [b for b in gw.bodies if "response_format" in b]
    assert len(with_form) == 1  # only the first call tried the form


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ("Ich denke, das gehört zur Akte über den Hub.", "no JSON object"),
        (
            json.dumps(
                {
                    "action": "answer",
                    "to": "admin",
                    "topic": "",
                    "questions": [],
                    "report_when_done": False,
                    "akte": "closed-akte",
                    "ablage": "keine",
                    "akte_title": "",
                }
            ),
            "off the form",
        ),
    ],
)
def test_an_answer_off_the_form_is_a_miss_with_its_reason(
    shipped: tuple[list[str], list[Any]], content: str, error: str
) -> None:
    ablagen, cases = shipped
    gw = FakeGateway(lambda text, ids: (ar.NONE, ar.NONE), content=content)
    outcomes = ar.run_case(gw, "m", cases[0], ablagen, False, set())
    assert all(o.got is None and not o.hit and o.error.startswith(error) for o in outcomes)
    assert ar.score(outcomes)["unusable"] == len(outcomes)


def test_an_opened_akte_joins_the_list_and_the_least_recent_one_leaves(tmp_path: Path) -> None:
    desk = {
        "ablagen": ["A"],
        "akten": [{"id": f"a{n}", "title": f"Akte {n}", "ablage": "A"} for n in range(12)],
    }
    case = {
        "id": "c",
        "turns": [
            {"user": "zu a0", "gold": "a0"},
            {"user": "neu x", "gold": "neu", "opens": {"id": "x", "title": "X", "ablage": "A"}},
            {"user": "zu x", "gold": "x"},
        ],
    }
    # CRLF line ends, as a Windows checkout writes them
    (tmp_path / "desk.json").write_bytes(json.dumps(desk, indent=1).replace("\n", "\r\n").encode())
    (tmp_path / "c.json").write_text(json.dumps({"cases": [case]}), encoding="utf-8")
    _, (loaded,) = ar.load_cases([tmp_path])
    ids = [[a.id for a in step] for step in loaded.open_at]
    assert ids[0] == ids[1] == [f"a{n}" for n in range(12)]
    assert ids[2] == ["a0"] + [f"a{n}" for n in range(2, 12)] + ["x"]  # a1 never active: out


@pytest.mark.parametrize(
    ("turn", "problem"),
    [
        ({"user": "x", "gold": "nicht-offen"}, "not neu/keine nor an open Akte"),
        (
            {"user": "x", "gold": "a0", "opens": {"id": "y", "title": "Y", "ablage": "A"}},
            "'opens' only on a neu turn",
        ),
        (
            {"user": "x", "gold": "neu", "opens": {"id": "a0", "title": "Y", "ablage": "A"}},
            "already exists",
        ),
        ({"user": "x", "gold": "neu", "ablage": "B"}, "a known one"),
        ({"user": " ", "gold": "keine"}, "needs 'user' text"),
    ],
)
def test_a_wrong_case_file_is_refused_with_its_place(
    tmp_path: Path, turn: dict[str, Any], problem: str
) -> None:
    data = {
        "ablagen": ["A"],
        "akten": [{"id": "a0", "title": "Akte", "ablage": "A"}],
        "cases": [{"id": "c1", "turns": [turn]}],
    }
    (tmp_path / "cases.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ar.CaseError, match="c1 turn 1") as exc:
        ar.load_cases([tmp_path])
    assert problem in str(exc.value)


def test_main_dry_run_prints_prompt_and_form_without_a_call(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert ar.main(["--dry-run", "--only", "c01-hub-dann-urlaub"]) == 0
    out = capsys.readouterr()
    assert "Open Akten:" in out.out and '"akte_title"' in out.out
    assert "1 cases" in out.err


def test_switch_and_return_turns_follow_an_akte_opened_on_a_neu_turn(tmp_path: Path) -> None:
    data = {
        "ablagen": ["A"],
        "akten": [{"id": "a0", "title": "Akte", "ablage": "A"}],
        "cases": [
            {
                "id": "c",
                "turns": [
                    {
                        "user": "t1",
                        "gold": "neu",
                        "opens": {"id": "x", "title": "X", "ablage": "A"},
                    },
                    {"user": "t2", "gold": "x"},  # follows the new Akte: no switch
                    {"user": "t3", "gold": "keine"},
                    {"user": "t4", "gold": "x"},  # back to it after small talk
                    {"user": "t5", "gold": "neu"},
                    {"user": "t6", "gold": "neu"},  # another new topic: a switch
                ],
            }
        ],
    }
    (tmp_path / "c.json").write_text(json.dumps(data), encoding="utf-8")
    ablagen, (case,) = ar.load_cases([tmp_path])
    gw = FakeGateway(lambda text, ids: (ar.NONE, ar.NONE))
    out = ar.run_case(gw, "m", case, ablagen, False, set())
    assert [o.switch for o in out] == [False, False, True, True, True, True]
    assert [o.back for o in out] == [False, False, False, True, False, False]


def test_a_refused_token_ends_the_run_instead_of_scoring_misses(
    shipped: tuple[list[str], list[Any]],
) -> None:
    ablagen, cases = shipped

    class Refusing:
        calls = 0

        def chat(self, body: dict[str, Any]) -> dict[str, Any]:
            self.calls += 1
            raise ar.HubError(401, "unauthorized")

    gw = Refusing()
    with pytest.raises(ar.HubError):
        ar.run(gw, ["m"], cases, ablagen)
    assert gw.calls == 1
