// @vitest-environment node
// The GUI map in the repository is the one the source gives: a renamed button, a new view or a
// control that is gone fails here until `npm run gui-map` was run.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeAll, describe, expect, it } from "vitest";
import { guiMapInput } from "../../src/layout/modules/guiMapInput.ts";
import { MODULES } from "../../src/layout/modules/meta.ts";
import { buildGuiMap, renderGuiMap } from "./gui-map.mjs";

const src = resolve(process.cwd(), "src");
const input = guiMapInput();
let map;
beforeAll(() => {
  map = buildGuiMap({ src, ...input });
}, 60_000);

const view = (id) => map.views.find((v) => v.id === id);
const names = (id, kind) => view(id).controls.filter((c) => !kind || c.kind === kind).map((c) => c.key);

/** The controls of a section of Settings that is a page of its own. */
const controlsOf = (tab, kind) =>
  view("page.settings").controls.filter((c) => c.tab === tab && (!kind || c.kind === kind)).map((c) => c.key);

describe("the GUI map", () => {
  it("is the one in proto/ui/gui-map.json (else: npm run gui-map)", () => {
    const stored = readFileSync(resolve(process.cwd(), "../proto/ui/gui-map.json"), "utf8").replace(/\r\n/g, "\n");
    // not toBe on the texts: the report of 2000 differing lines helps nobody
    const now = renderGuiMap(map).split("\n");
    const old = stored.split("\n");
    const at = now.findIndex((line, i) => line !== old[i]);
    expect(at < 0 && old.length > now.length ? now.length : at, `run \`npm run gui-map\`; first difference: ${now[at] ?? ""}`).toBe(-1);
  });

  it("changes when a button is renamed", () => {
    const en = structuredClone(input.en);
    en.proposal.run = "Do it";
    expect(renderGuiMap(buildGuiMap({ src, ...input, en }))).not.toBe(renderGuiMap(map));
  }, 60_000);

  it("has every module: as a view with an address, as a view opened from a list, or inside another", () => {
    for (const m of MODULES) {
      const v = view(m.id);
      if (m.needsProps) {
        expect(v.link, m.id).toBeNull();
        expect(view(v.from), `${m.id} is opened from ${v.from}`).toBeDefined();
        continue;
      }
      const home = input.resolveHome(input.moduleHref(m.id));
      expect(view(home.module), `${m.id} → ${home.module}`).toBeDefined();
      if (v) expect(home, m.id).toEqual({ module: m.id, props: {} });
    }
  });

  it("gives tabs and the sections of Settings an address that opens them", () => {
    for (const v of map.views)
      for (const tab of v.tabs ?? []) expect(input.resolveHome(tab.link)).toEqual({ module: v.id, props: { section: tab.key } });
    expect(view("page.settings").tabs.find((x) => x.key === "flows")).toMatchObject({ en: "Flows", admin: true });
    const memory = view("page.settings").controls.find((c) => c.key === "settingsApp.item.memory-notes");
    expect(input.resolveHome(memory.link)).toEqual({ module: "page.settings", props: { section: "memory" } });
  });

  it("follows a card into the chat, and a menu whose entries are data", () => {
    expect(names("page.chat", "button")).toEqual(expect.arrayContaining(["proposal.run", "proposal.refuse", "talk.send"]));
    expect(names("page.project", "button")).toContain("project.moveToTrash");
  });

  it("lists what a page shows in its own mode only", () => {
    // Maintenance and Settings draw the same component; the rules are edited in Settings
    expect(names("page.settings")).toContain("instructions.rules.heading");
    expect(controlsOf("maintenance")).not.toContain("instructions.rules.heading");
  });

  it("takes the names of generated tabs from the type of their key, and nothing beside them", () => {
    expect(names("page.node", "tab").sort()).toEqual(["history", "inventory", "maintenance", "models", "rights"].map((k) => `nodeTabs.${k}`));
  });

  it("names what a helper draws by the text it is called with, not by a text of the same name outside", () => {
    // triSelect(value, onChange, t("…")) in the chat policy, beside a `label` of the levels
    expect(controlsOf("parameters", "choice")).toEqual(expect.arrayContaining(["chatPolicy.field.second_look", "chatPolicy.field.recall"]));
  });
});
