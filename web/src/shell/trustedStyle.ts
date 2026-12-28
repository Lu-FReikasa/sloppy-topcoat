/**
 * The stylesheet of a {@link TrustedSurface} (#856, D113): the only CSS that reaches an approval
 * card. A string rather than a .css file, so the same text is what the build ships and what the
 * tests read.
 *
 * - `:host` resets every property the host could be given or inherit. Declarations marked
 *   `!important` inside a shadow tree win over the page's own `!important` ones on the host, so no
 *   theme rule can hide, move, fade or recolour the host itself. The host's own `::before` and
 *   `::after` are styled from outside, so they are switched off here; the host is a grid, which
 *   has no `::first-line` or `::first-letter` a theme could shrink or hide.
 * - No custom property at all, the card's own included: a page-wide `@property` can register a
 *   name with another syntax and turn every `var()` of it into nothing. The colours are written
 *   out, light or dark after the system setting, or as the shell took them from the theme and
 *   checked them (`trustedLook.ts`: a second sheet of literals behind this one).
 * - Marks on text (a selection, a misspelt word) are written out for the card too: a browser hands
 *   them down from the page into a shadow tree, whatever `all: initial` says on the host.
 * - Only generic font families: a page-wide `@font-face` can take any family name ("Segoe UI",
 *   "Consolas") and draw other letters, but not `system-ui`, `sans-serif` or `monospace`.
 */

export interface Palette {
  bg: string;
  text: string;
  muted: string;
  border: string;
  accent: string;
  onAccent: string;
  bad: string;
  ok: string;
  warn: string;
  code: string;
  scheme: "light" | "dark";
}

export const LIGHT: Palette = {
  bg: "#ffffff",
  text: "#1b1f24",
  muted: "#4a5260",
  border: "#8a94a3",
  accent: "#1d5fd1",
  onAccent: "#ffffff",
  bad: "#b42318",
  ok: "#1f7a45",
  warn: "#8a5a00",
  code: "#eef1f5",
  scheme: "light",
};

export const DARK: Palette = {
  bg: "#1e2127",
  text: "#e6e8eb",
  muted: "#a3aab5",
  border: "#6b7380",
  accent: "#6c9af2",
  onAccent: "#0b1220",
  bad: "#ff8080",
  ok: "#4cc386",
  warn: "#e0a040",
  code: "#2a2e35",
  scheme: "dark",
};

/** Every rule that carries a colour, for one palette. */
export function colours(c: Palette): string {
  return `
.trusted {
  color-scheme: ${c.scheme};
  background: ${c.bg};
  color: ${c.text};
  border: 2px solid ${c.accent};
}
.trusted code,
.trusted pre {
  background: ${c.code};
}
.trusted .muted,
.trusted .event-data {
  color: ${c.muted};
}
.trusted .notice,
.trusted a {
  color: ${c.accent};
}
.trusted .change-op-removed {
  color: ${c.bad};
}
.trusted .change-op-changed {
  color: ${c.warn};
}
.trusted .change-op-added {
  color: ${c.ok};
}
.trusted .error {
  color: ${c.bad};
}
.trusted .warn-text {
  color: ${c.warn};
}
.trusted .ok-text {
  color: ${c.ok};
}
.trusted .badge-guide-done {
  color: ${c.ok};
}
.trusted .badge-guide-timeout,
.trusted .badge-guide-lost,
.trusted .badge-guide-skipped,
.trusted .badge-guide-stopped {
  color: ${c.warn};
}
.trusted .fix-passed,
.trusted .fix-live {
  color: ${c.ok};
}
.trusted .fix-applying,
.trusted .fix-testing {
  color: ${c.accent};
}
.trusted .fix-failed,
.trusted .fix-refused,
.trusted .fix-rolled_back {
  color: ${c.warn};
}
.trusted .fix-draft,
.trusted .fix-queued,
.trusted .fix-waiting,
.trusted .fix-discarded {
  color: ${c.muted};
}
.trusted .guide-step[aria-current="step"] {
  border-left: 3px solid ${c.accent};
}
.trusted button,
.trusted a.button {
  border: 1px solid ${c.border};
  background: ${c.bg};
  color: ${c.text};
}
.trusted button.primary {
  background: ${c.accent};
  border-color: ${c.accent};
  color: ${c.onAccent};
}
.trusted input,
.trusted select,
.trusted textarea {
  border: 1px solid ${c.border};
  background: ${c.bg};
  color: ${c.text};
  accent-color: ${c.accent};
}
.trusted ::placeholder {
  color: ${c.muted};
}
.trusted fieldset {
  border: 1px solid ${c.border};
}
.trusted .plain-text {
  border-left: 3px solid ${c.border};
  background: ${c.code};
}
.trusted .app-badge.is-write {
  background: ${c.accent};
  border-color: ${c.accent};
  color: ${c.onAccent};
}
.trusted table.grants tr {
  border-bottom: 1px solid ${c.border};
}
.trusted::selection,
.trusted *::selection {
  background: ${c.accent};
  color: ${c.onAccent};
  text-shadow: none;
  text-decoration: none;
}
.trusted::spelling-error,
.trusted *::spelling-error {
  background: ${c.bg};
  color: ${c.text};
  text-shadow: none;
  text-decoration: spelling-error;
}
.trusted::grammar-error,
.trusted *::grammar-error {
  background: ${c.bg};
  color: ${c.text};
  text-shadow: none;
  text-decoration: grammar-error;
}
.trusted a:focus-visible,
.trusted button:focus-visible,
.trusted input:focus-visible,
.trusted select:focus-visible,
.trusted textarea:focus-visible,
.trusted summary:focus-visible {
  outline: 2px solid ${c.accent};
}
.trusted .proposal-target {
  border-left: 3px solid ${c.border};
}`;
}

export const TRUSTED_CSS = `
:host {
  all: initial !important;
  display: grid !important;
  position: relative !important;
  visibility: visible !important;
  opacity: 1 !important;
  transform: none !important;
  filter: none !important;
  clip-path: none !important;
  mask: none !important;
  pointer-events: auto !important;
  z-index: auto !important;
  content-visibility: visible !important;
  margin: 0.4rem 0 !important;
}
:host::before,
:host::after {
  content: none !important;
  display: none !important;
}
.trusted {
  display: block;
  visibility: visible;
  box-sizing: border-box;
  min-width: 0;
  border-radius: 8px;
  padding: 0.6rem 0.8rem;
  font-family: system-ui, sans-serif;
  font-size: 15px;
  font-weight: 400;
  font-style: normal;
  line-height: 1.45;
  letter-spacing: normal;
  word-spacing: normal;
  text-align: start;
  text-transform: none;
  text-decoration: none;
  text-shadow: none;
  white-space: normal;
  overflow-wrap: anywhere;
  direction: ltr;
  container-type: inline-size;
}
.trusted *,
.trusted *::before,
.trusted *::after {
  box-sizing: border-box;
}
.trusted h3 {
  margin: 0;
  font-size: 1rem;
  font-weight: 600;
}
.trusted p {
  margin: 0.4rem 0;
}
.trusted code,
.trusted pre {
  font-family: monospace, monospace;
  font-size: 0.85em;
  border-radius: 4px;
}
.trusted code {
  padding: 0 0.25rem;
}
.trusted pre {
  margin: 0.4rem 0;
  padding: 0.4rem 0.6rem;
  overflow: auto;
  white-space: pre-wrap;
}
.trusted pre.diff {
  max-height: 24rem;
  white-space: pre;
}
.trusted .detail-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.25rem 0.5rem;
}
/* the state beside the title is never squeezed: with no room for both it goes below */
.trusted .detail-head > h3 {
  flex: 1 1 12rem;
  min-width: 0;
}
.trusted .detail-head > span {
  flex: none;
  max-width: 100%;
}
.trusted .badge {
  display: inline-block;
  padding: 0.1rem 0.55rem;
  border-radius: 999px;
  border: 1px solid currentColor;
  font-size: 0.8rem;
  font-weight: 600;
  white-space: nowrap;
}
.trusted .small,
.trusted .event-data {
  font-size: 0.85rem;
}
.trusted .event-data {
  display: block;
  word-break: break-all;
}
.trusted details summary {
  cursor: pointer;
}
.trusted dl.proposal-facts {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 0.2rem 0.8rem;
  margin: 0.5rem 0;
}
.trusted dl.proposal-facts dt {
  font-weight: 600;
}
.trusted dl.proposal-facts dd {
  margin: 0;
}
/* a narrow card (phones, a small window): each fact under its label, not squeezed beside it */
@container (max-width: 30rem) {
  .trusted dl.proposal-facts {
    grid-template-columns: 1fr;
    row-gap: 0;
  }
  .trusted dl.proposal-facts dd {
    margin: 0 0 0.35rem 0.8rem;
  }
}
.trusted .proposal-target {
  margin: 0.5rem 0;
  padding: 0.4rem 0.6rem;
}
.trusted .proposal-target h4 {
  margin: 0 0 0.25rem;
  font-size: 0.85rem;
  font-weight: 600;
}
.trusted .proposal-target-peers {
  margin: 0.2rem 0 0;
  padding-left: 1.1rem;
  font-size: 0.9em;
}
.trusted .guide-steps {
  margin: 0.5rem 0;
  padding-left: 1.4rem;
}
.trusted .guide-step {
  margin: 0.4rem 0;
}
.trusted .guide-step[aria-current="step"] {
  padding-left: 0.5rem;
}
.trusted .guide-say {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 0.5rem;
}
.trusted .guide-facts {
  margin: 0.15rem 0 0;
  padding-left: 1rem;
}
.trusted .dialog-actions + details {
  margin-top: 0.75rem;
}
.trusted .dialog-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.6rem;
}
.trusted button,
.trusted a.button {
  font: inherit;
  min-height: 40px;
  padding: 0.35rem 0.8rem;
  border-radius: 8px;
  cursor: pointer;
}
.trusted a.button {
  display: inline-flex;
  align-items: center;
  text-decoration: none;
}
/* the fields of a scope form: how long, what for, and what is asked */
.trusted label {
  display: grid;
  gap: 0.2rem;
  margin: 0.5rem 0;
  font-size: 0.85rem;
}
.trusted label.check {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-height: 40px;
}
.trusted input,
.trusted select,
.trusted textarea {
  width: 100%;
  min-width: 0;
  min-height: 40px;
  margin: 0;
  padding: 0.35rem 0.6rem;
  border-radius: 8px;
  font: inherit;
  font-size: 16px;
}
.trusted textarea {
  display: block;
  resize: vertical;
}
.trusted input[type="checkbox"],
.trusted input[type="radio"] {
  flex: none;
  width: 18px;
  height: 18px;
  min-height: 0;
}
.trusted ::placeholder {
  opacity: 1;
}
.trusted fieldset {
  min-width: 0;
  margin: 0.75rem 0 0;
  padding: 0.4rem 0.75rem 0.75rem;
  border-radius: 8px;
}
/* prepared changes: each operation or new entry with what it writes */
.trusted .change-ops,
.trusted .change-items,
.trusted .batch-tasks {
  margin: 0.5rem 0;
  padding-left: 1.6rem;
}
.trusted .change-items {
  padding-left: 0;
  list-style: none;
}
.trusted .change-ops > li,
.trusted .change-items > li {
  margin: 0 0 0.75rem;
}
.trusted .batch-tasks > li {
  margin: 0.3rem 0;
}
.trusted .change-ops label.check {
  margin: 0;
  font-size: 1rem;
}
.trusted .change-ops label.check > strong {
  flex: none;
  max-width: 100%;
}
.trusted .change-ops label.check > span {
  flex: 1 1 12rem;
  min-width: 0;
}
.trusted .batch-tasks > li > .app-badge {
  margin-left: 0.4rem;
}
.trusted .plain-text {
  max-height: 16rem;
  margin: 0.2rem 0;
  padding: 0.4rem 0.55rem;
  overflow: auto;
  font: inherit;
  font-size: 0.9rem;
  white-space: pre-wrap;
}
.trusted dl.change-fields {
  margin: 0.3rem 0;
}
.trusted dl.change-fields > div {
  display: grid;
  grid-template-columns: 10rem minmax(0, 1fr);
  gap: 0.5rem;
  margin: 0.15rem 0;
}
.trusted dl.change-fields dd {
  margin: 0;
}
.trusted .app-badge {
  display: inline-block;
  padding: 0.1rem 0.55rem;
  border: 1px solid currentColor;
  border-radius: 999px;
  font-size: 0.8rem;
}
.trusted button.link {
  display: block;
}
@container (max-width: 30rem) {
  .trusted .badge {
    border-radius: 8px;
    white-space: normal;
  }
  .trusted .app-badge {
    border-radius: 8px;
  }
  .trusted .change-ops label.check {
    flex-wrap: wrap;
  }
  .trusted dl.change-fields > div {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
/* the files a fix touches, one below the other */
.trusted .fix-files {
  margin: 0.4rem 0;
  padding: 0;
  list-style: none;
}
/* a row of a fix history: its buttons stand beside the folded output, below it once it is open */
.trusted .fix-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.25rem 0.5rem;
}
.trusted .fix-foot > details {
  flex: 1 1 6rem;
  min-width: 0;
}
.trusted .fix-foot > details[open] {
  flex-basis: 100%;
}
.trusted .fix-foot > .dialog-actions {
  margin: 0 0 0 auto;
}
/* the grants of a project agent: what, and how far */
.trusted table.grants {
  width: 100%;
  margin: 0.5rem 0;
  border-collapse: collapse;
  overflow-wrap: break-word; /* a column is never narrower than its longest word */
}
.trusted table.grants th,
.trusted table.grants td {
  padding: 0.3rem 0.4rem;
  text-align: start;
}
/* the longest grant is read in full, in typewriter letters too */
.trusted table.grants th:last-child {
  width: 19rem;
}
/* no room for the three beside each other: application, action and grant below each other */
@container (max-width: 40rem) {
  .trusted table.grants,
  .trusted table.grants tbody,
  .trusted table.grants tr,
  .trusted table.grants td {
    display: block;
  }
  .trusted table.grants thead {
    display: none;
  }
  .trusted table.grants tr {
    padding: 0.3rem 0;
  }
  .trusted table.grants td {
    padding: 0.1rem 0;
  }
  .trusted table.grants td:first-child {
    font-weight: 600;
  }
}
.trusted legend {
  padding: 0 0.3rem;
  font-size: 0.85rem;
  font-weight: 600;
}
.trusted h4 {
  margin: 0.6rem 0 0.25rem;
  font-size: 0.85rem;
  font-weight: 600;
}
.trusted .change-notes {
  margin: 0;
  padding: 0;
  list-style: none;
}
.trusted .change-notes > li {
  display: flex;
  align-items: baseline;
  gap: 0.6rem;
  margin: 0.3rem 0;
}
.trusted .change-op {
  flex: 0 0 6.5rem;
  border: 1px solid currentColor;
  padding: 0 0.4rem;
  font-size: 0.85rem;
  font-weight: 600;
  white-space: nowrap;
}
.trusted .change-text {
  min-width: 0;
  white-space: pre-wrap;
}
.trusted .change-text summary {
  padding: 0.3rem 0;
}
.trusted .change-lines {
  margin: 0;
  padding: 0 0 0 0.8rem;
  list-style: none;
}
.trusted .change-lines li {
  margin: 0.2rem 0;
}
/* a narrow card: the words under their mark, over the whole width (behind the rules it changes) */
@container (max-width: 30rem) {
  .trusted .change-notes > li {
    display: grid;
    justify-items: start;
    gap: 0.15rem;
    margin: 0.5rem 0;
  }
}
.trusted button.primary {
  font-weight: 600;
}
.trusted button:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.trusted a:focus-visible,
.trusted button:focus-visible,
.trusted input:focus-visible,
.trusted select:focus-visible,
.trusted textarea:focus-visible,
.trusted summary:focus-visible {
  outline-offset: 2px;
}
${colours(LIGHT)}
@media (prefers-color-scheme: dark) {${colours(DARK)}
}
`;
