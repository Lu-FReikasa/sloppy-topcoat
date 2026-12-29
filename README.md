# Topcoat

**Your home lab, your models, one desktop.** Topcoat is a self-hosted control plane that turns the machines you
already own into one local AI system, and lets that system help you look after them.

[![License: AGPL-3.0-or-later](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue)](LICENSE)

![The Topcoat desktop: a chat that explains why a container restarted, the machines with their load, and a board of tasks](docs/images/desktop.png)

A **hub** keeps the users, conversations, memory and rules. A small **node** on each machine reports what it has, runs
models with [llama.cpp](https://github.com/ggml-org/llama.cpp) and offers a fixed set of tools. You use it all from a
desktop in the browser, in English or German. One machine is enough to start; a gaming PC and an old server make it fun.

[What it does](#what-it-does) · [How it works](#how-it-works) · [Try it](#try-it) · [Status](#status) · [Documentation](#documentation) · [Contributing](#contributing)

## The idea

- **Local first.** Every answer comes from a model on your own hardware. The hub calls no external LLM API. Web
  search and page reading are separate tools with their own rules about what may leave the network.
- **It looks a lot and changes little.** The assistant reads logs, containers and services by itself. A change waits
  for your click on a card that says exactly what will happen.
- **No remote shell.** Nodes run only named actions, checked against a schema and allowed per node. They connect out
  to the hub and open no port on the network, except a single-use socket while a model is copied between two nodes.
- **Claims need evidence.** A finding from a check of your servers links to the tool result behind it.

The name is the idea, too: a fresh coat over the tools you already run, not a replacement for them. The *sloppy* in
the repository name is there to keep us humble.

## What it does

### Ask about your home lab

Ask why something broke. Topcoat reads the logs and settings through the nodes, answers in plain words and keeps
the report with its evidence. Chats go on in the background when you close the browser, and what you ask it to
remember stays in a memory you can read, correct and delete.

![A chat about a photo server that restarted; the report lists two findings, each marked with its live evidence, and a proposal](docs/images/chat.png)

The tools cover Docker, systemd and journal logs, Windows, Unraid, Uptime Kuma, Omada networks, Keycloak and GitHub,
among others. You decide which node offers which.

### Stay in charge

Everything that needs you is in one overview: changes to confirm, questions, finished work and what runs right now.

![The overview with an open card: restart a container, with the reason, the effect, who notices and the way back, and the buttons Run and Refuse](docs/images/overview.png)

### Run models across machines

See the load of every machine; download, copy, load and measure models; and choose which model does which kind of
work. The hub queues requests and picks a node that fits. Nodes can make room when you need the GPU for a game, and
sleep and wake over the network. Other programs can use the same models through an OpenAI-compatible `/v1` API.

![The machines page: two compute nodes with CPU, GPU, RAM and VRAM and what they are working on, and one tool node](docs/images/machines.png)

### Plan and get things done

A case holds tasks, decisions, notes and reports, as a list, a table or a board. Tasks can be handed to Research,
Development or Administration, and the result comes back to the case.

![A board with the columns To do, In progress, In review, Blocked and Done](docs/images/cases.png)

### The seven areas of the desktop

| area | what is in it |
|---|---|
| **Start** | the overview, what runs right now, your chats and their archive; **Incognito**, a chat that leaves nothing behind; **Voice**, to talk instead of type *(experimental)* |
| **Cases** | your cases, all results in one list, and **Research**: longer questions, answered as a report with its sources |
| **Sheets** | chord sheets with transposing, capo, setlists and a stage mode, because the band rehearses on Saturday |
| **Knowledge** | Topcoat's own handbook, readable for you and for the agents, notes about your infrastructure, and what research found out |
| **Homelab** | the machines, their models, and the folders you released on them |
| **Development** | from an issue to a tested change: investigate, plan, write, test, then wait for your click *(experimental)*; also repositories and releases |
| **Settings** | your own settings, and for admins those of the whole system |

![A chord sheet with verse and chorus, and buttons for stage mode, guitar, piano and transposing](docs/images/sheets.png)

The look is a theme: data and CSS, never code; ASCII, shown above, is the default. How the windows stand (free,
tiles, nested, one at a time) is your own choice, with any theme. There is also a small [desktop client](desktop/README.md) for Windows
that lays the whole desktop over your screen with one key *(experimental)*.

<sub>The pictures show the real interface with an invented home lab. `npm run readme-shots` in `web/` draws them again.</sub>

## How it works

```mermaid
flowchart LR
  you["Browser or<br/>desktop client"] -->|HTTPS| hub
  apps["OpenAI-compatible<br/>programs"] -->|"HTTPS /v1"| hub
  subgraph server["Your server"]
    hub["<b>Hub</b><br/>chat, agents, memory,<br/>queue, rights"] --- db[("Postgres<br/>+ pgvector")]
  end
  pc["<b>Compute node</b><br/>llama.cpp on the GPU or CPU"] -->|"outbound WebSocket (TLS)"| hub
  tools["<b>Tool node</b><br/>Docker, logs, network"] -->|"outbound WebSocket (TLS)"| hub
```

The arrows show who opens the connection. The hub sends its requests back through the node's own session, so it never
reaches a model server directly. [docs/OVERVIEW.md](docs/OVERVIEW.md) explains the rest on one page.

| folder | what is in it |
|---|---|
| `hub/` | Python: API, agents, queue, memory (FastAPI, Postgres with pgvector) |
| `node/` | Go: one static binary per machine |
| `web/` | TypeScript: the desktop (React, Vite), served by the hub |
| `desktop/` | Rust: the client for Windows (Tauri) |
| `proto/` | JSON Schemas of the messages between node and hub |
| `deploy/` | Docker Compose files and example settings |

## Try it

You need a Linux machine with Docker for the hub. Nodes run on Windows and Linux. A node can also **pretend**: with
`--fake` it brings an invented 16 GB GPU and three invented models, so you can look around without a graphics card.

```sh
git clone https://github.com/Lu-FReikasa/sloppy-topcoat.git
cd sloppy-topcoat
cp deploy/hub.env.example deploy/hub.env     # then edit it: two secrets (the token: 32+ characters) and the host names
docker compose -f deploy/docker-compose.yml --env-file deploy/hub.env up -d
```

Open `https://<your server>:8443`, sign in with the admin token from `deploy/hub.env` and add your first node.

- **[Quickstart](docs/QUICKSTART.md):** every step with copy-paste commands, from the secrets to a pretend node
- **[Installing nodes](docs/INSTALL-NODE.md):** real GPUs, tool nodes, updates, sleep and wake

## Status

Topcoat is in daily use in one home lab, and it is **not at version 1.0**. Expect rough edges and changes that break
things. Builds of `main` are published for testing; there is no stable release yet.

- **In use:** chat and memory, checks of servers, research, cases, sheets, models across several machines
- **Experimental:** Voice, the desktop client, and Development, which already writes some of Topcoat's own fixes
- **Untested on real hardware:** marked `UNVERIFIED` in the code

Where it is heading is in [docs/VISION.md](docs/VISION.md): a direction, not a promise.

## Documentation

- [docs/README.md](docs/README.md): all pages, and which one wins when two disagree
- [docs/OVERVIEW.md](docs/OVERVIEW.md): how the parts fit together
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): the decisions and their reasons
- [docs/PROTOCOL.md](docs/PROTOCOL.md) and [docs/HUB-API.md](docs/HUB-API.md): between node and hub, and the web API

## Contributing

Help is welcome, from people and from their agents. Start with
[issue #1](https://github.com/Lu-FReikasa/sloppy-topcoat/issues/1), then [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for
the setup and [CLAUDE.md](CLAUDE.md) for the rules that apply to everyone. Found something odd? Open an issue.

## License

GNU Affero General Public License v3.0 or later, see [LICENSE](LICENSE). If you run a modified hub for other people
over a network, you must offer them the source of your modified version (AGPL section 13).
