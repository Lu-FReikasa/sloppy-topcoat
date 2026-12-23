// The pictures of the handbook pages: how each one is reached, and which state of a window it shows.
import { createHash } from "node:crypto";
import { SHEET_ID } from "./handbook-data.mjs";

/** By view and by the name the picture has in proto/ui/handbook/<view>.json: the address, what is
 *  pressed there (role and catalogue key), the list whose first real entry is chosen, and what must stand there before the picture is taken. */
export const SHOTS = {
  "page.sheets": {
    library: { href: "#/v/sheets", ready: "[data-testid=sheets-list]" },
    new: { href: "#/v/sheets", press: [["button", "sheets.new.open"]], ready: "[role=dialog]" },
    sheet: { href: `#/sheets/${SHEET_ID}`, ready: ".sheet-tabs" },
    history: { href: `#/sheets/${SHEET_ID}`, press: [["tab", "sheets.tab.history"]], ready: ".sheet-tabs" },
    setlists: { href: "#/v/sheets", choose: "sheets.setlists.choose", ready: "[data-testid=sheets-list]" },
    print: { href: "#/v/sheets", press: [["button", "sheets.print.list"]], ready: "[role=dialog]" },
  },
};

/** The label of a catalogue key as a pattern: a count or a name in it can be anything. */
export function labelled(catalogue, key) {
  const text = key.split(".").reduce((at, part) => at?.[part], catalogue);
  if (typeof text !== "string") throw new Error(`no text ${key} in the catalogue`);
  const plain = text.split(/\{\{\w+\}\}/).map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return new RegExp(`^${plain.join(".*")}$`);
}

/** The names of a view of the GUI map and of its controls in one language, as a hash: the hub makes
 *  the same one from its own map (handbook_pictures.fingerprint) and compares. */
export function fingerprint(view, lang) {
  const lines = [view[lang], ...(view.controls ?? []).map((c) => [c.kind, c.key, c[lang]].join("\t"))];
  return createHash("sha256").update(lines.join("\n")).digest("hex");
}
