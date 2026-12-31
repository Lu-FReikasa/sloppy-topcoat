/** What the research corrected in the open sheet by itself, each with the sources that say so. */
import { useTranslation } from "react-i18next";

import type { SheetCorrection } from "./types";

export function Corrections({ corrections }: { corrections: SheetCorrection[] }) {
  const { t } = useTranslation();
  if (corrections.length === 0) return null;
  return (
    <section className="sheet-checks" data-testid="sheet-corrections" aria-label={t("sheets.corrected.title")}>
      <h3>{t("sheets.corrected.title")}</h3>
      <ul>
        {corrections.map((c) => (
          <li key={`${c.kind} ${c.old} ${c.new}`}>
            {c.kind === "artist" && `${t("sheets.corrected.artist")}: `}
            {c.old} → <strong>{c.new}</strong>
            <span className="small">
              {" · "}
              {c.sources.length === 0 ? t("sheets.corrected.asked") : `${t("sheets.corrected.source")}: `}
              {c.sources.map((s, i) => (
                <span key={i}>
                  {i > 0 && ", "}
                  {s.url ? (
                    <a href={s.url} target="_blank" rel="noreferrer noopener">
                      {s.title}
                    </a>
                  ) : (
                    s.title
                  )}
                </span>
              ))}
            </span>
          </li>
        ))}
      </ul>
      <p className="muted small">{t("sheets.corrected.historyHint")}</p>
    </section>
  );
}
