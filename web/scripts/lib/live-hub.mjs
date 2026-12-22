// What keeps a GUI census of a running hub (gui-census.mjs with BASE) harmless: a gate that lets only
// reads through, and the check that real data is not written into a checkout.
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import https from "node:https";
import path from "node:path";

// a GET that changes something: it starts or ends a sign-in
const ACTING_READ = /^\/+api\/+auth\/+(login|callback)\b/i;
const ONE_CONNECTION = ["connection", "upgrade", "keep-alive", "te", "trailer", "transfer-encoding"];
// a read has no body here, and only the gate says who is asking
const NOT_FORWARDED = [...ONE_CONNECTION, "content-length", "expect", "cookie", "authorization"];
const without = (headers, names) => Object.fromEntries(Object.entries(headers).filter(([name]) => !names.includes(name)));

/** A server on loopback between the browser and the hub that forwards GET and nothing else: no other
 *  method, no WebSocket, no body. Interception inside the browser misses what a page does in a
 *  pop-up, a worker or while it closes; past this gate there is no way, because the page never has
 *  the hub's token. It gets `token`, which is worth nothing at the hub, and a caller without it (any
 *  local process can reach the port) reads only what the hub shows without a sign-in.
 *  @returns {Promise<{base: string, token: string, refused: string[], close: () => void}>} */
export async function readOnlyGate(hub, hubToken) {
  const target = new URL(hub);
  const lib = target.protocol === "https:" ? https : http;
  // the hub's own certificate, reached through a forwarded port
  const agent = new lib.Agent({ keepAlive: true, ...(lib === https ? { rejectUnauthorized: false } : {}) });
  const token = randomBytes(24).toString("hex");
  const refused = [];
  const server = http.createServer((req, res) => {
    req.resume();
    const answer = (status, detail) => {
      if (res.headersSent) return res.destroy();
      res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify({ detail }));
    };
    let at;
    try {
      at = decodeURIComponent(req.url.split("?")[0]);
    } catch {
      return answer(400, "bad address");
    }
    if (req.method !== "GET" || !req.url.startsWith("/") || ACTING_READ.test(at)) {
      refused.push(`${req.method} ${at}`);
      return answer(403, "the census only reads");
    }
    const headers = without(req.headers, NOT_FORWARDED);
    headers.host = target.host;
    if (req.headers.authorization === `Bearer ${token}`) headers.authorization = `Bearer ${hubToken}`;
    const up = lib.request({ hostname: target.hostname.replace(/^\[|\]$/g, ""), port: target.port, path: req.url, method: "GET", headers, agent }, (from) => {
      res.writeHead(from.statusCode, without(from.headers, ONE_CONNECTION));
      from.on("error", () => res.destroy());
      from.pipe(res);
    });
    up.on("error", (e) => answer(502, `hub not reached: ${e.message}`));
    res.on("close", () => up.destroy()); // a live stream ends with its page
    up.end();
  });
  server.on("upgrade", (req, socket) => {
    refused.push(`WebSocket ${req.url.split("?")[0]}`);
    socket.on("error", () => undefined);
    socket.end("HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n");
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const close = () => {
    server.close();
    server.closeAllConnections();
    agent.destroy();
  };
  return { base: `http://127.0.0.1:${server.address().port}`, token, refused, close };
}

/** The checkout of this repository (any clone or worktree) that `dir` lies in, or null. `dir` need not
 *  exist yet; links are followed. */
export function checkoutOf(dir) {
  let at = path.resolve(dir);
  while (!fs.existsSync(at) && path.dirname(at) !== at) at = path.dirname(at);
  at = fs.realpathSync(at);
  for (; ; at = path.dirname(at)) {
    if (fs.existsSync(path.join(at, "proto", "ui", "gui-map.json"))) return at;
    if (path.dirname(at) === at) return null;
  }
}
