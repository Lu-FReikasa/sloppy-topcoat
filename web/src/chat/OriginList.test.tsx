import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import i18n from "../i18n";
import type { AnswerOrigin, ChatMessage, ConversationDetail } from "../types";
import { bubblesOf } from "../persona/dock";
import { conversationToMarkdown, type ExportLabels } from "./exportMarkdown";
import { OriginList, originsOf } from "./OriginList";

const ORIGINS: AnswerOrigin[] = [
  { from: "live", items: ["docker.ps @ node-amd", "logs.search @ node-amd"], more: 2 },
  { from: "doc", items: [], more: 0 },
  { from: "web", items: ["https://example.org/a", "javascript:alert(1)"], more: 0 },
  { from: "assumption", items: ["The disk is old."], more: 0 },
];

function answer(extra: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: 2,
    role: "assistant",
    kind: "say",
    content: "Plex runs.",
    status: "complete",
    created_at: null,
    report: { origins: ORIGINS },
    ...extra,
  } as ChatMessage;
}

describe("OriginList", () => {
  it("lists where the statements come from, one line per origin", async () => {
    await i18n.changeLanguage("en");
    render(<OriginList origins={ORIGINS} />);
    const lines = screen.getAllByRole("listitem").map((li) => li.textContent);
    expect(lines).toEqual([
      "Checked just now: docker.ps @ node-amd · logs.search @ node-amd +2 more",
      "From your notes ",
      "From the web: example.org/a · javascript:alert(1)",
      "Assumed, not checked: The disk is old.",
    ]);
    // only an address of the web is a link
    expect(screen.getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(["https://example.org/a"]);
  });

  it("does not link an address the hub cut", () => {
    render(<OriginList origins={[{ from: "web", items: ["https://example.org/a-long-pa…"], more: 0 }]} />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("https://example.org/a-long-pa…")).toBeTruthy();
  });

  it("shows nothing where the hub listed nothing, and nothing under a report card", () => {
    const { container } = render(<OriginList origins={originsOf(answer({ report: null }))} />);
    expect(container.innerHTML).toBe("");
    expect(originsOf(answer({ kind: "report" }))).toEqual([]);
    expect(originsOf(answer({ role: "user" }))).toEqual([]);
  });

  it("goes along into the companion's bubbles and the export", () => {
    expect(bubblesOf([answer()])[0]!.origins).toEqual(ORIGINS);
    const labels = { assistant: "A", origin: (o: AnswerOrigin) => o.from, more: (n: number) => `+${n}` };
    const md = conversationToMarkdown(
      { title: "T", messages: [answer()] } as unknown as ConversationDetail,
      labels as unknown as ExportLabels,
      "en",
      "",
    );
    expect(md).toContain("Plex runs.\n\n- live: docker.ps @ node-amd · logs.search @ node-amd · +2\n- doc\n");
  });
});
