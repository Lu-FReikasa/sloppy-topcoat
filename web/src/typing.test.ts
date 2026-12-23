import { afterEach, describe, expect, it } from "vitest";
import { focused, typing } from "./typing";

/** What a key pressed on `el` says to a listener on the window. */
function press(el: Element): boolean | undefined {
  let said: boolean | undefined;
  const onKey = (e: KeyboardEvent) => (said = typing(e));
  window.addEventListener("keydown", onKey);
  el.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", ctrlKey: true, bubbles: true, composed: true }));
  window.removeEventListener("keydown", onKey);
  return said;
}

describe("whether a key belongs to a field", () => {
  afterEach(() => document.body.replaceChildren());

  it("knows a field on the page and one in a shadow root, and no button", () => {
    const host = document.createElement("div");
    host.attachShadow({ mode: "open" }).innerHTML = "<input><textarea></textarea><button></button>";
    document.body.append(document.createElement("input"), document.createElement("button"), host);
    const inside = (name: string) => press(host.shadowRoot!.querySelector(name)!);
    expect([press(document.querySelector("input")!), press(document.querySelector("button")!)]).toEqual([true, false]);
    expect([inside("input"), inside("textarea"), inside("button")]).toEqual([true, true, false]);
  });
});

describe("what has the focus", () => {
  afterEach(() => document.body.replaceChildren());

  it("is the field itself, also in a shadow root", () => {
    const host = document.createElement("div");
    host.attachShadow({ mode: "open" }).innerHTML = "<input>";
    document.body.append(document.createElement("button"), host);
    document.querySelector("button")!.focus();
    expect(focused()).toBe(document.querySelector("button"));
    host.shadowRoot!.querySelector("input")!.focus();
    expect(focused()).toBe(host.shadowRoot!.querySelector("input"));
  });
});
