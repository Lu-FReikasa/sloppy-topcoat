// What the pictures of the Settings page show: an invented person's name for the assistant, rules, notes
// and tags. The shapes are those of the hub's api/core.py, api/memory.py and api/personas.py.
const uuid = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const ago = (hours) => new Date(Date.now() - hours * 3_600_000).toISOString();

const WORDS = {
  en: {
    language: "Answer in the language of the user's last message unless asked otherwise.",
    rule: "Name the source when you quote a number.",
    style: ["Short sentences, no filler words.", "The backup ran last night. It took twelve minutes."],
    notes: ["Has two cats, Pixel and Byte.", "Prefers appointments in the late morning.", "Is allergic to birch pollen."],
    allergy: ["allergy", "What the person does not tolerate"],
    pets: ["pets", "Animals in the home"],
    template: "You are calm and attentive. You say what matters first and leave out what nobody asked for.",
  },
  de: {
    language: "Antworte in der Sprache der letzten Nachricht, wenn nichts anderes gewünscht ist.",
    rule: "Nenne die Quelle, wenn du eine Zahl anführst.",
    style: ["Kurze Sätze, keine Füllwörter.", "Das Backup lief letzte Nacht. Es hat zwölf Minuten gedauert."],
    notes: ["Hat zwei Katzen, Pixel und Byte.", "Mag Termine am späten Vormittag.", "Ist gegen Birkenpollen allergisch."],
    allergy: ["allergie", "Was die Person nicht verträgt"],
    pets: ["haustiere", "Tiere im Haushalt"],
    template: "Du bist ruhig und aufmerksam. Du sagst zuerst, was zählt, und lässt weg, wonach niemand gefragt hat.",
  },
};

const note = (n, text, more) => ({
  id: uuid(n), text, status: "active", evidence: "doc", confidence: 0.9, source_type: "chat", source_ref: {}, version: 1,
  confirmed_count: 1, last_confirmed_at: ago(30 + n % 10), disputed_with: null, superseded_by: null, embedder: "bge-m3",
  created_at: ago(400), updated_at: ago(30 + n % 10), kind: "person", stage: "sure", reliability: 0.9, usefulness: 0.7,
  last_verified_at: null, verified_count: 0, expires_at: null, verify_with: null, recalled_count: 6, used_count: 4,
  last_used_at: ago(40), feedback_positive: 0, feedback_negative: 0, halflife_days: 365, core: false, scope: "user",
  application: null, tags: [], example: null, weak: false, subject: null, subject_node_id: null, ...more,
});

// the top level and the seeded tags as memory_tags.py makes them, and two tags below them
function tagsIn(say) {
  const roots = [["person", "person"], ["preferences", "person"], ["everyday", "chat"], ["knowledge", "research"], ["development", "dev"], ["infrastructure", "admin"], ["project", "project"]];
  const tag = (n, name, parent, more = {}) => {
    const { responsible = null, sensitive = null, ...rest } = more;
    return {
      id: uuid(n), parent_id: parent, name, description: "", responsible, sensitive, released: null, created_by: "seed", reviewed: true,
      root: parent === null, notes: 0, effective: { responsible: responsible ?? "person", sensitive: sensitive ?? false, released: [] }, ...rest,
    };
  };
  const [person] = roots.map((_, i) => uuid(930 + i));
  const hidden = { responsible: "person", sensitive: true, released: [] };
  return {
    tags: [
      ...roots.map(([name, responsible], i) => tag(930 + i, name, null, { responsible, sensitive: false, notes: i === 1 ? 1 : 0 })),
      tag(940, "health", person, { sensitive: true }),
      tag(941, "finance", person, { sensitive: true }),
      tag(942, "private", person, { sensitive: true }),
      tag(943, say.allergy[0], uuid(940), { description: say.allergy[1], created_by: "user", notes: 1, effective: hidden }),
      tag(944, say.pets[0], person, { description: say.pets[1], created_by: "agent", reviewed: false, notes: 1 }),
    ],
    programs: ["chat", "research", "dev", "admin", "project"],
    responsible: ["person", "chat", "research", "dev", "admin", "project"],
    max_depth: 4,
  };
}

/** The answers of the hub in one language; `personas`: the person's own ones (handbook-chat.mjs),
 *  `core`, `memory`: the answers they are laid over. */
export function settingsIn(lang, { personas, core, memory }) {
  const say = WORDS[lang];
  const entry = (n, kind, text, more) => note(n, text, { kind, core: true, in_core: true, source_type: "user", ...more });
  const template = (n, key, name) => ({ ...personas.own[0], id: uuid(n), key, name, scope: "household", version: 1, text: say.template, tokens: 34, ref: `${uuid(n)}@1` });
  return {
    "/api/personas": { ...personas, templates: [template(912, "butler", "Butler"), template(913, "copilot", "Co-Pilot")] },
    "/api/personas/stats": [{ persona_id: personas.own[0].id, name: personas.own[0].name, key: null, answers: 42, helped: 9, unfit: 1 }],
    "/api/core": {
      ...core, proposals: [],
      rules: [entry(920, "rule", say.language), entry(921, "rule", say.rule, { version: 2 }), entry(922, "style", say.style[0], { example: say.style[1] })],
    },
    "/api/memory": {
      ...memory, questions: [], runs: [], blocked: 0, applications: { core: 3, chat: 4 }, purgeable: 0, counts: { active: 3, superseded: 1, disputed: 0, deleted: 0, archived: 2 },
      items: [
        note(925, say.notes[0], { tags: [say.pets[0]] }),
        note(926, say.notes[1], { kind: "preference", tags: ["preferences"], core: true }),
        note(927, say.notes[2], { tags: [say.allergy[0]] }),
      ],
    },
    "/api/memory/reports": { reports: [] },
    "/api/memory/tags": tagsIn(say),
  };
}
