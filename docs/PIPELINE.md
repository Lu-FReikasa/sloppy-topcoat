# How Development works on an issue

Status: current (2026-11-30). The parts marked *(#278)*, *(#280)* and *(#281)* describe pull requests that are
open while this page is written; until they are merged, the status line, the run record and the time budget
behave as described in the audit A3 (P1, P2, P5).

The issue pipeline turns a task of the Development application (an issue below a project) into a tested change of the
code. Each step is a **block program** ([BLOCKS.md](BLOCKS.md)) run as an agent task, with checks in the hub around it.
Nothing in the pipeline writes code into a repository by itself: every change is a draft until the person clicks.

## The steps a person sees

| button | program | what happens | ends with |
|---|---|---|---|
| **Fix entwerfen** (the default for an issue) | `issue_investigate` | an investigation in rounds (below), then a report with a plan | a report and a plan below the task |
| **Plan umsetzen** | `issue_plan` | the plan is carried out step by step (below) | one fix draft |
| **Übernehmen und testen** | (no program) | the draft is applied on a branch of the workshop, committed and tested ([D103](decisions/D103.md)) | a green or red test |
| **Ausrollen** | (no program) | a passed fix goes to the roll-out on the hub host through the spool ([D104](decisions/D104.md)) | the hub runs the new code |
| (in the maintainer's checkout) | `scripts/dev/pull-fixes.py` | each fix that runs becomes one commit on a branch `topcoat/fix-<n>` with the trailer `Topcoat-Fix: fix-<n>` | a branch to merge; the next overlay carries the fix |

An issue filed through the chat or the "file as issue" card takes the first two steps by itself, and its draft is
tested in the workshop ([D165](decisions/D165.md), `auto_issues.py`): one such issue after the other, oldest first.
Older issues and issues made another way start only by hand. **Übernehmen** and **Ausrollen** stay the person's clicks.

Every issue program, and each program it is made of, starts for an administrator only. The hub asks for the right on
each start with the role the person has at that moment (`project_runs.check_program`): a click, an iteration, a batch
and each run it starts later, a next draft. The steps around the programs follow the same rule (`auth.admin_user`): the
person's own plan, the check and the filing of a brief, splitting a large task and one step of its run. The page shows
other people the issue, its plan, its fixes and its sub-tasks, without the buttons for these steps.

`POST /api/project/nodes/{id}/iterate` starts a run (body: feedback, `model`, `program`); it answers `{"task", "run"}`.
`issue_steps` (plan and steps in one run) can be chosen there too; the GUI uses the two above. `issue_check` and
`issue_fix` are entry points without a program of their own: `issue_check` starts the investigation, `issue_fix`
carries out the settled plan, or starts the investigation when there is none or the iteration brings feedback. The run
is stored under the program that ran.

A plan has one form, `plan_v2` (`proto/agents/outputs/plan_v2.schema.json`), for the models and for a plan the person
gives (`POST /api/project/nodes/{id}/plan`): each step names its place by `symbol` and `where`, and the earlier steps it
builds on in `needs`. The older fields `anchor` and `after` are refused with the field to use instead. Stored plans with
`after` are read as `needs`; a stored plan that has only an anchor line has to be drafted again.

The plan's test is written by the last step. When it names a test file that exists and is small enough to be shown
whole (14,000 characters), the step answers with that file and its tests added; an answer that loses one of them is
refused. A larger file gets a new one beside it. The step also sees the changed functions and what in their file uses
them. When an existing test already checks the change (one more
entry of a list it loops over), the plan names that file with `"covered": true`: no test is written, and every step is
shown the file. The hub refuses that for a step that changes existing code, unless it changes a list in capitals that
the test names, or a style, text or Markdown file. A plan that also changes a test file in one of its steps gets a new
test all the same; only a test step that another step builds on stays, and changes the file in place.

## A brief for Claude (`claude_brief.py`)

Work too large for the local agents goes to a Claude Code session as one Markdown brief (local-first
workflow). **Brief for Claude** in the issue panel: *Draft with the local model* runs `issue_brief`
(reads the live code, writes the brief, read-only); the person edits it; *Check* holds it against its
rules (`POST /api/project/nodes/{id}/brief/check`); *Copy* is enabled only for a ready brief, files it as
the issue's newest iteration (`POST .../brief`, the person's click) and puts it on the clipboard.
Fixed sections: Goal, Today vs wanted, Places (`path:line`), Acceptance, Tests to add, Mockup,
Decisions taken, Open questions, Security notes. Ready means every section is filled (Mockup and
Decisions may say "none"), Open questions says "none", every place stands in the live code (the
workshop's `topcoat/live`), and a change under `web/src/` names its strings in en and de. The hub sends
the brief nowhere.

## A local review (`local_review.py`)

**Review locally** in the issue panel (shown once a fix has a diff) runs `issue_review` on the issue's
newest fix: read-only, one ask and no tool. The hub first checks the diff's added lines itself (tests and
comments left out): a process started in node or hub code (`no_shell`), a listener (`no_listening_port`),
a URL or HTTP client that is not loopback or a placeholder (`no_new_outbound`), an external LLM API
(`no_external_llm`), a new state-changing route (`person_click`: is it `person_user`?), a new `select(`
without `user_id` near it (`user_id_scope`), and a key added to `en.json` but not `de.json` or the other
way round (`strings_en_de`). The run gets the brief, the diff (cut at 30 000 characters) and those
findings, and answers with findings (`path:line`) and a verdict. The result is filed as an iteration:
`review_pass` only when the run said pass and nothing was found, `review_changes` when anything was
found, `review_unclear` otherwise. It is a pre-filter: a change that touches the security baseline still
goes to Claude.

## Films of animations *(D158)*

A fix that changes `web/src/talk/idleScenes.ts` is filmed by the workshop browser while its branch is in the workshop
(`fix_film.py`). The film stands on the fix and plays there; its measurements go with the feedback of a repair. Without
a browser the fix says why it has no film, and the test goes on as usual.

## The investigation (`issue_investigation.py`)

- A **lead** model reads the issue, the wiki paragraphs that name what the issue names, and everything found so far.
  Each round it either asks up to three questions or writes the report.
- Each question is answered by a fresh **probe** run (`probe_dev` reads the code, `probe_admin` the machines,
  `probe_research` looks up on the web how a technique is done), with its own few tool calls. The research run gets the
  question alone, not the issue, and files no report; its answer (3000 characters for all of them) goes with the plan to
  the steps, marked as data. A question close to one asked before is not sent again. The lead may also ask for a **try**: a
  small test under the probe mandate that shows the bug.
- At most `MAX_ROUNDS` (6) rounds. The report says either **already solved** (with the places in the live code), a
  **plan** (`plan_v2`: per step a symbol, where, what is near and which steps it needs), a **diagnosis** or a
  **question to the person** (`## Rückfrage`).
- The hub holds a plan against the live code (files and symbols exist, `plan_problems`). A refused plan gets up to
  `MAX_REPAIRS` (3) more rounds with the reason. Then a **second model** (`review_plan`, another family, D121) reads
  the plan at most `MAX_REVIEWS` (2) times; after that a plan that fits the code is taken anyway, and the outcome says
  it was not confirmed.
- When the person's agent places are all taken, a probe question waits for the next round instead of being recorded
  without an answer *(probe budget, open pull request)*.

## The missing texts of the handbook (`handbook_describe.py`)

A handbook page ([D107](decisions/D107.md), amendment) lists the controls nobody has described. **Draft the missing
texts** there (admins) files an issue with the program `issue_handbook` and starts it; an open one is used again. The
hub reads the code behind each control from the workshop's live copy (the component, the handler, the request, the hub's
route), one model writes a sentence in English and German or says that the code does not show it, and a second look
holds each sentence against the same code. At most 24 controls a run. The hub puts the sentences into
`proto/ui/handbook/<view>.json` itself, so the draft changes that one file and nothing else. It then goes the way of
every draft. A red one is not repaired by itself: it goes to the person.

## Plan umsetzen (`fix_steps.py`)

One fresh `fix_step` run per step of the plan. Each sees the code at its place as the steps before left it (their
edits applied to the live text), the plan and their diffs. Beside its place it sees a file of up to 14 000 characters
whole (not one with `## ` lines); when the prompt does not fit the model's context, that whole file is shortened or
left out first. Its edits are checked on that state; a refused step runs once more with the reason and the real lines.
All edits together (at most 30, 300 000 characters) are the **draft**, which the hub checks against the live code like
any other. A name the draft defines twice in one file (Python, TypeScript, Go) refuses a step's answer, a repair's
answer and the draft itself before any test run, and the reason names both places (`doubled_definitions.py`).

The hub applies and tests every new draft of a run itself, in a workshop without a network; the roll-out stays a click
([D160](decisions/D160.md)). A draft that was already waiting when the hub started keeps the click, or the issue's
**self-test scope** (one click on its card, three days, revocable, [D144](decisions/D144.md)).

## When a draft fails

A draft that does not fit the code, or a red workshop test after "Übernehmen und testen", starts the **next draft**
by itself (`issue_fixes.next_draft`), with what went wrong and the code at the failing place. It stops, and tells the
person through the inbox, after `AUTO_RETRIES` (2) failed drafts in a row, or when the same failure comes twice
(`failure_print.py`). The next drafts keep the model the person pinned *(#278)*.
A plan the person wrote themself ("Plan vorgeben") that could not be carried out is not replaced by a plan of the
model: the drafts stop and the inbox says why.
There is one open notice per issue: a later stop takes the place of the one before, and it goes by itself once the
issue is closed, a newer draft exists or the person discarded the failed one (`inbox.settle_stopped`).

A red draft that was whole is not planned anew but **repaired round by round** (`issue_repair`, `fix_repair.py`):
up to `REPAIR_ROUNDS` (5) red whole drafts in a row (refused plans before them do not count), stopping when the same
failure comes three times without new values (a test that stays red while what it measures changes every round
goes on), or when the last two drafts are the same or were refused before a test for the same reason
(`failure_print.no_headway`). A round whose two answers did not fit leaves the draft as it was, so it ends the repair.
A round no model answered (its node was away) is no draft: it is not counted and the next round repairs the same draft;
a second one right after it ends the repair.
What a machine can mend it mends without a round: spaces at line ends, unused imports and
unpacked names, a `raise` in `except` without its cause, and a missing import of a name from a module the draft
itself writes new (`draft_checks.py`).

Before the whole suite a quick check runs, one file at a time, the draft's own tests and the existing tests of the
modules it edits (`quick_tests`, at most four files).

A draft whose **edits do not fit the live code** (it quotes code that is not there, or the code moved on before the
click) is always planned anew: a repair changes the draft it is given, and that one cannot be applied.

A draft that stopped **half way** (a step or the test did not fit twice) is planned anew too, but on top of what
fitted: the run that follows it keeps its edits and new files, shows them to the planner and carries out only the steps
that are missing (`issue_fixes.half_made`, the `base` of `fix_steps.run_steps`). A run that does not follow the
half-made draft, such as one the person starts, begins from the live code. When the next run cannot start, its order is
taken back, so a start by hand is not told of edits it does not have.

**The workshop's own faults are not the draft's.** A node that is away, asleep or too slow, unsaved changes in the
workshop, too many test runs at once, or a run whose database did not start leaves the draft waiting with the reason
(`infra: ...`); no model is asked and nothing counts as a failed draft. Each try has a branch of its own
(`...-2`, `...-3`). A draft the hub tests by itself is tried again when a node connects and when another draft got
through. A test run that broke off (silent or running too long, lost with the node, no database) can also be the draft's
doing, so after three such runs the draft waits for a click. A workshop that a restart left in the middle of a draft or
a try goes back to the live code at the next connect or draft, unless it holds changes that are not that draft's.

**A test that is red without the draft too is not its failure** (`known_red.py`). When the whole suite of a draft of
the hub alone is red only in test files the draft does not write (at most four), those files run once on the live code
the draft was made from. Tests that fail there with the same words are listed on the draft (`tests.known_red`, shown in
the issue panel and on the card with the roll-out); when there are no others and the draft's run shows no error the live
code's run does not show, the draft passes, otherwise the repair is told to leave them alone. A test that the issue
(or what it is a part of), its plan, the person's feedback or the draft's summary names is never excused, and an unclear
run excuses nothing. It needs the list of errors `run-tests.sh` writes: with an older workshop image nothing is excused.

A repair may also extend an existing test file that the failure names (a fake that must learn what the change asks of
it), as long as no assertion goes. A new service class that nothing outside the tests builds is refused before any run
and planned anew with the step that wires it in: green tests with mocks do not show that code ever runs.

## Measuring cases beside the live code *(#979)*

An issue whose `run.repo` names a measuring repository (`topcoat-eval-<case>`, `work_repo.py`) is investigated, fixed
and tested there instead of on the live code. Each such repository has its own origin and worktree in the workshop, so
several cases go on at once; whole test suites still run one at a time. Such a run is refused every other repository,
also one on GitHub, because the live code holds the fix the case asks for. It has no scope for tries or for tests
without a click, its fix is never rolled out, and a deploy does not make it again. Only the scripts in `scripts/dev/`
set `run.repo`; no model is offered it.

The repository is stored with the work, not only known while it runs: an agent run has it in its scope and a draft from
the moment it is written, so a restart, "continue" or a later change of the issue does not move them to the live code.
An issue whose settings are written anew keeps its `run.repo` unless the new settings name `repo` themselves (`null`
takes it away), and the sub-tasks of a measuring task get it too.

## What the status line says *(#278)*

Each issue program reports its own **outcome**; the task's status line is the sentence for it
(`project_runs.OUTCOME_TEXT`):

| outcome | means |
|---|---|
| `solved_confirmed` / `solved_unreviewed` | already solved: the places stand in the live code; a second model confirmed it, or no second look ran (also when the test the issue calls red runs green on the live code before the investigation, `named_tests.py`; green runs of a flaky test are only a finding) |
| `plan_checked` | the plan fits the live code and the second model confirmed it |
| `plan_unreviewed` | the plan fits the live code; the second model gave no clear yes (the workshop test decides) |
| `plan_refused` | the last plan was refused; the next investigation starts from it |
| `outside` | a result, not a failure: the cause lies in `desktop/`, which drafts may not change (a sub-task of a large task is blocked with it, for the person) |
| `no_report` | no report after all rounds: the run failed, and the status line gives the reason |
| `fix_drafted` / `fix_refused` | a fix draft was written and holds against the live code, or it does not |
| `handbook_open` | the code showed nothing sure about the open controls of a handbook page: no draft |
| `diagnosis` | a diagnosis from the code read, not checked by another model |
| `question_for_person` | the code read does not show the cause; the report asks the person |

The only pass or fail that counts is the workshop test. The second model's review is advice, named as such.

## The run record *(#280)*

`GET /api/project/runs/{run_id}` tells a script what one run did: its state and outcome, the runs that followed it
(a retry, the next drafts: each names the run it follows), its result (every result names its run; a failed run files
a short result saying why), the models and nodes that served it with its probes and reviewers, and the seconds per
kind of work.

## Bounds *(#281)*

- **Time budget**: one run of a program ends after `programs_time_budget_seconds` (default 45 minutes, 0 = none) with
  the stop reason `time_budget`, checked between blocks and between investigation rounds.
- **Loop ceiling**: a `repeat_until` without its own `max` stops at `programs_loop_ceiling` (default 20).
- **Hub restart**: a program run lives in the hub's memory. A restart cuts it: its agent steps end with the reason
  `hub_restart` instead of starting again, and the task goes back to the queue with "cut by a restart".

## Where the code is

`api/project.py` (iterate, fixes, roll-out), `project_runs.py` (start, verdict, filing the result), `blocks/builtin.py`
(the issue programs), `issue_investigation.py`, `fix_steps.py`, `issue_fixes.py` (drafts, apply, next drafts,
roll-out), `project_iterations.py` (iterations below a task), `failure_print.py`.
