"""#817: a question about all the person's machines is answered from all of them. The live run
read 2 of 5 tool nodes and said "not checked" for the rest; the hub now reads the others itself
and sends the draft back once."""

import pytest
from fastapi.testclient import TestClient

from tests.test_agent import finish, start, tool, use, wait_for
from tests.test_tools import tools_node
from topcoat_hub.agent_fleet import asks_all, send_back, sweep

FLEET = ["tools-a", "tools-b", "tools-c", "tools-d", "tools-e"]


@pytest.mark.parametrize(
    "question",
    [
        "Laufen gerade alle meine Server ordentlich, oder kannst du Probleme sehen?",
        "Are all my servers fine?",
        "is everything ok on all of my machines",
        "Gibt es irgendwo Probleme auf meinen Servern? Schau überall nach.",
        "check every host for errors",
        "Wie geht es meinen Rechnern? Laufen meine Server?",
        "Gibt es Probleme auf meinen Servern?",  # dative plural (review of #823)
    ],
)
def test_questions_about_the_whole_set(question: str) -> None:
    assert asks_all(question)


@pytest.mark.parametrize(
    "question",
    [
        "Läuft der Server tools-a ordentlich?",
        "which containers on tools-b do not run",
        "Are all containers on tools-a running?",
        "zeig mir alle Fehler von Jellyfin heute",
        "zeig alle Server-Logs von tools-a",  # a compound word, not the machines
    ],
)
def test_questions_about_one_machine(question: str) -> None:
    assert not asks_all(question)


def test_only_reads_that_name_nothing_of_one_machine_are_repeated() -> None:
    tools = [
        {"node": n, "capability": c, "read_only": True}
        for n in FLEET
        for c in ("docker.ps", "docker.logs", "system.info")
        if not (n == "tools-e" and c == "docker.ps")
    ]
    reads = [
        ("tools-a", "docker.ps", {"all": True}),
        ("tools-a", "docker.logs", {"container": "web", "lines": 100}),  # one machine's container
        ("tools-b", "docker.ps", {"all": True}),  # the same read again: made once per machine
    ]
    calls, left = sweep(tools, reads, ["tools-c", "tools-d", "tools-e"])
    assert calls == [
        ("tools-c", "docker.ps", {"all": True}),
        ("tools-d", "docker.ps", {"all": True}),
    ]
    assert left == {"tools-e": ["docker.logs"]}  # offers the family, but no generic read fits
    text = send_back(
        ["tools-a", "tools-b"], [("E3", "tools-c", "docker.ps"), ("", "tools-d", "docker.ps")], left
    )
    assert "your draft rests on tools-a, tools-b only" in text
    assert "[E3] docker.ps on tools-c" in text and "docker.ps on tools-d failed" in text
    assert "tools-e offers docker.logs: look there too, or say in the answer" in text


def test_a_capability_that_changes_the_node_is_never_repeated() -> None:
    # a scratch capability of a dev node (D52) is offered without a click, but it is no read
    tools = [
        {"node": n, "capability": c, "read_only": c == "workshop.status"}
        for n in ("dev-a", "dev-b")
        for c in ("workshop.build", "workshop.status")
    ]
    reads = [("dev-a", "workshop.build", {}), ("dev-a", "workshop.status", {})]
    calls, left = sweep(tools, reads, ["dev-b"])
    assert calls == [("dev-b", "workshop.status", {})]
    calls, left = sweep(tools, reads[:1], ["dev-b"])
    assert calls == [] and left == {"dev-b": ["workshop.status"]}


def test_a_draft_about_all_servers_from_two_of_five_gets_the_other_three(
    client: TestClient, connect
) -> None:
    nodes = {n: tools_node(client, connect, n)[1] for n in FLEET}
    model = use(
        client,
        tool("tools-a", "docker.ps", all=True),
        tool("tools-b", "docker.ps", all=True),
        finish("tools-a and tools-b run fine."),
        finish("All five run fine."),
        # the hub's three reads bring back the same container list as the model's: no repeats
        # of the model, so they must not end the run as "same results" (review of #823)
        max_same_results=2,
    )
    question = "Laufen gerade alle meine Server ordentlich, oder kannst du Probleme sehen?"
    t = wait_for(client, start(client, question).json()["id"], "done")
    for name, node in nodes.items():
        calls = [c["input"] for c in node.capability_calls if c["capability"] == "docker.ps"]
        assert calls == [{"all": True}], name  # every machine read once, none twice
    assert len(model.calls) == 4  # the draft went back once, the second one was delivered
    shown = " ".join(str(m.get("content")) for m in model.calls[3])
    assert "brought back what you already had" not in shown  # no "same results" wrap-up
    back = str(model.calls[3][-1]["content"])
    assert "your draft rests on tools-a, tools-b only" in back
    assert "docker.ps on tools-c" in back and "docker.ps on tools-e" in back
    assert t["diagnosis"]["coverage"]["not_asked"] == []
    assert t["diagnosis"]["coverage"]["asked"] == FLEET


def test_a_question_about_one_machine_is_not_widened(client: TestClient, connect) -> None:
    nodes = {n: tools_node(client, connect, n)[1] for n in FLEET[:3]}
    model = use(client, tool("tools-a", "docker.ps", all=True), finish("tools-a runs fine."))
    t = wait_for(client, start(client, "Läuft der Server tools-a ordentlich?").json()["id"], "done")
    assert len(model.calls) == 2
    assert not [c for c in nodes["tools-b"].capability_calls if c["capability"] == "docker.ps"]
    assert t["diagnosis"]["coverage"]["not_asked"] == ["tools-b", "tools-c"]


def test_all_systems_on_a_named_machine_is_about_that_machine(client: TestClient, connect) -> None:
    # "alle Systeme" reads like the whole set, but the question names tools-a (review of #823)
    nodes = {n: tools_node(client, connect, n)[1] for n in FLEET[:3]}
    model = use(client, tool("tools-a", "docker.ps", all=True), finish("tools-a runs fine."))
    t = wait_for(client, start(client, "Sind auf tools-a alle Systeme ok?").json()["id"], "done")
    assert len(model.calls) == 2
    assert not [c for c in nodes["tools-b"].capability_calls if c["capability"] == "docker.ps"]
    assert t["diagnosis"]["coverage"]["not_asked"] == ["tools-b", "tools-c"]
