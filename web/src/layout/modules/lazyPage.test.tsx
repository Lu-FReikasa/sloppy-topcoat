// A page loaded on first use (#509): a failed fetch shows as a PageLoadError.
import { Component, Suspense, type ReactNode } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PageLoadError, lazyPage } from "./lazyPage";

class Catch extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error): { error: Error } {
    return { error };
  }
  render(): ReactNode {
    return this.state.error ? <p>failed: {this.state.error.name}</p> : this.props.children;
  }
}

function Hello({ who }: { who: string }): ReactNode {
  return <p>hello {who}</p>;
}

describe("lazyPage", () => {
  afterEach(cleanup);

  it("draws the page once its chunk is there, with the props it was given", async () => {
    const Page = lazyPage(async () => Hello);
    render(
      <Suspense fallback={<p>loading</p>}>
        <Page who="Ada" />
      </Suspense>,
    );
    expect(await screen.findByText("hello Ada")).toBeTruthy();
  });

  it("reports a failed fetch as a PageLoadError, once", async () => {
    const load = vi
      .fn<() => Promise<typeof Hello>>()
      .mockRejectedValue(new TypeError("Failed to fetch dynamically imported module"));
    const Page = lazyPage(load);
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    render(
      <Catch>
        <Suspense fallback={<p>loading</p>}>
          <Page who="Ada" />
        </Suspense>
      </Catch>,
    );
    expect(await screen.findByText(`failed: ${new PageLoadError("x").name}`)).toBeTruthy();
    expect(load).toHaveBeenCalledOnce();
    quiet.mockRestore();
  });
});
