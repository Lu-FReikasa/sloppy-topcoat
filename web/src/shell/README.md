# shell/

The **trusted shell** (D113): the parts no theme may restyle or replace, because they carry a person's
decision or identity. Theme CSS is nested under the desktop root (`.dt-root`, `desktop/theme.ts`), so
only what is drawn outside that root is out of a theme's reach. Sign-in already is; the approval cards
and confirmations are still drawn inside the views today, so a theme's CSS reaches them. Moving each
part here is where it gets out of the theme's reach.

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
