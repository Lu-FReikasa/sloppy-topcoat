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
