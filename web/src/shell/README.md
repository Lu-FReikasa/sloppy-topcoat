# shell/

The **trusted shell** (D113): the parts no theme may restyle or replace, because they carry a person's
decision or identity. Theme CSS is nested under the desktop root (`.dt-root`, `desktop/theme.ts`), so
only what is drawn outside that root is out of a theme's reach. Where each part stands today:

- Sign-in is drawn before the desktop exists: out of reach.
- `askConfirm` is the browser's own `confirm`, or in the desktop client a dialog appended to
  `document.body`: out of reach.
- The approval cards (`ProposalCard`) and `Dialog` are drawn inside the views, under `.dt-root`: a
  theme's CSS reaches them. Moving them here, drawn outside that root, is where D113's promise gets built.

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
