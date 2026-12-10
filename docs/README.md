# Documentation

Which page to open, and which one wins when two disagree.

| you want to know | open | status |
|---|---|---|
| how the parts fit together today | [OVERVIEW.md](OVERVIEW.md) | current; wins over an old decision |
| what we build, goals, constraints | [SPEC.md](SPEC.md) | stable |
| where this is heading | [VISION.md](VISION.md) | direction, no commitment |
| why something is the way it is | [ARCHITECTURE.md](ARCHITECTURE.md) and [decisions/](decisions) | history; a removed or replaced decision says so |
| which model and node runs a job (target) | [SCHEDULING.md](SCHEDULING.md), [SCHEDULING-CHECKS.md](SCHEDULING-CHECKS.md) | decided; queue and record built, table and chains not (D85 to D90, D94, D95) |
| the node ↔ hub protocol | [PROTOCOL.md](PROTOCOL.md) (the schemas in `proto/` win) | current |
| what the hub does on top, and its web API | [HUB-API.md](HUB-API.md) | current |
| applications, inbox, hand-over, incognito, one home for settings | [PLATFORM.md](PLATFORM.md) | partly built; its flow parts are history (see its top and last section) |
| the desktop and its programs | [DESKTOP.md](DESKTOP.md), [THEMES.md](THEMES.md) | current |
| block programs (functions of a program) | [BLOCKS.md](BLOCKS.md) | built, with the editor |
| the program Sheets (chord sheets, capo, transposition, its research) | [SHEETS.md](SHEETS.md) | current |
| how Development works on an issue (investigate, plan, steps, test, roll-out) | [PIPELINE.md](PIPELINE.md) | current |
| working local-first: what the local agents do, the brief for Claude, mockups, the local review | [WORKFLOW-LOCAL.md](WORKFLOW-LOCAL.md) | current |
| the assistant reading Topcoat itself | [TOPCOAT-SELF-TOOL.md](TOPCOAT-SELF-TOOL.md) | prototype |
| measuring a running hub | [EVAL.md](EVAL.md) | tool for the owner |
| trying it, installing nodes | [QUICKSTART.md](QUICKSTART.md), [INSTALL-NODE.md](INSTALL-NODE.md) | current |
| developing, testing, releasing | [DEVELOPMENT.md](DEVELOPMENT.md) | current |
| every hub setting (environment variable, default, meaning) | [SETTINGS.md](SETTINGS.md) | generated from `config.py` |

Plans, task briefs, hand-overs, measurements and the roadmap are kept outside the repository, in the
maintainer's private docs folder. A comment that names "brief X" or "the roadmap" points there.

Rules for anyone working here: [../CLAUDE.md](../CLAUDE.md).
