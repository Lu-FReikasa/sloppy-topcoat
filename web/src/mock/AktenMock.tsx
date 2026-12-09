// D138 step 4: a layout mock of the one conversation with Clipper, before any chip UI is built.
// Static sample data, no hub calls. It replaces the chat window's content only when the page is
// opened with `?mock=akten` (render.tsx), so the maintainer can judge the layout in the desktop
// overlay (`npm run overlay-layout` with MOCK=akten) before step 5 builds the real thing.
import { useTranslation } from "react-i18next";
import "./akten-mock.css";

type Chip =
  | { kind: "filed"; ablage: string; akte: string }
  | { kind: "suggested"; ablage: string; akte: string }
  | { kind: "none" };

interface Turn {
  who: "person" | "clipper";
  text: string;
  chip?: Chip;
  /** a proposal card (D83): Clipper never creates an Akte by itself */
  propose?: { ablage: string; akte: string; reason: string };
  /** a finished order, told as one line at the top of the answer */
  report?: { akte: string; text: string };
}

interface Card {
  akte: string;
  ablage: string;
  line: string;
}

interface Sample {
  turns: Turn[];
  board: Record<"new" | "working" | "waiting" | "done", Card[]>;
}

// sample data in the person's language: not interface text, so not in the catalogues
const SAMPLES: Record<"en" | "de", Sample> = {
  en: {
    turns: [
      {
        who: "person",
        text: "The nightly backup to the NAS failed again. Can you find out why?",
        chip: { kind: "filed", ablage: "Homelab", akte: "Backup" },
      },
      {
        who: "clipper",
        text: "I asked Administration to read the last backup logs on node-amd. I will tell you what it finds.",
        chip: { kind: "filed", ablage: "Homelab", akte: "Backup" },
      },
      {
        who: "person",
        text: "Also, Jellyfin keeps buffering on the TV since yesterday.",
        chip: { kind: "suggested", ablage: "Media", akte: "Jellyfin" },
      },
      {
        who: "clipper",
        report: {
          akte: "Backup",
          text: "The backup failed because the target disk is 98 % full.",
        },
        text: "That sounds like transcoding. Shall I open an Akte for it?",
        propose: {
          ablage: "Media",
          akte: "Jellyfin buffering",
          reason: "a new problem, no open Akte fits",
        },
      },
      {
        who: "person",
        text: "What's the weather tomorrow?",
        chip: { kind: "none" },
      },
    ],
    board: {
      new: [
        {
          akte: "Jellyfin buffering",
          ablage: "Media",
          line: "proposed 2 min ago",
        },
      ],
      working: [
        {
          akte: "Backup",
          ablage: "Homelab",
          line: "Administration reads the logs",
        },
        {
          akte: "UPS runtime",
          ablage: "Research",
          line: "report draft 2 of 3",
        },
      ],
      waiting: [
        {
          akte: "GPU driver update",
          ablage: "PC",
          line: "restart node-nvidia? needs your yes",
        },
      ],
      done: [
        {
          akte: "Router firmware",
          ablage: "Homelab",
          line: "closed: updated, works",
        },
      ],
    },
  },
  de: {
    turns: [
      {
        who: "person",
        text: "Das nächtliche Backup aufs NAS ist wieder fehlgeschlagen. Findest du heraus, warum?",
        chip: { kind: "filed", ablage: "Homelab", akte: "Backup" },
      },
      {
        who: "clipper",
        text: "Ich habe die Verwaltung gebeten, die letzten Backup-Logs auf node-amd zu lesen. Ich sage dir, was sie findet.",
        chip: { kind: "filed", ablage: "Homelab", akte: "Backup" },
      },
      {
        who: "person",
        text: "Außerdem ruckelt Jellyfin seit gestern auf dem Fernseher.",
        chip: { kind: "suggested", ablage: "Medien", akte: "Jellyfin" },
      },
      {
        who: "clipper",
        report: {
          akte: "Backup",
          text: "Das Backup scheiterte, weil die Zielplatte zu 98 % voll ist.",
        },
        text: "Das klingt nach Transcoding. Soll ich dafür eine Akte anlegen?",
        propose: {
          ablage: "Medien",
          akte: "Jellyfin ruckelt",
          reason: "ein neues Problem, keine offene Akte passt",
        },
      },
      {
        who: "person",
        text: "Wie wird das Wetter morgen?",
        chip: { kind: "none" },
      },
    ],
    board: {
      new: [
        {
          akte: "Jellyfin ruckelt",
          ablage: "Medien",
          line: "vor 2 Min. vorgeschlagen",
        },
      ],
      working: [
        {
          akte: "Backup",
          ablage: "Homelab",
          line: "Verwaltung liest die Logs",
        },
        {
          akte: "USV-Laufzeit",
          ablage: "Recherche",
          line: "Berichtsentwurf 2 von 3",
        },
      ],
      waiting: [
        {
          akte: "GPU-Treiber-Update",
          ablage: "PC",
          line: "node-nvidia neu starten? braucht dein Ja",
        },
      ],
      done: [
        {
          akte: "Router-Firmware",
          ablage: "Homelab",
          line: "abgeschlossen: aktualisiert, läuft",
        },
      ],
    },
  },
};

function ChipView({ chip }: { chip: Chip }) {
  const { t } = useTranslation();
  if (chip.kind === "none")
    return (
      <div className="am-chip am-chip-none">
        <span>{t("aktenMock.notFiled")}</span>
        <button type="button" className="am-link">
          {t("aktenMock.file")}
        </button>
      </div>
    );
  const place = `${chip.ablage} › ${chip.akte}`;
  if (chip.kind === "filed")
    return (
      <div className="am-chip am-chip-filed">
        <span>{t("aktenMock.filedIn", { place })}</span>
        <button type="button" className="am-link">
          {t("aktenMock.refile")}
        </button>
      </div>
    );
  return (
    <div className="am-chip am-chip-suggested">
      <span>{t("aktenMock.suggested", { place })}</span>
      <button type="button" className="am-link">
        {t("aktenMock.fileHere")}
      </button>
      <button type="button" className="am-link">
        {t("aktenMock.otherAkte")}
      </button>
    </div>
  );
}

const COLUMNS = ["new", "working", "waiting", "done"] as const;

export function AktenMock() {
  const { t, i18n } = useTranslation();
  const sample = SAMPLES[i18n.language.startsWith("de") ? "de" : "en"];
  return (
    <div className="am">
      <div className="am-grid">
        <section className="am-talk" aria-label={t("aktenMock.conversation")}>
          <p className="am-banner">{t("aktenMock.banner")}</p>
          <ol className="am-turns">
            {sample.turns.map((turn, i) => (
              <li key={i} className={`am-turn am-${turn.who}`}>
                {turn.report && (
                  <p className="am-report">
                    <strong>{turn.report.akte}:</strong> {turn.report.text}{" "}
                    <button type="button" className="am-link">
                      {t("aktenMock.openAkte")}
                    </button>
                  </p>
                )}
                <p className="am-text">{turn.text}</p>
                {turn.propose && (
                  <div
                    className="am-card"
                    role="group"
                    aria-label={t("aktenMock.newAkte")}
                  >
                    <strong>{t("aktenMock.newAkte")}</strong>
                    <dl>
                      <dt>{t("aktenMock.title")}</dt>
                      <dd>{turn.propose.akte}</dd>
                      <dt>{t("aktenMock.ablage")}</dt>
                      <dd>{turn.propose.ablage}</dd>
                      <dt>{t("aktenMock.reason")}</dt>
                      <dd>{turn.propose.reason}</dd>
                    </dl>
                    <div className="am-actions">
                      <button type="button">{t("aktenMock.create")}</button>
                      <button type="button">{t("aktenMock.notNow")}</button>
                    </div>
                  </div>
                )}
                {turn.chip && <ChipView chip={turn.chip} />}
              </li>
            ))}
          </ol>
          <div className="am-input">
            <input
              aria-label={t("aktenMock.write")}
              placeholder={t("aktenMock.write")}
            />
            <button type="button">{t("aktenMock.send")}</button>
          </div>
        </section>
        <section className="am-board" aria-label={t("aktenMock.board")}>
          {COLUMNS.map((col) => (
            <div key={col} className={`am-col am-col-${col}`}>
              <h3>
                {t(`aktenMock.col.${col}`)}{" "}
                <span className="am-count">{sample.board[col].length}</span>
              </h3>
              <ul>
                {sample.board[col].map((card) => (
                  <li key={card.akte} className="am-akte">
                    <strong>{card.akte}</strong>
                    <span className="am-ablage">{card.ablage}</span>
                    <span className="am-line">{card.line}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </section>
      </div>
    </div>
  );
}
