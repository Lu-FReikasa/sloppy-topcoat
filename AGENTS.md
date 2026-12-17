# AGENTS.md: house rules for code agents

For any agent that writes code here, including Topcoat's own local fix pipeline, which shows this file
next to the code of a step. Short on purpose: the conventions, the connections and the don'ts.
A folder may have its own `AGENTS.md`; the nearest one adds to this one.

## The parts and how they connect
- `hub/` (Python 3.12, FastAPI, SQLAlchemy, Postgres + pgvector): the centre. Code in
  `hub/src/topcoat_hub/`, tests in `hub/tests/`.
- `node/` (Go): runs on each machine, connects outbound to the hub over one WebSocket, runs only
  named, schema-validated actions. Protocol: `proto/` (JSON Schema) and `docs/PROTOCOL.md`.
- `web/` (TypeScript, React): the GUI. Strings in `web/src/i18n/en.json` and `de.json`.
- `desktop/`: the desktop overlay (Tauri) around the web GUI.
- Models run in `llama-server` on the nodes; the hub reaches them only through the node session.

## Conventions (hub)
- A module logs with `log = logging.getLogger(__name__)` (never `logger`, never `print`).
- Tests: `hub/tests/test_<module>.py`, plain functions `test_<what happens>`, async tests need no
  marker (`asyncio_mode = "auto"`). Fake nodes: `tests/fakenode.py` (`FakeNode`, `eventually`).
- Test behaviour, not source text: never assert that a file contains a string.
- Every DB row that belongs to a person has a `user_id`; every query filters by it.
- A new GUI string goes into both catalogues (`en.json`, `de.json`) under the same key.
- Comments say why, not what. A dated comment (`live 2026-12-16: ...`) records the case that
  made the code so; keep it when you change the code nearby.

## Adding a hub tool for the agents (pattern: `hub/src/topcoat_hub/kb_tools.py`, `wiki_tools.py`)
- A module with a class on a virtual node (its own fixed UUID, e.g. `KB_NODE_ID`) and two methods:
  `offer(caller)` lists the tools this caller may use, `run_tool(caller, capability, input)` runs
  one and refuses a caller `offer` would not list (the second gate).
- Wire it in `agent_service.py` (`ToolsAdapter.__init__` argument, `_available` adds `offer`, the
  run path checks the node id) and in `main.py` where `ToolsAdapter` is built.
- Name its group in `tool_groups.py` and in the contract of each application that may use it
  (`proto/agents/<app>.json`); the group's label goes into `web/src/i18n/en.json` and `de.json`.
- Tests next to it (`hub/tests/test_kb_tools.py`): the tool answers, another application is refused.

## Code rules (checked: `hub/src/topcoat_hub/code_rules.py`)
- A function has at most 60 lines. Add a new function instead of growing a long one.
- `while True` says in a comment on its line what ends it (a count, a deadline, a closed stream).
- `except Exception` re-raises, logs, or says in a comment on its line why swallowing is right.
  A failure is never reported as an empty result ("nothing found", "ok").
- Every loop that waits for a model, a node or the network has a count and a deadline.

## Don'ts
- No real host names, IP addresses or user names in code, tests or docs. Node names in code come
  from settings or the database, never as a literal (a hard-wired node name broke 2.58).
- No secrets in the repository; configuration ships as `*.example`.
- No calls to external LLM APIs from the hub; no new outbound network path without a decision.
- No generic shell on a node; a new node capability is a named action with a schema.
- Do not invent names: use only functions, attributes and fields the code you are shown has. When
  something is missing, say so instead of guessing (`NodeEvent.created_at` does not exist, it is `ts`).
- Do not import what you do not use; do not use what you did not import.
- No fixed `sleep` to wait for something in a test; wait for what only the real answer shows.

## Before you are done
- `make lint` (ruff, mypy baseline, code rules) and the tests of the changed modules are green.
- A protocol change starts in `proto/` and bumps the version when it breaks.
