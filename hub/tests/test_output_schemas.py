"""The forms a model's answer must have (output_schemas.py, plan step 1.12): the schemas are
valid, a block that names one sends it as response_format, a server that refuses it is asked
without it once and remembered, and the check block uses its form."""

import json
from types import SimpleNamespace
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from topcoat_hub import output_schemas
from topcoat_hub.blocks import builtin, service
from topcoat_hub.blocks.engine import BlockEngine
from topcoat_hub.blocks.program import ProgramError, validate
from topcoat_hub.gateway import GatewayError
from topcoat_hub.model_resolver import ModelResolver
from topcoat_hub.node_policy import NodePolicy

PLAN = {
    "summary": "Leere Texte zählen 0 Wörter",
    "steps": [{"path": "hub/src/topcoat_hub/x.py", "symbol": "Counter.count", "where": "in",
               "do": "return 0 for None", "needs": []}],
    "test": {"path": "hub/tests/test_x_none.py", "do": "None counts 0"},
}  # fmt: skip


def test_every_schema_is_valid_and_takes_its_answers() -> None:
    for name in output_schemas.NAMES:
        if name in output_schemas.PER_RUN:  # built per run, below
            continue
        schema = output_schemas.get(name)
        assert schema is not None, name
        Draft202012Validator.check_schema(schema)
    Draft202012Validator(output_schemas.get("plan_v2")).validate(PLAN)
    Draft202012Validator(output_schemas.get("verdict")).validate({"ok": False, "problems": ["x"]})
    Draft202012Validator(output_schemas.get("check")).validate({"ok": True, "issues": []})
    report = {"title": "t", "problem": "p", "checks": ["c"], "cause": "c", "fix": "f",
              **PLAN}  # fmt: skip
    investigate = Draft202012Validator(output_schemas.get("investigate"))
    investigate.validate({"report": report})
    investigate.validate({"questions": [{"to": "dev", "question": "q?"}]})
    assert not Draft202012Validator(output_schemas.get("plan_v2")).is_valid(
        {**PLAN, "steps": [{**PLAN["steps"][0], "where": "line 147"}]}
    )
    # every place the hub takes, and the prompt names, is one the form lets a model write (#605)
    from topcoat_hub.fix_steps import WHERE

    step = output_schemas.get("plan_v2")["properties"]["steps"]["items"]["properties"]
    assert step["where"]["enum"] == list(WHERE) and not {"anchor", "after"} & set(step)
    assert output_schemas.get("nothing") is None
    fmt = output_schemas.response_format("verdict")
    assert fmt is not None and fmt["type"] == "json_schema" and "$schema" not in json.dumps(fmt)


def test_a_fix_as_json_is_read() -> None:
    from topcoat_hub.issue_fixes import parse_fix

    answer = {
        "summary": "Leere Texte zählen 0 Wörter",
        "edits": [{"path": "hub/src/topcoat_hub/x.py", "old": "return n", "new": "return n or 0"}],
        "files": [{"path": "hub/tests/test_x_none.py", "content": "def test_x(): ..."}],
    }
    summary, edits, files, problems = parse_fix(json.dumps(answer))
    assert problems == []
    assert summary == answer["summary"]
    assert edits == answer["edits"] and files == answer["files"]


def test_the_plan_programs_name_their_forms_and_an_unknown_form_is_refused() -> None:
    def forms(program: dict[str, Any]) -> list[str]:
        return [b["schema"] for b in program["stack"] if isinstance(b, dict) and "schema" in b]

    # every issue program finds its places with the two list forms first (X2 step 2)
    assert forms(builtin.ISSUE_STEPS) == ["terms", "places", "plan_v2"]
    assert forms(builtin.INVESTIGATE_ROUND) == ["investigate"]
    assert forms(builtin.REVIEW_PLAN) == ["verdict"]
    bad = {"name": "x", "title": "x", "inputs": {"question": "text"},
           "stack": [{"b": "ask", "prompt": "p", "out": "o", "schema": "free"}]}  # fmt: skip
    with pytest.raises(ProgramError, match="schema"):
        validate(bad)


class Ports:
    def __init__(self) -> None:
        self.schemas: list[Any] = []

    async def ask(self, messages, picked, max_tokens, temperature, think=None, **kw):  # type: ignore[no-untyped-def]
        self.schemas.append(kw.get("schema"))
        return '{"ok": true, "issues": []}', "m"

    async def candidates(self) -> list[Any]:
        from topcoat_hub.blocks.pick import Candidate

        return [Candidate("m", "node-a", loaded=True), Candidate("other", "node-b", loaded=True)]


@pytest.mark.asyncio
async def test_a_block_with_a_form_sends_it_and_the_check_block_uses_its_own() -> None:
    program = {
        "name": "x", "title": "x", "inputs": {"question": "text"},
        "stack": [
            {"b": "ask", "prompt": "plan", "out": "a", "schema": "plan_v2"},
            {"b": "ask", "prompt": "free text", "out": "b"},
            {"b": "check", "in": "b", "out": "v"},
        ],
    }  # fmt: skip
    ports = Ports()
    await BlockEngine(ports).run(program, {"question": "q"})  # type: ignore[arg-type]
    assert ports.schemas[0] == output_schemas.get("plan_v2")
    assert ports.schemas[1] is None  # a port without the keyword is called as before
    assert ports.schemas[2] == output_schemas.get("check")


OK = {"choices": [{"message": {"content": '{"ok": true}'}}]}


class Gateway:
    def __init__(self, answers: list[object]) -> None:
        self.policy = NodePolicy(house={"node-tower": "coder"})
        self.resolver = ModelResolver(self)  # type: ignore[arg-type]
        self.answers = answers
        self.payloads: list[dict[str, Any]] = []

    async def route(self, requested: str) -> SimpleNamespace:
        return SimpleNamespace(candidates=[requested.partition("@")[2]])

    def _has_room(self, node: str) -> bool:
        return True

    async def call_streamed(self, requested, path, payload, label):  # type: ignore[no-untyped-def]
        self.payloads.append(dict(payload))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.mark.asyncio
async def test_a_server_that_refuses_the_form_is_asked_without_it_and_remembered() -> None:
    service._NO_SCHEMA.discard("coder")
    gw = Gateway([GatewayError(400, "bad_request", "response_format not supported"), OK, OK])
    ports = service.HubBlockPorts(gw, None, None, None, SimpleNamespace())  # type: ignore[arg-type]
    schema = output_schemas.get("verdict")
    msgs = [{"role": "user", "content": "x"}]
    assert (await ports.ask(msgs, None, 100, 0.0, False, schema=schema))[0] == '{"ok": true}'
    assert gw.payloads[0]["response_format"]["json_schema"]["schema"] == schema
    assert "response_format" not in gw.payloads[1]
    await ports.ask(msgs, None, 100, 0.0, False, schema=schema)  # remembered: not sent again
    assert "response_format" not in gw.payloads[2] and "coder" in service._NO_SCHEMA
    service._NO_SCHEMA.discard("coder")


def test_a_row_has_exactly_the_task_columns_as_its_form() -> None:
    """X2 step 2: a result row's form is built from the task's columns (the program's ``form``);
    the column names are the person's words, every one is required and nothing else is taken."""
    form = output_schemas.row("Datei | Befund |  | Beleg | Datei")
    assert form is not None and form["required"] == ["Datei", "Befund", "Beleg"]
    Draft202012Validator.check_schema(form)
    rows = Draft202012Validator(form)
    assert rows.is_valid({"Datei": "a.py", "Befund": "ok", "Beleg": "E1"})
    assert not rows.is_valid({"Datei": "a.py", "Befund": "ok"})
    assert not rows.is_valid({"Datei": "a.py", "Befund": "ok", "Beleg": "E1", "Note": "x"})
    assert output_schemas.row(" | ") is None
    assert output_schemas.get("row") is None  # no file: it is built per run


def test_the_row_steps_send_the_columns_of_their_run_as_the_form() -> None:
    import asyncio

    from tests.test_blocks import FakePorts

    class Ports(FakePorts):
        def __init__(self) -> None:
            super().__init__(lambda model, msgs: '{"Item": "x", "Beleg": "-"}')
            self.schemas: list[Any] = []

        async def ask(self, messages, picked, max_tokens, temperature, think=None, schema=None):  # type: ignore[no-untyped-def]
            self.schemas.append(schema)
            return await super().ask(messages, picked, max_tokens, temperature, think, schema)

    program = {
        "name": "rows",
        "inputs": {"items": "texts", "form": "text"},
        "stack": [
            {"b": "for_each", "in": "items", "as": "item", "collect": "row", "into": "rows",
             "stack": [{"b": "ask", "prompt": "{{item}} as {{form}}", "schema": "row",
                        "out": "row"}]},
        ],
    }  # fmt: skip
    ports = Ports()
    result = asyncio.run(
        BlockEngine(ports, seed=1).run(program, {"items": ["a", "b"], "form": "Item | Beleg"})
    )
    assert result.status == "ok"
    assert ports.schemas == [output_schemas.row("Item | Beleg")] * 2
    # the shipped row steps name the form; a program without the variable form is refused
    assert '"schema": "row"' in json.dumps(builtin.PROGRAMS["checklist_check"])
    assert '"schema": "verdict_row"' in json.dumps(builtin.PROGRAMS["wiki_check"])
    no_form = {**program, "inputs": {"items": "texts"}}
    with pytest.raises(ProgramError, match="form"):
        validate(no_form)


def test_a_verdict_row_holds_one_of_the_four_verdicts_in_its_verdict_column() -> None:
    """X2 step 2: the verdict column, whatever the person called it, takes only the English
    values; the other columns stay free text, and a plain row keeps a free Befund."""
    for columns, verdict in (
        ("Aussage | Befund | Beleg", "Befund"),
        ("Claim | Verdict | Evidence", "Verdict"),
    ):
        form = output_schemas.row(columns, verdicts=True)
        assert form is not None
        Draft202012Validator.check_schema(form)
        rows = Draft202012Validator(form)
        first = columns.split(" | ")[0]
        assert rows.is_valid({first: "x", verdict: "outdated", columns.split(" | ")[2]: "F3"})
        assert not rows.is_valid({first: "x", verdict: "veraltet", columns.split(" | ")[2]: "F3"})
    free = Draft202012Validator(output_schemas.row("Aussage | Befund | Beleg"))
    assert free.is_valid({"Aussage": "x", "Befund": "Bild-Code liegt in images/", "Beleg": "E1"})


def test_the_search_terms_and_the_places_are_held_to_their_lists() -> None:
    """X2 step 2: the lists the issue programs search and read with are forms of their own."""
    terms = Draft202012Validator(output_schemas.get("terms"))
    assert terms.is_valid(["_start_program", "no JSON list"])
    assert not terms.is_valid([]) and not terms.is_valid(["a", "bb", "cc", "dd", "ee"])
    places = Draft202012Validator(output_schemas.get("places"))
    assert places.is_valid([{"path": "hub/src/topcoat_hub/x.py", "lines": "120-199"}])
    assert not places.is_valid([{"path": "x.py", "lines": "near 120"}])
    # lines count from 1: the node's repo.read refuses start_line 0
    assert not places.is_valid([{"path": "x.py", "lines": "0-80"}])
    assert not places.is_valid([{"path": "x.py"}])
    assert output_schemas.response_format("places") is not None


def test_a_round_may_search_after_it_asked() -> None:
    """The grammar writes an object's properties in the schema's order, and the prompt shows
    "questions" first: with "find" before it, a search planned after the questions could not be
    written (live 2027-01-01, issue 2.88: nine rounds held an empty "solved" instead)."""
    order = list(output_schemas.get("investigate")["properties"])
    assert order.index("questions") < order.index("find") < order.index("report")
