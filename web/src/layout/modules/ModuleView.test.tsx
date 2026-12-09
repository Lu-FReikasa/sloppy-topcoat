// A window whose page chunk could not be fetched (#509): Retry reloads the GUI, since React keeps
// the failed load; any other failure draws the page again.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../../api/client";
import { ModuleView } from "./ModuleView";
import type { ModuleCtx } from "./render";

const reload = vi.hoisted(() => vi.fn());
const failure = vi.hoisted(() => ({ make: (): Error => new Error("x") }));

vi.mock("./lazyPage", async (real) => ({
  ...(await real<typeof import("./lazyPage")>()),
  reloadGui: reload,
}));
vi.mock("./render", () => ({
  renderModule: () => {
    function Broken(): never {
      throw failure.make();
    }
    return <Broken />;
  },
}));

const ctx = { api: {} as ApiClient } as ModuleCtx;
const win = { id: "w1", module: "page.wiki", docked: false };

describe("ModuleView retry", () => {
  afterEach(() => {
    cleanup();
    reload.mockReset();
  });

  it("reloads the GUI when the page's chunk could not be fetched", async () => {
    const { PageLoadError } = await import("./lazyPage");
    failure.make = () => new PageLoadError(new TypeError("Failed to fetch dynamically imported module"));
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(<ModuleView win={win} ctx={ctx} winCtx={{ workspace: "wiki", boot: null }} />);
    fireEvent.click(await screen.findByRole("button"));
    expect(reload).toHaveBeenCalledOnce();
    quiet.mockRestore();
  });

  it("draws the page again after any other failure", async () => {
    failure.make = () => new Error("boom");
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(<ModuleView win={win} ctx={ctx} winCtx={{ workspace: "wiki", boot: null }} />);
    fireEvent.click(await screen.findByRole("button"));
    expect(reload).not.toHaveBeenCalled();
    quiet.mockRestore();
  });
});
