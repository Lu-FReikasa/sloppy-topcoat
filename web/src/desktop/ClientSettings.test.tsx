import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import type { ApiClient } from "../api/client";
import { ClientSettings } from "./ClientSettings";
import { isNewer } from "./ClientUpdate";

type Global = { topcoatClient?: { config?: object; onResult?: (r: object) => void } };

afterEach(() => {
  delete (window as unknown as Global).topcoatClient;
  vi.restoreAllMocks();
});

describe("ClientSettings", () => {
  it("is not there in a browser", () => {
    render(<ClientSettings />);
    expect(screen.queryByTestId("client-settings")).toBeNull();
  });

  it("records a new key and shows the client's answer", () => {
    (window as unknown as Global).topcoatClient = {
      config: { version: "0.2.0", key: "ctrl+alt+Space", effect: "blur" },
    };
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    render(<ClientSettings />);
    const [button, allButton, clipperButton] = screen.getAllByRole("button", { pressed: false });
    fireEvent.click(button!);
    // a modifier alone is not a key yet
    fireEvent.keyDown(button!, { key: "Control", code: "ControlLeft", ctrlKey: true });
    expect(assign).not.toHaveBeenCalled();
    // AltGr+C
    fireEvent.keyDown(button!, { key: "c", code: "KeyC", ctrlKey: true, altKey: true });
    expect(assign).toHaveBeenCalledWith("?client=set-key&slot=overlay&key=ctrl%2Balt%2BKeyC");
    // the second row records the key for every screen (AltGr+F by default)
    fireEvent.click(allButton!);
    fireEvent.keyDown(allButton!, { key: "g", code: "KeyG", ctrlKey: true, altKey: true });
    expect(assign).toHaveBeenLastCalledWith("?client=set-key&slot=all&key=ctrl%2Balt%2BKeyG");
    // the third one Clipper's
    fireEvent.click(clipperButton!);
    fireEvent.keyDown(clipperButton!, { key: "j", code: "KeyJ", ctrlKey: true, altKey: true });
    expect(assign).toHaveBeenLastCalledWith("?client=set-key&slot=clipper&key=ctrl%2Balt%2BKeyJ");

    const g = (window as unknown as Global).topcoatClient!;
    g.config = { ...g.config, key: "ctrl+alt+KeyC", clipperKey: "ctrl+alt+KeyJ" };
    act(() => g.onResult?.({ what: "key", ok: true, error: null }));
    expect(screen.getByRole("status").className).toContain("ok");
    expect(screen.getByText(/\+C$/)).toBeTruthy();
  });
});

describe("the client's update", () => {
  it("offers what the client takes: a release is newer than its pre-releases", () => {
    expect(isNewer("0.10.0", "0.9.9")).toBe(true);
    expect(isNewer("0.4.0", "0.4.0-rc1")).toBe(true);
    expect(isNewer("0.4.0-rc2", "0.4.0-rc1")).toBe(true);
    for (const old of ["0.4.0", "0.4.0-rc1", "0.3.9"]) expect(isNewer(old, "0.4.0")).toBe(false);
  });

  const offer = { version: "0.4.0", size: 1, manifest: '{"v":1}', signature: "sig" };

  it("hands the release to the client, then the program", async () => {
    (window as unknown as Global).topcoatClient = {
      config: { version: "0.3.0", key: "ctrl+alt+Space", effect: "blur", updates: true },
    };
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    const desktopProgram = vi.fn().mockResolvedValue("blob:x");
    const api = { desktopUpdate: () => Promise.resolve(offer), desktopProgram } as unknown as ApiClient;
    render(<ClientSettings api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: /0\.4\.0/ }));
    expect(String(assign.mock.calls[0]![0])).toContain("client=update&manifest=");
    expect(desktopProgram).not.toHaveBeenCalled();
    await act(async () => {
      (window as unknown as Global).topcoatClient!.onResult!({ what: "update", ok: true, error: null });
    });
    expect(desktopProgram).toHaveBeenCalledOnce();
  });

  it("can be asked again after a refusal, whatever the client answered in between", async () => {
    (window as unknown as Global).topcoatClient = {
      config: { version: "0.3.0", key: "ctrl+alt+Space", effect: "blur", updates: true },
    };
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign: vi.fn() } as Location);
    const api = { desktopUpdate: () => Promise.resolve(offer) } as unknown as ApiClient;
    render(<ClientSettings api={api} />);
    const button = await screen.findByRole<HTMLButtonElement>("button", { name: /0\.4\.0/ });
    const say = (r: object) => act(async () => (window as unknown as Global).topcoatClient!.onResult!(r));
    fireEvent.click(button);
    await say({ what: "update", ok: false, error: "wrong signature" });
    expect(screen.getByRole("alert").textContent).toContain("wrong signature");
    await say({ what: "key", ok: true, error: null });
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    expect(button.disabled).toBe(true);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
