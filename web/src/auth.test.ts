import { describe, expect, it, vi } from "vitest";
import { authHeaders, endSession, SESSION } from "./auth";
import { mockFetch } from "./test/mockFetch";

describe("sign-in session (D130)", () => {
  it("sends no Authorization header for a session, a bearer for a token", () => {
    expect(authHeaders(SESSION)).toEqual({});
    expect(authHeaders("tok")).toEqual({ Authorization: "Bearer tok" });
  });

  it("ends the session at the hub, then goes to the issuer's logout", async () => {
    const mock = mockFetch({ "POST /api/auth/logout": { end_session_url: "https://auth.example.lan/logout?x=1" } });
    const go = vi.fn();
    await endSession(mock.fetch, go);
    expect(mock.calls.map((c) => `${c.method} ${c.url}`)).toEqual(["POST /api/auth/logout"]);
    expect(go).toHaveBeenCalledWith("https://auth.example.lan/logout?x=1");
  });

  it("stays on the page when the hub names no logout of the issuer", async () => {
    const go = vi.fn();
    await endSession(mockFetch({ "POST /api/auth/logout": { end_session_url: null } }).fetch, go);
    expect(go).not.toHaveBeenCalled();
  });
});

describe("approval cards (D130)", () => {
  it("a session asks the hub for the card's nonce and sends it with the click", async () => {
    const { ApiClient } = await import("./api/client");
    const mock = mockFetch({
      "POST /api/auth/cards/proposal/p1/nonce": { nonce: "n-1", expires_at: "x" },
      "POST /api/agent/proposals/p1/execute": { id: "p1" },
    });
    await new ApiClient({ token: SESSION, fetchImpl: mock.fetch }).executeProposal("p1");
    expect(mock.calls.map((c) => c.url)).toEqual(["/api/auth/cards/proposal/p1/nonce", "/api/agent/proposals/p1/execute"]);
    expect(mock.calls[1]?.headers["x-card-nonce"]).toBe("n-1");
    expect(mock.calls[1]?.headers.authorization).toBeUndefined();
  });

  it("a token asks for no nonce", async () => {
    const { ApiClient } = await import("./api/client");
    const mock = mockFetch({ "POST /api/agent/proposals/p1/execute": { id: "p1" } });
    await new ApiClient({ token: "tok", fetchImpl: mock.fetch }).executeProposal("p1");
    expect(mock.calls.map((c) => c.url)).toEqual(["/api/agent/proposals/p1/execute"]);
  });
});
