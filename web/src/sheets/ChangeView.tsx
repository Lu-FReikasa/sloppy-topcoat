import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { changeWords, partName } from "../shell/changeWords";
import { asWritten } from "./collapse";
import { Body, kindClass, Line } from "./SheetBody";
import type { ChangedLine, ChangedPart, SheetChange, SheetLine, SheetSection } from "./types";

const VIEWS = ["changes", "before", "after"] as const;
type View = (typeof VIEWS)[number];
const SIGN = { same: "", removed: "−", changed: "~", added: "+" } as const;

/** A change of a sheet drawn in the sheet: what goes is struck through and marked −, what comes is
 *  marked +, a changed line ~ with the old beside the new, down to the single chord (never by its
 *  colour alone). Parts that stay are folded to one line. "Before" and "after" are the plain sheet.
 *  Printing and the stage show the sheet itself, never these marks. */
export function ChangeView({ change }: { change: SheetChange }) {
  const { t } = useTranslation();
  const [view, setView] = useState<View>("changes");
  return (
    <div className="sheet-change" data-testid="sheet-change">
      <div className="sheet-switch" role="group" aria-label={t("sheetChange.view.label")}>
        {VIEWS.map((v) => (
          <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)}>
            {t(`sheetChange.view.${v}`)}
          </button>
        ))}
      </div>
      {change.sounding && <p className="muted small">{t("sheetChange.sounding")}</p>}
      {view === "changes" ? (
        <Changes change={change} />
      ) : (
        <Body items={asWritten((view === "before" ? change.before : change.after).sections)} anchors={false} />
      )}
    </div>
  );
}

function Changes({ change }: { change: SheetChange }) {
  const { t } = useTranslation();
  const head = change.notes.filter((n) => n.what === "field" || n.what === "shift");
  return (
    <div className="sheet-body">
      {head.map((n, i) => (
        <Marked key={i} state={n.op}>
          {changeWords(n, t)}
        </Marked>
      ))}
      {runs(change.parts).map((run) =>
        run[0]!.state === "same" ? (
          <Same key={key(run[0]!)} parts={run} change={change} />
        ) : (
          run.map((p) => <Part key={key(p)} part={p} change={change} />)
        ),
      )}
    </div>
  );
}

const key = (p: ChangedPart): string => `${p.old ?? "-"}:${p.new ?? "-"}`;

/** Neighbouring parts that stayed the same, together; every other part by itself. */
function runs(parts: readonly ChangedPart[]): ChangedPart[][] {
  return parts.reduce<ChangedPart[][]>((out, p) => {
    const last = out[out.length - 1];
    if (last && p.state === "same" && last[0]!.state === "same") last.push(p);
    else out.push([p]);
    return out;
  }, []);
}

function Same({ parts, change }: { parts: ChangedPart[]; change: SheetChange }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const sections = parts.map((p) => change.after.sections[p.new!]!);
  return (
    <>
      <button type="button" className="sheet-change-same" aria-expanded={open} onClick={() => setOpen(!open)}>
        {sections.map((s) => partName(s.label, s.kind, t)).join(", ")} ·{" "}
        {t(change.shift ? "sheetChange.view.moved" : "sheetChange.view.unchanged")}
      </button>
      {open && <Body items={asWritten(sections)} anchors={false} />}
    </>
  );
}

function Part({ part, change }: { part: ChangedPart; change: SheetChange }) {
  const { t } = useTranslation();
  const before = part.old === null ? undefined : change.before.sections[part.old];
  const after = part.new === null ? undefined : change.after.sections[part.new];
  const shown = (after ?? before)!;
  const name = (s: SheetSection) => partName(s.label, s.kind, t);
  const renamed = before && after && name(before) !== name(after);
  return (
    <section className={`sheet-part ${kindClass(shown.kind)}`}>
      <h3 className="sheet-part-label">
        {renamed ? (
          <>
            <del>{name(before)}</del> <ins>{name(after)}</ins>
          </>
        ) : part.state === "changed" ? (
          name(shown)
        ) : (
          <Marked state={part.state}>{name(shown)}</Marked>
        )}
        {shown.repeat_of !== null && <span className="muted small"> · {t("sheets.repeat")}</span>}
      </h3>
      {part.lines.map((ln, i) => (
        <LineChange key={i} line={ln} before={before} after={after} />
      ))}
    </section>
  );
}

function Marked({ state, children }: { state: ChangedLine["state"]; children: ReactNode }) {
  const { t } = useTranslation();
  const said = state === "same" ? undefined : t(`sheetChange.op.${state}`);
  const text = state === "removed" ? <del>{children}</del> : state === "added" ? <ins>{children}</ins> : children;
  return (
    <div className="sheet-change-row">
      <span className="sheet-change-sign" role={said ? "img" : undefined} aria-label={said} title={said}>
        {SIGN[state]}
      </span>
      <div className="sheet-change-text">{text}</div>
    </div>
  );
}

function LineChange({ line, before, after }: { line: ChangedLine; before?: SheetSection; after?: SheetSection }) {
  const old = line.old === null ? undefined : before?.lines[line.old];
  const now = line.new === null ? undefined : after?.lines[line.new];
  if (line.state === "changed" && old && now) {
    const merged = sameWords(old, now) ? mergeChords(old, now) : null;
    return (
      <Marked state="changed">
        {merged ? (
          <MergedLine cells={merged} />
        ) : (
          <>
            <del>
              <Line line={old} />
            </del>
            <ins>
              <Line line={now} />
            </ins>
          </>
        )}
      </Marked>
    );
  }
  const shown = now ?? old;
  return shown ? (
    <Marked state={line.state}>
      <Line line={shown} />
    </Marked>
  ) : null;
}

// ---------- one line with its old and its new chords ----------

interface Cell {
  text: string;
  old: string;
  now: string;
}

const wordsOf = (ln: SheetLine): string => (ln.segments ?? []).map((s) => s.text).join("");

function sameWords(a: SheetLine, b: SheetLine): boolean {
  return a.comment === undefined && b.comment === undefined && wordsOf(a) === wordsOf(b);
}

/** The chords over each place of the words (several at one place stay together). */
function chordsAt(line: SheetLine): Map<number, string> {
  const out = new Map<number, string>();
  let at = 0;
  for (const s of line.segments ?? []) {
    if (s.chord !== null) out.set(at, [out.get(at), s.chord].filter(Boolean).join(" "));
    at += s.text.length;
  }
  return out;
}

/** Both lines over their common words: a column starts wherever one of them has a chord. */
export function mergeChords(before: SheetLine, after: SheetLine): Cell[] {
  const text = wordsOf(after);
  const [old, now] = [chordsAt(before), chordsAt(after)];
  const starts = [...new Set([0, ...old.keys(), ...now.keys()])].sort((a, b) => a - b);
  return starts.map((at, i) => ({
    text: text.slice(at, starts[i + 1] ?? text.length),
    old: old.get(at) ?? "",
    now: now.get(at) ?? "",
  }));
}

function MergedLine({ cells }: { cells: readonly Cell[] }) {
  const wordless = cells.every((c) => !c.text.trim());
  return (
    <div className={`sheet-line${wordless ? " sheet-line-chords" : ""}`}>
      {cells.map((c, i) => (
        <span key={i} className="sheet-seg">
          <span className="sheet-chord">
            {c.old === c.now ? (
              c.now || " "
            ) : (
              <>
                {c.old && <del>{c.old}</del>}
                {c.old && c.now && " "}
                {c.now && <ins>{c.now}</ins>}
              </>
            )}
          </span>
          <span className="sheet-text">{c.text || " "}</span>
        </span>
      ))}
    </div>
  );
}
