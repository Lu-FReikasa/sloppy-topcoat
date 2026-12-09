/**
 * The stylesheet of a {@link TrustedSurface} (#856, D113): the only CSS that reaches an approval
 * card. A string rather than a .css file, so the same text is what the build ships and what the
 * tests read.
 *
 * - `:host` resets every property the host could be given or inherit. Declarations marked
 *   `!important` inside a shadow tree win over the page's own `!important` ones on the host, so no
 *   theme rule can hide, move, fade or recolour the host itself.
 * - Nothing here reads a theme token (`var(--…)` from outside): the card has its own palette,
 *   light or dark after the system setting, so a theme cannot make its text invisible.
 */
export const TRUSTED_CSS = `
:host {
  all: initial !important;
  display: block !important;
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
.trusted {
  --t-bg: #ffffff;
  --t-text: #1b1f24;
  --t-muted: #4a5260;
  --t-border: #8a94a3;
  --t-accent: #1d5fd1;
  --t-on-accent: #ffffff;
  --t-bad: #b42318;
  --t-ok: #1f7a45;
  --t-warn: #8a5a00;
  --t-code: #eef1f5;
  color-scheme: light;
  display: block;
  visibility: visible;
  box-sizing: border-box;
  background: var(--t-bg);
  color: var(--t-text);
  border: 2px solid var(--t-accent);
  border-radius: 8px;
  padding: 0.6rem 0.8rem;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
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
}
@media (prefers-color-scheme: dark) {
  .trusted {
    --t-bg: #1e2127;
    --t-text: #e6e8eb;
    --t-muted: #a3aab5;
    --t-border: #6b7380;
    --t-accent: #6c9af2;
    --t-on-accent: #0b1220;
    --t-bad: #ff8080;
    --t-ok: #4cc386;
    --t-warn: #e0a040;
    --t-code: #2a2e35;
    color-scheme: dark;
  }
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
  font-family: ui-monospace, "Cascadia Mono", Consolas, monospace;
  font-size: 0.85em;
  background: var(--t-code);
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
  gap: 0.5rem;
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
.trusted .muted,
.trusted .event-data {
  color: var(--t-muted);
}
.trusted .small,
.trusted .event-data {
  font-size: 0.85rem;
}
.trusted .event-data {
  display: block;
  word-break: break-all;
}
.trusted .notice {
  color: var(--t-accent);
}
.trusted .error {
  color: var(--t-bad);
}
.trusted .warn-text {
  color: var(--t-warn);
}
.trusted .badge-guide-done {
  color: var(--t-ok);
}
.trusted .badge-guide-timeout,
.trusted .badge-guide-lost,
.trusted .badge-guide-skipped,
.trusted .badge-guide-stopped {
  color: var(--t-warn);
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
.trusted .guide-steps {
  margin: 0.5rem 0;
  padding-left: 1.4rem;
}
.trusted .guide-step {
  margin: 0.4rem 0;
}
.trusted .guide-step[aria-current="step"] {
  border-left: 3px solid var(--t-accent);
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
.trusted .dialog-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.6rem;
}
.trusted button {
  font: inherit;
  min-height: 40px;
  padding: 0.35rem 0.8rem;
  border: 1px solid var(--t-border);
  border-radius: 8px;
  background: var(--t-bg);
  color: var(--t-text);
  cursor: pointer;
}
.trusted button.primary {
  background: var(--t-accent);
  border-color: var(--t-accent);
  color: var(--t-on-accent);
  font-weight: 600;
}
.trusted button:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.trusted button:focus-visible,
.trusted summary:focus-visible {
  outline: 2px solid var(--t-accent);
  outline-offset: 2px;
}
`;
