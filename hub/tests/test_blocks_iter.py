"""iter_blocks: the one walk over a program's nested blocks (#615)."""


def test_iter_blocks_walks_every_nested_stack_in_reading_order() -> None:
    """#615: the one walk over C-shaped blocks (if, repeat_until, for_each, parallel lanes)."""
    from topcoat_hub.blocks.program import iter_blocks

    stack = [
        {"b": "ask", "out": "a"},
        {
            "b": "if",
            "then": [{"b": "ask", "out": "t"}],
            "else": [{"b": "repeat_until", "stack": [{"b": "ask", "out": "r"}]}],
        },
        {
            "b": "parallel",
            "lanes": [[{"b": "ask", "out": "l1"}], [{"b": "ask", "out": "l2"}], "bad"],
        },
        {"b": "for_each", "into": "all", "stack": [{"b": "ask", "out": "f"}]},
    ]
    seen = [b.get("out") or b["b"] for b in iter_blocks(stack)]
    assert seen == ["a", "if", "t", "repeat_until", "r", "parallel", "l1", "l2", "for_each", "f"]


def test_the_readers_on_iter_blocks_answer_as_their_own_walks_did() -> None:
    """#615 review: the readers moved onto iter_blocks keep their answers and their order. The
    expected values are what the hand walks on main gave for this stack; ``written`` names a
    for_each's ``into`` after the loop block's own ``out`` and before its inner blocks' names."""
    from topcoat_hub.blocks import engine, program

    stack = [
        {"b": "ask", "out": "a", "role": "r1"},
        {"b": "tool", "ref": "t1", "out": "x"},
        {
            "b": "if",
            "then": [{"b": "agent", "out": "t", "role": "r2"}],
            "else": [
                {"b": "file_report", "n": 1},
                {"b": "repeat_until", "stack": [{"b": "ask", "out": "r", "role": "r1"}]},
            ],
        },
        {
            "b": "parallel",
            "lanes": [
                [{"b": "pool", "parts": "pp", "out": "po"}],
                [{"b": "agent", "out": "l2"}, {"b": "file_report", "n": 2}],
            ],
        },
        {
            "b": "for_each",
            "as": "item",
            "into": "all",
            "out": "fo",
            "stack": [
                {"b": "for_each", "as": "inner", "stack": [{"b": "ask", "out": "in"}]},
                {"b": "file_report", "n": 3},
            ],
        },
    ]
    assert program.written(stack) == ["a", "x", "t1", "t", "r", "po", "pp", "l2", "fo", "all", "in"]
    assert program.loop_names(stack) == ["item", "inner"]
    assert [b["out"] for b in program._agents(stack)] == ["t", "l2"]
    assert [b["n"] for b in engine._file_blocks(stack)] == [3, 2, 1]
    assert program.roles({"stack": stack}) == ["r1", "r2"]
    swapped = program.with_roles({"stack": stack}, {"r1": "m@node-b"})
    picks = [b.get("pick") for b in program.iter_blocks(swapped["stack"]) if b.get("role")]
    assert picks == [{"fixed": "m@node-b"}, None, {"fixed": "m@node-b"}]
    assert "pick" not in stack[0]  # with_roles works on a copy
