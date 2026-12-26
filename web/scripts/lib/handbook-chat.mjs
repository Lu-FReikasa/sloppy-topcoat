// The conversations in the pictures of the handbook pages (handbook-data.mjs): the chat about the photo
// server, an incognito tab and a voice conversation, in the language of the picture. Invented, and with
// placeholder names only.
import { readmeAnswer } from "./readme-data.mjs";

const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (minutes) => new Date(Date.now() - minutes * 60_000).toISOString();

export const CHAT_ID = "photos";
const VOICE_ID = uuid(900);
const TAB_ID = "tab";
const PERSONA_ID = uuid(910);

const WORDS = {
  en: {
    place: ["Home lab", "Photo server"],
    personas: ["Calm butler", "Dry humour"],
    otherTab: "How loud is 40 dB?",
    secret: ["Gift ideas for a gardener, up to 30 euros", "Three things that are used often and rarely bought by oneself:\n\n- a good pair of hand shears\n- a soil thermometer\n- seeds of old tomato varieties, with labels to write on\n\nIs there a greenhouse, too?"],
    voices: ["What runs tonight", "Plan for the move of the rack"],
    said: ["What runs tonight?", "The backup starts at two, and the photo server imports new pictures after that. Nothing else is planned.", "Is there enough space for it?", "Yes. 1.2 terabytes are free, and a night needs about three gigabytes."],
  },
  de: {
    title: "Neustarts des Fotoservers",
    place: ["Heimlabor", "Fotoserver"],
    personas: ["Ruhiger Butler", "Trockener Humor"],
    asked: "Warum ist der Fotoserver letzte Nacht neu gestartet?",
    looking: "Ich sehe mir den Container und seine Logs an.",
    answer: "Ihm ist beim nächtlichen Import der Speicher ausgegangen, dreimal. Die Grenze liegt bei 1 GB, der Import braucht etwa 1,6 GB; mit 2 GB wäre etwas Luft.\n\nGeändert habe ich nichts. Soll ich dir die Änderung zum Bestätigen vorbereiten?",
    report: {
      summary: "Der Container photos wurde letzte Nacht dreimal beendet, weil er an seine Speichergrenze kam.",
      claims: ["Das System hat den Prozess um 02:14, 02:31 und 02:52 beendet (Speicher voll).", "Die Grenze liegt bei 1 GB; der nächtliche Import braucht etwa 1,6 GB."],
      proposal: { text: "Die Speichergrenze von photos auf 2 GB anheben und den Container neu starten.", impact: "photos ist etwa zehn Sekunden weg.", rollback: "Die Grenze wieder auf 1 GB setzen." },
    },
    otherTab: "Wie laut sind 40 dB?",
    secret: ["Geschenkideen für jemanden mit Garten, bis 30 Euro", "Drei Dinge, die oft gebraucht und selten selbst gekauft werden:\n\n- eine gute Handschere\n- ein Bodenthermometer\n- Samen alter Tomatensorten, mit Schildern zum Beschriften\n\nGibt es dort auch ein Gewächshaus?"],
    voices: ["Was heute Nacht läuft", "Plan für den Umzug des Schranks"],
    said: ["Was läuft heute Nacht?", "Um zwei startet das Backup, danach importiert der Fotoserver neue Bilder. Sonst ist nichts geplant.", "Reicht der Platz dafür?", "Ja. 1,2 Terabyte sind frei, und eine Nacht braucht etwa drei Gigabyte."],
  },
};

/** The chat of README.md, with its words in the language of the picture. */
function photos(say) {
  const chat = readmeAnswer(`/api/conversations/${CHAT_ID}`, {});
  if (!say.answer) return chat;
  const [asked, looking, card, answer] = chat.messages;
  const { summary, claims, proposal } = say.report;
  const report = {
    ...card.report, summary, proposal: { ...card.report.proposal, ...proposal },
    findings: card.report.findings.map((finding, i) => ({ ...finding, claim: claims[i] })),
  };
  return {
    ...chat, title: say.title,
    messages: [{ ...asked, content: say.asked }, { ...looking, content: say.looking }, { ...card, report }, { ...answer, content: say.answer }],
  };
}

/** The answers by address, in one language. */
export function chatIn(lang) {
  const say = WORDS[lang];
  const chat = photos(say);
  const answer = chat.messages.at(-1);
  const tab = (id, title, minutes) => ({ id, title, internet: true, count: 2, created_at: ago(minutes) / 1000, updated_at: ago(minutes) / 1000 });
  const talk = (id, title, minutes) => ({ ...chat, id, title, channel: "voice", persona_ref: PERSONA_ID, created_at: ago(minutes), updated_at: ago(minutes), messages: undefined });
  const library = readmeAnswer("/api/personas", {});
  const persona = (id, name) => ({ ...library.own[0], id, key: null, name, version: 1, truncated: false, ref: `${id}@1` });
  const voices = [talk(VOICE_ID, say.voices[0], 25), talk(uuid(901), say.voices[1], 1600)];
  // the hub names a tab after its first message (incognito.py)
  const tabs = [tab(TAB_ID, say.secret[0], 3), tab("tab-2", say.otherTab, 40)];
  const [area, title] = say.place;
  return {
    [`/api/conversations/${CHAT_ID}`]: chat,
    [`/api/conversations/${CHAT_ID}/akten`]: {
      filings: [{ message_id: answer.id, state: "filed", project_id: uuid(106), title, ablage: area, by: "routing", change_set_id: null }],
    },
    "/api/incognito": { tabs },
    [`/api/incognito/${TAB_ID}`]: { ...tabs[0], messages: say.secret.map((content, i) => ({ role: i ? "assistant" : "user", content })) },
    "/api/voice": { transcribe: true, speak: true, dialogue: true },
    "/api/voice/names": ["de_DE-thorsten-medium", "en_US-amy-medium"],
    "/api/personas": { ...library, wizard: { ...library.wizard, banner: false }, own: [persona(PERSONA_ID, say.personas[0]), persona(uuid(911), say.personas[1])], templates: [], default_id: PERSONA_ID },
    "/api/conversations?channel=voice": voices,
    [`/api/conversations/${VOICE_ID}`]: {
      ...voices[0],
      messages: say.said.map((content, i) => ({ ...answer, id: 90 + i, role: i % 2 ? "assistant" : "user", content, agent_task_id: null, created_at: ago(25 - i) })),
    },
  };
}
