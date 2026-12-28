// A window that fails twice: the first "Noch einmal" draws the page again, the second
// reloads the GUI, since the same failure keeps coming back.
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

describe("ModuleView second failure", () => {
  afterEach(() => {
    cleanup();
    reload.mockReset();
  });

  it("reloads the GUI only on the second failure of the same window", async () => {
    failure.make = () => new Error("boom");
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(<ModuleView win={win} ctx={ctx} winCtx={{ workspace: "wiki", boot: null }} />);

    // First click: draws the page again, does NOT reload the GUI
    fireEvent.click(await screen.findByRole("button", { name: "Noch einmal" }));
    expect(reload).not.toHaveBeenCalled();
    // The error reappears after the page was drawn again
    // and the button now says what the next click does
    const again = await screen.findByRole("button", { name: "Oberfläche neu laden" });

    // Second click: the same window failed again, now reload the GUI
    fireEvent.click(again);
    expect(reload).toHaveBeenCalledOnce();

    quiet.mockRestore();
  });
});
