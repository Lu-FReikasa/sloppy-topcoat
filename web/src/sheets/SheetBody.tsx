import { useTranslation } from "react-i18next";
import { glideTo } from "../motion";
import type { SheetDetail, SheetLine, SheetSection } from "./types";
import type { BodyItem } from "./collapse";

const KINDS = ["intro", "verse", "pre_chorus", "chorus", "bridge", "solo", "riff", "interlude", "outro", "tab", "other"];

/** The colour class of a part of the song (the same colour in the flow and in the sheet). */
export function kindClass(kind: string): string {
  return `sheet-kind-${KINDS.includes(kind) ? kind : "other"}`;
}

/** A short name of a part for the flow: "Verse 2" → "V2", "Chorus" → "C". */
export function flowLabel(kind: string, label: string): string {
  const n = /(\d+)\s*$/.exec(label)?.[1] ?? "";
  const short: Record<string, string> = {
    intro: "In", verse: "V", pre_chorus: "Pre", chorus: "C", bridge: "B",
    solo: "Solo", riff: "Riff", interlude: "Int", outro: "Out", tab: "Tab",
  };
  return (short[kind] ?? (label.slice(0, 3) || "?")) + n;
}
export function Flow({ sheet }: { sheet: SheetDetail }) {
  const { t } = useTranslation();
  return (
    <ol className="sheet-flow" aria-label={t("sheets.flow")} data-testid="sheet-flow">
      {sheet.view.flow.map((f) => (
        <li key={f.index} className={`sheet-flow-step ${kindClass(f.kind)}`} title={f.label}>
          <a href={`#sheet-part-${f.index}`} onClick={(e) => {
            e.preventDefault();
            glideTo(document.getElementById(`sheet-part-${f.repeat_of ?? f.index}`));
          }}>
            {flowLabel(f.kind, f.label)}
          </a>
        </li>
      ))}
    </ol>
  );
}

/** `anchors` off for the stage's hidden measuring copy, so ids stay unique on the page. */
export function Body({ items, anchors: withAnchors = true }: { items: BodyItem[]; anchors?: boolean }) {
  const { t } = useTranslation();
  const name = (s: SheetSection) => s.label || t(`sheets.kind.${KINDS.includes(s.kind) ? s.kind : "other"}`);
  return (
    <div className="sheet-body">
      {items.map(({ section: s, again, times, indices }) => {
        // the flow links to every part; parts merged into this block keep their anchor here
        const id = (i: number) => (withAnchors ? `sheet-part-${i}` : undefined);
        const anchors = withAnchors && indices.slice(1).map((i) => <span key={i} id={id(i)} />);
        const count = times > 1 && <span className="sheet-times"> ×{times}</span>;
        if (again)
          return (
            <section key={s.index} id={id(s.index)} className={`sheet-part sheet-again ${kindClass(s.kind)}`} data-testid="sheet-again">
              {anchors}
              <h3 className="sheet-part-label">
                {name(s)}
                {count}
                <span className="muted small"> · {t("sheets.asAbove")}</span>
              </h3>
            </section>
          );
        return (
          <section key={s.index} id={id(s.index)} className={`sheet-part ${kindClass(s.kind)}`}>
            {anchors}
            <h3 className="sheet-part-label">
              {name(s)}
              {count}
              {s.repeat_of !== null && <span className="muted small"> · {t("sheets.repeat")}</span>}
            </h3>
            {s.lines.map((ln, i) => (
              <Line key={i} line={ln} />
            ))}
          </section>
        );
      })}
    </div>
  );
}

/** A line as chords over lyrics: each piece is a column with its chord on top. */
export function Line({ line }: { line: SheetLine }) {
  if (line.comment !== undefined) return <div className="sheet-comment">{line.comment}</div>;
  const segs = line.segments ?? [];
  // a line of chords only; "x4" after it is a repeat mark, shown as such
  const repeat = /(?:^|\s)x(\d+)(?=\s|$)/i.exec(segs.map((g) => g.text).join(" "))?.[1];
  const lyricless = segs.every((g) => !g.text.replace(/(?:^|\s)x\d+(?=\s|$)/i, "").trim());
  return (
    <div className={`sheet-line${lyricless ? " sheet-line-chords" : ""}`}>
      {lyricless
        ? segs.map((g, i) => <Seg key={i} {...g} />)
        : words(segs).map((word, i) => (
            <span key={i} className="sheet-word">
              {word.map((g, k) => (
                <Seg key={k} {...g} joined={k < word.length - 1} />
              ))}
            </span>
          ))}
      {lyricless && repeat && <span className="sheet-repeat">×{repeat}</span>}
    </div>
  );
}

function Seg({ chord, text, joined = false }: { chord: string | null; text: string; joined?: boolean }) {
  return (
    <span className={`sheet-seg${joined ? " is-joined" : ""}`}>
      <span className="sheet-chord">{chord ?? "\u00a0"}</span>
      <span className="sheet-text">{text.length ? text : "\u00a0"}</span>
    </span>
  );
}

/** The segments regrouped into words, so a line wraps between words and never inside one. The
 *  chord stays on the first piece of its segment; the other pieces get an empty one (its height
 *  comes from the style, so the lyrics stay one run of text). */
function words(segs: readonly { chord: string | null; text: string }[]) {
  const out: { chord: string | null; text: string }[][] = [[]];
  for (const g of segs) {
    // "eins zwei" → "eins ", "zwei"; an empty text stays one piece (its chord must show)
    const pieces = g.text.match(/[^ ]* +|[^ ]+/g) ?? [""];
    pieces.forEach((text, i) => {
      out[out.length - 1]!.push({ chord: i === 0 ? g.chord : "", text });
      if (text.endsWith(" ")) out.push([]);
    });
  }
  return out.filter((word) => word.length > 0);
}
