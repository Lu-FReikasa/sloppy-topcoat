"""The typed answers of the repositories API (``api/dev_repos.py``).

A step in a workshop (branches, branch, merge, publish, pull) answers what the dev node sent back
(node ``internal/workshop/local.go``). Its model names the fields the node writes and keeps
anything else, all of them optional: a node of another version may write fewer or more, and its
answer must not turn into an error. Those routes use ``response_model_exclude_unset``, so a field
the node did not send stays absent."""

from typing import Any, Literal

from pydantic import ConfigDict

from topcoat_hub.api.answers import Answer


class Repo(Answer):
    """A registered repository (``devrepos.view``); the token is never part of it."""

    id: str
    kind: str
    node_id: str | None
    upstream_id: str | None
    name: str
    full_name: str
    default_branch: str
    mode: str
    test_template: str
    token_set: bool
    state: dict[str, Any] | None
    checked_at: str | None
    created_at: str | None


class CloneRunning(Answer):
    """A local clone that is still being made: the same request again waits for it."""

    running: Literal[True]
    name: str


class ListedRepo(Repo):
    node: str | None
    clones: list[str]


class DevNode(Answer):
    id: str
    name: str
    online: bool


class RepoList(Answer):
    repos: list[ListedRepo]
    modes: list[str]
    templates: list[str]
    nodes: list[DevNode]


class WorkshopStep(Answer):
    """What a dev node answered to a step on a local repository."""

    model_config = ConfigDict(extra="allow")

    repo: str | None = None
    default_branch: str | None = None
    branches: list[Any] | None = None
    branch: str | None = None
    created: bool | None = None
    merged: bool | None = None
    published: bool | None = None
    updated: bool | None = None
    fast_forward: bool | None = None
    into: str | None = None
    commit: str | None = None
    conflicts: list[Any] | None = None
    reason: str | None = None
