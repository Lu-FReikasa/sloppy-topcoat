import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "./api/client";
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

  it.each([
    ["repo_merge", "/api/dev/repos/r1/merge", (api: ApiClient) => api.mergeRepoBranch("r1", "feature")],
    ["repo_publish", "/api/dev/repos/r1/publish", (api: ApiClient) => api.publishRepoBranch("r1", "feature")],
    ["release_rollout", "/api/releases/builds/r1/rollout", (api: ApiClient) => api.rolloutRelease("r1", false)],
    ["project_purge", "/api/project/projects/r1/purge", (api: ApiClient) => api.purgeProject("r1", "Old", "keep_timeline")],
    ["node_purge", "/api/project/nodes/r1/purge", (api: ApiClient) => api.purgeProjectNode("r1", "Old")],
  ])("the admin's click %s sends its card's nonce", async (kind, path, click) => {
    const { ApiClient: Client } = await import("./api/client");
    const mock = mockFetch({
      [`POST /api/auth/cards/${kind}/r1/nonce`]: { nonce: "n-2", expires_at: "x" },
      [`POST ${path}`]: {},
    });
    await click(new Client({ token: SESSION, fetchImpl: mock.fetch }));
    expect(mock.calls.map((c) => c.url)).toEqual([`/api/auth/cards/${kind}/r1/nonce`, path]);
    expect(mock.calls[1]?.headers["x-card-nonce"]).toBe("n-2");
  });

  it("removing a repository sends its card's nonce", async () => {
    const { ApiClient: Client } = await import("./api/client");
    const mock = mockFetch({
      "POST /api/auth/cards/repo_remove/r1/nonce": { nonce: "n-3", expires_at: "x" },
      "DELETE /api/dev/repos/r1": () => new Response(null, { status: 204 }),
    });
    await new Client({ token: SESSION, fetchImpl: mock.fetch }).removeDevRepo("r1");
    expect(mock.calls.map((c) => c.url)).toEqual(["/api/auth/cards/repo_remove/r1/nonce", "/api/dev/repos/r1"]);
    expect(mock.calls[1]?.headers["x-card-nonce"]).toBe("n-3");
  });
});
