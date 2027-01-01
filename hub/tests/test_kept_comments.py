from topcoat_hub.kept_comments import kept

OLD = """/** Scrolls an element into view, gliding only
 *  when asked. */
export function glideTo(el) {
  el.scroll(reducedMotion() ? 1 : 2);
}
"""


def test_the_comment_of_a_rewritten_function_stays() -> None:
    new = """/** How fast. */
export function scrollBehavior() {}

export function glideTo(el) {
  el.scroll(scrollBehavior());
}
"""
    out = kept(OLD, new)
    assert "gliding only\n *  when asked. */\nexport function glideTo" in out
    assert out.count("/** How fast. */") == 1 and out.endswith("}\n")


def test_a_comment_the_model_wrote_or_a_removed_function_stays_as_answered() -> None:
    own = "// new words\nexport function glideTo(el) {}\n"
    assert kept(OLD, own) == own
    assert kept(OLD, "const a = 1;\n") == "const a = 1;\n"


def test_a_python_comment_above_decorators_stays() -> None:
    old = "# why cached\n@cache\ndef f():\n    return 1\n"
    assert kept(old, "@cache\ndef f():\n    return 2\n") == old.replace("1", "2")
