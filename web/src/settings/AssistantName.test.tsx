import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ApiClient } from "../api/client";
import i18n from "../i18n";
import { isAssistantName, setAssistantName } from "../i18n/assistantName";
import { jsonResponse, mockFetch } from "../test/mockFetch";
import { AssistantName } from "./AssistantName";
import { useTranslation } from "react-i18next";

afterEach(() => act(() => setAssistantName("")));

/** A text of another part of the GUI that names the assistant. */
function Other() {
  const { t } = useTranslation();
  return <p data-testid="other">{t("figure.dock.close")}</p>;
}
const other = () => screen.getByTestId("other").textContent;

describe("the assistant's name in the texts", () => {
  it("is the word of the language until the person chooses one, and changes at once", async () => {
    render(<Other />);
    expect(other()).toBe("Assistent lösen");
    await act(() => i18n.changeLanguage("en"));
    expect(other()).toBe("Detach Assistant");
    act(() => setAssistantName("Ada"));
    expect(other()).toBe("Detach Ada");
    await act(() => i18n.changeLanguage("de"));
    expect(other()).toBe("Ada lösen");
    act(() => setAssistantName(undefined));
    expect(other()).toBe("Assistent lösen");
  });

  it("takes what the hub takes", () => {
    for (const ok of ["", "Ada", "R2-D2", "Frau Müller", "Zoë 2", "  Ada  "]) expect(isAssistantName(ok), ok).toBe(true);
    for (const bad of ["<b>", "{{x}}", "$t(a)", "Ada: hallo", "-a", "a\nb", "a_b", "\u3164", "x".repeat(41)])
      expect(isAssistantName(bad), bad).toBe(false);
  });
});

describe("AssistantName", () => {
  const api = (routes: Parameters<typeof mockFetch>[0]) => {
    const m = mockFetch(routes);
    return { m, client: new ApiClient({ token: "t", fetchImpl: m.fetch }) };
  };

  it("saves the name and uses it everywhere", async () => {
    const { client } = api({ "PUT /api/ui/prefs": { assistant_name: "Ada" } });
    render(
      <>
        <AssistantName api={client} />
        <Other />
      </>,
    );
    fireEvent.change(screen.getByRole("textbox", { name: "Name" }), { target: { value: " Ada " } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(other()).toBe("Ada lösen"));
    expect(screen.getByRole<HTMLInputElement>("textbox", { name: "Name" }).value).toBe("Ada");
    expect(screen.getByRole("status").textContent).toContain("Gespeichert");
  });

  it("does not send a name the hub refuses, and keeps the old one when saving fails", async () => {
    const { client } = api({ "PUT /api/ui/prefs": jsonResponse({}, 500) });
    render(
      <>
        <AssistantName api={client} />
        <Other />
      </>,
    );
    const box = screen.getByRole("textbox", { name: "Name" });
    fireEvent.change(box, { target: { value: "<Ada>" } });
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Speichern" }).disabled).toBe(true);
    fireEvent.change(box, { target: { value: "Ada" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    await screen.findByRole("alert");
    expect(other()).toBe("Assistent lösen");
  });
});
