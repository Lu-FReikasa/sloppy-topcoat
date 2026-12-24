import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiClient } from "../../api/client";
import { AGENT, bootstrap, workspace } from "../../test/layoutFixtures";
import { jsonResponse, mockFetch } from "../../test/mockFetch";
import type { UiProfileView, UiTemplateView, UiUserView } from "../types";
import { WorkspacesAdmin } from "./WorkspacesAdmin";

const tpl = (key: string, over: Partial<UiTemplateView> = {}): UiTemplateView => ({
  key,
  title: key[0]?.toUpperCase() + key.slice(1),
  title_key: null,
  icon: "",
  position: 10,
  modules: ["page.chat", "page.library"],
  agent: { ...AGENT, tool_scope: { ...AGENT.tool_scope } },
  requires_role: null,
  builtin: false,
  rev: 2,
  ...over,
});

const TEMPLATES = [tpl("talk", { builtin: true, rev: 1, title_key: "workspace.research" }), tpl("room")];
const PROFILES: UiProfileView[] = [
  { name: "default", description: "", default: true, builtin: true, grants: [{ kind: "workspace", key: "talk", effect: "allow" }] },
  { name: "guest", description: "", default: false, builtin: true, grants: [{ kind: "tool", key: "shell", effect: "deny" }] },
  { name: "family", description: "The family", default: false, builtin: false, grants: [] },
];
const USERS: UiUserView[] = [
  { id: "u1", name: "dev-admin", role: "admin", profile: null, sessions: 0 },
  { id: "u2", name: "user-b", role: "user", profile: "guest", sessions: 2 },
];

function setup(routes: Record<string, unknown> = {}) {
  const mock = mockFetch({
    "GET /api/ui/templates": { templates: TEMPLATES },
    "GET /api/ui/profiles": { profiles: PROFILES },
    "GET /api/ui/users": { users: USERS },
    ...routes,
  });
  const api = new ApiClient({ token: "tok", fetchImpl: mock.fetch });
  const boot = bootstrap([workspace("talk", ["page.chat"])]);
  render(<WorkspacesAdmin api={api} boot={boot} />);
  return mock;
}

const sent = (mock: ReturnType<typeof setup>, method: string, url: string) =>
  mock.calls.find((c) => c.method === method && c.url === url);

afterEach(() => vi.restoreAllMocks());

describe("WorkspacesAdmin", () => {
  it("shows one half when asked: the applications with their profiles, or the people", async () => {
    const mock = mockFetch({
      "GET /api/ui/templates": { templates: TEMPLATES },
      "GET /api/ui/profiles": { profiles: PROFILES },
      "GET /api/ui/users": { users: USERS },
    });
    const api = new ApiClient({ token: "tok", fetchImpl: mock.fetch });
    const boot = bootstrap([workspace("talk", ["page.chat"])]);
    const apps = render(<WorkspacesAdmin api={api} boot={boot} part="apps" />);
    expect(await screen.findByText("Room")).toBeTruthy();
    expect(screen.getByText("family", { selector: "strong" })).toBeTruthy();
    expect(screen.queryByLabelText("Profil von user-b")).toBeNull();
    apps.unmount();
    render(<WorkspacesAdmin api={api} boot={boot} part="people" />);
    expect(await screen.findByLabelText("Profil von user-b")).toBeTruthy();
    expect(screen.queryByText("Room")).toBeNull();
  });

  it("lists the workspaces, the profiles and the people", async () => {
    setup();
    expect(await screen.findByText("Recherche")).toBeTruthy(); // the built-in title through its key
    expect(screen.getByText("eingebaut")).toBeTruthy();
    expect(screen.getByText("Room")).toBeTruthy();
    // a built-in application can only be copied: no buttons that never work
    const buttons = (el: HTMLElement | null) => within(el as HTMLElement).getAllByRole("button").map((b) => b.textContent);
    expect(buttons(screen.getByText("Recherche").closest("tr"))).toEqual(["Kopieren"]);
    expect(buttons(screen.getByText("Room").closest("tr"))).toEqual(["Bearbeiten", "Kopieren", "Löschen"]);
    // a built-in profile can be changed but never deleted
    expect(buttons(screen.getByText("guest", { selector: "strong" }).closest("li"))).toEqual(["Bearbeiten"]);
    expect(buttons(screen.getByText("family", { selector: "strong" }).closest("li"))).toEqual(["Bearbeiten", "Löschen"]);
    expect(screen.getByText("guest", { selector: "strong" })).toBeTruthy();
    expect(screen.getByText("family", { selector: "strong" })).toBeTruthy();
    expect((screen.getByLabelText("Profil von user-b") as HTMLSelectElement).value).toBe("guest");
  });

  it("creates a workspace with the windows and the tool groups that were chosen", async () => {
    const mock = setup({ "PUT /api/ui/templates/office": tpl("office") });
    fireEvent.click(await screen.findByRole("button", { name: "Neue Anwendung" }));
    const form = screen.getByRole("form", { name: "Neue Anwendung" });
    fireEvent.change(within(form).getByLabelText("Schlüssel"), { target: { value: "office" } });
    fireEvent.change(within(form).getByLabelText("Anwendung"), { target: { value: "Büro" } });
    fireEvent.click(within(form).getByLabelText("Chat"));
    fireEvent.click(within(form).getByLabelText("Ergebnisse"));
    fireEvent.click(within(form).getByLabelText("nur Admin"));
    fireEvent.click(within(form).getByLabelText("Alle Werkzeuggruppen"));
    // only groups that have tools stand there, and all of them
    expect(within(form).queryByLabelText("Dokumente")).toBeNull();
    expect(within(form).queryByLabelText("Akkordblätter (PDF)")).toBeNull();
    fireEvent.click(within(form).getByLabelText("Sheets"));
    fireEvent.click(within(form).getByLabelText("Akten"));
    fireEvent.change(within(form).getByLabelText("Internet"), { target: { value: "off" } });
    expect(within(form).queryByLabelText("Modell")).toBeNull();
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(sent(mock, "PUT", "/api/ui/templates/office")).toBeDefined());
    expect(sent(mock, "PUT", "/api/ui/templates/office")?.body).toEqual({
      title: "Büro",
      icon: "",
      position: 50,
      modules: ["page.chat", "page.library"],
      requires_role: "admin",
      agent: { tool_scope: { groups: ["project", "sheets"], internet: false, memory: null } },
    });
    expect(await screen.findByText("Gespeichert.")).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Neue Anwendung" })).toBeNull();
  });

  it("edits a workspace of its own and keeps its key", async () => {
    const mock = setup({ "PUT /api/ui/templates/room": tpl("room") });
    const row = (await screen.findByText("Room")).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Bearbeiten" }));
    const form = screen.getByRole("form", { name: "Anwendung bearbeiten" });
    expect((within(form).getByLabelText("Schlüssel") as HTMLInputElement).disabled).toBe(true);
    fireEvent.change(within(form).getByLabelText("Anwendung"), { target: { value: "Raum" } });
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(sent(mock, "PUT", "/api/ui/templates/room")).toBeDefined());
    expect(sent(mock, "PUT", "/api/ui/templates/room")?.body).toMatchObject({ title: "Raum", modules: ["page.chat", "page.library"] });
  });

  it("does not empty what the form does not show: the nodes, the persona, the tone and rules, other views and their order", async () => {
    const frame = { tone: "Calm.", rules: ["Name the sources."] };
    const room = tpl("room", {
      // page.node needs an id and is not offered in the form
      modules: ["page.library", "page.node", "page.chat"],
      agent: { ...AGENT, frame, persona: "sachlich", tool_scope: { ...AGENT.tool_scope, nodes: ["node-amd"] } },
    });
    const mock = setup({ "GET /api/ui/templates": { templates: [room] }, "PUT /api/ui/templates/room": room });
    const row = (await screen.findByText("Room")).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Bearbeiten" }));
    const form = screen.getByRole("form", { name: "Anwendung bearbeiten" });
    fireEvent.change(within(form).getByLabelText("Anwendung"), { target: { value: "Raum" } });
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(sent(mock, "PUT", "/api/ui/templates/room")).toBeDefined());
    const body = sent(mock, "PUT", "/api/ui/templates/room")?.body as {
      modules: string[];
      agent: { tool_scope: Record<string, unknown> };
    };
    // the hub keeps what a save leaves out; sent as null it would be emptied
    expect(body.agent).not.toHaveProperty("frame");
    expect(body.agent).not.toHaveProperty("persona");
    expect(body.agent.tool_scope).not.toHaveProperty("nodes");
    expect(body.modules).toEqual(["page.library", "page.node", "page.chat"]);
  });

  it("copies a workspace under a new key", async () => {
    const mock = setup({ "POST /api/ui/templates/talk/duplicate": tpl("talk-2") });
    const row = (await screen.findByText("Recherche")).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Kopieren" }));
    expect((screen.getByLabelText("Kopie von talk als") as HTMLInputElement).value).toBe("talk-2");
    fireEvent.click(screen.getAllByRole("button", { name: "Kopieren" }).at(-1) as HTMLElement);
    await waitFor(() => expect(sent(mock, "POST", "/api/ui/templates/talk/duplicate")?.body).toEqual({ key: "talk-2" }));
  });

  it("asks before it deletes a workspace, and cannot delete a built-in one", async () => {
    const mock = setup({ "DELETE /api/ui/templates/room": { deleted: "room" } });
    const builtin = (await screen.findByText("Recherche")).closest("tr") as HTMLElement;
    expect(within(builtin).queryByRole("button", { name: "Löschen" })).toBeNull();
    const row = screen.getByText("Room").closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Löschen" }));
    expect(sent(mock, "DELETE", "/api/ui/templates/room")).toBeUndefined();
    const dialog = screen.getByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Löschen" }));
    await waitFor(() => expect(sent(mock, "DELETE", "/api/ui/templates/room")).toBeDefined());
  });

  it("creates a profile with the workspaces it offers and the tool groups it takes away", async () => {
    const mock = setup({ "PUT /api/ui/profiles/kids": { ...PROFILES[2], name: "kids" } });
    fireEvent.click(await screen.findByRole("button", { name: "Neues Profil" }));
    const form = screen.getByRole("form", { name: "Neues Profil" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "kids" } });
    fireEvent.change(within(form).getByLabelText("Recherche"), { target: { value: "allow" } });
    fireEvent.click(within(form).getByLabelText("Wegnehmen: Lese-Shell"));
    fireEvent.click(within(form).getByLabelText("Wegnehmen: Internet"));
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(sent(mock, "PUT", "/api/ui/profiles/kids")).toBeDefined());
    expect(sent(mock, "PUT", "/api/ui/profiles/kids")?.body).toEqual({
      description: "",
      default: false,
      grants: [
        { kind: "workspace", key: "talk", effect: "allow" },
        { kind: "tool", key: "shell", effect: "deny" },
        { kind: "tool", key: "web", effect: "deny" },
      ],
    });
  });

  it("shows what a profile has and keeps it when saved again", async () => {
    const mock = setup({ "PUT /api/ui/profiles/guest": PROFILES[1] });
    const item = (await screen.findByText("guest", { selector: "strong" })).closest("li") as HTMLElement;
    fireEvent.click(within(item).getByRole("button", { name: "Bearbeiten" }));
    const form = screen.getByRole("form", { name: "Profil bearbeiten" });
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(sent(mock, "PUT", "/api/ui/profiles/guest")).toBeDefined());
    expect(sent(mock, "PUT", "/api/ui/profiles/guest")?.body).toMatchObject({ grants: [{ kind: "tool", key: "shell", effect: "deny" }] });
  });

  it("keeps the tool groups of an application the form does not offer", async () => {
    const room = tpl("room", { agent: { ...AGENT, tool_scope: { ...AGENT.tool_scope, groups: ["docker", "docs", "newer"] } } });
    const mock = setup({ "GET /api/ui/templates": { templates: [room] }, "PUT /api/ui/templates/room": room });
    const row = (await screen.findByText("Room")).closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Bearbeiten" }));
    fireEvent.click(within(screen.getByRole("form")).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(sent(mock, "PUT", "/api/ui/templates/room")).toBeDefined());
    const body = sent(mock, "PUT", "/api/ui/templates/room")?.body as { agent: { tool_scope: { groups: string[] } } };
    expect(body.agent.tool_scope.groups).toEqual(["docker", "docs", "newer"]);
  });

  it("asks before a new application replaces one with the same key", async () => {
    const mock = setup({ "PUT /api/ui/templates/room": tpl("room") });
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    fireEvent.click(await screen.findByRole("button", { name: "Neue Anwendung" }));
    const form = screen.getByRole("form", { name: "Neue Anwendung" });
    fireEvent.change(within(form).getByLabelText("Schlüssel"), { target: { value: "room" } });
    fireEvent.change(within(form).getByLabelText("Anwendung"), { target: { value: "Zimmer" } });
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith(expect.stringContaining("room")));
    expect(sent(mock, "PUT", "/api/ui/templates/room")).toBeUndefined();
    expect((within(form).getByLabelText("Anwendung") as HTMLInputElement).value).toBe("Zimmer");
    ask.mockReturnValue(true);
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(sent(mock, "PUT", "/api/ui/templates/room")).toBeDefined());
  });

  it("asks before a new profile replaces one with the same name", async () => {
    const mock = setup({ "PUT /api/ui/profiles/family": PROFILES[2] });
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    fireEvent.click(await screen.findByRole("button", { name: "Neues Profil" }));
    const form = screen.getByRole("form", { name: "Neues Profil" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "family" } });
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith(expect.stringContaining("family")));
    expect(sent(mock, "PUT", "/api/ui/profiles/family")).toBeUndefined();
  });

  it("knows the name of a profile also when it is typed with more spaces, as the hub stores it", async () => {
    const mock = setup({ "GET /api/ui/profiles": { profiles: [{ ...PROFILES[1]!, name: "our guests" }] } });
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    await screen.findByText("our guests", { selector: "strong" });
    fireEvent.click(screen.getByRole("button", { name: "Neues Profil" }));
    const form = screen.getByRole("form", { name: "Neues Profil" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: " our   guests" } });
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith(expect.stringContaining("our guests")));
    expect(mock.calls.some((c) => c.method === "PUT")).toBe(false);
  });

  it("shows the profile whose Edit was pressed, also while another form is open, and asks before typed text goes", async () => {
    setup();
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    const edit = (name: string) =>
      fireEvent.click(
        within(screen.getByText(name, { selector: "strong" }).closest("li") as HTMLElement).getByRole("button", { name: "Bearbeiten" }),
      );
    const field = (label: string) => screen.getByLabelText(label) as HTMLInputElement;
    await screen.findByText("family", { selector: "strong" });
    edit("default");
    edit("family");
    await waitFor(() => expect(field("Name").value).toBe("family"));
    expect(field("Das Profil für Personen ohne eigenes").checked).toBe(false);
    expect(ask).not.toHaveBeenCalled();

    fireEvent.change(field("Beschreibung"), { target: { value: "Us" } });
    edit("default");
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    expect(field("Beschreibung").value).toBe("Us");
    ask.mockReturnValue(true);
    edit("default");
    await waitFor(() => expect(field("Name").value).toBe("default"));
  });

  it("shows the application whose Edit was pressed, also while the form of a new one is open", async () => {
    setup({ "GET /api/ui/templates": { templates: [tpl("room"), tpl("cellar")] } });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await screen.findByText("Cellar");
    fireEvent.click(screen.getByRole("button", { name: "Neue Anwendung" }));
    fireEvent.change(screen.getByLabelText("Schlüssel"), { target: { value: "room" } });
    const row = screen.getByText("Cellar").closest("tr") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Bearbeiten" }));
    await waitFor(() => expect((screen.getByLabelText("Schlüssel") as HTMLInputElement).value).toBe("cellar"));
  });

  it("asks before it deletes a profile", async () => {
    const mock = setup({ "DELETE /api/ui/profiles/family": new Response(null, { status: 204 }) });
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    const family = (await screen.findByText("family", { selector: "strong" })).closest("li") as HTMLElement;
    fireEvent.click(within(family).getByRole("button", { name: "Löschen" }));
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    expect(sent(mock, "DELETE", "/api/ui/profiles/family")).toBeUndefined();
    ask.mockReturnValue(true);
    fireEvent.click(within(family).getByRole("button", { name: "Löschen" }));
    await waitFor(() => expect(sent(mock, "DELETE", "/api/ui/profiles/family")).toBeDefined());
  });

  it("shows what a profile is for, and offers no tick to take from the default one", async () => {
    setup();
    const family = (await screen.findByText("family", { selector: "strong" })).closest("li") as HTMLElement;
    expect(family.textContent).toContain("The family");
    const first = screen.getByText("default", { selector: "strong" }).closest("li") as HTMLElement;
    fireEvent.click(within(first).getByRole("button", { name: "Bearbeiten" }));
    const tick = screen.getByLabelText("Das Profil für Personen ohne eigenes") as HTMLInputElement;
    expect(tick.checked).toBe(true);
    expect(tick.disabled).toBe(true);
    expect(tick.getAttribute("aria-describedby")).toBeTruthy();
    expect(screen.getByText(/bei einem anderen Profil/)).toBeTruthy();
  });

  it("takes away every tool group the hub has and keeps lines the form does not know", async () => {
    const guest: UiProfileView = {
      ...PROFILES[1]!,
      grants: [{ kind: "tool", key: "newer", effect: "deny" }, { kind: "tool", key: "wiki", effect: "deny" }],
    };
    const mock = setup({ "GET /api/ui/profiles": { profiles: [guest] }, "PUT /api/ui/profiles/guest": guest });
    const item = (await screen.findByText("guest", { selector: "strong" })).closest("li") as HTMLElement;
    fireEvent.click(within(item).getByRole("button", { name: "Bearbeiten" }));
    const form = screen.getByRole("form", { name: "Profil bearbeiten" });
    expect((within(form).getByLabelText("Wegnehmen: Handbuch") as HTMLInputElement).checked).toBe(true);
    fireEvent.click(within(form).getByLabelText("Wegnehmen: Sheets"));
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(sent(mock, "PUT", "/api/ui/profiles/guest")).toBeDefined());
    expect(sent(mock, "PUT", "/api/ui/profiles/guest")?.body).toMatchObject({
      grants: [
        { kind: "tool", key: "wiki", effect: "deny" },
        { kind: "tool", key: "sheets", effect: "deny" },
        { kind: "tool", key: "newer", effect: "deny" },
      ],
    });
  });

  it("does not delete the built-in or the default profile", async () => {
    setup();
    const guest = (await screen.findByText("guest", { selector: "strong" })).closest("li") as HTMLElement;
    expect(within(guest).queryByRole("button", { name: "Löschen" })).toBeNull();
    const family = screen.getByText("family", { selector: "strong" }).closest("li") as HTMLElement;
    expect((within(family).getByRole("button", { name: "Löschen" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("gives a person another profile", async () => {
    const mock = setup({ "PUT /api/ui/users/u2/profile": { user: "u2", profile: "family" } });
    fireEvent.change(await screen.findByLabelText("Profil von user-b"), { target: { value: "family" } });
    await waitFor(() => expect(sent(mock, "PUT", "/api/ui/users/u2/profile")?.body).toEqual({ profile: "family" }));
  });

  it("ends a person's sign-ins after asking, and offers it only to people who have some", async () => {
    const mock = setup({ "DELETE /api/auth/users/u2/sessions": { ended: 2 } });
    const button = await screen.findByRole("button", { name: "Anmeldungen beenden (2)" });
    expect(screen.getAllByRole("button", { name: /Anmeldungen beenden \(/ })).toHaveLength(1); // not dev-admin's
    fireEvent.click(button);
    const ask = screen.getByRole("alertdialog");
    expect(ask.textContent).toContain("user-b");
    expect(sent(mock, "DELETE", "/api/auth/users/u2/sessions")).toBeUndefined();
    fireEvent.click(within(ask).getByRole("button", { name: "Anmeldungen beenden" }));
    await waitFor(() => expect(sent(mock, "DELETE", "/api/auth/users/u2/sessions")).toBeTruthy());
    expect(await screen.findByText("Anmeldungen von user-b beendet.")).toBeTruthy();
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("says what the hub refused", async () => {
    setup({ "PUT /api/ui/templates/office": () => jsonResponse({ detail: { code: "modules", message: "unknown module page.nope" } }, 422) });
    fireEvent.click(await screen.findByRole("button", { name: "Neue Anwendung" }));
    const form = screen.getByRole("form", { name: "Neue Anwendung" });
    fireEvent.change(within(form).getByLabelText("Schlüssel"), { target: { value: "office" } });
    fireEvent.change(within(form).getByLabelText("Anwendung"), { target: { value: "Büro" } });
    fireEvent.click(within(form).getByRole("button", { name: "Speichern" }));
    expect((await screen.findByRole("alert")).textContent).toBe("unknown module page.nope");
    expect(screen.getByRole("form", { name: "Neue Anwendung" })).toBeTruthy(); // the form stays
  });

  it("says when the hub cannot be asked", async () => {
    setup({ "GET /api/ui/templates": () => jsonResponse({ detail: "down" }, 503) });
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
