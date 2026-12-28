# shell/

The **trusted shell** (D113): the parts no theme may restyle or replace, because they carry a person's
decision or identity. Theme CSS is nested under the desktop root (`.dt-root`, `desktop/theme.ts`), so
only what is drawn outside that root is out of a theme's reach. Where each part stands today:

- Sign-in is drawn before the desktop exists: out of reach.
- `askConfirm` is the browser's own `confirm`, or in the desktop client a dialog appended to
  `document.body`: out of reach.
- The approval cards (`ProposalCard`, `SheetChangeCard`) stand inside the views, but in a shadow root of
  their own (`TrustedSurface`): a theme's rules cannot match them. They wear a few of the theme's values,
  which the shell reads, checks for contrast and writes out itself (`trustedLook.ts`, D113's amendment).
- The forms that give a scope stand in the same surface, wherever a page draws them: the sheet scope
  (`SheetScopeCard`), the Akten scope (`project/AktenScopeCard.tsx`), the mandate of an order
  (`project/MessageCards.tsx`), the scope of an agent's run and the grants of a project agent (`AskAgent`
  and `ScopeEditor` in `project/AgentScopeForms.tsx`), the workshop scope (`project/WorkshopScopeCard.tsx`), an
  issue's tries and self-tests (`project/IssueScopeCards.tsx`).
  Prepared changes (`ChangeSetCard`, `SingleChanges`) and the form that deletes for good
  (`project/PurgeForm.tsx`) stand in it too, and so does a request, proposal or order of an application that waits
  for a click (`project/MessageCards.tsx`), with its message, and a fix with its roll-out: the row in an
  issue's history (`project/FixHistoryRow.tsx`) and the card on Home (`home/FixCard.tsx`).
  In all of them a character that turns the reading direction is written as its number, `[U+202E]`
  (`directionMarks.ts`). A card that is drawn outside the surface takes the same ref, `showDirections`,
  with a row in `directionCards.test.tsx`; a question asked with `askConfirm` is written that way too.
  A new one goes into `TrustedSurface` as well, in a small file of its own that joins the hub's
  `SECURITY_CORE` (D104), with a row in `scopeForms.test.tsx`; `trustedStyle.ts` has the styles of its fields.
- `Dialog` is drawn inside the views, under `.dt-root`: a theme's CSS reaches it.

**What goes here**

- Sign-in and sign-out (today `components/Login.tsx`).
- Approval cards and confirmations of state-changing actions (D15, D83): the card that shows exactly what
  a click covers (today `agent/Proposals.tsx`, `components/askConfirm.tsx`, `components/Dialog.tsx`).
- The error boundary around each view (today `Boundary` in `layout/modules/ModuleView.tsx`).

**What does not**

- Pages and their content: they are views (`views/`).
- The engines that arrange views (windows, taskbar, `single`, `dashboard`): they stay in `desktop/`, as
  trusted code a theme chooses but does not write.

A shell part may be imported by views; a shell part never imports a view. The parts above move here one
at a time, each in its own PR, so each move can be reviewed against D15/D83 on its own.
