// Every option of Settings, as data (the desktop plan, phase 4): the section it is in, its name and
// the words it is found by, in German and English. The search of Settings and the command palette
// (Ctrl+K) both read this list, so "temperatur" finds the same place in either.

export const SECTIONS = [
  "general", "appearance", "client", "assistant", "apps", "memory", "household", "approvals",
] as const;
/** What an admin sets up for the whole hub, listed under "System". */
export const SYSTEM_SECTIONS = [
  "distribution", "measurements", "parameters", "flows", "applications", "task_kinds", "plugins",
  "rights", "access", "identities", "sources", "maintenance", "themes",
] as const;
export type SectionKey = (typeof SECTIONS)[number] | (typeof SYSTEM_SECTIONS)[number];

export function isSection(v: unknown): v is SectionKey {
  return typeof v === "string" && ([...SECTIONS, ...SYSTEM_SECTIONS] as readonly string[]).includes(v);
}

interface SettingEntry {
  /** Stable: it is the `data-setting` anchor on the page and the `focus` prop of a jump. */
  id: string;
  section: SectionKey;
  /** Further words it is found by (both languages, lower case); the label is searched too. */
  words: string;
  /** A section that is one page: the entry stands for the section, and who may open this module
   *  has it. */
  module?: string;
  /** One part of a section that everyone has: only who may open this module has it. */
  needs?: string;
}

/** The catalogue key of an entry's name. */
export function settingLabel(e: SettingEntry): string {
  return e.module ? `settingsApp.section.${e.section}` : `settingsApp.item.${e.id}`;
}

/** Is an entry there for this person? */
export function settingOffered(e: SettingEntry, modules: ReadonlyMap<string, { allowed: boolean }>): boolean {
  const module = e.module ?? e.needs;
  return !module || (modules.get(module)?.allowed ?? false);
}

/** The props of page.settings that lead to an entry. */
export function settingProps(e: SettingEntry): Record<string, string> {
  return e.module ? { section: e.section } : { section: e.section, focus: e.id };
}

export const SETTINGS: readonly SettingEntry[] = [
  { id: "language", section: "general", words: "sprache language deutsch english englisch" },
  { id: "look", section: "appearance", words: "optik theme aussehen look design farben colours colors" },
  { id: "colours", section: "appearance", words: "farbton hue farbe farben colour colours color colors akzent accent kontrast contrast lesbar readable hintergrund background text" },
  { id: "shell", section: "general", words: "oberfläche navigation fenster desktop windows browser ansicht layout" },
  { id: "chatlist", section: "general", words: "chatliste liste unterhaltungen chat list kompakt karten compact cards" },
  { id: "client-keys", section: "client", words: "taste tasten hotkey tastenkürzel key shortcut altgr clipper overlay" },
  { id: "client-look", section: "client", words: "blur unschärfe abgedunkelt bildschirm bildschirme screen screens backdrop" },
  { id: "client-tile", section: "client", words: "kacheln tiling snapping fenster window windows" },
  { id: "assistant-name", section: "assistant", words: "name nennen heißen heißt rufen umbenennen call called rename clipper butler" },
  { id: "assistant-voice", section: "assistant", words: "stimme stimmen voice voices vorlesen sprechen sprachchat piper thorsten klang speak" },
  { id: "assistant-address", section: "assistant", words: "anrede du sie address formal informal" },
  { id: "assistant-quality", section: "assistant", words: "qualität schnell ausgewogen gründlich quality fast balanced thorough tempo" },
  { id: "assistant-internet", section: "assistant", words: "internet web suche search online" },
  { id: "assistant-proposals", section: "assistant", words: "vorschläge proposals wünsche" },
  { id: "assistant-persona", section: "assistant", words: "persona stimme voice butler clipper ton tone fragebogen" },
  { id: "assistant-rules", section: "assistant", words: "regeln stile rules styles style" },
  { id: "assistant-advanced", section: "assistant", words: "erweitert advanced system-prompt systemprompt prompt temperatur temperature" },
  { id: "assistant-core", section: "assistant", words: "kern core vorschau preview zuletzt besprochen recent so sieht die ki" },
  { id: "approvals-sheets", section: "approvals", words: "freigabe freigaben erlauben zurücknehmen widerrufen klick bestätigen sheets noten akkorde approval allow revoke take back click confirm songs chords" },
  { id: "approvals-folders", section: "approvals", needs: "page.file-access", words: "freigabe freigaben ordner lesen zugriff releases folders read access deny" },
  { id: "apps", section: "apps", words: "anwendungen applications rahmen frame werkzeuge tools heikel sensitive gedächtnis memory" },
  { id: "memory-switch", section: "memory", words: "gedächtnis memory an aus on off notizen notes" },
  { id: "memory-notes", section: "memory", words: "gedächtnis memory notizen notes kern core profil profile tags archiv archive rückfragen" },
  { id: "household", section: "household", words: "haushalt household grundlagen basics feste regeln fixed rules" },
  { id: "distribution", section: "distribution", module: "page.scheduling", words: "zuständigkeiten pools wer macht was modelle responsibilities scheduling who does what models" },
  { id: "measurements", section: "measurements", module: "page.scheduling", words: "messung bench benchmark tempo qualität speed quality second look zweiter blick modellwechsel switches" },
  { id: "parameters", section: "parameters", module: "page.params", words: "werte tuning grenzen limits werkzeuge tools" },
  { id: "flows", section: "flows", module: "page.programs", words: "programme blöcke programs blocks ablauf abläufe" },
  { id: "applications", section: "applications", module: "page.applications", words: "programme employees mitarbeiter dienste" },
  { id: "task_kinds", section: "task_kinds", module: "page.task_kinds", words: "aufgabenarten tasks work" },
  { id: "plugins", section: "plugins", module: "page.plugins", words: "plug-in erweiterung extension register registry" },
  { id: "rights", section: "rights", module: "layout.workspaces", words: "profil profile vorlagen templates berechtigung permissions arbeitsbereiche workspaces" },
  { id: "access", section: "access", module: "layout.workspaces", words: "personen people benutzer users api-schlüssel api keys anmeldung sign-in" },
  { id: "identities", section: "identities", module: "page.identity", words: "konten accounts gruppen groups" },
  { id: "sources", section: "sources", module: "page.sources", words: "quellen dokumente upload notizen index documents notes" },
  { id: "maintenance", section: "maintenance", module: "page.care", words: "pflege läufe budget care runs aufräumen" },
  { id: "themes", section: "themes", module: "page.themes", words: "optik gestalten design look editor werkstatt workshop" },
];

/** The entries every word of the query is in (label, section name or words): those whose name
 *  holds the words first, then the others, each in their order. */
export function searchSettings(
  query: string,
  t: (key: string) => string,
  entries: readonly SettingEntry[] = SETTINGS,
): SettingEntry[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return [];
  const label = (e: SettingEntry) => t(settingLabel(e)).toLowerCase();
  const hits = entries.filter((e) => {
    const hay = `${label(e)} ${t(`settingsApp.section.${e.section}`)} ${e.words}`.toLowerCase();
    return words.every((w) => hay.includes(w));
  });
  const byName = (e: SettingEntry) => words.every((w) => label(e).includes(w));
  return [...hits.filter(byName), ...hits.filter((e) => !byName(e))];
}
