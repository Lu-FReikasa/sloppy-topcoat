# Hub settings

Generated from `hub/src/topcoat_hub/config.py` by `hub/scripts/settings_reference.py`; do not
edit by hand (run the script after changing a setting, the hub's tests fail until the file
matches).

Every setting is an environment variable with the prefix `TOPCOAT_` (or a line in the hub's `.env`).
Settings that `config.py` keeps together share a table. `<repo>` is the checkout (or the image's
application directory); an empty path or string means the feature it names is off unless the text
says otherwise.

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_DATABASE_URL` | `str` | `postgresql+psycopg://topcoat:topcoat@localhost:5432/topcoat` | SQLAlchemy URL, psycopg 3 driver (used for both async app and sync Alembic). |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_DEV_ADMIN_TOKEN` | `str` | `""` | Dev-only authentication: a static bearer token that maps to the seeded dev admin. Empty means "no GUI access at all". Replaced by OIDC in stage 5. |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_PROTO_ROOT` | `Path` | `<repo>/proto` | Directory holding the JSON Schemas of every protocol version (proto/v1, ...). |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_WEB_DIST` | `Path` | `<repo>/web/dist` | Built web GUI (web/dist). Served under / when the directory exists. |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_TLS_MODE` | `Literal["auto", "files", "off"]` | `auto` | TLS (ARCHITECTURE D11, hub/src/topcoat_hub/tls.py): auto \| files \| off. |
| `TOPCOAT_TLS_DIR` | `Path` | `<repo>/hub/.tls` | auto: where the hub CA and server certificate live (a volume in the container). |
| `TOPCOAT_SECRET_DIR` | `Path \| None` | `unset` | where secrets.key lives (tokens of registered repositories are sealed with it); empty = next to the hub CA in tls_dir, which is a volume that survives updates |
| `TOPCOAT_TLS_HOSTNAMES` | `str` | `""` | auto: comma-separated DNS names / IPs the nodes use to reach the hub. |
| `TOPCOAT_TLS_CERT_FILE` | `Path \| None` | `unset` | files: admin-provided certificate (chain) and key; optional CA for pairing commands. |
| `TOPCOAT_TLS_KEY_FILE` | `Path \| None` | `unset` |  |
| `TOPCOAT_TLS_CA_FILE` | `Path \| None` | `unset` |  |
| `TOPCOAT_PUBLIC_URL` | `str` | `""` | URL shown in pairing commands (e.g. the reverse proxy's https URL). Empty: the GUI uses the address it was opened with. |
| `TOPCOAT_OIDC_ISSUER` | `str` | `""` | Sign-in with OIDC (D130): the hub is a confidential client of this issuer (e.g. a Keycloak realm, https://auth.example.lan/realms/topcoat). Empty: no OIDC, the token sign-in stays. With an issuer, public_url must be the https address the browser uses (redirect URI, Origin). |
| `TOPCOAT_OIDC_CLIENT_ID` | `str` | `topcoat-hub` |  |
| `TOPCOAT_OIDC_CLIENT_SECRET_FILE` | `Path \| None` | `unset` | the client secret, read from this file (never the value itself in the environment) |
| `TOPCOAT_OIDC_CA_FILE` | `Path \| None` | `unset` | a CA bundle for the issuer's certificate (a LAN CA); empty: the system's |
| `TOPCOAT_OIDC_ADMIN_ROLE` | `str` | `topcoat-admin` | client roles in the ID token: the admin role makes an admin, the user role a person; a token with neither is refused (403) |
| `TOPCOAT_OIDC_USER_ROLE` | `str` | `topcoat-user` |  |
| `TOPCOAT_OIDC_ADMIN_SUBJECT` | `str` | `""` | The issuer's `sub` of the person who owns the existing admin row (or "&lt;iss&gt; &lt;sub&gt;"), by hand. Only this subject is linked to it; without the setting an admin sign-in gets a new row. |
| `TOPCOAT_SESSION_IDLE_HOURS` | `float` | `12` | how long a sign-in lasts: hours without a request, and days at most |
| `TOPCOAT_SESSION_MAX_DAYS` | `float` | `7` |  |
| `TOPCOAT_HOST` | `str` | `0.0.0.0` | Listen address of `python -m topcoat_hub.serve`. |
| `TOPCOAT_PORT` | `int` | `8443` |  |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_UPDATE_DIR` | `Path \| None` | `unset` | Signed update channel for the nodes (E2-06, D50). Empty update_dir switches the channel off. The hub only distributes: nodes verify against the keys built into their own program. |
| `TOPCOAT_UPDATE_PUBKEYS` | `str` | `""` | Optional: comma-separated base64 ed25519 public keys. With them the hub also refuses an upload that no key signed (the same keys the nodes are built with). |
| `TOPCOAT_UPDATE_KEEP` | `int` | `2` | How many releases per channel and platform are kept (the newest ones). |
| `TOPCOAT_RELEASE_DIR` | `Path \| None` | `unset` | Where the artifacts of the build service wait for the admin's signature (NS-01). Empty: below `update_dir`, in `.builds`. Without either, the Releases page is switched off. |
| `TOPCOAT_ROLLOUT_NODE` | `str` | `""` | The node on the production host that rolls the hub out (hub.update, NS-01 phase 5). Empty: no roll-out from the page. |
| `TOPCOAT_RELEASE_STEP_TIMEOUT_SECONDS` | `float` | `1800` | How long a build step may take (a node build compiles two platforms). |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_PAIRING_CODE_TTL_SECONDS` | `int` | `900` |  |
| `TOPCOAT_ACTION_TIMEOUT_SECONDS` | `float` | `30` |  |
| `TOPCOAT_SHUTDOWN_GRACE_SECONDS` | `float` | `3` | on shutdown, fire-and-forget work (note extraction, a started run) may finish for this long; what is left is cancelled and awaited before the database engine is disposed |
| `TOPCOAT_HELLO_TIMEOUT_SECONDS` | `float` | `10` |  |
| `TOPCOAT_MODEL_TRANSFER_TIMEOUT_SECONDS` | `float` | `900` | a direct model transfer (E2-07) that reports no progress for this long fails with "timeout" |
| `TOPCOAT_HEARTBEAT_INTERVAL_SECONDS` | `int` | `10` |  |
| `TOPCOAT_SSE_KEEPALIVE_SECONDS` | `float` | `2` | the GUI counts the hub as lost after 5 s without a byte on its stream (web/src/api/sse.ts, LOST_AFTER_MS), so a quiet stream must send a comment well within that |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_GATEWAY_LOAD_MB_PER_SECOND` | `float` | `400` | Model gateway (/v1, E1-05). Which node and model do which work is decided by the table of applications of the node policy (the GUI, model_resolver.py). The variables that used to steer it (legacy_policy.LEGACY_ENV: TOPCOAT_CHAT_NODE_CHAIN, TOPCOAT_GATEWAY_NODE_ORDER, TOPCOAT_GATEWAY_BACKGROUND_NODES, TOPCOAT_GATEWAY_BACKGROUND_MODEL, TOPCOAT_MEMORY_MODEL, TOPCOAT_REVIEW_MODEL) are read once at start and turned into rows of the table (legacy_policy.convert); they are not settings any more. Node choice by time: how fast a model comes off the disk (MB/s, a rough default) and how long a typical reply is (tokens); used only when every candidate has a measured speed. |
| `TOPCOAT_HANDOFF_ENABLED` | `bool` | `true` | Hand-over of heavy chat requests to the task queue (only when the person asks for it). |
| `TOPCOAT_SECRETARY_ROUTING` | `bool` | `true` | The secretary (D112, issue #36): in Chat, one model call decides from the contracts whether the assistant answers itself, hands a reading task on to an employee, or says how far the tasks it handed on are. Cost: that decision is one extra (short) model call before every Chat answer, so each turn waits for it; plain acknowledgements (thanks, ok) skip it. Set TOPCOAT_SECRETARY_ROUTING=false to answer every Chat message directly. |
| `TOPCOAT_AKTEN_FILE_MODELS` | `str` | `qwen4-35b-a3b-ud-iq4_xs` | D138 step 5: a turn is filed into its Ablage or Akte only by a model that passed the bar (nine turns in ten, scripts/dev/akten_routing.py); any other model only suggests the place and the person confirms with one click. ``akten_file_models``: the models that passed, comma separated, each a model name or a family (model_profiles.family_of). When the chat runs on another model, one of these files the turn afterwards, once it is loaded and free; a turn that just ended may wake the node whose house model it is, if that fell asleep by itself (akten_sorter.py). Measured 2026-12-22 on 173 turns: Qwen4-35B-A3B 92 %, Gemma 4 26B 83 %, Qwen3.5-9B 83 %. TOPCOAT_AKTEN_FILE_TURNS=true files with every model. |
| `TOPCOAT_AKTEN_FILE_TURNS` | `bool` | `false` | D138 step 5: true files every routed turn into its Akte, whatever model routed it. |
| `TOPCOAT_REVIEW_ENABLED` | `bool` | `true` | The second look: a model other than the author reads answers of the last ``review_hours``. |
| `TOPCOAT_REACTIONS_ENABLED` | `bool` | `true` | a plain acknowledgement (thanks, ok) is answered with an emoji, not a text block |
| `TOPCOAT_REVIEW_BEFORE_ANSWER_TOOLS` | `str` | `repo.test_start,repo.apply_patch` | A second model reads the agent's draft BEFORE it goes out when the task used one of these tools (comma separated; empty = off): slow (the reviewer is the slow node), for work where a wrong answer costs most. |
| `TOPCOAT_PRECHECK_TIMEOUT_SECONDS` | `float` | `240` |  |
| `TOPCOAT_REVIEW_HOURS` | `int` | `24` |  |
| `TOPCOAT_REVIEW_CATCHUP_MINUTES` | `int` | `30` | the scheduled look reads only answers of the last ``review_catchup_minutes`` and does not dig through the chats from before a start (0 = every answer of ``review_hours``) |
| `TOPCOAT_REVIEW_BATCH` | `int` | `3` |  |
| `TOPCOAT_REVIEW_TICK_SECONDS` | `float` | `0` | 0 = no clock: answers are reviewed when a chat is finished (``ChatDigester``). A value &gt; 0 adds the old fixed-interval look on top. |
| `TOPCOAT_REVIEW_SCHEDULED` | `bool` | `false` | a model reads answers on its own (the scheduled look, also when a chat rests). Off since 2026-11-14: the hub checks citations without a model, a model reads when the person asks |
| `TOPCOAT_CHAT_DIGEST_ENABLED` | `bool` | `true` | The two looks at a finished chat: the author writes a summary, another model reads chat and summary and learns what the author did not. Event-driven: a chat counts as finished when it rested ``chat_digest_idle_seconds``; nothing runs on a clock. |
| `TOPCOAT_CHAT_DIGEST_IDLE_SECONDS` | `float` | `600` |  |
| `TOPCOAT_CHAT_DIGEST_MIN_MESSAGES` | `int` | `4` |  |
| `TOPCOAT_CHAT_DIGEST_MAX_LEARNED` | `int` | `3` |  |
| `TOPCOAT_CHAT_DIGEST_CATCHUP_HOURS` | `int` | `48` | after a restart: unfinished chats of this age are done |
| `TOPCOAT_CHAT_DIGEST_CATCHUP_MAX` | `int` | `10` |  |
| `TOPCOAT_MAIN_THREAD_ENABLED` | `bool` | `false` | One continuous conversation (user area): the hub cuts it into segments by rests of ``segment_idle_seconds`` (event-driven, no timer); a new segment starts from the hand-over of the last closed one plus up to ``segment_recall_max`` older segments that fit the question. |
| `TOPCOAT_SEGMENT_IDLE_SECONDS` | `float` | `1200` |  |
| `TOPCOAT_SEGMENT_RECALL_MAX` | `int` | `2` |  |
| `TOPCOAT_GATEWAY_TYPICAL_REPLY_TOKENS` | `int` | `300` |  |
| `TOPCOAT_GATEWAY_MAX_REQUEST_BYTES` | `int` | `1048576` |  |
| `TOPCOAT_GATEWAY_LOAD_TIMEOUT_SECONDS` | `float` | `600` | Loading a model can take minutes (large GGUF from a slow disk). |
| `TOPCOAT_GATEWAY_KEEP_LOADED_SECONDS` | `float` | `120` | a model unused for this long is idle: background work may unload it (max_loaded) |
| `TOPCOAT_GATEWAY_LOAD_BUFFER_PERCENT` | `float` | `20` | a model is loaded only when its size plus this share of its size (percent) fits into the node's free memory; otherwise idle models are unloaded (least recently used first) or the load waits |
| `TOPCOAT_GATEWAY_MIN_FREE_RAM_MB` | `float` | `2048` | a node with less free RAM than this loads no model at all (idle models are unloaded first) |
| `TOPCOAT_GATEWAY_FIRST_BYTE_TIMEOUT_SECONDS` | `float` | `300` | First bytes of an answer: prompt processing of a long context runs before them. |
| `TOPCOAT_GATEWAY_BACKGROUND_FIRST_BYTE_TIMEOUT_SECONDS` | `float` | `1200` | background work (summaries, care) may wait longer: a big model on a slow node reads a long prompt for minutes, and nobody is waiting for the answer |
| `TOPCOAT_GATEWAY_IDLE_TIMEOUT_SECONDS` | `float` | `120` | Pause between two parts of a streamed answer before the hub gives up. |
| `TOPCOAT_GATEWAY_PAUSE_TIMEOUT_SECONDS` | `float` | `3600` | how long an answer may stand still while its node says it is paused for local use (D24); the node unloads its models after its own limit (config.yield) and ends the stream then |
| `TOPCOAT_TOOL_TIMEOUT_SECONDS` | `float` | `45` | Tool nodes (E2-04): how long the hub waits for a capability call, and how much of a call's output the audit log keeps (0 = none; the caller always gets the whole output). |
| `TOPCOAT_TOOL_RECONNECT_WAIT_SECONDS` | `float` | `10` | A read call whose node dropped its session a moment ago waits this long for the node to be back and is then asked once more (#397); 0 = never wait. |
| `TOPCOAT_SEARCH_MIN_INTERVAL_SECONDS` | `float` | `3` | The web.search gate (search_gate.py): searches of all runs go out one at a time with this gap, so a search engine does not take a burst for a bot and block the hub's address; an answer is kept this long for the same query; a failed or degraded search (its main engine blocked) is asked again after these waits (comma separated, seconds) instead of being dropped. |
| `TOPCOAT_SEARCH_CACHE_SECONDS` | `float` | `21600` |  |
| `TOPCOAT_SEARCH_RETRY_WAITS` | `str` | `30,60,120,240` |  |
| `TOPCOAT_SEARCH_MAIN_ENGINES` | `str` | `google cse` | the engines whose outage makes a search "degraded" (asked again after a wait) |
| `TOPCOAT_SEARCH_MARK_ENGINES` | `str` | `braveapi` | a report says that it is incomplete when a search of its run ran without one of these engines (comma separated); unlike the main engines this makes no search wait |
| `TOPCOAT_TOOL_AUDIT_OUTPUT_BYTES` | `int` | `16384` |  |
| `TOPCOAT_RETENTION_NODE_EVENTS_DAYS` | `int` | `90` | Old rows leave the tables that only grow (retention.py): what the nodes reported, and the audit log of capability calls. 0 days = keep for ever; the tick is how often the hub looks (0 = never on its own). |
| `TOPCOAT_RETENTION_TOOL_CALLS_DAYS` | `int` | `365` |  |
| `TOPCOAT_RETENTION_NODE_BENCHMARKS_DAYS` | `int` | `365` | node benchmark history (pp/tg per run): the newest one with a speed per node and model always stays, it is what the gateway estimates with (#607) |
| `TOPCOAT_RETENTION_LAB_DIGESTS_DAYS` | `int` | `30` | the person's lab digests (D133): their findings that led to a proposal live on in it |
| `TOPCOAT_RETENTION_BLOCK_STEPS_DAYS` | `int` | `30` | what each step of a block program asked its model and got back (block_steps.py) |
| `TOPCOAT_RETENTION_TICK_SECONDS` | `float` | `21600` |  |
| `TOPCOAT_INVENTORY_INTERVAL_SECONDS` | `float` | `300` | The inventory of what runs on the nodes (E3-10): how often each connected node is read (0 = only on demand), how long a container or service that vanished stays listed as gone. A look older than three intervals is shown as stale, never as current. |
| `TOPCOAT_INVENTORY_GONE_DAYS` | `int` | `14` |  |
| `TOPCOAT_SYSTEM_UPDATES_INTERVAL_SECONDS` | `float` | `3600` | how often a node with system.updates is read for pending updates (D159); 0 = on demand |
| `TOPCOAT_SELF_TOOL_ENABLED` | `bool` | `true` | Topcoat as a tool of the assistant (read-only: guide, own chats, own settings, servers, admin-only config). False switches it off for the whole hub; users also switch it per conversation with the tool group "topcoat". |
| `TOPCOAT_IDENTITY_CACHE_SECONDS` | `float` | `60` | The identity view (E3-12): how long a read of Keycloak is reused (memory only, never stored). |
| `TOPCOAT_AGENT_ENABLED` | `bool` | `true` | The agent (E3-01a): limits of one run of a task. A run ends when one is hit; the agent then writes its diagnosis with what it has. "Continue" starts a new run with fresh limits. |
| `TOPCOAT_RESUME_STUCK_ENABLED` | `bool` | `true` | a node comes online: tasks that stopped for lack of one go on (resume_stuck.py) |
| `TOPCOAT_RESUME_STUCK_HOURS` | `float` | `72` | how long a task that stopped for lack of a node waits |
| `TOPCOAT_RESUME_STUCK_MAX` | `int` | `5` | tasks continued per person and arrival |
| `TOPCOAT_STEP_CHECK_ENABLED` | `bool` | `false` | Gründlich: a small model on the checking node looks at each tool step while the run goes on (step_check.py, the plan section 7); the chat's answer is still checked before it is shown off unless an admin switches it on (PRG-00 R5) |
| `TOPCOAT_STEP_CHECK_MODEL` | `str` | `Qwen3-4B-Instruct-2507-Q4_K_M` |  |
| `TOPCOAT_EFFORT_THOROUGH_REVISIONS` | `int` | `2` | Gründlich: how often an answer may be revised after its check (0 = checked, not revised) |
| `TOPCOAT_HANDOVER_TO_KNOWLEDGE` | `bool` | `true` | a finished hand-over's file (the request, the report with its sources) goes into the person's knowledge base, in the private source "Akten" |
| `TOPCOAT_RESUME_STUCK_ATTEMPTS` | `int` | `3` | a task is started this many times at most this way |
| `TOPCOAT_AGENT_MAX_TURNS` | `int` | `30` | model calls per run |
| `TOPCOAT_AGENT_MAX_TOOL_CALLS` | `int` | `20` |  |
| `TOPCOAT_AGENT_STAGED` | `bool` | `false` | Phase 1 (2026-11-11): a chat check is planned in steps, each with a fresh context |
| `TOPCOAT_ADMIN_CHECKS` | `bool` | `true` | a question of a known shape ("which containers on X do not run") is answered by the hub's own calls first and worded by the model in one short turn (admin_checks.py) |
| `TOPCOAT_AGENT_STAGE_CALLS` | `int` | `6` | the tool calls of one working step |
| `TOPCOAT_AGENT_MAX_WEB_SEARCHES` | `int` | `3` | web.search calls per run |
| `TOPCOAT_AGENT_MAX_WEB_FETCHES` | `int` | `2` | web.fetch calls per run |
| `TOPCOAT_AGENT_TIME_BUDGET_SECONDS` | `float` | `600` |  |
| `TOPCOAT_TASK_MAX_TOOL_CALLS` | `int` | `60` | A task of Projekte run in Entwicklung (dev: reading and changing code) is bigger than a chat check (the maintainer, 2026-11-17: tasks grow, slower is fine). Live: a code survey stopped at 20 calls with a prompt of 20000 characters on a 128k slot. The hub still fits the prompt to the slot of the model that runs it (agent_loop._fit_to_context). |
| `TOPCOAT_TASK_MAX_TURNS` | `int` | `90` |  |
| `TOPCOAT_TASK_TIME_BUDGET_SECONDS` | `float` | `2700` |  |
| `TOPCOAT_TASK_CONTEXT_CHARS` | `int` | `160000` | about 45k tokens of transcript |
| `TOPCOAT_TASK_OBSERVATION_CHARS` | `int` | `8000` | what the model sees of one file or search at once |
| `TOPCOAT_RESEARCH_MAX_TURNS` | `int` | `0` | The Research program (research_profile.py): a run there is not cut by a count or the clock. It ends when its frame (quick, default, thorough) is satisfied, or when it makes no progress (``research_stall_turns`` model turns in a row without a new source or a new piece of evidence). 0 = no limit for the counts and times below; the stall guard is off at 0 too. |
| `TOPCOAT_RESEARCH_MAX_TOOL_CALLS` | `int` | `0` |  |
| `TOPCOAT_RESEARCH_TIME_BUDGET_SECONDS` | `float` | `0` |  |
| `TOPCOAT_RESEARCH_STALL_TURNS` | `int` | `12` |  |
| `TOPCOAT_RESEARCH_QUICK_SECONDS` | `float` | `900` | a quick look has a soft time frame, in minutes |
| `TOPCOAT_RESEARCH_OUTPUT_TOKENS` | `int` | `4096` | one model answer; a long report is written in sections |
| `TOPCOAT_RESEARCH_OBSERVATION_CHARS` | `int` | `8000` | what the model sees of one page or search result |
| `TOPCOAT_RESEARCH_CONTEXT_CHARS` | `int` | `48000` | the whole prompt of a research run |
| `TOPCOAT_RESEARCH_MIN_CONTEXT` | `int` | `24576` | the slot a research run needs (tokens) |
| `TOPCOAT_VOICE_BACKGROUND_AFTER_SECONDS` | `float` | `20` | the live voice (D127): a spoken answer whose first sentence has not come after this long goes on in the background and is announced when it is done (0 = the voice always waits) |
| `TOPCOAT_VOICE_ROUTE` | `str` | `cascade` | who answers in a live conversation: "cascade" the agent of the chat alone (what the person says becomes text, its answer is spoken), "hold" a full-duplex speech model with the agent behind it, on a node with tools.voice.dialogue |
| `TOPCOAT_VOICE_ROUTE_HOLD_MS` | `int` | `2500` | Haru's frames wait at most this long for the route of an utterance (D127 V2, #438; 0 = no hold), and this much quiet ends an utterance of the person |
| `TOPCOAT_VOICE_PAUSE_MS` | `int` | `700` |  |
| `TOPCOAT_VOICE_PRONUNCIATION` | `bool` | `false` | English computing words are respelled for a German Piper voice (voice_pronunciation.py) |
| `TOPCOAT_BROWSER_SHOT_ALLOWED` | `bool` | `false` | the models can read images, so the agent is offered browser.shot (E6-02); the hub cannot tell |
| `TOPCOAT_AGENT_MODEL_TIMEOUT_SECONDS` | `float` | `300` | the coordinator's planning calls only |
| `TOPCOAT_PROJECT_AKTE_WARN_MB` | `int` | `500` | the Akte of the projects (tables project_events and project_node_versions) grows with every change; above this size (MB, both tables together) the admin page shows a soft warning. Nothing is deleted because of it; 0 = no warning |
| `TOPCOAT_HUB_TIMEZONE` | `str` | `UTC` | the time zone of the installation (an IANA name); a person may choose their own (users.timezone). Instants are stored in UTC either way; this decides what "today" and "09:00" mean (D4-4) |
| `TOPCOAT_PROJECT_REMINDER_TICK_SECONDS` | `float` | `60` | The reminder tick of the projects (04h, background task "project_reminders", D75): how often the hub looks for due reminders (0 = the tick does not run), and how late a reminder may be and still be delivered after downtime or quiet hours (older ones are closed without a message; the Akte says so) |
| `TOPCOAT_PROJECT_REMINDER_CATCHUP_HOURS` | `int` | `48` |  |
| `TOPCOAT_PROJECT_DIGEST_ENABLED` | `bool` | `true` | the daily list of overdue tasks, for people who chose an hour for it |
| `TOPCOAT_AGENT_MODEL_HARD_CAP_SECONDS` | `float` | `0` | An upper limit for one model answer of an agent run, 0 = none. A run is not cut off by the clock: a slow node may take minutes, and every piece of the streamed answer shows that it is alive. The run ends when the node is gone or stands still (gateway_idle_timeout). |
| `TOPCOAT_AGENT_STREAM` | `bool` | `true` | Ask the model for a streamed answer and put it together in the hub (see Gateway.call_streamed); False = one request, one answer, no sign of life before the end. |
| `TOPCOAT_AGENT_MODEL_RETRY_SECONDS` | `float` | `10` | pause between tries when no node can serve the model |
| `TOPCOAT_AGENT_OBSERVATION_CHARS` | `int` | `3500` | what the model sees of one tool output |
| `TOPCOAT_AGENT_CONTEXT_CHARS` | `int` | `20000` | the whole prompt; older tool outputs are dropped first |
| `TOPCOAT_ADMIN_OBSERVATION_CHARS` | `int` | `8000` | Verwaltung (admin) reads logs, listings and media metadata of whole servers: with the small frame above a model pages a 20 KB answer in 3.5 KB steps and runs out of turns. Like research it gets a larger frame; the prompt is still fitted to the loaded model's slot |
| `TOPCOAT_ADMIN_CONTEXT_CHARS` | `int` | `48000` |  |
| `TOPCOAT_AGENT_SAME_RESULTS_STOP` | `int` | `2` | a server check (Verwaltung or a chat's check) whose calls bring back, this many times in a row, what it already had is asked for its answer in one short turn without tools; 0 = off. (a live server check: the guards said "the same result", and the model kept searching variants of the same log search until the time budget ended the run) |
| `TOPCOAT_AGENT_MAX_ACTIVE_PER_USER` | `int` | `3` |  |
| `TOPCOAT_PROGRAMS_MAX_ACTIVE_PER_USER` | `int` | `3` | block programs (an issue's investigation, its questions, a report) one person may run at once |
| `TOPCOAT_PROGRAMS_LOOP_CEILING` | `int` | `20` | the hub's bounds of every program run (R3, D84): a ceiling for each loop (repeat_until, its own max above it included) and a time budget per run (0 = none); admin settings |
| `TOPCOAT_PROGRAMS_TIME_BUDGET_SECONDS` | `int` | `2700` |  |
| `TOPCOAT_BLOCK_AGENT_WAIT_SECONDS` | `float` | `900` | an agent block waits this long for a free agent run of the person, then fails visibly with no_place (A2-03; it was 3 h without a word) |
| `TOPCOAT_PROPOSALS_ENABLED` | `bool` | `false` | E3-01b: the agent may propose state-changing actions (restart a container or a unit) that run only after the owner's click. Off by default: nothing changes until an admin switches it on (and a node's config lists what may be restarted). |
| `TOPCOAT_COORDINATOR_ENABLED` | `bool` | `true` | E3-08: the coordinator splits a question into read-only checks per machine. Few at a time: a node has one model slot, so more parallel checks only queue for the model. |
| `TOPCOAT_COORDINATOR_PARALLEL` | `int` | `2` |  |
| `TOPCOAT_COORDINATOR_MAX_CHILDREN` | `int` | `6` |  |
| `TOPCOAT_COORDINATOR_TIME_BUDGET_SECONDS` | `float` | `900` |  |
| `TOPCOAT_COORDINATOR_CHILD_TURNS` | `int` | `12` |  |
| `TOPCOAT_COORDINATOR_CHILD_TOOL_CALLS` | `int` | `8` |  |
| `TOPCOAT_COORDINATOR_CHILD_TIME_SECONDS` | `float` | `300` |  |
| `TOPCOAT_COORDINATOR_POLL_SECONDS` | `float` | `1` |  |
| `TOPCOAT_PROPOSAL_TTL_SECONDS` | `int` | `1800` | a proposal not clicked by then expires |
| `TOPCOAT_PROPOSALS_MAX_PER_TASK` | `int` | `3` |  |
| `TOPCOAT_AGENT_TOOL_MODE` | `str` | `auto` | how the agent talks to a model: auto (native tool calls, JSON where the model cannot), native or json; overridable per model in the GUI (hub setting agent_tool_modes) |
| `TOPCOAT_AGENT_MIN_CONTEXT` | `int` | `16384` | Context of ONE slot that an agent (and a chat that can use tools) asks a node to load a model with when the node's own config gives less (or nothing, then 8192): tool results and the diagnosis need room. 0 = do not ask. A model that is already loaded with less is only reported (a note in the task), never reloaded. |
| `TOPCOAT_CONTEXT_FILL` | `bool` | `true` | Heavy work may fill the card (D135): an agent run of a heavy kind (context_fill.py: research, Development, tasks, block programs, reports, sub-tasks of a large task) asks the node for a fill load, as much context as the card holds, one slot. Chat answers, voice and the hub's chores never do. False = every load gets its floor. |
| `TOPCOAT_AGENT_EFFORT` | `str` | `fast` | the effort level (fast, balanced, thorough) whose entry of ``chat_effort`` the agent's own model calls send, e.g. the switch that turns thinking off for gemma; no entry = nothing sent |
| `TOPCOAT_AGENT_TOOLS_WAIT_SECONDS` | `float` | `60` | after a restart the tool nodes reconnect first |
| `TOPCOAT_AGENT_AUTO_TOOL_GROUPS` | `bool` | `true` | a chat check is offered only the tool groups its question names (shorter tool definitions) |
| `TOPCOAT_AGENT_LAZY_TOOL_GROUPS` | `bool` | `true` | a run with many tools is offered the groups it clearly needs and loads others on request |
| `TOPCOAT_WOL_BROADCAST` | `str` | `255.255.255.255` | Wake-on-LAN (E2-05 E): the broadcast address(es, comma-separated: the directed broadcast of each LAN when the hub sits in another subnet) the magic packet goes to, and the port |
| `TOPCOAT_WOL_PORT` | `int` | `9` |  |
| `TOPCOAT_WAKE_TIMEOUT_SECONDS` | `float` | `240` | a request whose model only a sleeping node has as its house model wakes that node and waits this long for it to connect (1.7, E2); 0 = never wake on demand |
| `TOPCOAT_BACKGROUND_NODE_WAIT_SECONDS` | `float` | `43200` | A batch run of a project task that only a sleeping node can answer is never a reason to wake it (#947): the run stays queued until such a node is on, at most this long (#948); then it starts anyway and ends as "the node did not run it". 0 = never wait. |
| `TOPCOAT_GATEWAY_QUEUE_AGING_SECONDS` | `float` | `0` | A request that waits in a node's queue counts one place better for every this many seconds (0 = off), so background work cannot starve behind a steady stream of chat requests. |
| `TOPCOAT_GATEWAY_QUEUE_MAX_WAITING` | `int` | `100` | A queue stays short: when this many requests wait for a node (0 = no cap), or this many from one person and source (background, agent, bench), a new one is refused at once with ``queue_full`` instead of waiting for hours. A chat request is never refused by these. |
| `TOPCOAT_GATEWAY_QUEUE_MAX_WAITING_PER_SOURCE` | `int` | `20` |  |
| `TOPCOAT_GATEWAY_RETRY_AFTER_SECONDS` | `int` | `30` |  |
| `TOPCOAT_GATEWAY_PINNED_WAIT_SECONDS` | `float` | `900` | No room for a model right now (the node is busy, yielded to a game or paused, holds another model, its memory or queue is full) is a bounded wait on retry_after, not a failure (#263): an agent turn or block step pinned to a node (model@node) waits in the gateway up to the first, a block step that is not pinned waits in the block port up to the second. A refusal no waiting ends (model not on the node, node kept free by the node policy) is answered at once. A chat answer or a /v1 client pinned to a busy node hears 503 at once. |
| `TOPCOAT_GATEWAY_FILL_WAIT_SECONDS` | `float` | `120` | A fill load for heavy work replaces an everyday load of the same model only while the node answers nobody else: the reload waits this long for running requests to end, then the work runs on the everyday load as it is (D135). |
| `TOPCOAT_GATEWAY_LEASE_SECONDS` | `float` | `1800` | A running agent run leases the model on the node it works on: between its turns (a tool call, a workshop test) the model is not unloaded for another load (A2-06). A lease lapses this long after the run's last request (a run the hub lost track of). |
| `TOPCOAT_BLOCK_ROOM_WAIT_SECONDS` | `float` | `600` |  |
| `TOPCOAT_BLOCK_PARK_SECONDS` | `float` | `10800` | A block step whose node is taken by its owner (a game, a yield, a pause: Gateway BLOCKED_STATES) and has no other place for its model parks: it asks the node's state every ``block_park_poll_seconds`` and goes on when the node is free, up to this long; then the run fails as before. The GPU is the owner's at once; the work waits instead of failing. |
| `TOPCOAT_BLOCK_PARK_POLL_SECONDS` | `float` | `30` |  |
| `TOPCOAT_BLOCK_PLANNER_MIN_CONTEXT` | `int` | `16384` | The context a block program's planner step (``"role": "planner"``: the lead of an issue investigation, the plan of a thorough research) asks a node to load its model with: it reads everything found so far (#604). 0 = do not ask; every ask step is still cut to the context the node has (blocks/prompt_budget.py). |
| `TOPCOAT_BLOCK_PLANNER_THINK_TOKENS` | `int` | `6000` | A planner step that thinks ("think": true: the plan of an issue) reasons with low effort and at most this many tokens, on top of the room for its answer and of the context above. Without it a thinking planner spends the answer's room and writes no plan. On a node whose context cannot hold that much, the step runs without thinking. 0 = it does not think. |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_CHAT_DEFAULT_CONTEXT_TOKENS` | `int` | `8192` | Chat (E2-01). The default model is the default of the pool (PRG-00 R2): the admin picks it on the pools page (stored in hub_settings), else the best answering model of the pools. Context length assumed for a model that is not loaded (the node's default for -c). |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_EMBEDDING_MODEL` | `str` | `""` | Memory (E2-02). Embeddings: empty = the transitional hashing embedder (no model needed); set to an embedding model served through the gateway (bge-m3 after E2-03) to use it. |
| `TOPCOAT_EMBEDDING_AUTO` | `bool` | `true` | without embedding_model: use bge-m3 as soon as a node serves it (the transitional embedder until then); false = always the transitional one |
| `TOPCOAT_EMBEDDING_WATCH_SECONDS` | `float` | `120` | how often that check looks for the model (seconds; 0 = no background check, tests) |
| `TOPCOAT_MEMORY_CONSOLIDATION_INTERVAL_SECONDS` | `float` | `1800` | The idle consolidation looks at unchecked notes this often (0 = never on its own; the GUI can still start a run) ... |
| `TOPCOAT_MEMORY_AGENT_LEARNS` | `bool` | `true` | D48: the assistant writes rules and styles it hears in a conversation (marked, undoable) |
| `TOPCOAT_MEMORY_AUTO_SETTLE` | `bool` | `true` | Conflicting notes are settled by the hub (stronger evidence, then the latest word; undoable from the history) instead of asking the person. False: the person gets a question again. |
| `TOPCOAT_MEMORY_IDLE_SECONDS` | `float` | `0` | ... and only when a node is `available`. 0: background work does not wait for a quiet time -- the queue of the node serves chat first and takes background work as soon as nothing more important is left. A value above 0 adds the old rule: no chat answer ran for this long. |
| `TOPCOAT_MEMORY_RUN_MAX_TOKENS` | `int` | `6000` | Budget of one run (model tokens and seconds). |
| `TOPCOAT_MEMORY_RUN_MAX_SECONDS` | `float` | `300` |  |
| `TOPCOAT_MEMORY_NOTE_WAIT_SECONDS` | `float` | `8` | How long the chat waits after an answer for the "remembered: …" note. |
| `TOPCOAT_MEMORY_NOTES_FROM_EVERY_ANSWER` | `bool` | `false` | D1 of the plan after the audits (2026-11-30): an ordinary answer notes nothing; memory is written on an explicit request and by the digest. True brings back the extraction after every answer; only the tests of the extraction itself (corrections, disputes) turn it on. |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_MEMORY_HALFLIFE_PERSON_DAYS` | `float` | `365` | Memory care (E3-05). Reliability = base x trust x 0.5^(age / half-life of the kind); every confirmation resets the clock and lengthens the half-life (x boost per confirmation, at most x boost_max); a live check counts `live_weight` confirmations. |
| `TOPCOAT_MEMORY_HALFLIFE_PREFERENCE_DAYS` | `float` | `180` |  |
| `TOPCOAT_MEMORY_HALFLIFE_OPERATIONAL_DAYS` | `float` | `14` |  |
| `TOPCOAT_MEMORY_HALFLIFE_DEV_DAYS` | `float` | `7` | what Dev knows (a branch, how the tests run, a day of work) is stale after days, not a year |
| `TOPCOAT_MEMORY_HALFLIFE_VOLATILE_DAYS` | `float` | `1` |  |
| `TOPCOAT_MEMORY_HALFLIFE_BOOST` | `float` | `1.5` |  |
| `TOPCOAT_MEMORY_HALFLIFE_BOOST_MAX` | `float` | `8` |  |
| `TOPCOAT_MEMORY_LIVE_CHECK_WEIGHT` | `float` | `2` |  |
| `TOPCOAT_MEMORY_VOLATILE_TTL_HOURS` | `float` | `24` | a volatile state ("service X is down") is kept at most this long (0 = never stored) |
| `TOPCOAT_CHAT_SAMPLING` | `dict[str, dict[str, float]]` | `{}` | E3-07 D4: sampling parameters sent with every chat request, by model family (a part of the model id, case-insensitive; the longest match wins; `{}` switches a default off), e.g. TOPCOAT_CHAT_SAMPLING='{"gemma": {"repeat_penalty": 1.15}, "qwen": {}}' |
| `TOPCOAT_CHAT_EFFORT` | `dict[str, dict[str, dict[str, Any]]]` | `{}` | Prototype: what each quality level sends to a model family to set how long it thinks, e.g. TOPCOAT_CHAT_EFFORT='{"qwen": {"fast": {"reasoning_effort": "low"}}}' (empty = nothing sent). |
| `TOPCOAT_MEASURE_SEED` | `int` | `0` | #570: a fixed sampling seed sent with chat answers and the agent's model calls, for a measurement run (scripts/dev/live_cases.py --seed); 0 = none, each node picks its own |
| `TOPCOAT_ISSUE_PROJECT` | `str` | `Topcoat` | the project issues from the running system are filed in (project_issues.py), by its title |
| `TOPCOAT_FIX_SPOOL_DIR` | `str` | `""` | the directory the hub hands a fix to the host's roll-out (issue_fixes.py, D104); empty: none |
| `TOPCOAT_MEMORY_STAGE_SURE` | `float` | `0.7` | stages the model sees (never numbers): reliability &gt;= sure: sure, &gt;= older: older, else stale |
| `TOPCOAT_MEMORY_STAGE_OLDER` | `float` | `0.35` |  |
| `TOPCOAT_MEMORY_CHECK_THRESHOLD` | `float` | `0.5` | unused since D124 (the care run checks no note); still shown in the GUI's care settings |
| `TOPCOAT_MEMORY_ARCHIVE_USEFULNESS` | `float` | `0.3` | a note is archived only if usefulness AND reliability are below these AND it has not been used for this many days (age alone never archives) |
| `TOPCOAT_MEMORY_ARCHIVE_RELIABILITY` | `float` | `0.25` |  |
| `TOPCOAT_MEMORY_ARCHIVE_IDLE_DAYS` | `float` | `90` |  |
| `TOPCOAT_MEMORY_UNCONFIRMED_MAX_OPEN` | `int` | `3` | #945: a note that is only an assumption and has gone stale is not recalled unasked; the care run asks the person about it (a memory question in the inbox, at most this many open at a time) and archives it when nobody confirmed it this many days after the question |
| `TOPCOAT_MEMORY_UNCONFIRMED_WAIT_DAYS` | `float` | `30` |  |
| `TOPCOAT_MEMORY_CARE_HOUR` | `int` | `3` | The care run: nightly at this hour (server time; -1 = no fixed hour), and when the hub has been idle; the tick looks this often (0 = never on its own, the GUI can still start a run). |
| `TOPCOAT_MEMORY_CARE_INTERVAL_SECONDS` | `float` | `900` |  |
| `TOPCOAT_MEMORY_CARE_MAX_NOTES` | `int` | `10` | unused since D124 (the care run checks no note); still shown in the GUI's care settings |
| `TOPCOAT_MEMORY_CARE_IDLE_EVERY_HOURS` | `float` | `12` | idle care runs (besides the night) at most this often per user |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_LAB_DIGEST_ENABLED` | `bool` | `true` | The lab digest (D133 stage 2): the hub reads logs.digest, health.check and kuma.monitors of every node once per run (no model) and keeps a digest per person. Every few idle hours and once at this night hour (server time; -1 = none); the tick looks this often (0 = never). |
| `TOPCOAT_LAB_DIGEST_HOUR` | `int` | `4` |  |
| `TOPCOAT_LAB_DIGEST_IDLE_EVERY_HOURS` | `float` | `1` |  |
| `TOPCOAT_LAB_DIGEST_TICK_SECONDS` | `float` | `300` |  |
| `TOPCOAT_LAB_DIGEST_QUIET_SECONDS` | `float` | `120` | a run waits while somebody chatted in the last this many seconds |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_HANDBOOK_PICTURES_TICK_SECONDS` | `float` | `900` | The pictures of the handbook pages (D107): how often the hub looks whether one is missing or shows an earlier version of its window, and has the workshop browser of the dev node take it while nobody needs that node (0 = never on its own). |
| `TOPCOAT_HANDBOOK_PICTURES_QUIET_SECONDS` | `float` | `300` | nobody chatted in the last this many seconds |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_KNOWLEDGE_EXCLUDE` | `str` | `""` | Knowledge base (E2-03): extra exclude globs (comma-separated) on top of the fixed list (\*SENSIBEL\*, \*ZUGANGSDATEN\*, \*.key, \*.pem, \*.env, \*password\*, \*secret\* …), and how often every source is indexed again (0 = only when started in the GUI). |
| `TOPCOAT_KNOWLEDGE_REINDEX_SECONDS` | `float` | `21600` |  |
| `TOPCOAT_KNOWLEDGE_DIRECTORY_STALE_DAYS` | `int` | `14` | a directory file (10_KI_Verzeichnis.md) older than this is reported as possibly out of date |
| `TOPCOAT_KNOWLEDGE_HIT_CHARS` | `int` | `1200` | the most of a hit that is shown; a hit is the whole chunk (1200 characters at most), so a larger value changes nothing, a smaller one shortens the hits |
| `TOPCOAT_GITHUB_ENABLED` | `bool` | `true` | GitHub as a read-only tool of the assistant (admin only): the code, the pull requests and the issues of the repositories registered on the Repositories page (each with its own fine-grained token, read rights only, stored encrypted); there is no setting for a token. |
| `TOPCOAT_GITHUB_API_URL` | `str` | `https://api.github.com` |  |
| `TOPCOAT_GITHUB_VERIFY_TLS` | `bool` | `true` |  |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_CORE_TOKENS` | `int` | `1000` | The core (E3-06): the block at the start of every system prompt (rules, style, profile, household, system rules); a model context below 8k gets at most 500 tokens of it. The latest chats ("discussed last": key terms of their running summaries) have their own budget on top. |
| `TOPCOAT_CORE_RECENT_TOKENS` | `int` | `150` |  |
| `TOPCOAT_CORE_RECENT_CHATS` | `int` | `2` | how many of the latest chats of the program the block names |
| `TOPCOAT_CORE_RECENT_DAYS` | `int` | `14` | a chat older than this is no longer "discussed last" |

| variable | type | default | meaning |
|---|---|---|---|
| `TOPCOAT_REDACT_DOMAINS` | `str` | `""` | No data goes to an external model: the hub has no code that calls one (the escalation of E3-02 was removed; see ARCHITECTURE D33). The redaction layer stays for what it still guards (web search queries, hand-over summaries). Own public domains (comma-separated) that it pseudonymises on top of the private top-level names (.lan, .local, ...). |
