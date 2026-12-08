"""The typed answers of the identity view (``api/identity.py``): the hub's reading of a
``keycloak.snapshot`` (``identity.build``) per source node, and why a person can or cannot use an
app (``identity.explain``). Every text in it went through ``identity._s`` on the way in."""

from topcoat_hub.api.answers import Answer


class SourceNode(Answer):
    id: str
    name: str


class SourceError(Answer):
    code: str
    message: str


class Via(Answer):
    group: str
    member_of: str
    kind: str  # role: a role mapping of the group; configured: the admin's note


class PersonApp(Answer):
    app: str
    roles: list[str]
    via: list[Via]
    name: str
    known_app: bool


class Person(Answer):
    id: str
    username: str
    name: str
    enabled: bool
    source: str
    groups: list[str]
    apps: list[PersonApp]


class Opens(Answer):
    app: str
    roles: list[str]
    via_group: str
    kind: str


class Group(Answer):
    id: str
    path: str
    name: str
    members: int
    members_ok: bool
    realm_roles: list[str]
    opens: list[Opens]


class App(Answer):
    client_id: str
    name: str
    enabled: bool
    builtin: bool
    url: str
    roles: list[str]
    known_app: bool
    people: int
    people_enabled: int
    groups: list[str]
    configured_groups: list[str]


class Source(Answer):
    """One source node: its look, or ``error`` when it could not be read (then the look's keys are
    absent; the routes answer with ``response_model_exclude_unset``)."""

    node: SourceNode
    error: SourceError | None = None
    realm: str | None = None
    node_taken_at: str | None = None
    people: list[Person] | None = None
    groups: list[Group] | None = None
    apps: list[App] | None = None
    notes: list[str] | None = None
    read_at: float | None = None  # epoch seconds
    age_seconds: int | None = None
    cached: bool | None = None


class IdentityView(Answer):
    sources: list[Source]
    app_groups: dict[str, list[str]]


class Explained(Answer):
    """Per source: found or not, and if found why the person can or cannot use the app; the keys
    of the other case are absent."""

    node: str
    found: bool
    people_matching: list[str] | None = None
    apps_matching: list[str] | None = None
    person: str | None = None
    app: str | None = None
    enabled_user: bool | None = None
    enabled_app: bool | None = None
    has_access: bool | None = None
    member_of: list[str] | None = None
    roles: list[str] | None = None
    via: list[Via] | None = None
    why_not: str | None = None
    groups_that_would_open_it: list[str] | None = None


class Explanations(Answer):
    results: list[Explained]


class AppGroups(Answer):
    app_groups: dict[str, list[str]]
