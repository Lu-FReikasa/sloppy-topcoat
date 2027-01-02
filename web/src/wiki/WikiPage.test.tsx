import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../api/client";
import { mockFetch } from "../test/mockFetch";
import type { WikiPage as Page, WikiPageDetail } from "../types";
import { linkCitations, parseDoc } from "./doc";
import { WikiPage } from "./WikiPage";

const BODY = [
  "# B12 Projekte: Läufe",
  "",
  "_Erzeugt aus dem Code des Hub-Builds `abc123` am 2026-11-12; jeder Absatz ist geprüft._",
  "",
  "## Zweck",
  "",
  "Die Datei `project_runs.py` führt Aufgaben aus. [E3]",
  "",
  "## Ablauf",
  "",
  "Neuer Absatz. [E7]",
  "",
  "## Belege",
  "",
  "- **E3** `hub/src/topcoat_hub/project_runs.py` Z. 1–40",
  "- **E7** `hub/src/topcoat_hub/project_runs.py` Z. 41–90",
  "",
  "## Nicht belegt, entfernt",
  "",
  "- Eine Behauptung - kein Beleg",
].join("\n");

const PAGE: Page = {
  id: "p1",
  section: "B Hub",
  title: "B12 Projekte: Läufe",
  path: "B Hub/B12 Projekte: Läufe",
  current_version: 2,
  source_node_id: "n1",
  created_at: null,
  updated_at: null,
};

const v = (n: number, body: string) => ({
  version: n,
  parent_version: n > 1 ? n - 1 : null,
  kind: "agent" as const,
  note: "",
  content_hash: "h",
  meta: { build: "abc123", date: "2026-11-12" } as never,
  created_at: "2026-11-12T09:00:00Z",
  body,
});

const DETAIL: WikiPageDetail = {
  ...PAGE,
  shown: v(2, BODY),
  versions: [v(1, ""), v(2, "")],
};

function show(routes: Record<string, unknown>, id?: string) {
  const mock = mockFetch({
    "GET /api/wiki/pages": { sections: [{ name: "B Hub", pages: [PAGE] }] },
    "GET /api/wiki/pages/p1": DETAIL,
    "GET /api/handbook?language=de": { pages: [] },
    ...routes,
  });
  render(<WikiPage api={new ApiClient({ token: "t", fetchImpl: mock.fetch })} id={id} />);
  return mock;
}

describe("the wiki document", () => {
  it("takes the title, the note, the sources and the removed statements apart", () => {
    const doc = parseDoc(BODY);
    expect(doc.title).toBe("B12 Projekte: Läufe");
    expect(doc.made).toContain("Hub-Builds");
    expect(doc.body.startsWith("## Zweck")).toBe(true);
    expect(doc.body).not.toContain("Belege");
    expect(doc.headings.map((h) => h.id)).toEqual(["zweck", "ablauf"]);
    expect(doc.sources.map((s) => s.ref)).toEqual(["E3", "E7"]);
    expect(doc.removed).toEqual(["Eine Behauptung - kein Beleg"]);
    expect(linkCitations("x [E3] y [E10](#a)")).toBe("x [E3](#cite-E3) y [E10](#a)");
  });

  it("keeps a page of another shape whole", () => {
    const doc = parseDoc("Some text\n\n## A\n\nmore");
    expect(doc.title).toBeNull();
    expect(doc.body).toBe("Some text\n\n## A\n\nmore");
  });
});

describe("WikiPage", () => {
  it("shows the tree by section with the open page marked, and no release status", async () => {
    show({}, "p1");
    const tree = await screen.findByTestId("wiki-tree");
    await waitFor(() => expect(tree.textContent).toContain("B Hub"));
    const link = within(tree).getByRole("link", { name: "B12 Projekte: Läufe" });
    expect(link.getAttribute("href")).toBe("#/wiki/p1");
    expect(link.getAttribute("aria-current")).toBe("page");
    expect(screen.queryByText(/Freigegeben|Freigeben/)).toBeNull();
  });

  it("moves the focus to the way back when a page is opened, and to that page again on the way back", async () => {
    // a window draws the view anew for each address: three of them, one after the other
    show({});
    // clicked the moment it is there: before the effects of the drawing that brought it
    await new Promise<void>((done) => {
      const seen = new MutationObserver(() => {
        const link = document.querySelector<HTMLElement>(".wiki-tree a");
        if (!link) return;
        seen.disconnect();
        link.click();
        done();
      });
      seen.observe(document.body, { childList: true, subtree: true });
    });
    cleanup();
    show({}, "p1");
    const back = await screen.findByRole("link", { name: "Alle Seiten" });
    expect(back.getAttribute("href")).toBe("#/wiki");
    await waitFor(() => expect(document.activeElement).toBe(back));
    fireEvent.click(back);
    cleanup();
    show({});
    const page = await screen.findByRole("link", { name: "B12 Projekte: Läufe" });
    await waitFor(() => expect(document.activeElement).toBe(page));
  });

  it("says that the wiki is empty", async () => {
    show({ "GET /api/wiki/pages": { sections: [] } });
    expect(await screen.findByText(/noch keine Seiten/)).toBeTruthy();
  });

  it("shows the page as a document: one title, its origin, citations that lead to the sources", async () => {
    show({}, "p1");
    const open = await screen.findByTestId("wiki-open");
    await waitFor(() => expect(open.textContent).toContain("Neuer Absatz"));
    // the title once (the header), the section only in the tree
    expect(within(open).getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(open.textContent).not.toContain("B Hub");
    expect(open.textContent).not.toContain("_Erzeugt");
    expect(screen.getByTestId("wiki-status").textContent).toMatch(/Version 2.*Build abc123/);
    const cite = within(open).getByRole("link", { name: "E3" });
    expect(cite.closest("sup")).not.toBeNull();
    expect(cite.getAttribute("href")).toBe("#cite-E3");
    expect(open.querySelector("#cite-E3")?.textContent).toContain("project_runs.py");
    expect(open.querySelector("h2#zweck")).not.toBeNull();
    expect(open.textContent).toContain("Ohne Beleg entfernt (1)");
  });

  it("shows an older version with a way back, and the changes between two versions", async () => {
    show(
      {
        "GET /api/wiki/pages/p1?version=1": { ...DETAIL, shown: v(1, "# B12 Projekte: Läufe\n\nAlt.") },
        "GET /api/wiki/pages/p1/diff?old=1&new=2": { from: 1, to: 2, added: 1, removed: 1, diff: "-Alt.\n+Neuer Absatz." },
      },
      "p1",
    );
    const open = await screen.findByTestId("wiki-open");
    await waitFor(() => expect(open.textContent).toContain("Neuer Absatz"));
    const versions = screen.getByTestId("wiki-versions");
    fireEvent.click(within(versions).getByRole("button", { name: /Änderungen von Version 1 zu 2/ }));
    const diff = await screen.findByTestId("wiki-diff");
    expect(diff.querySelector(".diff-add")?.textContent).toBe("+Neuer Absatz.");
    fireEvent.click(within(versions).getAllByRole("button", { name: "Zeigen" })[0] as HTMLElement);
    expect(await screen.findByText(/Du siehst Version 1/)).toBeTruthy();
  });

  it("moves a page by dragging it onto a folder, and orders it in its header", async () => {
    const other: Page = { ...PAGE, id: "p2", section: "E Betrieb", folder: "E Betrieb", title: "Deploy", path: "E Betrieb/Deploy" };
    const mock = show(
      {
        "GET /api/wiki/pages": {
          sections: [
            { name: "B Hub", pages: [{ ...PAGE, categories: ["Entwurf"] }] },
            { name: "E Betrieb", pages: [other] },
          ],
          categories: ["Entwurf"],
        },
        "PATCH /api/wiki/pages/p2": { ...other, folder: "B Hub" },
        "PATCH /api/wiki/pages/p1": { ...PAGE, folder: "B Hub/Neu", categories: ["Betrieb"] },
      },
      "p1",
    );
    const tree = await screen.findByRole("tree");
    await waitFor(() => expect(tree.textContent).toContain("Deploy"));
    // a category filters the tree
    fireEvent.click(screen.getByRole("button", { name: "Entwurf" }));
    expect(within(tree).queryByRole("link", { name: "Deploy" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Entwurf" }));

    // drag "Deploy" onto the folder "B Hub"
    const data = new Map<string, string>();
    const dataTransfer = {
      setData: (k: string, v: string) => data.set(k, v),
      getData: (k: string) => data.get(k) ?? "",
      get types() {
        return [...data.keys()];
      },
      effectAllowed: "",
    };
    fireEvent.dragStart(within(tree).getByRole("link", { name: "Deploy" }), { dataTransfer });
    const hub = within(tree).getByRole("button", { name: "B Hub schließen" }).parentElement as HTMLElement;
    fireEvent.dragOver(hub, { dataTransfer });
    fireEvent.drop(hub, { dataTransfer });
    await waitFor(() => expect(mock.calls.some((c) => c.method === "PATCH" && c.url === "/api/wiki/pages/p2")).toBe(true));
    const moved = mock.calls.find((c) => c.url === "/api/wiki/pages/p2");
    expect(moved?.body).toEqual({ folder: "B Hub" });

    // the open page's folder, title and categories
    fireEvent.click(await screen.findByRole("button", { name: "Ordner und Kategorien" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Ordner" }), { target: { value: "B Hub/Neu" } });
    fireEvent.change(screen.getByLabelText(/Kategorien \(/), { target: { value: "Betrieb, " } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(mock.calls.some((c) => c.method === "PATCH" && c.url === "/api/wiki/pages/p1")).toBe(true));
    const saved = mock.calls.find((c) => c.url === "/api/wiki/pages/p1" && c.method === "PATCH");
    expect(saved?.body).toEqual({ folder: "B Hub/Neu", title: PAGE.title, categories: ["Betrieb"] });
  });

  const SHEETS = { view: "page.sheets", title: "Sheets", area: "Sheets", open: null };
  const APP = { "GET /api/handbook?language=de": { pages: [SHEETS, { view: "page.node", title: "Node", area: "Homelab", open: 3 }] } };

  it("keeps the pages of the GUI in a folder that is searched but not renamed, also without own pages", async () => {
    show({ ...APP, "GET /api/wiki/pages": { sections: [] } });
    const tree = await screen.findByRole("tree");
    const link = within(tree).getByRole("link", { name: "Sheets" });
    expect(link.getAttribute("href")).toBe("#/wiki/app%3Apage.sheets");
    expect(within(tree).getByRole("link", { name: /^Homelab › Node/ })).toBeTruthy();
    expect(within(tree).queryByRole("button", { name: /umbenennen/ })).toBeNull();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "homelab" } });
    expect(within(tree).queryByRole("link", { name: "Sheets" })).toBeNull();
    expect(within(tree).getByRole("link", { name: /^Homelab › Node/ })).toBeTruthy();
  });

  it("gives the focus back to a page of the GUI, whose list is an answer of its own", async () => {
    show(APP, "app:page.sheets");
    fireEvent.click(await screen.findByRole("link", { name: "Alle Seiten" }));
    cleanup();
    show(APP);
    const page = await screen.findByRole("link", { name: "Sheets" });
    await waitFor(() => expect(document.activeElement).toBe(page));
  });

  it("opens the page of a window with what its controls do, and asks the wiki for none", async () => {
    const mock = show(
      {
        ...APP,
        "GET /api/handbook/page.sheets?language=de": {
          ...SHEETS,
          link: "#/v/sheets",
          admin: false,
          about: "Deine Akkordblätter.",
          picture: null,
          groups: [{ title: "Papierkorb", picture: null, controls: [{ key: "k", name: "Zurücklegen", text: "Bringt das Sheet zurück." }] }],
          undescribed: ["Neu"],
          can_describe: false,
          issue: null,
        },
      },
      "app:page.sheets",
    );
    const open = await screen.findByTestId("wiki-app");
    expect(within(open).getByRole("term").textContent).toBe("Zurücklegen");
    expect(within(open).getByRole("definition").textContent).toBe("Bringt das Sheet zurück.");
    expect(within(open).getByRole("link", { name: "Dieses Fenster öffnen" }).getAttribute("href")).toBe("#/v/sheets");
    expect(open.textContent).toContain("Noch nicht beschrieben (1)");
    expect(within(open).queryByRole("button", { name: "Fehlende Texte entwerfen", hidden: true })).toBeNull();
    expect(mock.calls.some((c) => c.url.startsWith("/api/wiki/pages/"))).toBe(false);
  });

  const MISSING = { ...SHEETS, link: null, admin: false, about: "Deine Akkordblätter.", picture: null, groups: [], undescribed: ["Neu"], can_describe: true };
  const ISSUE = { project: "p", task: "n", number: "2.7", state: "running" };

  it("lets an admin have the missing texts drafted and leads to the issue", async () => {
    const mock = show(
      {
        ...APP,
        "GET /api/handbook/page.sheets?language=de": { ...MISSING, issue: null },
        "POST /api/handbook/page.sheets/describe?language=de": ISSUE,
      },
      "app:page.sheets",
    );
    const open = await screen.findByTestId("wiki-app");
    // what is not described is folded up at first
    open.querySelector("details")!.open = true;
    const start = within(open).getByRole("button", { name: "Fehlende Texte entwerfen", hidden: true });
    start.focus();
    fireEvent.click(start);
    fireEvent.click(start);
    const link = await within(open).findByRole("link", { name: "Issue 2.7 öffnen", hidden: true });
    expect(link.getAttribute("href")).toBe("#/project/p/n");
    await waitFor(() => expect(document.activeElement).toBe(link)); // the button is gone
    expect(open.textContent).toContain("Der Agent schreibt gerade.");
    expect(within(open).queryByRole("button", { name: "Fehlende Texte entwerfen", hidden: true })).toBeNull();
    expect(mock.calls.filter((c) => c.method === "POST")).toHaveLength(1);
    // the list says how much is open, to the person who can change it
    const tree = screen.getByRole("tree");
    expect(within(tree).getByRole("link", { name: /Homelab › Node/ }).textContent).toContain("3 offen");
    expect(within(tree).getByRole("link", { name: /Sheets/ }).textContent).not.toContain("offen");
  });

  it("offers a new start for an issue in which nothing waits any more", async () => {
    show({ ...APP, "GET /api/handbook/page.sheets?language=de": { ...MISSING, issue: { ...ISSUE, state: "open" } } }, "app:page.sheets");
    const open = await screen.findByTestId("wiki-app");
    expect(within(open).getByRole("button", { name: "Fehlende Texte entwerfen", hidden: true })).toBeTruthy();
    expect(within(open).getByRole("link", { name: "Issue 2.7 öffnen", hidden: true })).toBeTruthy();
  });

  it("shows the pictures of a window with what they show, says when one is old, and opens it large", async () => {
    URL.createObjectURL = vi.fn(() => "blob:picture");
    URL.revokeObjectURL = vi.fn();
    const picture = { name: "library", shows: "Die Liste deiner Songs.", width: 1680, height: 999, version: "ab12", current: true };
    const mock = show(
      {
        ...APP,
        "GET /api/handbook/page.sheets?language=de": {
          ...SHEETS,
          link: "#/v/sheets",
          admin: false,
          about: "Deine Akkordblätter.",
          picture,
          groups: [
            {
              title: "Papierkorb",
              picture: { ...picture, name: "trash", shows: "Der Papierkorb.", current: false },
              controls: [{ key: "k", name: "Zurücklegen", text: "Bringt das Sheet zurück." }],
            },
          ],
          undescribed: [],
          can_describe: false,
          issue: null,
        },
        "GET /api/handbook/page.sheets/pictures/library?language=de&version=ab12": "file",
      },
      "app:page.sheets",
    );
    const open = await screen.findByTestId("wiki-app");
    // one file is there, the other cannot be loaded: the rest of the page stands
    const large = await within(open).findByRole("button", { name: "Bild groß zeigen: Die Liste deiner Songs." });
    await waitFor(() => expect((large as HTMLButtonElement).disabled).toBe(false));
    expect(await within(open).findByText("Das Bild konnte nicht geladen werden.")).toBeTruthy();
    expect(open.textContent).not.toContain("früheren Version");
    expect(mock.calls.some((c) => c.url.includes("/pictures/trash?"))).toBe(true);
    fireEvent.click(large);
    expect(within(screen.getByRole("dialog")).getByRole("img", { name: "Die Liste deiner Songs." }).getAttribute("src")).toBe("blob:picture");
  });
});

describe("the dossiers in the wiki", () => {
  const dossier = (id: string, title: string, over: Record<string, unknown> = {}) => ({
    report_id: id,
    title,
    question: title,
    status: "draft",
    updated_at: "2027-01-01T10:00:00Z",
    topic: "Hardware/Cooling",
    keywords: ["fan"],
    hidden: false,
    related: [],
    ...over,
  });
  const library = [
    dossier("r1", "Fan curves", { related: ["r2"] }),
    dossier("r2", "Fan noise", { topic: "" }),
    dossier("r3", "Old one", { hidden: true }),
  ];

  it("lists them by topic, shows a related one and moves one", async () => {
    const mock = show(
      {
        "GET /api/wiki/library": { dossiers: library },
        "PATCH /api/wiki/library/r1": { dossiers: [dossier("r1", "Fan curves", { topic: "My PC" })] },
      },
      "dossier:r1",
    );
    const open = await screen.findByTestId("wiki-dossier");
    const tree = screen.getByRole("tree");
    expect(within(tree).getByRole("treeitem", { name: "Cooling" })).toBeTruthy();
    expect(within(tree).queryByRole("treeitem", { name: "Old one" })).toBeNull();
    fireEvent.click(within(tree).getByRole("button", { name: /Ausgeblendete zeigen/ }));
    expect(within(tree).getByRole("treeitem", { name: "Old one" })).toBeTruthy();
    expect(within(open).getByRole("link", { name: "Fan noise" })).toBeTruthy();
    fireEvent.change(within(open).getByRole("combobox"), { target: { value: "My PC" } });
    fireEvent.click(within(open).getByRole("button", { name: "Verschieben" }));
    await waitFor(() => expect(within(screen.getByRole("tree")).getByRole("treeitem", { name: "My PC" })).toBeTruthy());
    expect(mock.calls.some((c) => c.method === "PATCH")).toBe(true);
  });
});
