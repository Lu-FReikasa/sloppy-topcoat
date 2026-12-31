// What the pictures of the handbook pages show: an invented person's sheets, in the language of the
// picture, their documents (handbook-documents.mjs), cases (handbook-cases.mjs), conversations (handbook-chat.mjs), home lab
// (handbook-homelab.mjs), repositories (handbook-development.mjs), settings (handbook-settings.mjs), models and flows (handbook-models.mjs), the admin sections (handbook-admin.mjs) and what waits and runs (handbook-start.mjs). Everything else comes from the pictures of README.md (readme-data.mjs).
import { fakeAnswer } from "./census-data.mjs";
import { adminIn } from "./handbook-admin.mjs";
import { casesIn } from "./handbook-cases.mjs";
import { chatIn } from "./handbook-chat.mjs";
import { developmentIn } from "./handbook-development.mjs";
import { documentsIn } from "./handbook-documents.mjs";
import { homelabIn } from "./handbook-homelab.mjs";
import { modelsIn } from "./handbook-models.mjs";
import { settingsIn } from "./handbook-settings.mjs";
import { startIn } from "./handbook-start.mjs";
import { readmeAnswer } from "./readme-data.mjs";

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();

/** The sheet that is open in the pictures. */
export const SHEET_ID = uuid(700);

const WORDS = {
  en: {
    songs: [["Lamp in the Rack", "The Placeholders", "A", 2], ["Copper Lights", "The Placeholders", "E", 0], ["Distant Tide", "Example Band", "Am", 0], ["Late Train Home", "Example Band", "D", 0]],
    labels: ["Verse 1", "Chorus", "Verse 2"],
    lines: [
      ["Little green lamp in the ", "corner tonight", "Counting the hours by ", "blinking its light"],
      ["Hum with me, ", "hum with me low", "All of the fans know the ", "way that we go"],
      ["Somebody tripped on the ", "cable again", "Back in a minute, or ", "maybe in ten"],
    ],
    changes: ["The second verse has the words of the live version", "Capo on the 2nd fret"],
    setlist: "Garden party",
  },
  de: {
    songs: [["Lampe im Regal", "Die Platzhalter", "A", 2], ["Kupferlicht", "Die Platzhalter", "E", 0], ["Ferne Flut", "Beispielband", "Am", 0], ["Der letzte Zug", "Beispielband", "D", 0]],
    labels: ["Strophe 1", "Refrain", "Strophe 2"],
    lines: [
      ["Kleine grüne Lampe im ", "Regal in der Nacht", "Zählt alle Stunden und ", "hält still die Wacht"],
      ["Summ mit mir, ", "summ mit mir leis", "Alle Lüfter drehen sich ", "mit uns im Kreis"],
      ["Einer ist wieder am ", "Kabel gestolpert", "Gleich bin ich wieder da, ", "sagt er und poltert"],
    ],
    changes: ["Die zweite Strophe hat den Text der Live-Fassung", "Kapo im 2. Bund"],
    setlist: "Gartenfest",
  },
};
const CHORDS = [["G", "D", "Em", "C"], ["C", "G", "Am", "D"], ["G", "D", "Em", "C"]];

function sheetsIn(lang) {
  const say = WORDS[lang];
  const sheets = say.songs.map(([title, artist, key, capo], i) => ({
    id: uuid(700 + i), title, artist, instrument: "guitar", key, capo, capo_view: true, view_transpose: 0, version_note: "",
    version: i ? 1 : 3, sources: 2, report_id: null, updated_at: ago(3 + i * 50), created_at: ago(200 + i * 50),
  }));
  const sections = say.labels.map((label, i) => {
    const [a, b, c, d] = say.lines[i].map((text, n) => ({ chord: CHORDS[i][n], text }));
    return { index: i, kind: i === 1 ? "chorus" : "verse", label, repeat_of: null, lines: [{ segments: [a, b] }, { segments: [c, d] }] };
  });
  sections.push({ index: 3, kind: "chorus", label: say.labels[1], repeat_of: 1, lines: [] });
  const [first] = sheets;
  const version = (number, author, reason, hours) => ({
    number, title: first.title, artist: first.artist, key: "A", capo: number > 1 ? 2 : 0, version_note: "", author, reason,
    restored_from: null, conversation_id: null, message_id: null, proposal_id: null, at: ago(hours),
  });
  return {
    "/api/sheets": { sheets },
    "/api/sheets/trash": { sheets: [] },
    "/api/sheets/research": { jobs: [] },
    "/api/sheets/setlists": {
      setlists: [{ id: uuid(710), name: say.setlist, items: [2, 0, 3].map((n) => ({ sheet_id: uuid(700 + n), newest: true })), updated_at: ago(20), created_at: ago(90) }],
    },
    [`/api/sheets/${SHEET_ID}`]: {
      ...first, source_list: [], checks: [], corrections: [], verse_choice: null,
      view: {
        title: first.title, artist: first.artist, instrument: "guitar", key: "A", key_estimated: false, shown_key: "G", capo: 2, capo_view: true,
        transpose: 0, original_key: "A", chordpro: "", flow: sections.map(({ lines: _lines, ...s }) => s), sections,
      },
    },
    [`/api/sheets/${SHEET_ID}/history`]: {
      versions: [version(3, "agent", say.changes[0], 3), version(2, "person", say.changes[1], 26), version(1, "research", "", 200)],
    },
  };
}
const settings = (lang) => settingsIn(lang, { personas: chatIn(lang)["/api/personas"], core: readmeAnswer("/api/core", {}), memory: readmeAnswer("/api/memory", {}) });
const DATA = Object.fromEntries(["en", "de"].map((lang) => [lang, { ...sheetsIn(lang), ...documentsIn(lang), ...casesIn(lang), ...startIn(lang, readmeAnswer("/api/conversations", {})), ...chatIn(lang), ...homelabIn(lang, readmeAnswer("/api/nodes", {})), ...developmentIn(lang, readmeAnswer("/api/nodes", {})), ...settings(lang), ...modelsIn(lang), ...adminIn(lang, { memory: settings(lang)["/api/memory"] }) }]));

/** The answer to a GET of the GUI in one language; `search`: the query, where an answer depends on it. */
export function handbookAnswer(path, { lang, look, desktop, search = "" }) {
  if (path === "/api/me") return { ...readmeAnswer(path, { look, desktop }), language: lang };
  if (path.startsWith("/api/handbook")) return fakeAnswer(path, { lang, look });
  return DATA[lang][path + search] ?? DATA[lang][path] ?? readmeAnswer(path, { look, desktop });
}
