import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import i18n from "../i18n";
import { MANDATE } from "../test/projectFixtures";
import { AktenScopeCard } from "./AktenScopeCard";
import type { ProjectMandate } from "./types";

beforeEach(async () => {
  await i18n.changeLanguage("en");
});

const SCOPE: ProjectMandate = {
  ...MANDATE,
  id: "s1",
  target: "akten",
  actions: ["akte_edit", "akte_report"],
  repo: "",
  branch: "",
  push: false,
  text: "",
  uses: 3,
  expires_at: "2027-01-18T10:00:00+00:00",
};

function api(mandates: ProjectMandate[]) {
  return {
    projectMandates: vi.fn(async () => ({ mandates })),
    giveAktenScope: vi.fn(async () => ({ mandate: SCOPE })),
    revokeProjectMandate: vi.fn(async () => ({ mandate: SCOPE })),
  };
}

describe("AktenScopeCard", () => {
  it("shows the whole scope before the click and gives it for this Ablage", async () => {
    const fake = api([MANDATE]); // a dev mandate of the same project is not an Akten scope
    render(
      <AktenScopeCard
        api={fake as unknown as ApiClient}
        ablageId="a1"
        ablageTitle="Homelab"
        onError={vi.fn()}
      />,
    );
    expect(await screen.findByText(/open Akten in “Homelab”/)).toBeTruthy();
    expect(screen.getByText(/Not covered: deleting/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Purpose/), {
      target: { value: "Pflege" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Give the Akten scope" }),
    );
    await waitFor(() =>
      expect(fake.giveAktenScope).toHaveBeenCalledWith("a1", {
        days: 30,
        text: "Pflege",
      }),
    );
  });

  it("shows an active scope with its uses and revokes it", async () => {
    const fake = api([SCOPE]);
    render(
      <AktenScopeCard
        api={fake as unknown as ApiClient}
        ablageId="a1"
        ablageTitle="Homelab"
        onError={vi.fn()}
      />,
    );
    expect((await screen.findByRole("status")).textContent).toContain(
      "used 3 times",
    );
    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    await waitFor(() =>
      expect(fake.revokeProjectMandate).toHaveBeenCalledWith("s1"),
    );
  });
});
