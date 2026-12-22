// @vitest-environment node
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { checkoutOf, readOnlyGate } from "./live-hub.mjs";

describe("the gate in front of a running hub", () => {
  let hub;
  let gate;
  let reached;
  beforeEach(async () => {
    reached = [];
    hub = http.createServer((req, res) => {
      reached.push({ method: req.method, url: req.url, auth: req.headers.authorization, cookie: req.headers.cookie });
      res.writeHead(200, { "content-type": "application/json" }).end('{"ok":true}');
    });
    hub.on("upgrade", (req, socket) => {
      reached.push({ method: "UPGRADE", url: req.url });
      socket.destroy();
    });
    await new Promise((resolve) => hub.listen(0, "127.0.0.1", resolve));
    gate = await readOnlyGate(`http://127.0.0.1:${hub.address().port}`, "the-hubs-token");
  });
  afterEach(() => {
    gate.close();
    hub.close();
    hub.closeAllConnections();
  });

  /** Bytes as they are, for what `fetch` would not send. */
  const raw = (text) =>
    new Promise((resolve) => {
      let got = "";
      const socket = net.connect(new URL(gate.base).port, "127.0.0.1", () => socket.write(text));
      socket.on("data", (d) => (got += d)).on("error", () => resolve(got)).on("close", () => resolve(got));
    });

  it("forwards a read with the hub's token, which the page never has", async () => {
    const res = await fetch(`${gate.base}/api/nodes?x=1`, { headers: { authorization: `Bearer ${gate.token}`, cookie: "session=1" } });
    expect(await res.json()).toEqual({ ok: true });
    expect(reached).toEqual([{ method: "GET", url: "/api/nodes?x=1", auth: "Bearer the-hubs-token", cookie: undefined }]);
    expect(gate.token).not.toContain("the-hubs-token");
  });

  it("signs nobody else in: another process on this machine can reach the port", async () => {
    await fetch(`${gate.base}/api/nodes`);
    await fetch(`${gate.base}/api/nodes`, { headers: { authorization: "Bearer guess" } });
    expect(reached.map((r) => r.auth)).toEqual([undefined, undefined]);
  });

  it("refuses every other method on every path, with the page's own token too", async () => {
    for (const method of ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
      for (const at of ["/api/nodes", "/api/stream", "/v1/chat/completions"]) {
        const res = await fetch(gate.base + at, { method, headers: { authorization: `Bearer ${gate.token}` } });
        expect(res.status, `${method} ${at}`).toBe(403);
      }
    expect(reached).toEqual([]);
    expect(gate.refused).toHaveLength(18);
  });

  it("refuses a WebSocket and the reads that start or end a sign-in", async () => {
    const upgrade = await raw("GET /api/voice/ws HTTP/1.1\r\nHost: x\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: eA==\r\n\r\n");
    expect(upgrade).toMatch(/^HTTP\/1\.1 403/);
    for (const at of ["/api/auth/login", "/api/auth/callback?code=1", "/api/%61uth/login"]) expect((await fetch(gate.base + at)).status, at).toBe(403);
    expect(reached).toEqual([]);
  });

  it("does not pass on the body of a read, where a second request could hide", async () => {
    const hidden = "POST /api/hidden HTTP/1.1\r\nHost: x\r\n\r\n";
    await raw(`GET /api/nodes HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: ${hidden.length}\r\n\r\n${hidden}`);
    expect(reached.map((r) => `${r.method} ${r.url}`)).toEqual(["GET /api/nodes"]);
  });

  it("says when the hub is not there", async () => {
    hub.closeAllConnections();
    await new Promise((resolve) => hub.close(resolve));
    expect((await fetch(`${gate.base}/api/me`)).status).toBe(502);
  });
});

describe("where real data may be written", () => {
  const repo = fs.realpathSync(fileURLToPath(new URL("../../../", import.meta.url)));
  let dir;
  beforeEach(() => {
    dir = fs.mkdtempSync(path.join(os.tmpdir(), "census-"));
  });
  afterEach(() => fs.rmSync(dir, { recursive: true, force: true }));

  it("is nowhere in a checkout, the ignored folder included, also through a link", () => {
    for (const inside of [".", "web/gui-census", "docs/new/deep"]) expect(checkoutOf(path.join(repo, inside)), inside).toBe(repo);
    fs.symlinkSync(path.join(repo, "docs"), path.join(dir, "link"), "junction");
    expect(checkoutOf(path.join(dir, "link", "new"))).toBe(repo);
  });

  it("is any folder outside, whether it exists or not", () => {
    expect(checkoutOf(dir)).toBeNull();
    expect(checkoutOf(path.join(dir, "a", "b"))).toBeNull();
  });
});
