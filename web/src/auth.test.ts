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
