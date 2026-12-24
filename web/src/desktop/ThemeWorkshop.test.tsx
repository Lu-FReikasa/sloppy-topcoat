import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { usePreviewTheme } from "./preview";
import { LAYOUT_KINDS, type ThemeManifest } from "./theme";
import { ThemeWorkshop } from "./ThemeWorkshop";

const START: ThemeManifest = {
  key: "wire",
  name: "Wire",
  base: "terminal",
  layout: { kind: "cascade" },
  bar: { position: "bottom", items: ["programs"] },
  chrome: { buttons: ["close"], titlebar: "top" },
  motion: { style: "fade", ms: 180 },
  css: "--bg: #f0f0f0;",
};

function Shown() {
  const draft = usePreviewTheme();
  return (
    <output data-testid="shown" data-layout={draft?.layout.kind ?? ""}>
      {draft?.css ?? "none"}
    </output>
  );
}

function setup(extra: Partial<Record<string, unknown>> = {}) {
  const api = {
    workshopStart: vi.fn().mockResolvedValue({ theme: START, lint: [], from: "1.8.2.4" }),
    workshopTurn: vi.fn().mockResolvedValue({
      theme: { ...START, css: "--bg: #000000;" },
      applied: true,
      reply: "Jetzt schwarz.",
      changed: ["changed --bg"],
      notes: [],
      problems: [],
      lint: [],
      model: "m",
      calls: 1,
      ms: 900,
    }),
    workshopSave: vi.fn().mockResolvedValue({ key: "wire", stored: true, result: "r5", number: "1.8.2.5", iteration: 5 }),
    projectIterations: vi.fn().mockResolvedValue({
      task: "t1",
      title: "Theme",
      number: "1.8.2",
      revision: 3,
      requirements: [{ id: "a", text: "dunkle Grundfarbe" }],
      iterating: false,
      iterations: [],
    }),
    putProjectRequirements: vi.fn(),
    ...extra,
  };
  render(
    <>
      <ThemeWorkshop api={api as unknown as ApiClient} task="t1" base="r4" />
      <Shown />
    </>,
  );
  return api;
}

beforeEach(() => window.localStorage.clear());
afterEach(() => window.localStorage.clear());

describe("the theme workshop", () => {
  it("draws the draft live, sends a turn with the requirements and shows the change", async () => {
    const api = setup();
    await waitFor(() => expect(screen.getByTestId("shown").textContent).toBe("--bg: #f0f0f0;"));
    expect(await screen.findByText("dunkle Grundfarbe")).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox", { name: "Deine Nachricht" }), { target: { value: "dunkler" } });
    fireEvent.click(screen.getByRole("button", { name: "Senden" }));
    await waitFor(() => expect(screen.getByTestId("shown").textContent).toBe("--bg: #000000;"));
    expect(api.workshopTurn).toHaveBeenCalledWith({
      theme: START,
      message: "dunkler",
      history: [],
      requirements: ["dunkle Grundfarbe"],
    });
    expect(screen.getByText(/Jetzt schwarz\./)).toBeTruthy();
    // back: the theme before the turn is drawn again
    fireEvent.click(screen.getByRole("button", { name: "Zurück" }));
    await waitFor(() => expect(screen.getByTestId("shown").textContent).toBe("--bg: #f0f0f0;"));
  });

  it("a colour control changes the draft without a model", async () => {
    const api = setup();
    const bg = await screen.findByLabelText("--bg");
    fireEvent.change(bg, { target: { value: "#102030" } });
    await waitFor(() => expect(screen.getByTestId("shown").textContent).toBe("--bg: #102030;"));
    expect(api.workshopTurn).not.toHaveBeenCalled();
  });

  it("offers every layout the desktop knows, nest too, and draws the one picked", async () => {
    setup();
    const layout = (await screen.findByLabelText("Anordnung")) as HTMLSelectElement;
    expect([...layout.options].map((o) => o.value).sort()).toEqual([...LAYOUT_KINDS].sort());
    fireEvent.change(layout, { target: { value: "nest" } });
    await waitFor(() => expect(screen.getByTestId("shown").dataset.layout).toBe("nest"));
  });

  it("saves as an iteration of the task, with the steps, on the version it began from", async () => {
    const api = setup();
    fireEvent.change(await screen.findByRole("textbox", { name: "Deine Nachricht" }), { target: { value: "dunkler" } });
    fireEvent.click(screen.getByRole("button", { name: "Senden" }));
    await screen.findByText(/Jetzt schwarz\./);
    fireEvent.click(screen.getByRole("button", { name: "Als Iteration speichern" }));
    await waitFor(() =>
      expect(api.workshopSave).toHaveBeenCalledWith({
        theme: { ...START, css: "--bg: #000000;" },
        task_id: "t1",
        based_on: "r4",
        steps: [{ message: "dunkler", reply: "Jetzt schwarz." }],
        store: true,
      }),
    );
    expect(await screen.findByText(/als Iteration 5 \(1.8.2.5\)/)).toBeTruthy();
  });

  it("does not take a turn whose patch would break the theme", async () => {
    setup({
      workshopTurn: vi.fn().mockResolvedValue({
        theme: START,
        applied: false,
        reply: "Spirale.",
        changed: [],
        notes: [],
        problems: ["layout.kind: 'spiral' is not one of …"],
        lint: [],
        model: "m",
        calls: 2,
        ms: 1,
      }),
    });
    fireEvent.change(await screen.findByRole("textbox", { name: "Deine Nachricht" }), { target: { value: "Spirale" } });
    fireEvent.click(screen.getByRole("button", { name: "Senden" }));
    expect(await screen.findByText(/Nicht übernommen/)).toBeTruthy();
    expect(screen.getByTestId("shown").textContent).toBe("--bg: #f0f0f0;");
  });
});

describe("the workshop's contrast button", () => {
  it("shows with the contrast finding and takes the hub's fixed theme", async () => {
    const fixed = { ...START, css: "--bg: #000;\n.dt-titlebar { background: var(--surface); }" };
    const api = setup({
      workshopStart: vi.fn().mockResolvedValue({
        theme: { ...START, css: "--bg: #000;\n.dt-titlebar { background: #ddd; }" },
        lint: ["css: the theme is dark (--bg #000), but these rules keep a light background of their own: .dt-titlebar (#ddd)"],
        from: null,
      }),
      workshopFixContrast: vi.fn().mockResolvedValue({ theme: fixed, changed: ["changed .dt-titlebar"], lint: [] }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Helle Flächen angleichen" }));
    await waitFor(() => expect(screen.getByTestId("shown").textContent).toBe(fixed.css));
    expect(api.workshopTurn).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Helle Flächen angleichen" })).toBeNull();
  });
});

describe("the draft the browser keeps", () => {
  const NEW = "topcoat.workshop.new";
  const EMPTY: ThemeManifest = { ...START, key: "werkstatt-1", name: "Neues Theme", css: "" };
  const draftOf = (theme: ThemeManifest) => JSON.stringify({ theme, lines: [], steps: [] });
  const nameField = async () => (await screen.findByLabelText("Name des Themes")) as HTMLInputElement;

  function open(props: { themeKey?: string; task?: string; base?: string } = {}, extra: Partial<Record<string, unknown>> = {}) {
    const api = {
      workshopStart: vi.fn().mockResolvedValue({ theme: props.themeKey ? START : EMPTY, lint: [], from: null }),
      workshopSave: vi.fn().mockResolvedValue({ key: "x", stored: true, result: null, iteration: null }),
      uiThemes: vi.fn().mockResolvedValue([]),
      ...extra,
    };
    const view = render(<ThemeWorkshop api={api as unknown as ApiClient} {...props} />);
    return { api, close: view.unmount };
  }

  it("a new theme starts empty again after the last one was saved", async () => {
    const first = open();
    fireEvent.change(await nameField(), { target: { value: "Erstes" } });
    fireEvent.click(screen.getByRole("button", { name: "Theme speichern" }));
    await screen.findByText(/„Erstes“ ist gespeichert/);
    expect(window.localStorage.getItem(NEW)).toBeNull();
    first.close();

    const next: ThemeManifest = { ...EMPTY, key: "werkstatt-2" };
    open({}, { workshopStart: vi.fn().mockResolvedValue({ theme: next, lint: [], from: null }) });
    expect((await nameField()).value).toBe("Neues Theme");
    expect(screen.getByText("werkstatt-2")).toBeTruthy();
  });

  it("keeps what was changed after the save with the saved theme, not with the next new one", async () => {
    const first = open();
    fireEvent.change(await nameField(), { target: { value: "Erstes" } });
    fireEvent.click(screen.getByRole("button", { name: "Theme speichern" }));
    await screen.findByText(/„Erstes“ ist gespeichert/);
    fireEvent.change(await nameField(), { target: { value: "Erstes, heller" } });
    first.close();

    const next = open();
    expect((await nameField()).value).toBe("Neues Theme");
    next.close();
    open({ themeKey: EMPTY.key });
    expect((await nameField()).value).toBe("Erstes, heller");
  });

  it("keeps a change made while the save was running", async () => {
    let stored: (v: unknown) => void = () => undefined;
    const { close } = open({}, { workshopSave: vi.fn(() => new Promise((ok) => (stored = ok))) });
    fireEvent.change(await nameField(), { target: { value: "Erstes" } });
    fireEvent.click(screen.getByRole("button", { name: "Theme speichern" }));
    fireEvent.change(await nameField(), { target: { value: "Erstes, heller" } });
    stored({ key: EMPTY.key, stored: true, result: null, iteration: null });
    await screen.findByText(/ist gespeichert/);
    close();
    open({ themeKey: EMPTY.key });
    expect((await nameField()).value).toBe("Erstes, heller");
  });

  it("keeps such a change also when the workshop was left before the save was done", async () => {
    let stored: (v: unknown) => void = () => undefined;
    const { close } = open({}, { workshopSave: vi.fn(() => new Promise((ok) => (stored = ok))) });
    fireEvent.change(await nameField(), { target: { value: "Erstes" } });
    fireEvent.click(screen.getByRole("button", { name: "Theme speichern" }));
    fireEvent.change(await nameField(), { target: { value: "Erstes, heller" } });
    close();
    stored({ key: EMPTY.key, stored: true, result: null, iteration: null });
    await waitFor(() => expect(window.localStorage.getItem(NEW)).toBeNull());
    open({ themeKey: EMPTY.key });
    expect((await nameField()).value).toBe("Erstes, heller");
  });

  it("a save leaves the draft of another new theme alone that a second window keeps by now", async () => {
    const { close } = open();
    fireEvent.change(await nameField(), { target: { value: "Erstes" } });
    window.localStorage.setItem(NEW, draftOf({ ...EMPTY, key: "werkstatt-2", name: "Zweites" }));
    fireEvent.click(screen.getByRole("button", { name: "Theme speichern" }));
    await screen.findByText(/„Erstes“ ist gespeichert/);
    close();
    open();
    expect((await nameField()).value).toBe("Zweites");
  });

  it("keeps the draft when the save fails", async () => {
    const { close } = open({}, { workshopSave: vi.fn().mockRejectedValue(new Error("nope")) });
    fireEvent.change(await nameField(), { target: { value: "Erstes" } });
    fireEvent.click(screen.getByRole("button", { name: "Theme speichern" }));
    await screen.findByRole("alert");
    close();
    open();
    expect((await nameField()).value).toBe("Erstes");
  });

  it("looking at a stored theme leaves no draft: the next look shows what is stored", async () => {
    const first = open({ themeKey: "wire" });
    expect((await nameField()).value).toBe("Wire");
    first.close();
    expect(window.localStorage.length).toBe(0);
    const changed = { ...START, name: "Wire 2" };
    open({ themeKey: "wire" }, { workshopStart: vi.fn().mockResolvedValue({ theme: changed, lint: [], from: "wire" }) });
    expect((await nameField()).value).toBe("Wire 2");
  });

  it("a kept draft of a theme that is stored meanwhile is not taken for a new one", async () => {
    // what an earlier version left behind after a save
    window.localStorage.setItem(NEW, draftOf({ ...EMPTY, key: "wire", name: "Wire" }));
    const first = open({}, { uiThemes: vi.fn().mockResolvedValue([START]) });
    expect((await nameField()).value).toBe("Neues Theme");
    expect(window.localStorage.getItem(NEW)).toBeNull();
    first.close();
    // nothing is thrown away: it waits with its theme
    expect(window.localStorage.getItem("topcoat.workshop.wire")).toContain('"Wire"');
  });

  it("brings an unsaved draft back, also when the hub cannot say which themes are stored", async () => {
    window.localStorage.setItem(NEW, draftOf({ ...EMPTY, name: "Halb fertig" }));
    open({}, { uiThemes: vi.fn().mockRejectedValue(new Error("offline")) });
    expect((await nameField()).value).toBe("Halb fertig");
    expect(screen.getByText(/Entwurf deines letzten Besuchs/)).toBeTruthy();
  });

  it("drops a kept draft after a question and shows the stored theme", async () => {
    const own = "topcoat.workshop.wire";
    window.localStorage.setItem(own, draftOf({ ...START, name: "Alt" }));
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    try {
      open({ themeKey: "wire" });
      expect((await nameField()).value).toBe("Alt");
      fireEvent.click(screen.getByRole("button", { name: "Entwurf verwerfen" }));
      await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
      expect((await nameField()).value).toBe("Alt");

      ask.mockReturnValue(true);
      fireEvent.click(screen.getByRole("button", { name: "Entwurf verwerfen" }));
      await waitFor(async () => expect((await nameField()).value).toBe("Wire"));
      expect(window.localStorage.getItem(own)).toBeNull();
      expect(document.activeElement).toBe(await nameField());
      expect(screen.queryByRole("button", { name: "Entwurf verwerfen" })).toBeNull();
    } finally {
      ask.mockRestore();
    }
  });
});
