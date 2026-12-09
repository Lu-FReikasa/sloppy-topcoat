# views/

The catalogue of **views**: the pages a theme places (D113, `docs/THEMES.md`). A view knows its data and
draws its content; it does not know which engine shows it (`desktop`, `single`, `dashboard`), in which
window, region or tab, or what frame is around it.

**What goes here**

- One folder per view, named after its module id without `page.` (`page.handovers` → `handovers/`). The
  folder holds the view component, its helpers and their tests, nothing else.
- The component takes plain props: the API client, the props the module registry passes
  (`layout/modules/meta.ts` lists them), and the ticks it reloads on. It reads data through the API client
  and asks for confirmations through the trusted shell (`shell/`; until those parts move, `components/askConfirm`
  and `agent/Proposals`), never through its own dialogs.
- A view may import shared building blocks (`api/`, `chat/Markdown`, `components/`, `types`, i18n) and
  other views' exported pieces.

**What does not**

- Window, taskbar, region or navigation code, the engines and the theme machinery (`desktop/`,
  `webshell/`, `layout/`): a view never imports them. `views/boundary.test.ts` checks this.
- Sign-in, approval cards and other parts a theme must not reach: they belong to `shell/`.

**Adding or moving a view**

1. Move the page into `views/<name>/` (with its tests and helpers) and fix the relative imports.
2. Point its `case` in `layout/modules/render.tsx` at the new path. The module id, its metadata and its
   i18n keys stay as they are, so saved desktops and themes keep working.
3. Run `npx vitest run src/views` and `npx tsc --noEmit`.

Pattern: `handovers/` (Handovers, #184). The other pages follow one at a time.
