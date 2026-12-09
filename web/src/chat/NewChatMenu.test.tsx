import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { takeIntent } from "../layout/intent";
import { NewChatMenu } from "./NewChatMenu";
import { OpenChatsList } from "./OpenChatsList";
import { chatApplications } from "./startChat";

const APPS = [
  { key: "research", title: "Recherche" },
  { key: "admin", title: "Verwaltung" },
];

describe("Start: a new chat with another application, from ⋯ beside Chat (#813)", () => {
  it("offers the applications the person has, in the navigation's order, not the other programs", () => {
    expect(chatApplications([{ key: "admin" }, { key: "wiki" }, { key: "chat" }, { key: "research" }])).toEqual([
      "chat",
      "research",
      "admin",
    ]);
  });

  it("keeps the applications behind the menu until it is opened", () => {
    render(<NewChatMenu api={{} as ApiClient} program="chat" applications={APPS} />);
    expect(screen.queryByRole("menuitem")).toBeNull();
    const button = screen.getByRole("button", { name: "Chat mit einer anderen Anwendung beginnen" });
    fireEvent.click(button);
    const [first, second] = screen.getAllByRole("menuitem") as [HTMLElement, HTMLElement];
    const items = [first, second];
    expect(items.map((i) => i.getAttribute("aria-label"))).toEqual([
      "Neuer Chat mit Recherche",
      "Neuer Chat mit Verwaltung",
    ]);
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(first, { key: "ArrowDown" });
    expect(document.activeElement).toBe(second);
    fireEvent.keyDown(second, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(button);
  });

  it("starts the chat, opens it in Start and lists it among the open chats at once", async () => {
    const made = { id: "c1", title: null, application: "admin", open: true, updated_at: "2026-12-08T21:00:00Z" };
    let list: unknown[] = [];
    const api = {
      listConversations: vi.fn(async () => list),
      createConversation: vi.fn(async () => {
        list = [made];
        return made;
      }),
      updateConversation: vi.fn(),
    } as unknown as ApiClient;
    render(
      <>
        <NewChatMenu api={api} program="chat" applications={APPS} />
        <OpenChatsList api={api} program="chat" tick={0} />
      </>,
    );
    expect(await screen.findByText("Nichts offen.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Chat mit einer anderen Anwendung beginnen" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Neuer Chat mit Verwaltung" }));
    await waitFor(() => expect(api.createConversation).toHaveBeenCalledWith({ application: "admin" }));
    expect(await screen.findByRole("button", { name: /Neue Unterhaltung/ })).toBeTruthy();
    expect(screen.queryByRole("menu")).toBeNull();
    expect(takeIntent()).toEqual({ module: "page.chat", props: { id: "c1" }, program: "chat" });
  });

  it("says so when the hub refuses the chat", async () => {
    const api = { createConversation: vi.fn(async () => Promise.reject(new Error("no"))) } as unknown as ApiClient;
    render(<NewChatMenu api={api} program="chat" applications={APPS} />);
    fireEvent.click(screen.getByRole("button", { name: "Chat mit einer anderen Anwendung beginnen" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Neuer Chat mit Recherche" }));
    expect((await screen.findByRole("alert")).textContent).toContain("konnte nicht gestartet werden");
  });
});
