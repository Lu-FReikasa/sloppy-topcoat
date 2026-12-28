/** What is doubtful about the open sheet, and the question about its verses when there are many
 *  and the recordings do not settle it. */
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";

import type { SheetFinding, VerseChoice } from "./types";

interface Props {
  checks: SheetFinding[];
  choice: VerseChoice | null;
  onKeep: (sections: number[]) => void;
  /** An answer is on its way: a second click would be refused as made on an old version. */
  busy: boolean;
}

/** Why a source was ruled out, in words (`flags_of` in `sheets/research.py`: "version:live"). */
function flagText(flag: string, t: TFunction): string {
  const at = flag.indexOf(":");
  const [name, value] = at < 0 ? [flag, ""] : [flag.slice(0, at), flag.slice(at + 1)];
  return t(`sheets.flag.${name}`, { value, defaultValue: flag });
}

export function Checks({ checks, choice, onKeep, busy }: Props) {
  const { t } = useTranslation();
  if (checks.length === 0) return null;
  return (
    <section className="sheet-checks" data-testid="sheet-checks" aria-label={t("sheets.check.title")}>
      <h3>{t("sheets.check.title")}</h3>
      <ul>
        {checks.map((c) => (
          <li key={c.code}>{t(`sheets.check.${c.code}`, { detail: c.detail.map((d) => (c.code === "unverified" ? flagText(d, t) : d)).join(" · ") })}</li>
        ))}
      </ul>
      {choice && <Verses key={choice.verses.map((v) => `${v.index} ${v.line}`).join("\n")} choice={choice} onKeep={onKeep} busy={busy} />}
    </section>
  );
}

function Verses({ choice, onKeep, busy }: { choice: VerseChoice; onKeep: Props["onKeep"]; busy: boolean }) {
  const { t } = useTranslation();
  const [ticked, setTicked] = useState(() => new Set(choice.verses.filter((v) => v.keep).map((v) => v.index)));
  const toggle = (index: number) => {
    const next = new Set(ticked);
    if (!next.delete(index)) next.add(index);
    setTicked(next);
  };
  return (
    <div className="sheet-verses">
      {choice.verses.map((v) => (
        <label key={v.index}>
          <input type="checkbox" checked={ticked.has(v.index)} onChange={() => toggle(v.index)} />
          <span>
            <strong>{v.label}</strong> {v.line}
            {v.sung !== null && <span className="muted small"> · {t("sheets.check.sung", { n: v.sung, of: choice.recordings })}</span>}
          </span>
        </label>
      ))}
      <div className="sheet-controls">
        <button type="button" disabled={busy || ticked.size === 0} onClick={() => onKeep(choice.verses.map((v) => v.index).filter((i) => ticked.has(i)))}>
          {t("sheets.check.keepTicked")}
        </button>
        <button type="button" disabled={busy} onClick={() => onKeep(choice.verses.map((v) => v.index))}>
          {t("sheets.check.keepAll")}
        </button>
      </div>
      <p className="muted small">{t("sheets.check.historyHint")}</p>
    </div>
  );
}
