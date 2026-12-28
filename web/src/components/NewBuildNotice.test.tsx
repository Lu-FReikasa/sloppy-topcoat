import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { reloadGui } from "../layout/modules/lazyPage";
import { NewBuildNotice } from "./NewBuildNotice";

vi.mock("../layout/modules/lazyPage", () => ({ reloadGui: vi.fn() }));

const page = (script: string) => `<!doctype html><script type="module" src="${script}"></script>`;
const serve = (body: string, ok = true) =>
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok, text: () => Promise.resolve(body) }));

describe("NewBuildNotice", () => {
  let script: HTMLScriptElement;

  beforeEach(() => {
    script = document.createElement("script");
    script.type = "module";
    script.setAttribute("src", "/assets/index-old.js");
    document.head.appendChild(script);
  });
  afterEach(() => {
    cleanup();
    script.remove();
    vi.unstubAllGlobals();
    vi.mocked(reloadGui).mockReset();
  });

  it("offers a reload once the hub names another build, and reloads only on the click", async () => {
    serve(page("/assets/index-new.js"));
    render(<NewBuildNotice tick={0} />);
    const button = await screen.findByRole("button", { name: "Neu laden" });
    expect(reloadGui).not.toHaveBeenCalled();
    fireEvent.click(button);
    expect(reloadGui).toHaveBeenCalledOnce();
  });

  it.each([
    ["the same build", page("/assets/index-old.js"), true],
    ["an error answer", page("/assets/index-new.js"), false],
    ["a page without a script", "<p>gateway</p>", true],
  ])("says nothing for %s", async (_, body, ok) => {
    serve(body, ok);
    render(<NewBuildNotice tick={0} />);
    await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
    await new Promise((done) => setTimeout(done, 0));
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("looks again when the stream to the hub reopens", async () => {
    serve(page("/assets/index-old.js"));
    const view = render(<NewBuildNotice tick={0} />);
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    serve(page("/assets/index-new.js"));
    view.rerender(<NewBuildNotice tick={1} />);
    expect(await screen.findByRole("status")).toBeDefined();
  });

  it("goes away on 'Later' and comes back only for the next build", async () => {
    serve(page("/assets/index-new.js"));
    const view = render(<NewBuildNotice tick={0} />);
    fireEvent.click(await screen.findByRole("button", { name: "Später" }));
    expect(screen.queryByRole("status")).toBeNull();
    expect(reloadGui).not.toHaveBeenCalled();

    view.rerender(<NewBuildNotice tick={1} />);
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    await new Promise((done) => setTimeout(done, 0));
    expect(screen.queryByRole("status")).toBeNull();

    serve(page("/assets/index-newer.js"));
    view.rerender(<NewBuildNotice tick={2} />);
    expect(await screen.findByRole("status")).toBeDefined();
  });

  it("takes the offer back when the hub returns to this build, not when it does not answer", async () => {
    serve(page("/assets/index-new.js"));
    const view = render(<NewBuildNotice tick={0} />);
    await screen.findByRole("status");

    serve("", false);
    view.rerender(<NewBuildNotice tick={1} />);
    await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
    await new Promise((done) => setTimeout(done, 0));
    expect(screen.queryByRole("status")).not.toBeNull();

    serve(page("/assets/index-old.js"));
    view.rerender(<NewBuildNotice tick={2} />);
    await vi.waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  });
});
