// Topcoat's browser extension (#322, D131): the tabs the person allowed, and their pages for the
// Topcoat desktop helper.
//
// A click on the extension's button allows the tab (or ends the allowance); the extension then
// holds `activeTab` for it and no host permission at all. The allowance ends when the tab goes to
// another site or closes. While at least one tab is allowed the extension is connected to the
// native messaging host `com.topcoat.desktop` (the helper's program, which relays to the helper of
// this session); with none it is not connected. The host asks `{id, op: "tabs"}` and
// `{id, op: "page", tab}`; nothing else is answered. The extension never runs in a private window
// (manifest: "incognito": "not_allowed") and refuses an incognito tab anyway. Reading a page is
// read.js: no form field's value, nothing hidden, nothing of Topcoat's own pages.
//
// UNVERIFIED on real hardware: tested with a fake `chrome` API only; that Chrome and Edge keep the
// service worker alive while the native port is open, that `activeTab` holds until the tab
// navigates, and the native host registration.

export const HOST = "com.topcoat.desktop";
const KEY = "allowed";
const ERROR_MAX = 300;

/** The origin of a page that may be read (http or https), else null. */
export function webOrigin(url) {
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.origin : null;
  } catch {
    return null;
  }
}

/**
 * The extension's logic over a `chrome`-like API (tests pass a fake).
 * @param {any} api
 * @param {{readFile?: string, retryMinutes?: number}} [options]
 */
export function createAgent(api, { readFile = "read.js", retryMinutes = 1 } = {}) {
  let port = null;

  // tab id -> the origin it was allowed on; in session storage: gone when the browser closes
  async function load() {
    const got = await api.storage.session.get(KEY);
    return { ...(got && got[KEY]) };
  }

  // Every change of the allowed tabs reads the stored list, changes it and stores it, one after the
  // other: events and the host's requests overlap, and none may store a list another has changed.
  let last = Promise.resolve();
  /** Runs `edit` on the stored list and stores it when `edit` says it changed something. */
  function change(edit) {
    const run = last.then(async () => {
      const allowed = await load();
      if (!edit(allowed)) return false;
      await api.storage.session.set({ [KEY]: allowed });
      if (Object.keys(allowed).length === 0) disconnect();
      else connect();
      return true;
    });
    last = run.catch(() => {});
    return run;
  }
  /** The stored list once every change asked for so far is stored. */
  function settled() {
    return last.then(load);
  }
  /** Ends a tab's allowance; with `origin` only the one given for that origin. */
  function end(tabId, origin) {
    const key = String(tabId);
    return change((allowed) => {
      if (!allowed[key] || (origin !== undefined && allowed[key] !== origin)) return false;
      delete allowed[key];
      return true;
    });
  }

  async function badge(tabId, state) {
    const text = state === "on" ? "ON" : "";
    const title = { on: "titleOn", off: "titleOff", refused: "titleRefused" }[state];
    try {
      await api.action.setBadgeText({ tabId, text });
      await api.action.setTitle({ tabId, title: api.i18n.getMessage(title) });
    } catch {
      // the tab is gone
    }
  }

  /** The button: allows the tab, or ends its allowance. */
  async function toggle(tab) {
    if (!tab || tab.id === undefined || tab.incognito) return false;
    const key = String(tab.id);
    const origin = webOrigin(tab.url);
    let state = "refused";
    await change((allowed) => {
      const before = allowed[key];
      delete allowed[key];
      if (origin && before === origin) state = "off";
      else if (origin) {
        // new, or allowed on the site the tab has left: the click is for the site it shows
        allowed[key] = origin;
        state = "on";
      }
      return before !== allowed[key];
    });
    await badge(tab.id, state);
    return state === "on";
  }

  async function forget(tabId) {
    await end(tabId);
  }

  /**
   * A tab that goes to another site loses its allowance; on the same site it keeps it, and the badge,
   * which the browser clears with every new page, is set again. `activeTab` ends with the site, so
   * the event for another site carries no url: the tab is looked up.
   */
  async function onUpdated(tabId, info) {
    if (!info || (info.url === undefined && info.status !== "loading")) return;
    const key = String(tabId);
    const origin = (await settled())[key];
    if (!origin) return;
    if (info.url !== undefined && webOrigin(info.url) !== origin) await end(tabId, origin);
    else await allowedTab(tabId, origin);
    await badge(tabId, (await settled())[key] ? "on" : "off");
  }

  /** The allowed tab, still on its origin and not private; null otherwise (and forgotten). */
  async function allowedTab(tabId, origin) {
    if (!origin) return null;
    let tab;
    try {
      tab = await api.tabs.get(Number(tabId));
    } catch {
      tab = null;
    }
    if (!tab || tab.incognito || webOrigin(tab.url) !== origin) {
      await end(tabId, origin);
      return null;
    }
    return tab;
  }

  async function tabs() {
    const out = [];
    for (const [id, origin] of Object.entries(await settled())) {
      const tab = await allowedTab(id, origin);
      if (tab) out.push({ origin, tab: { tab: tab.id, url: tab.url, title: tab.title || "" } });
    }
    // only what is still allowed now that every tab was looked up
    const now = await settled();
    return out.filter((o) => now[String(o.tab.tab)] === o.origin).map((o) => o.tab);
  }

  async function page(tabId) {
    const origin = (await settled())[String(tabId)];
    const tab = await allowedTab(tabId, origin);
    if (!tab) return { withheld: true };
    let result;
    try {
      await api.scripting.executeScript({ target: { tabId: tab.id }, files: [readFile] });
      const [first] = await api.scripting.executeScript({
        target: { tabId: tab.id },
        func: () => self.topcoatRead(document, location.href),
      });
      result = first && first.result;
    } catch {
      // the permission ended (the tab navigated): the person allows it again
      if (await end(tab.id, origin)) await badge(tab.id, "off");
      return { error: "Topcoat may no longer read this tab: click the extension's button on it again" };
    }
    if (!result) return { error: "the page could not be read" };
    // the page counts only while its tab is allowed: the reading takes a moment
    const now = (await settled())[String(tab.id)];
    if (result.topcoat || now !== origin || webOrigin(result.url) !== origin) return { withheld: true };
    return { page: { ...result, tab: tab.id } };
  }

  /** One request of the host; anything but tabs and page is refused. */
  async function answer(msg) {
    const id = msg && msg.id;
    try {
      if (msg && msg.op === "tabs") return { id, tabs: await tabs() };
      if (msg && msg.op === "page" && Number.isInteger(msg.tab)) return { id, ...(await page(msg.tab)) };
      return { id, error: "unknown request" };
    } catch (e) {
      return { id, error: String((e && e.message) || e).slice(0, ERROR_MAX) };
    }
  }

  function connect() {
    if (port) return;
    port = api.runtime.connectNative(HOST);
    const mine = port;
    mine.onMessage.addListener(async (msg) => {
      const reply = await answer(msg);
      try {
        if (port === mine) mine.postMessage(reply);
      } catch {
        // the host went away meanwhile
      }
    });
    mine.onDisconnect.addListener(() => {
      if (port !== mine) return;
      port = null;
      // the helper may not run yet (logon): try again while a tab is allowed
      api.alarms.create("reconnect", { delayInMinutes: retryMinutes });
    });
  }

  function disconnect() {
    if (!port) return;
    const old = port;
    port = null;
    try {
      old.disconnect();
    } catch {
      // already gone
    }
  }

  async function connectIfAllowed() {
    await change((allowed) => {
      if (Object.keys(allowed).length > 0) connect();
      return false;
    });
  }

  function start() {
    api.action.onClicked.addListener(toggle);
    api.tabs.onRemoved.addListener(forget);
    api.tabs.onUpdated.addListener(onUpdated);
    api.alarms.onAlarm.addListener((a) => {
      if (a.name === "reconnect") connectIfAllowed();
    });
    connectIfAllowed();
  }

  return { start, toggle, forget, onUpdated, tabs, page, answer, connected: () => port !== null };
}
