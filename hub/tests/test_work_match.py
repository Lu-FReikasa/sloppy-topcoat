"""The choosing rule of the work list (D143, step S1): no loop, no database, no node."""

import random
from dataclasses import replace

import pytest

from topcoat_hub.work_match import Held, Job, Place, Priority, finish, level, match


def job(id: str, **kw: object) -> Job:
    return Job(**{"id": id, "kind": "chat", "since": 0.0, **kw})  # type: ignore[arg-type]


def slot(id: str, node: str = "node-amd", **kw: object) -> Place:
    base = {"id": id, "node": node, "kind": "chat", "model": "qwen-q4", "family": "qwen"}
    return Place(**{**base, "rate": 50.0, **kw})  # type: ignore[arg-type]


def went(jobs: list[Job], places: list[Place], now: float = 0.0, **kw: float) -> dict[str, str]:
    return {s.job.id: s.place.id for s in match(jobs, places, now, **kw)}


# --- allowed and able ---------------------------------------------------------------------------


def test_another_quantisation_of_the_family_serves_the_job_and_not_the_pin() -> None:
    # live: a fix run waited on one node while the other held the same model in another file
    places = [slot("a", held=Held()), slot("b", "node-nvidia", model="qwen-q8")]
    assert went([job("any", families=("qwen",))], places) == {"any": "b"}
    assert went([job("pinned", families=("qwen",), pin="qwen-q4")], places) == {}


@pytest.mark.parametrize(
    "need",
    [
        {"kind": "embed"},
        {"families": ("gemma",)},
        {"nodes": ("node-nvidia",)},
        {"min_context": 8193},
        {"after": frozenset({"answer"})},
    ],
)
def test_a_job_the_place_does_not_fit_waits(need: dict[str, object]) -> None:
    assert went([job("j", **need)], [slot("a", context=8192)]) == {}


def test_a_place_without_a_known_context_is_not_ruled_out() -> None:
    assert went([job("j", min_context=32768)], [slot("a")]) == {"j": "a"}


def test_heavy_work_never_goes_to_a_light_node() -> None:
    heavy = job("h", weight="heavy")
    assert went([heavy], [slot("l", tier="light")]) == {}
    assert went([heavy], [slot("l", tier="light"), slot("s", tier="heavy", rate=1.0)]) == {"h": "s"}
    # one machine and nobody set a tier: it takes everything
    assert went([heavy], [slot("only")]) == {"h": "only"}


def test_a_workshop_run_needs_no_model() -> None:
    run = Place(id="runner", node="node-amd", kind="workshop_test")
    assert went([job("t", kind="workshop_test")], [slot("a"), run]) == {"t": "runner"}


# --- the order of the jobs ----------------------------------------------------------------------


def test_the_most_important_job_goes_first_then_the_oldest() -> None:
    jobs = [
        job("low", priority="low"),
        job("normal-late", since=2.0, owner="a"),
        job("normal", since=1.0, owner="b"),
        job("high", priority="high", since=9.0),
        job("voice", priority="realtime", since=10.0),
    ]
    places = [slot(str(i)) for i in range(4)]
    assert [s.job.id for s in match(jobs, places, 10.0)] == [
        "voice",
        "high",
        "normal",
        "normal-late",
    ]


def test_waiting_raises_a_job_but_never_to_a_live_voice() -> None:
    old = job("old", priority="low")
    assert [level(old, t, 300) for t in (0, 299, 300, 600, 9000)] == [3, 3, 2, 1, 1]
    assert level(old, 9000, 0) == 3  # switched off
    fresh = job("fresh", since=9000.0)
    assert went([fresh, old], [slot("a")], 9000.0, aging_seconds=300) == {"old": "a"}
    voice = job("voice", priority="realtime", since=9000.0)
    assert went([voice, old], [slot("a")], 9000.0, aging_seconds=300) == {"voice": "a"}


def test_one_person_does_not_get_every_place_while_another_waits() -> None:
    many = [job(f"a{i}", owner="a", since=float(i)) for i in range(5)]
    one = job("b", owner="b", since=100.0)
    places = [slot(str(i)) for i in range(3)]
    assert "b" in went([*many, one], places, 100.0)
    # alone, the person may fill the house
    assert len(went(many, places, 100.0)) == 3


def test_places_held_from_before_count_for_fairness_per_kind() -> None:
    jobs = [job("a", owner="a", since=0.0), job("b", owner="b", since=5.0)]
    chat = slot("busy", held=Held(owner="a"))
    embed = replace(chat, kind="embed")
    assert went(jobs, [chat, slot("free")], 5.0) == {"b": "free"}
    assert went(jobs, [embed, slot("free")], 5.0) == {"a": "free"}


def test_a_job_that_cannot_start_does_not_hold_back_the_next() -> None:
    first = job("first", priority="high", families=("gemma",))
    assert went([first, job("second")], [slot("a")]) == {"second": "a"}


# --- the best place -----------------------------------------------------------------------------


def test_the_first_family_that_has_a_place_wins_over_speed() -> None:
    j = job("j", families=("gemma", "qwen"))
    gemma = slot("g", model="gemma-q4", family="gemma", rate=5.0)
    assert went([j], [slot("q"), gemma]) == {"j": "g"}
    assert went([j], [slot("q"), replace(gemma, held=Held())]) == {"j": "q"}


def test_the_earliest_finish_counts_the_load() -> None:
    fast = slot("fast", "node-nvidia", rate=100.0, loaded=False, load_seconds=60.0)
    slow = slot("slow", rate=10.0)
    assert went([job("short", size=100.0)], [fast, slow]) == {"short": "slow"}
    assert went([job("long", size=5000.0)], [fast, slow]) == {"long": "fast"}
    assert finish(job("long", size=5000.0), fast, 0.0) == 110.0


def test_a_loaded_model_nobody_measured_comes_before_a_long_load() -> None:
    new = slot("new", rate=None)
    load = slot("load", "node-nvidia", loaded=False, load_seconds=60.0)
    assert went([job("j", size=100.0)], [load, new]) == {"j": "new"}
    # and after a place known to be faster
    assert went([job("j", size=100.0)], [new, slot("z", rate=99.0), slot("y", rate=9.0)]) == {
        "j": "z"
    }


def test_light_work_leaves_the_strong_node_free() -> None:
    places = [slot("s", tier="heavy", rate=200.0), slot("l", "node-laptop", tier="light")]
    assert went([job("j", size=100.0)], places) == {"j": "l"}
    assert went([job("j")], [places[0], replace(places[1], held=Held())]) == {"j": "s"}


def test_light_work_loads_no_model_for_longer_than_a_free_strong_place_takes() -> None:
    strong = slot("strong", tier="heavy")
    load = slot("load", "node-laptop", tier="light", loaded=False, load_seconds=90.0)
    assert went([job("j", size=100.0)], [strong, load]) == {"j": "strong"}
    # a short load is worth it, and so is any load once the strong place is taken
    assert went([job("j", size=1000.0)], [replace(strong, rate=5.0), load]) == {"j": "load"}
    assert went([job("j", size=100.0)], [replace(strong, held=Held()), load]) == {"j": "load"}


def test_a_loaded_place_comes_before_an_equal_load() -> None:
    load = slot("a", loaded=False)
    assert went([job("j")], [load, slot("b", "node-nvidia")]) == {"j": "b"}


def test_a_job_stays_where_its_cache_is_unless_the_model_is_gone_there() -> None:
    j = job("j", stay_on="node-laptop", size=100.0)
    places = [slot("a", rate=200.0), slot("l", "node-laptop", rate=10.0)]
    assert went([j], places) == {"j": "l"}
    assert went([j], [places[0], replace(places[1], held=Held())]) == {"j": "a"}
    assert went([j], [places[0], replace(places[1], loaded=False)]) == {"j": "a"}


def test_equal_places_follow_the_order_of_the_nodes_of_the_job() -> None:
    places = [slot("a", "node-amd"), slot("n", "node-nvidia")]
    assert went([job("j", nodes=("node-nvidia", "node-amd"))], places) == {"j": "n"}


def test_a_free_place_beats_a_faster_one_later_unless_the_job_waits() -> None:
    fast = slot("fast", rate=100.0, held=Held(until=20.0))
    slow = slot("slow", "node-laptop", rate=1.0)
    j = job("j", size=100.0)
    assert went([j], [fast, slow], 10.0) == {"j": "slow"}
    picky = replace(j, wait_for_best=True)
    assert went([picky], [fast, slow], 10.0) == {}  # 11 s there, 100 s here
    long_wait = replace(fast, held=Held(until=500.0))
    assert went([picky], [long_wait, slow], 10.0) == {"j": "slow"}


def test_jobs_that_wait_for_the_best_share_its_free_slots() -> None:
    jobs = [job(i, wait_for_best=True) for i in "ab"]
    assert len(went(jobs, [slot("1"), slot("2")])) == 2
    # nothing is measured: a free slot is as good as a taken one of the same model
    taken = slot("1", rate=None, held=Held(until=0.0))
    assert went(jobs[:1], [taken, slot("2", rate=None)]) == {"a": "2"}


# --- loads --------------------------------------------------------------------------------------


def test_a_node_begins_one_load_at_a_time() -> None:
    loads = [slot("x", loaded=False), slot("y", loaded=False, model="b", family="b")]
    assert len(went([job("1"), job("2")], loads)) == 1


def test_a_load_that_runs_already_counts() -> None:
    runs = slot("x", loaded=False, held=Held(), evicts=frozenset({"old"}))
    other = slot("y", loaded=False, model="b", family="b")
    assert went([job("j")], [runs, other]) == {}
    assert went([job("j")], [runs, slot("z", model="old", family="old")]) == {}
    assert went([job("j")], [runs, replace(other, node="node-nvidia")]) == {"j": "y"}


def test_a_load_and_the_model_it_pushes_out_exclude_each_other() -> None:
    old = slot("old")
    load = slot("load", model="b", family="b", loaded=False, evicts=frozenset({"qwen-q4"}))
    for_old, for_new = job("old", families=("qwen",)), job("new", families=("b",))
    first_old = [for_old, replace(for_new, since=1.0)]
    assert went(first_old, [old, load], 1.0) == {"old": "old"}
    first_new = [replace(for_old, since=1.0), for_new]
    assert went(first_new, [old, load], 1.0) == {"new": "load"}
    assert went([for_new], [replace(old, held=Held()), load]) == {}  # work runs on it


# --- low work keeps out of the way --------------------------------------------------------------


def test_low_work_never_pushes_a_model_out_however_long_it_waited() -> None:
    load = slot("load", loaded=False, evicts=frozenset({"other"}))
    low = job("low", priority="low")
    assert went([low], [load], 9000.0, aging_seconds=300) == {}
    assert went([low], [replace(load, evicts=frozenset())]) == {"low": "load"}


def test_a_check_loads_only_into_free_memory_whatever_its_priority() -> None:
    load = slot("load", loaded=False, evicts=frozenset({"other"}))
    check = job("check", priority="high", free_memory_only=True)
    assert went([check], [load]) == {}
    assert went([check], [replace(load, evicts=frozenset())]) == {"check": "load"}


def test_low_work_that_waits_for_the_best_waits_for_its_node_too() -> None:
    low = job("low", priority="low", wait_for_best=True, size=100.0)
    places = [slot("best", rate=100.0), slot("1", held=Held()), slot("s", "node-laptop", rate=1.0)]
    assert went([low], places) == {}
    assert went([low], [places[0], places[2]]) == {"low": "best"}


def test_low_work_stays_off_a_node_where_more_important_work_runs_or_waits() -> None:
    low = job("low", priority="low")
    busy = slot("1", held=Held(priority="normal"))
    assert went([low], [busy, slot("2")]) == {}
    assert went([low], [busy, slot("2"), slot("3", "node-nvidia")]) == {"low": "3"}
    assert went([low], [replace(busy, held=Held(priority="low")), slot("2")]) == {"low": "2"}
    # it starts in the same round
    assert went([low, job("normal")], [slot("1"), slot("2")]) == {"normal": "1"}
    # it waits for a taken model of this node
    waits = job("waits", families=("gemma",))
    gemma = slot("g", family="gemma", held=Held(priority="low"))
    assert went([low, waits], [gemma, slot("2")]) == {}
    # a wait of some minutes lifts the rule
    assert went([low], [busy, slot("2")], 300.0, aging_seconds=300) == {"low": "2"}


def test_a_job_that_waits_for_one_node_does_not_block_low_work_on_the_others() -> None:
    picky = job("picky", wait_for_best=True, size=100.0)
    best = slot("best", held=Held(until=1.0), rate=100.0)
    other = slot("other", "node-laptop", rate=1.0)
    assert went([picky, job("low", priority="low")], [best, other]) == {"low": "other"}


# --- what holds for every input -----------------------------------------------------------------


def test_random_rounds_keep_the_hard_rules() -> None:
    rng = random.Random(143)  # noqa: S311 - test data
    priorities: tuple[Priority, ...] = ("realtime", "high", "normal", "low")
    for _ in range(400):
        jobs = [
            job(
                f"j{i}",
                since=float(rng.randrange(50)),
                owner=rng.choice("abc"),
                priority=rng.choice(priorities),
                weight=rng.choice(("heavy", "light")),
                families=rng.choice(((), ("qwen",), ("gemma", "qwen"))),
                stay_on=rng.choice(("", "n0", "n1")),
                wait_for_best=rng.random() < 0.2,
            )
            for i in range(rng.randrange(9))
        ]
        places = [
            slot(
                f"p{i}",
                f"n{rng.randrange(3)}",
                family=(family := rng.choice(("qwen", "gemma"))),
                model=family,
                tier=rng.choice(("heavy", "light", None)),
                loaded=rng.random() < 0.7,
                evicts=frozenset(rng.choice(((), ("qwen",), ("gemma",)))),
                rate=rng.choice((None, 5.0, 80.0)),
                held=rng.choice((None, None, Held(owner="a", until=60.0), Held(priority="low"))),
            )
            for i in range(rng.randrange(7))
        ]
        starts = match(jobs, places, 50.0, aging_seconds=20)
        assert starts == match(jobs[::-1], places[::-1], 50.0, aging_seconds=20)
        assert len({s.job.id for s in starts}) == len({s.place.id for s in starts}) == len(starts)
        loads = [s.place.node for s in starts if not s.place.loaded]
        assert len(loads) == len(set(loads))
        for s in starts:
            assert s.place.held is None
            assert not (s.job.weight == "heavy" and s.place.tier == "light")
            assert not s.job.families or s.place.family in s.job.families
            if not s.place.loaded:
                running = {
                    (p.node, p.model) for p in places if p.held or p in [o.place for o in starts]
                } - {(s.place.node, s.place.model)}
                assert not running & {(s.place.node, m) for m in s.place.evicts}
