import { act, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { MessageBlock } from "../project/MessageBlock";
import type { ProjectNode } from "../project/types";
import { markDirections, showDirections } from "./directionMarks";
import { drawTrustedSurfacesInPlace, TrustedSurface } from "./TrustedSurface";

const RLO = "\u202e";

describe("markDirections", () => {
  it("names exactly the characters that turn the reading direction", () => {
    const turns = /\p{Bidi_Control}/u;
    for (let n = 0; n < 0x3000; n++) {
      const c = String.fromCodePoint(n);
      const number = n.toString(16).toUpperCase().padStart(4, "0");
      expect(markDirections(c)).toBe(turns.test(c) ? `[U+${number}]` : c);
    }
  });

  it("leaves words, line ends, joined emoji and right-to-left letters as they are", () => {
    const text = "Größe\n\t👩\u200d💻 \u05d0\u05d1";
    expect(markDirections(text)).toBe(text);
  });
});

describe("showDirections", () => {
  it("marks what is drawn, what comes later and what changes, and stops with the card", async () => {
    const card = (text: string, more: boolean) => (
      <div ref={showDirections} data-testid="card">
        <p>{text}</p>
        {more && (
          <ul>
            <li>later {text}</li>
          </ul>
        )}
      </div>
    );
    const { getByTestId, rerender, unmount } = render(card(`a${RLO}b`, false));
    const el = getByTestId("card");
    // at once, without waiting for the observer
    expect(el.textContent).toBe("a[U+202E]b");
    rerender(card(`c${RLO}d`, true));
    await waitFor(() => expect(el.textContent).toBe("c[U+202E]dlater c[U+202E]d"));
    rerender(card("plain", false));
    expect(el.textContent).toBe("plain");
    unmount();
    el.append(RLO);
    await act(async () => undefined);
    expect(el.textContent).toContain(RLO);
  });

  it("leaves the text of a field alone", () => {
    const { container } = render(
      <div ref={showDirections}>
        <textarea defaultValue={`a${RLO}b`} />
      </div>,
    );
    expect(container.querySelector("textarea")!.value).toBe(`a${RLO}b`);
  });
});

describe("the trusted surface", () => {
  beforeEach(() => drawTrustedSurfacesInPlace(false));
  afterEach(() => drawTrustedSurfacesInPlace(true));

  const words = (page: HTMLElement) =>
    page.querySelector("[data-trusted-surface]")?.shadowRoot?.querySelector(".trusted")?.textContent;

  it("marks every text a card draws in it", async () => {
    const { container } = render(
      <TrustedSurface>
        <code>{`x${RLO}y`}</code>
      </TrustedSurface>,
    );
    await waitFor(() => expect(words(container)).toBe("x[U+202E]y"));
  });

  it("marks the payload, repository and branch of an order and releases it by its id", async () => {
    const api = { decideProjectRequest: vi.fn(async () => ({})) };
    const node = {
      id: "t1",
      message: {
        type: "project.order",
        state: "awaiting_click",
        payload: { repo: `acme/${RLO}app`, branch: "topcoat/\u2066x", spec: { goal: "Page\u200f the list" } },
      },
    } as unknown as ProjectNode;
    const { container } = render(
      <MessageBlock api={api as unknown as ApiClient} node={node} onChanged={() => undefined} onError={() => undefined} />,
    );
    await waitFor(() => expect(words(container)).toContain("Page[U+200F] the list"));
    // once in the message, once in what the mandate covers
    expect(words(container)?.split("acme/[U+202E]app")).toHaveLength(3);
    expect(words(container)?.split("topcoat/[U+2066]x")).toHaveLength(3);
  });
});
