import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { CONVERSATIONS_EVENT } from "../chat/openChats";
import { NEW_CHAT_EVENT } from "../chat/startChat";
import { INTENT_EVENT, takeIntent } from "../layout/intent";
import { bootstrap, workspace } from "../test/layoutFixtures";
import { HomePage } from "./HomePage";

describe("HomePage", () => {
  it("lists every application but Start itself, each one click away, with its views", () => {
    const boot = bootstrap([
      workspace("chat", ["page.home", "page.inbox"], { title: "Start" }),
      workspace("research", ["page.research", "page.library"], { title: "Research", icon: "~" }),
    ]);
    render(<HomePage workspaces={boot.workspaces} modules={boot.modules} self="chat" />);
    expect(screen.queryByRole("button", { name: /Start/ })).toBeNull();
    let asked = false;
    window.addEventListener(INTENT_EVENT, () => (asked = true), { once: true });
    fireEvent.click(screen.getByRole("button", { name: /Research/ }));
    expect(asked).toBe(true);
    expect(takeIntent()).toEqual({ module: "page.research", props: {}, program: "research" });
    expect(screen.getByRole("button", { name: "Bibliothek" })).toBeTruthy();
  });

  it("starts a chat with an application, and with Start's own assistant, from Start (#813)", async () => {
    const boot = bootstrap([
      workspace("chat", ["page.home", "page.chat"], { title: "Start" }),
      workspace("research", ["page.research"], { title: "Research", icon: "~" }),
      workspace("wiki", ["page.wiki"], { title: "Wiki" }),
    ]);
    const createConversation = vi.fn(async (b: { application?: string | null }) => ({ id: `c-${b.application}` }));
    const api = { createConversation } as unknown as ApiClient;
    render(<HomePage api={api} workspaces={boot.workspaces} modules={boot.modules} self="chat" />);
    // only applications with an assistant offer a chat: the wiki has none
    expect(screen.queryByRole("button", { name: /Wiki$/ })).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /^Neuer Chat mit/ })).toHaveLength(2);

    const listed = vi.fn();
    window.addEventListener(CONVERSATIONS_EVENT, listed, { once: true });
    fireEvent.click(screen.getByRole("button", { name: "Neuer Chat mit Research" }));
    await waitFor(() => expect(listed).toHaveBeenCalled());
    expect(createConversation).toHaveBeenCalledWith({ application: "research" });
    // it opens in Start's chat view, with the research conversation
    expect(takeIntent()).toEqual({ module: "page.chat", props: { id: "c-research" }, program: "chat" });

    // Start's own: a new chat in its window, made only with its first message (no empty row)
    const again = vi.fn();
    window.addEventListener(NEW_CHAT_EVENT, again, { once: true });
    fireEvent.click(screen.getByRole("button", { name: "Neuer Chat mit Chat" }));
    await waitFor(() => expect(takeIntent()).toEqual({ module: "page.chat", props: {}, program: "chat" }));
    expect((again.mock.calls[0]![0] as CustomEvent).detail).toBe("chat");
    expect(createConversation).toHaveBeenCalledTimes(1);
  });

  it("says so when the hub refuses the new chat", async () => {
    const boot = bootstrap([workspace("chat", ["page.home"]), workspace("research", ["page.research"], { title: "Research" })]);
    const api = { createConversation: vi.fn().mockRejectedValue(new Error("no")) } as unknown as ApiClient;
    render(<HomePage api={api} workspaces={boot.workspaces} modules={boot.modules} self="chat" />);
    fireEvent.click(screen.getByRole("button", { name: "Neuer Chat mit Research" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
