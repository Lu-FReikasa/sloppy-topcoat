/** What is doubtful about the open sheet, and the question about its verses when there are many
 *  and the recordings do not settle it. */
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { SheetFinding, VerseChoice } from "./types";

interface Props {
  checks: SheetFinding[];
  choice: VerseChoice | null;
  onKeep: (sections: number[]) => void;
}

export function Checks({ checks, choice, onKeep }: Props) {
  const { t } = useTranslation();
  if (checks.length === 0) return null;
  return (
    <section className="sheet-checks" data-testid="sheet-checks" aria-label={t("sheets.check.title")}>
      <h3>{t("sheets.check.title")}</h3>
      <ul>
        {checks.map((c) => (
          <li key={c.code}>{t(`sheets.check.${c.code}`, { detail: c.detail.join(" · ") })}</li>
        ))}
      </ul>
      {choice && <Verses key={choice.verses.map((v) => v.line).join("\n")} choice={choice} onKeep={onKeep} />}
    </section>
  );
}

function Verses({ choice, onKeep }: { choice: VerseChoice; onKeep: Props["onKeep"] }) {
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
        <button type="button" disabled={ticked.size === 0} onClick={() => onKeep(choice.verses.map((v) => v.index).filter((i) => ticked.has(i)))}>
          {t("sheets.check.keepTicked")}
        </button>
        <button type="button" onClick={() => onKeep(choice.verses.map((v) => v.index))}>
          {t("sheets.check.keepAll")}
        </button>
      </div>
      <p className="muted small">{t("sheets.check.historyHint")}</p>
    </div>
  );
}
