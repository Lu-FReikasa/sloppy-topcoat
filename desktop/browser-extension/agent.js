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
  async function save(allowed) {
    await api.storage.session.set({ [KEY]: allowed });
    if (Object.keys(allowed).length === 0) disconnect();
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
    const allowed = await load();
    const key = String(tab.id);
    if (allowed[key]) {
      delete allowed[key];
      await save(allowed);
      await badge(tab.id, "off");
      return false;
    }
    const origin = webOrigin(tab.url);
    if (!origin) {
      await badge(tab.id, "refused");
      return false;
    }
    allowed[key] = origin;
    await save(allowed);
    await badge(tab.id, "on");
    connect();
    return true;
  }

  async function forget(tabId) {
    const allowed = await load();
    if (allowed[String(tabId)]) {
      delete allowed[String(tabId)];
      await save(allowed);
    }
  }

  /** A tab that goes to another site loses its allowance. */
  async function onUpdated(tabId, change) {
    if (!change || change.url === undefined) return;
    const allowed = await load();
    const origin = allowed[String(tabId)];
    if (origin && webOrigin(change.url) !== origin) {
      delete allowed[String(tabId)];
      await save(allowed);
      await badge(tabId, "off");
    }
  }

  /** The allowed tab, still on its origin and not private; null otherwise (and forgotten). */
  async function allowedTab(tabId, allowed) {
    const origin = allowed[String(tabId)];
    if (!origin) return null;
    let tab;
    try {
      tab = await api.tabs.get(Number(tabId));
    } catch {
      tab = null;
    }
    if (!tab || tab.incognito || webOrigin(tab.url) !== origin) {
      delete allowed[String(tabId)];
      return null;
    }
    return tab;
  }

  async function tabs() {
    const allowed = await load();
    const out = [];
    for (const id of Object.keys(allowed)) {
      const tab = await allowedTab(id, allowed);
      if (tab) out.push({ tab: tab.id, url: tab.url, title: tab.title || "" });
    }
    await save(allowed);
    return out;
  }

  async function page(tabId) {
    const allowed = await load();
    const tab = await allowedTab(tabId, allowed);
    if (!tab) {
      await save(allowed);
      return { withheld: true };
    }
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
      delete allowed[String(tab.id)];
      await save(allowed);
      await badge(tab.id, "off");
      return { error: "Topcoat may no longer read this tab: click the extension's button on it again" };
    }
    if (!result) return { error: "the page could not be read" };
    if (result.topcoat || webOrigin(result.url) !== allowed[String(tab.id)]) return { withheld: true };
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
    if (Object.keys(await load()).length > 0) connect();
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
