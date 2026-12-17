"""The self-test scope of an issue (fix_selftest.py, D144)."""

from topcoat_hub import fix_selftest


def test_network_blocks_the_self_test() -> None:
    def node(runner: dict[str, object]) -> dict[str, object]:
        return {"tools": {"workshop": {"runner": runner}}}

    assert not fix_selftest.has_network(None)
    assert not fix_selftest.has_network(node({"type": "docker"}))
    build = node({"network": "pkg", "network_templates": ["build-node"]})
    assert not fix_selftest.has_network(build)
    assert fix_selftest.has_network(node({"network": "pkg", "network_templates": ["pytest"]}))


def test_a_new_secret_waits_for_the_click() -> None:
    line = 'password = "hunter2hunter2"\n'
    assert fix_selftest.refusal([], [{"path": "hub/x.py", "content": line}]) is not None
    # quoted unchanged from the file: nothing new
    assert (
        fix_selftest.refusal([{"path": "hub/x.py", "old": line, "new": line + "x = 1\n"}], [])
        is None
    )
    assert fix_selftest.refusal([], [{"path": "hub/x.py", "content": "x = 1\n"}]) is None
