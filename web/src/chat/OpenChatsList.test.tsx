import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { takeIntent } from "../layout/intent";
import { OpenChatsList } from "./OpenChatsList";
import { chatApplications } from "./startChat";

describe("Start's rail: a new chat with any application (#813)", () => {
  it("offers the applications the person has, in the navigation's order, not the other programs", () => {
    expect(chatApplications([{ key: "admin" }, { key: "wiki" }, { key: "chat" }, { key: "research" }])).toEqual([
      "chat",
      "research",
      "admin",
    ]);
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
      <OpenChatsList
        api={api}
        program="chat"
        tick={0}
        applications={[
          { key: "chat", title: "Chat" },
          { key: "admin", title: "Verwaltung" },
        ]}
      />,
    );
    expect(await screen.findByText("Nichts offen.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Neuer Chat mit Verwaltung" }));
    await waitFor(() => expect(api.createConversation).toHaveBeenCalledWith({ application: "admin" }));
    expect(await screen.findByRole("button", { name: /Neue Unterhaltung/ })).toBeTruthy();
    expect(takeIntent()).toEqual({ module: "page.chat", props: { id: "c1" }, program: "chat" });
  });
});
