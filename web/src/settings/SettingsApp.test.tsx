import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import i18n from "../i18n";
import type { Workspace } from "../layout/types";
import { mockFetch } from "../test/mockFetch";
import { SettingsApp } from "./SettingsApp";
import { searchSettings } from "./registry";

const api = () => new ApiClient({ token: "t", fetchImpl: mockFetch({}).fetch });
const ws = (key: string, title: string): Workspace =>
  ({ key, title, title_key: null, icon: "", position: 0, modules: [], builtin: true }) as unknown as Workspace;

describe("searchSettings", () => {
  const t = i18n.t.bind(i18n) as (k: string) => string;
  it("finds an option by its name, a synonym in either language, or its section", () => {
    expect(searchSettings("temperatur", t).map((e) => e.id)).toEqual(["assistant-advanced"]);
    expect(searchSettings("temperature", t).map((e) => e.id)).toEqual(["assistant-advanced"]);
    expect(searchSettings("anrede", t).map((e) => e.id)).toContain("assistant-address");
    expect(searchSettings("", t)).toEqual([]);
    // a hit in the name comes before a hit among the synonyms ("tempo" is a word of quality)
    expect(searchSettings("temp", t).map((e) => e.id)[0]).toBe("assistant-advanced");
  });
});

describe("SettingsApp", () => {
  it("jumps from the search to the option and marks it", async () => {
    render(<SettingsApp api={api()} workspaces={[]} section="household" />);
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "kompakt" } });
    const found = within(screen.getByRole("list", { name: /Gefundene|found/ }));
    fireEvent.click(found.getByRole("button", { name: /Liste der Unterhaltungen|List of conversations/ }));
    await screen.findByRole("heading", { level: 1, name: /Allgemein|General/ });
    await waitFor(() =>
      expect(document.querySelector('[data-setting="chatlist"]')?.classList.contains("setting-flash")).toBe(true),
    );
  });

  it("lists the applications that have an assistant and opens the one it was asked for", () => {
    render(
      <SettingsApp
        api={api()}
        workspaces={[ws("chat", "Start"), ws("wiki", "Wiki"), ws("research", "Recherche")]}
        section="apps"
        app="research"
      />,
    );
    const tabs = within(screen.getByRole("tablist")).getAllByRole("tab");
    expect(tabs.map((b) => b.textContent)).toEqual(["Start", "Recherche"]);
    expect(tabs[1]!.getAttribute("aria-selected")).toBe("true");
  });

  it("lists the pages the person may open, an admin's under System, and finds them by the search", async () => {
    const pages = [
      { key: "approvals" as const, module: "page.file-access", render: () => <p>releases here</p> },
      { key: "flows" as const, module: "page.programs", render: () => <p>flows here</p> },
    ];
    render(<SettingsApp api={api()} workspaces={[]} pages={pages} section="approvals" />);
    expect(screen.getByText("releases here")).toBeTruthy();
    expect(screen.getAllByRole("heading").map((h) => h.textContent)[0]).toBe("Freigaben"); // a page gets it too
    const nav = within(screen.getByRole("navigation"));
    const names = nav.getAllByRole("button").map((b) => b.textContent);
    expect(names.slice(-2)).toEqual(["Freigaben", "Flows"]);
    expect(nav.getByText("System")).toBeTruthy();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "blöcke" } });
    fireEvent.click(within(screen.getByRole("list", { name: /Gefundene/ })).getByRole("button", { name: "Flows" }));
    expect(await screen.findByText("flows here")).toBeTruthy();
  });

  it("shows the approvals to everyone: the scope for sheets, and the folders to who may open them", async () => {
    const search = () => fireEvent.change(screen.getByRole("searchbox"), { target: { value: "freigabe" } });
    const hits = () => within(screen.getByRole("list", { name: /Gefundene/ })).getAllByRole("button").map((b) => b.textContent);
    const { unmount } = render(<SettingsApp api={api()} workspaces={[]} section="approvals" />);
    expect(screen.getByRole("heading", { level: 1, name: "Freigaben" })).toBeTruthy();
    expect(screen.getByTestId("sheet-scope")).toBeTruthy();
    search();
    expect(hits()).toHaveLength(1);
    unmount();
    const pages = [{ key: "approvals" as const, module: "page.file-access", render: () => <p>releases here</p> }];
    render(<SettingsApp api={api()} workspaces={[]} pages={pages} section="approvals" />);
    expect(screen.getByTestId("sheet-scope")).toBeTruthy();
    expect(screen.getByText("releases here")).toBeTruthy();
    search();
    expect(hits()).toHaveLength(2);
  });

  it("shows no System to someone who has none of its pages, also when asked for one", () => {
    render(<SettingsApp api={api()} workspaces={[]} section="flows" />);
    expect(screen.queryByText("System")).toBeNull();
    expect(screen.getByRole("heading", { level: 1, name: "Allgemein" })).toBeTruthy();
  });
});
