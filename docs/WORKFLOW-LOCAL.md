# Working local-first

Status: current (2026-12-10). How the maintainer works on Topcoat with its own local agents, and what goes to a
Claude Code session. No external LLM API is involved anywhere (D33): the person carries a brief to Claude, the hub
never sends one.

## The steps

| step | where | who does what | what it leaves |
|---|---|---|---|
| 1. Report the problem | the chat or a card ("file as issue") | the person; the hub files the issue with its conversation and message | an issue in the project's Issues |
| 2. Analyse it | the issue panel: **Draft a fix** (`issue_investigate`) | the local lead model asks, probes read the code and the machines (`docs/PIPELINE.md`) | a report with a plan, or a question to the person |
| 3. Settle the plan | the issue panel: answer the report's question, **Give the plan**, requirements | the person | the plan as the issue's result |
| 4. A mockup, when the screen changes | **Brief for Claude** → **Draft a mockup** (`issue_mockup`) | a local model writes the screen as HTML and CSS; the dev node's workshop browser draws it in en and de at 1920 x 1080 and 1366 x 768 | pictures and the HTML below the issue |
| 5a. A small fix | **Carry out the plan** (`issue_plan`) → **Apply and test** → **Roll out** | the local models write the draft; the workshop tests it; the host's spool rolls it out (D103, D104) | the hub runs the fix |
| 5b. A larger change | **Brief for Claude** → **Draft with the local model** (`issue_brief`), edit, **Check**, **Copy** | a local model drafts; the person edits until no question is open and every place resolves | the brief on the clipboard and as an iteration of the issue |
| 6. Claude works | a Claude Code session on the person's checkout | the person pastes the brief; Claude builds on a branch | a pull request |
| 7. A first review | the issue panel: **Review locally** (`issue_review`) on the issue's newest fix (once a fix has a diff) | the hub's own checks and a local model, read-only | findings with `path:line` and a verdict as an iteration |
| 8. Merge and bring fixes home | the person's checkout | `python scripts/dev/pull-fixes.py` turns every rolled-out fix into a branch `topcoat/fix-<n>`; the person merges it | the next overlay deploy carries the fixes |

## Which model does what

- **Lead and probes** (step 2), **planner and fix steps** (5a): the models the person picked for Development and
  Verwaltung (`docs/PIPELINE.md`); a second model of another family reads the plan (D121).
- **The brief, the mockup, the review** (4, 5b, 7): the Development author model, or the model pinned on the issue.
  They read and write text only: `issue_brief` uses `repo.search` and `repo.read`, `issue_mockup` and `issue_review`
  use no tool at all.
- **Claude** (6): only what the person carries over. Security-relevant changes (the baseline in `CLAUDE.md`) go to
  Claude even when the local review says pass: the local review is a pre-filter, its checks are patterns.

## The brief

Fixed sections, in this order: Goal; Today vs wanted (with the conversation or message); Places (`path:line`, each
checked against the live code); Acceptance (observable behaviour, every new string in en and de); Tests to add;
Mockup (the HTML from step 4, a link, or "none"); Decisions taken; Open questions; Security notes (which baseline
rules the change touches). **Copy** is offered only when the hub's check says ready: every section filled, Open
questions "none", every place resolves, and a GUI change names its strings in both languages.

## Where things land

- Issues, reports, plans, briefs, mockups and reviews: below the issue in Projekte, each run an iteration.
- Mockup pictures: kept by the hub for this person (`/api/reports/images/...`), shown in the result.
- Fixes: the workshop's branch `topcoat/issue-...` on the dev node, the overlay on the hub host after a roll-out,
  and `topcoat/fix-<n>` in the person's checkout after `pull-fixes.py`.

## What stays manual

- Pasting the brief into Claude, and merging Claude's pull request.
- Merging the `topcoat/fix-<n>` branches (a pull request or `git merge`) before the next overlay deploy;
  `deploy-overlay.sh` refuses to push over a fix the checkout does not have.
- A fix into the hub's security core is never rolled out by the spool (D104): it goes through a brief and a pull
  request.
- A roll-out onto an overlay that moved on is refused ("base changed"): the fix is made again on the code that runs.
