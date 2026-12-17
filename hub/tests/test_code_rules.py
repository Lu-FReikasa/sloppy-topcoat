"""Code rules after "Power of Ten" (code_rules): long functions, open loops, swallowed excepts;
a draft is held only to what it added, the hub's code to its baseline."""

from collections import Counter

from topcoat_hub import code_rules as cr


def _fn(name: str, lines: int, doc: bool = False) -> str:
    body = '    """Doc\n    over two lines."""\n' if doc else ""
    body += "".join(f"    x{i} = {i}\n" for i in range(lines - 1))
    return f"def {name}():\n{body}"


def test_a_function_over_the_limit_is_named_with_its_length() -> None:
    found = cr.problems("a.py", _fn("short", cr.MAX_LINES) + _fn("long", cr.MAX_LINES + 1))
    assert [(p.rule, p.where, p.length) for p in found] == [
        ("long-function", "long", cr.MAX_LINES + 1)
    ]


def test_the_docstring_does_not_count() -> None:
    # MAX_LINES lines of code plus a two-line docstring
    assert cr.problems("a.py", _fn("f", cr.MAX_LINES, doc=True)) == []


def test_methods_are_named_by_their_class() -> None:
    text = "class C:\n" + "".join("    " + line + "\n" for line in _fn("m", 70).splitlines())
    assert [p.where for p in cr.problems("a.py", text)] == ["C.m"]


def test_an_open_loop_needs_a_comment_that_says_what_ends_it() -> None:
    bare = "def f():\n    while True:\n        break\n"
    said = "def f():\n    while True:  # ends when the stream closes\n        break\n"
    assert [(p.rule, p.where) for p in cr.problems("a.py", bare)] == [("open-loop", "f")]
    assert cr.problems("a.py", said) == []
    assert cr.problems("a.py", "def f(n):\n    while n:\n        n -= 1\n") == []


def test_a_broad_except_must_raise_log_or_say_why() -> None:
    def h(body: str, head: str = "except Exception:") -> str:
        return f"def f():\n    try:\n        g()\n    {head}\n        {body}\n"

    assert [p.rule for p in cr.problems("a.py", h("pass"))] == ["broad-except"]
    assert [p.rule for p in cr.problems("a.py", h("return []", "except:"))] == ["broad-except"]
    assert cr.problems("a.py", h("raise")) == []
    assert cr.problems("a.py", h("log.warning('x')")) == []
    assert cr.problems("a.py", h("self._logger.exception('x')")) == []
    assert (
        cr.problems("a.py", h("pass", "except Exception:  # best effort, the next run retries"))
        == []
    )
    assert cr.problems("a.py", h("pass", "except ValueError:")) == []
    assert [p.rule for p in cr.problems("a.py", h("pass", "except (OSError, Exception):"))] == [
        "broad-except"
    ]


def test_non_python_and_broken_files_have_no_findings() -> None:
    assert cr.problems("a.ts", "while (true) {}") == []
    assert cr.problems("a.py", "def f(:\n") == []


def test_a_draft_is_held_only_to_what_it_added() -> None:
    before = "def f():\n    try:\n        g()\n    except Exception:\n        pass\n"
    after = before + "\n\ndef h():\n    while True:\n        break\n"
    found = cr.new_problems("a.py", after, before)
    assert len(found) == 1 and "a.py:9: 'while True' in h" in found[0]
    assert cr.new_problems("a.py", before, None)[0].startswith("a.py:4: broad 'except' in f")


def test_a_long_function_may_grow_a_little_but_not_much() -> None:
    before = _fn("f", 80)
    assert cr.new_problems("a.py", _fn("f", 80 + cr.GROWTH), before) == []
    grown = cr.new_problems("a.py", _fn("f", 81 + cr.GROWTH), before)
    assert len(grown) == 1 and f"has {81 + cr.GROWTH} lines" in grown[0]


def test_the_baseline_counts_each_listed_finding_once() -> None:
    text = "def f():\n" + "".join(
        "    try:\n        g()\n    except Exception:\n        pass\n" for _ in range(2)
    )
    found = cr.problems("a.py", text)
    key = "a.py: broad-except f"
    assert len(cr.over(found, Counter({key: 2}), {})) == 0
    assert len(cr.over(found, Counter({key: 1}), {})) == 1
