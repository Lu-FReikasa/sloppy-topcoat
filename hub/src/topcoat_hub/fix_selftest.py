"""Self-tests (D144, D160; amends D103): the hub applies and tests the drafts its runs write,
without a click per draft.

A new draft needs nothing (D160). The scope of an issue covers the drafts that were already
waiting when the hub started: the person gives it by a click on the issue's card (D83), with the
action kinds, the repository, the issue's branches and the expiry all fixed by the hub.

Either way it is "Übernehmen und testen" in the workshop and nothing else: the roll-out stays a
click (D104), push, merge and deploy are never part of it. The checks run on every draft: a draft a
run wrote (not one filed by hand), an admin, a workshop without a network, no secret in the new
text, and everything :meth:`~topcoat_hub.issue_fixes.FixService.apply` checks itself."""

from __future__ import annotations

from typing import Any

from topcoat_hub.releases import mask_secrets

ACTION = "selftest"
DAYS = 3
# templates of the workshop's test runner that are not a test of a fix (a build has its own rules)
BUILD_ONLY = frozenset({"build-node"})


def selftest_branch(number: str) -> str:
    """Names the scope: every draft of the issue gets its own branch ``<this>-<draft>``."""
    from topcoat_hub.issue_fixes import topic_of

    return f"topcoat/{topic_of(number)}"


def selftest_text(number: str, repo: str) -> str:
    """What the mandate stores: the scope as the hub enforces it."""
    return (
        f"Drafts of issue {number} are applied and tested in the workshop ({repo}) on branches "
        f"{selftest_branch(number)}-<draft> without a click per draft. No roll-out, push or merge."
    )


def has_network(config: dict[str, Any] | None) -> bool:
    """Whether a test run of the node's workshop could have a network. The drafts are code a model
    wrote and nobody has read yet: with a network they could send data out (the rule on outbound
    paths), so they wait for the click."""
    runner = ((((config or {}).get("tools") or {}).get("workshop") or {}).get("runner")) or {}
    if not runner.get("network"):
        return False
    return any(t not in BUILD_ONLY for t in runner.get("network_templates") or [])


def refusal(edits: list[dict[str, str]], files: list[dict[str, str]]) -> str | None:
    """Why this draft waits for a click although its issue has the scope."""
    texts = [e.get("new", "") for e in edits] + [f.get("content", "") for f in files]
    old = "\n".join(e.get("old", "") for e in edits)
    for text in texts:
        for line in text.splitlines():
            # a line that only repeats what the file already said adds no secret
            if line not in old and mask_secrets(line) != line:
                return "the new text looks like it holds a secret"
    return None
