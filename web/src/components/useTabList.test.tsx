import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { tabStep, useTabList } from "./useTabList";

function Row({ vertical = false }: { vertical?: boolean }) {
  const [tab, setTab] = useState("a");
  const tabList = useTabList();
  return (
    <>
      <div
        role="tablist"
        aria-orientation={vertical ? "vertical" : undefined}
        {...tabList}
      >
        {["a", "b", "c"].map((k) => (
          <button
            key={k}
            type="button"
            role="tab"
            aria-selected={tab === k}
            onClick={() => setTab(k)}
          >
            {k}
          </button>
        ))}
      </div>
      <p data-testid="shown">{tab}</p>
    </>
  );
}

const tab = (name: string) => screen.getByRole("tab", { name });

describe("tabStep", () => {
  it("wraps at both ends and knows Home and End", () => {
    expect(tabStep("ArrowRight", 2, 3, false)).toBe(0);
    expect(tabStep("ArrowLeft", 0, 3, false)).toBe(2);
    expect(tabStep("Home", 2, 3, false)).toBe(0);
    expect(tabStep("End", 0, 3, false)).toBe(2);
    expect(tabStep("ArrowDown", 0, 3, false)).toBeNull();
    expect(tabStep("ArrowDown", 0, 3, true)).toBe(1);
  });
});

describe("useTabList", () => {
  it("leaves one Tab stop, on the selected tab", () => {
    render(<Row />);
    expect([tab("a").tabIndex, tab("b").tabIndex, tab("c").tabIndex]).toEqual([
      0, -1, -1,
    ]);
    fireEvent.click(tab("c"));
    expect([tab("a").tabIndex, tab("b").tabIndex, tab("c").tabIndex]).toEqual([
      -1, -1, 0,
    ]);
  });

  it("moves to the next tab with the arrow keys and opens it", () => {
    render(<Row />);
    tab("a").focus();
    fireEvent.keyDown(tab("a"), { key: "ArrowRight" });
    expect(document.activeElement).toBe(tab("b"));
    expect(screen.getByTestId("shown").textContent).toBe("b");
    fireEvent.keyDown(tab("b"), { key: "End" });
    expect(screen.getByTestId("shown").textContent).toBe("c");
    fireEvent.keyDown(tab("c"), { key: "ArrowRight" });
    expect(screen.getByTestId("shown").textContent).toBe("a");
  });

  it("uses the up and down arrows in a vertical list", () => {
    render(<Row vertical />);
    fireEvent.keyDown(tab("a"), { key: "ArrowRight" });
    expect(screen.getByTestId("shown").textContent).toBe("a");
    fireEvent.keyDown(tab("a"), { key: "ArrowDown" });
    expect(screen.getByTestId("shown").textContent).toBe("b");
  });

  it("leaves arrows with a modifier to the desktop's shortcuts", () => {
    render(<Row />);
    for (const mod of ["ctrlKey", "altKey", "metaKey", "shiftKey"]) {
      const ev = fireEvent.keyDown(tab("a"), {
        key: "ArrowRight",
        [mod]: true,
      });
      expect(ev, mod).toBe(true); // not prevented
    }
    expect(screen.getByTestId("shown").textContent).toBe("a");
  });

  it("skips disabled tabs and leaves a nested tab list to its own row", () => {
    function Nested() {
      const [tab, setTab] = useState("a");
      const outer = useTabList();
      const inner = useTabList();
      return (
        <div role="tablist" {...outer}>
          {["a", "b", "c"].map((k) => (
            <button
              key={k}
              type="button"
              role="tab"
              disabled={k === "b"}
              aria-selected={tab === k}
              onClick={() => setTab(k)}
            >
              {k}
            </button>
          ))}
          <div role="tablist" {...inner}>
            <button type="button" role="tab" aria-selected="true">
              x
            </button>
          </div>
        </div>
      );
    }
    render(<Nested />);
    fireEvent.keyDown(tab("a"), { key: "ArrowRight" });
    expect(document.activeElement).toBe(tab("c"));
    fireEvent.keyDown(tab("c"), { key: "ArrowRight" });
    expect(document.activeElement).toBe(tab("a"));
    // the inner list's tab keeps its own Tab stop, and its keys do not move the outer row
    expect(tab("x").tabIndex).toBe(0);
    fireEvent.keyDown(tab("x"), { key: "ArrowRight" });
    expect(document.activeElement).toBe(tab("x"));
  });
});
