# Block programs

A function of a program (D115) written as typed blocks. Code: `hub/src/topcoat_hub/blocks/`. API: `/api/blocks` (admin).
A program is JSON; the validator (`program.validate`) runs when it is saved and before every run.

```json
{"name": "research_report", "inputs": {"question": "text"}, "stack": [
  {"b": "agent", "app": "research", "depth": "thorough", "prompt": "{{question}}", "out": "draft"},
  {"b": "check", "in": "draft", "question": "question", "pick": {"other_than": ["draft"]}, "out": "verdict"},
  {"b": "repeat_until", "cond": "verdict.ok", "max": 3, "stack": [
    {"b": "revise", "draft": "draft", "issues": "verdict", "out": "draft"},
    {"b": "check", "in": "draft", "question": "question", "pick": {"other_than": ["draft"]}, "out": "verdict"}]},
  {"b": "file_report", "in": "draft", "title": "{{question}}"}]}
```

## Types and variables

`text`, `texts` (a list), `bool`, `verdict` (`ok`, `issues`, `model`), `compare` (`agree`, `verdict`, `text`, `differences`, `judge`).
`ask` and `agent` may carry a `role` (a name the person can pin a model to for one run, e.g. `author`, `planner`);
`ask`, `agent` and `tool` may carry `on_fail: empty` (a failure writes an empty value and the run goes on, e.g. one item of a `for_each`).
A variable is written before it is read. Templates (`{{question}}`, `{{verdict.issues}}`) may name only defined variables.
After an `if`, only what both branches define exists.

## Blocks

| block | does | writes |
|---|---|---|
| `ask` | one request to a model (`prompt`, `system`, `pick`, `max_tokens`, `temperature`, `think`; `as: texts` asks for a JSON list and `max_items` keeps its first items, `schema` names an output form in `proto/agents/outputs/`, or a form built per run from its `form` columns: `row`, one result row with exactly those columns; `verdict_row`, the same with the verdict column held to `current`, `outdated`, `wrong`, `unclear`; `doc_rows`, a list of such rows each with `about_reading`) | text / texts |
| `agent` | a task of an application (`app`, `depth`) under the person's rights and the application's tool ceiling (D69, D116); `report: false` makes a research one part of the program's work: it files no report of its own in the Ablage (the task carries `report: none` in its header; #354) | text |
| `check` | a model reads `in` (against `question`) and answers `ok` + `issues`; `ok` with issues is not ok. `lint` (e.g. `theme`) adds the hub's own rule check; `decides: lint` lets that check alone decide | verdict |
| `revise` | a model rewrites `draft` with the `issues`; default pick: the author's model | text |
| `set` | a text from a template | text |
| `if` | `cond` (`v.ok`, `not v.ok`, `c.agree`, a `bool`, a `texts` that has items), `then`, `else` | what both define |
| `repeat_until` | `while not cond`: body, bounded by the **progress guard** (a round that changes none of the variables the body writes ends the loop) and an optional count `max` (0 = none); the hub's ceiling `programs_loop_ceiling` (an admin setting, D84) bounds every loop, the run's time budget `programs_time_budget_seconds` is checked before every block | body |
| `parallel` | 2 to 8 `lanes`, at most `max_parallel` at a time (1 = one after another); lanes write different variables | lanes |
| `compare` | the third agent: verdicts by a fixed rule (`all`, `majority`), texts by a judge model that did not write them (anonymous, order shuffled; `pick` runs twice with the order swapped and counts only a winner of both rounds; `merge`, `flag`) | verdict / compare |
| `for_each` | a body per item of a `texts`; `max_parallel` runs up to that many items at a time (1 to 8), `places` as many as the Research row's nodes have free places when the loop starts, at most the person's free agent runs | body |
| `stop` | ends the run with a reason | |
| `file_report` | files `in` in the Ablage (a new version of the report the agent filed, else a new report); with `sources` (a `pool`'s variable) the report is built on the pooled evidence: its sources, key claims and backed share come from all part tasks, the text gives foreword (before the first `##`) and chapters (D136). A new report is titled with the draft's own `# ` heading when it names a topic (not a question, not a bare "Report"/"Bericht"), else with `title`'s first sentence (#828) | |
| `pool` | no model: the evidence of the agent tasks a `for_each … into` gathered in `in` (every agent block of that loop has `report: false`: one report per run) as one source list `S1`, `S2` … (de-duplicated by URL, search query or tool call); writes each item's text with its marks rewritten to S-ids and the cited sources with short excerpts, for writers who cite `[S#]` and never fetch (D136); `parts` (a `texts`) gets each item that found something as its own text, its findings and the sources it cites, for a writer per part | text |
| `tool` | one named read-only capability (`capability`, `input`, `node`, `app`; `lines` reads a range, `field` keeps one field of the JSON answer); the answer becomes a source (`ref` holds its mark) | text |
| `choose` | no model: the variable that `cases` names for the value of `field` in the JSON object `in` (`found` says whether a case matched) | text |
| `join` | no model: the items of a `texts` as one text, an empty line between them (empty items left out) | text |
| `ranges` | no model: line ranges of `size` lines over a file read that names `total_lines`; with `at` (a search's `path:line:def` lines) a range starts where a definition starts | texts |
| `pieces` | no model: a long text in pieces of at most `size` characters (default 12000, 2000–40000), cut before a heading, after a blank line or a line; each piece starts `[ab Zeile N]` and its lines are numbered as in the whole text, `N| …` (`passages.split`, `passages.numbered`) | texts |
| `lines_in` | no model: the line ranges a model named (`in`, a JSON list of `{"lines": "12-15", "why"}`, schema `line_ranges`) cut out of `piece` (a `pieces` item) with the lines as they stand there; a range outside the piece is dropped, one longer than 30 lines cut (`passages.ranges_found`) | text |

## Picks

A pick chooses model and node from the pool (`pick.py`, pure): `fixed` (`model` or `model@node`), `same_as` (a variable's author),
`other_than` (variables, lists included, whose authors are avoided; with no other model in the pool the best remaining one is used and the run says
the result is not independent), `kind` (default `chat`), `rank` (`best`, `fastest`, `largest`, `loaded`, `rated`: the best score of the bench suite named by `suite`, default `answer`; with no current rating it falls back to `best` and the run notes say so), `node`, `min_tps`, `worker` (`true`: a worker node's model first, when one fits the rest of the pick, else the pick as without it, `min_tps` then being the workers' floor only; without `worker` a worker's model is a candidate only when the pool has nothing else; #354 step 6), `exclusive` (unload the other models of the node before the request: a small card holds one model at a time; skipped while the node answers somebody else). Unless the pick names its node (`fixed` with a node, or `node`), an exclusive pick keeps its model but first moves to a node that already holds that model loaded and has a free place, then to a node with nothing loaded and a free place, and unloads only when neither exists (#571); the `pick` step shows the node it ran on.
Only models of the node pools are candidates (`NodePolicy.pools`).

## Run

`POST /api/blocks/runs {"name": "research_report"|"program": {...}, "inputs": {...}}` → `202`, `GET /api/blocks/runs/{id}` shows
status, variables, authors, notes, and the steps (`step` start/done/end, `pick`, `branch`, `loop_end`, `run`), `POST .../stop`.
At most 3 runs per person at once; runs are kept in memory for 30 minutes. A run lives in the hub's memory only: a hub restart cuts it. Its agent steps then end as "cut by a
restart" (stop reason `hub_restart`) and are not started again, a research message in the chat says so
without "Continue", and a project task's program run goes back to the queue marked the same way
(`scripts/dev/deploy-overlay.sh` warns before it restarts a hub with active runs). An agent block waits for
a free agent run of the person at most `block_agent_wait_seconds` (default 15 min) and then fails with
`no_place`. An issue investigation sends a round only as many probes as the person has free program
places; the other questions, and a probe that found no place, are asked first thing in the next round.

The editor (`web/src/blocks/BlockEditor.tsx`) shows the block catalogue the hub sends (`GET /api/blocks/catalogue`) and
saves an admin's own programs in the hub (`hub_settings.block_programs`); the built-in programs (`blocks/builtin.py`) are read-only. Besides
`research_report` the hub ships the programs of Development (the issue programs, see [PIPELINE.md](PIPELINE.md)),
Administration's probes, the theme designer and others; `GET /api/blocks/programs` lists them.

`research_team` (#354, not the default) is a thorough research by a team: a planner splits the question into 3 to 6
sub-questions (one is always where sources disagree), a researcher per sub-question works side by side with the others
(`report: false`, `depth: default`, a tighter `stall_guard`, `max_parallel: places`; each part's first turn goes to the node
of the row that runs the fewest agent runs, so the parts take one node each before a node's second slot), `pool` turns what they read into one
source list, a gap round (a model other than the planner) asks at most 2 follow-up questions that are researched and
pooled the same way, a writer per part writes its chapter from its own findings (`pool … parts`), two writers add the
foreword and the closing chapters, three checks side by side (facts against the pooled sources, coverage of the
sub-questions, the form of D101) are merged by the rule `all`, revisions follow (at most 3), and `file_report … sources`
files one report. It takes the inputs of `research_report` and writes `draft`, so an admin tries it by saving a copy and
binding `research_report` to it; whether it becomes the default is decided by a measurement first (#354 step 4).

`research_team_workers` (#354 step 6, not the default) is `research_team` with its form check on a worker: the `form` lane's
pick says `worker: true` and `min_tps: 8`, so with house models it goes to the small model a worker node keeps (D117) and the
GPU nodes take the facts and coverage checks side by side. With no worker that fits (none in the pool, too slow, or the
worker's model wrote the text), the lane runs as in `research_team`; a worker that cannot take the step (context, a stall,
the node left) hands it back once, off the workers, and the run notes it. `research_ab.py run --candidate research_team_workers`
compares it; an admin tries it as above, by binding `research_report` to a saved copy.

## A task's run settings (`run`, X2)

A project task says how it is run in its `run` object (`project_nodes.run`, `hub/src/topcoat_hub/task_run.py`), not in
lines of its text: `application` (research | dev | project | admin), `mode` (read | write), `result` (the columns of its
result table), `program` (a program name or `free`), `models` (role → model or model@node), and for a repository task
`area`, `files` and `page`. The hub checks every value and refuses an unknown key or value with the key named (422).
`POST`/`PATCH /api/project/.../nodes` take `run` (a PATCH replaces the whole object); the node view shows it.
Older tasks held German lines (`Zielanwendung:`, `Ergebnisform:`, `Modus:`, `Programm:`, `Modelle:`, `Bereich:`,
`Dateien:`, `Seite:`): migration `tr01_task_run` read them into the column. Since #348 (one release later) the hub reads no
such line: in a body it is text like any other. The project agent's task writer answers with its own two lines,
`Application:` and `Result:`, which `project_write.py` reads into the task's `run`.

## Functions bound to saved programs (D115, X3)

A *function* is the name of the built-in program the hub runs for it: `research_report` (a research from the chat, the
Research application and a Research task), `issue_check`, `issue_investigate`, `issue_plan`, `issue_fix` and
`issue_steps` (the issue rounds of a project). The admin may bind each of them to a **saved** program (`PUT /api/blocks/bindings/{function} {"program": name}`,
`{"program": null}` gives the built-in back; `GET /api/blocks/bindings`); the binding is one hub setting
(`program_bindings`). The callers then run the copy, and the hub finishes its result exactly as it finishes the built-in's:
the post-processing belongs to the function, not to the program's name (`blocks/bindings.py`, `BlockService.program_for`).

- A copy **fits** a function when it takes the same inputs (names and types), writes its result to the text variable
  `draft`, and its `agent` and `tool` blocks work only for the applications the built-in's blocks work for (a research
  copy starts no Development task; `issue_plan` calls no tools). Only a fitting copy is bound (`422 does_not_fit`); a bound copy is not saved into something that no longer fits
  nor deleted (`409 bound`, naming the function).
- A binding that cannot be used at the start (the copy is gone or no longer fits) runs the built-in, and the run's first
  note says why.
- A binding changes how a result is made, never what may be done with it: the copy runs for the same person under the same
  ceiling, picks and pool, and what it proposes goes through the same click (D15, D83).
- `GET /api/blocks/programs` names the copy bound to each built-in (`bound`) and the functions a saved program serves
  (`serves`).
- Not yet: a task naming a saved program by its own name, the `programs` field of a plug-in manifest.

## Hooks of the agent block (R5)

The `agent` block takes `hooks` (`agent_hooks.py`) that switch the fixed checks of one agent run on top of the application's frame: `step_check` (a small model looks at every tool result; **off by default**, the setting `step_check_enabled` is now off too), `claims` (rules on the answer: a claim about passing tests, a branch or an announced step needs backing), `second_reader` (a second model reads the draft against the tool results), `repeat_guard` (1 to 20 equal calls), `stall_guard` (0 to 50 model turns without new evidence). A hook that is not named keeps what the frame gives. The tool ceiling, the rights of the person and the node whitelist are not hooks. The chat's own functions (answer pick, tool decision, reactions, second look) are **not** block programs yet; they need parity tests against the old path first.

## The bench (R6)

`hub/src/topcoat_hub/bench/`: shipped suites (easy: `answer`, `instruct`, `json`, `review`; harder: `reason`, `context` (facts in a long text), `tools` (a tool call as JSON), `german`, `review2` (subtle errors); small general cases, no private data), scored by rules only (`scoring.py`: must / must_not / regex / words / JSON keys, never a model as judge), `BenchService` (one run per node at a time, last place in the queue, stoppable, models of the pool only) and `model_ratings` (one row per finished suite; the suite `version` goes up when a case changes, older ratings are shown but never rank). API `/api/bench` (admin): `suites`, `runs` (start, read, stop), `ratings`. Parameter sweeps per model (`model_profiles`) are not built yet.
