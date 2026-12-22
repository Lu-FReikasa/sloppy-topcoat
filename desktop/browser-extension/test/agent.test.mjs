// agent.js with a fake `chrome` API (#322): which tabs are allowed, when the native host is
// connected, and what the host's requests get.
import assert from "node:assert/strict";
import { test } from "node:test";
import { createAgent, HOST, webOrigin } from "../agent.js";

function event() {
  const listeners = [];
  return { addListener: (f) => listeners.push(f), fire: (...a) => Promise.all(listeners.map((f) => f(...a))) };
}

/** A fake browser: tabs by id, session storage, a native port, a page result per tab. */
function fakeChrome(tabs, pages = {}) {
  const store = {};
  const api = {
    connects: [],
    alarmsMade: [],
    badges: {},
    storage: {
      session: {
        get: async (k) => ({ [k]: store[k] }),
        set: async (o) => Object.assign(store, JSON.parse(JSON.stringify(o))),
      },
    },
    action: {
      onClicked: event(),
      setBadgeText: async ({ tabId, text }) => (api.badges[tabId] = text),
      setTitle: async () => {},
    },
    i18n: { getMessage: (k) => k },
    tabs: {
      onRemoved: event(),
      onUpdated: event(),
      get: async (id) => {
        if (!tabs[id]) throw new Error("no tab");
        return { id, ...tabs[id] };
      },
    },
    scripting: {
      executeScript: async ({ target, files, func }) => {
        if (pages[target.tabId] instanceof Error) throw pages[target.tabId];
        if (files) return [];
        assert.equal(typeof func, "function");
        return [{ result: pages[target.tabId] }];
      },
    },
    alarms: { create: (name, o) => api.alarmsMade.push([name, o]), onAlarm: event() },
    runtime: {
      connectNative: (name) => {
        const port = {
          name,
          sent: [],
          disconnected: false,
          onMessage: event(),
          onDisconnect: event(),
          postMessage: (m) => port.sent.push(m),
          disconnect: () => (port.disconnected = true),
        };
        api.connects.push(port);
        return port;
      },
    },
  };
  return api;
}

const A = { url: "https://example.org/a", title: "A" };

test("only http and https pages have an origin", () => {
  assert.equal(webOrigin("https://example.org/a?b"), "https://example.org");
  for (const u of ["chrome://settings", "file:///C:/x", "edge://flags", "not a url", "chrome-extension://abc/x"]) {
    assert.equal(webOrigin(u), null, u);
  }
});

test("a click allows the tab and connects the host; a second click ends both", async () => {
  const api = fakeChrome({ 7: A });
  const agent = createAgent(api);
  agent.start();
  assert.equal(api.connects.length, 0, "nothing allowed, no connection");
  assert.equal(await agent.toggle({ id: 7, ...A }), true);
  assert.equal(api.badges[7], "ON");
  assert.equal(api.connects.length, 1);
  assert.equal(api.connects[0].name, HOST);
  assert.deepEqual(await agent.tabs(), [{ tab: 7, url: A.url, title: "A" }]);
  assert.equal(await agent.toggle({ id: 7, ...A }), false);
  assert.equal(api.badges[7], "");
  assert.equal(api.connects[0].disconnected, true);
  assert.deepEqual(await agent.tabs(), []);
});

test("a private tab or a browser page cannot be allowed", async () => {
  const api = fakeChrome({});
  const agent = createAgent(api);
  assert.equal(await agent.toggle({ id: 1, url: "https://example.org/", incognito: true }), false);
  assert.equal(await agent.toggle({ id: 2, url: "chrome://settings/" }), false);
  assert.equal(api.connects.length, 0);
});

test("going to another site ends the allowance, the same site keeps it", async () => {
  const tabs = { 7: { ...A } };
  const api = fakeChrome(tabs);
  const agent = createAgent(api);
  await agent.toggle({ id: 7, ...A });
  tabs[7].url = "https://example.org/b";
  await agent.onUpdated(7, { url: tabs[7].url });
  assert.equal((await agent.tabs()).length, 1);
  tabs[7].url = "https://other.example.net/";
  await agent.onUpdated(7, { url: tabs[7].url });
  assert.deepEqual(await agent.tabs(), []);
  assert.equal(api.badges[7], "");
});

test("the host gets the page of an allowed tab and nothing of the others", async () => {
  const pages = {
    7: { url: A.url, title: "A", text: "# A", links: [], fields_skipped: 1, truncated: false },
    8: { url: "https://hub.example.lan/", title: "", text: "", links: [], topcoat: true },
  };
  const tabs = { 7: { ...A }, 8: { url: "https://hub.example.lan/", title: "Topcoat" }, 9: { ...A } };
  const api = fakeChrome(tabs, pages);
  const agent = createAgent(api);
  agent.start();
  await agent.toggle({ id: 7, ...tabs[7] });
  await agent.toggle({ id: 8, ...tabs[8] });
  const port = api.connects[0];
  await port.onMessage.fire({ id: 1, op: "page", tab: 7 });
  await port.onMessage.fire({ id: 2, op: "page", tab: 8 });
  await port.onMessage.fire({ id: 3, op: "page", tab: 9 });
  await port.onMessage.fire({ id: 4, op: "click", tab: 7 });
  await port.onMessage.fire({ id: 5, op: "tabs" });
  assert.deepEqual(port.sent[0], { id: 1, page: { ...pages[7], tab: 7 } });
  assert.deepEqual(port.sent[1], { id: 2, withheld: true }, "Topcoat's own page");
  assert.deepEqual(port.sent[2], { id: 3, withheld: true }, "a tab nobody allowed");
  assert.deepEqual(port.sent[3], { id: 4, error: "unknown request" });
  assert.equal(port.sent[4].tabs.length, 2);
});

test("a tab that turned private or lost the permission is forgotten", async () => {
  const tabs = { 7: { ...A } };
  const pages = { 7: new Error("Cannot access contents of the page") };
  const api = fakeChrome(tabs, pages);
  const agent = createAgent(api);
  await agent.toggle({ id: 7, ...A });
  const r = await agent.page(7);
  assert.match(r.error, /click the extension's button/);
  assert.deepEqual(await agent.tabs(), []);
  await agent.toggle({ id: 7, ...A });
  tabs[7].incognito = true;
  assert.deepEqual(await agent.page(7), { withheld: true });
});

test("a click while the host lists the tabs counts", async () => {
  const tabs = { 7: { ...A }, 8: { ...A } };
  const api = fakeChrome(tabs);
  const agent = createAgent(api);
  await agent.toggle({ id: 7, ...A });
  await agent.toggle({ id: 8, ...A });
  const get = api.tabs.get;
  let clicked = false;
  api.tabs.get = async (id) => {
    if (!clicked) {
      clicked = true;
      assert.equal(await agent.toggle({ id: 7, ...A }), false);
    }
    return get(id);
  };
  assert.deepEqual((await agent.tabs()).map((t) => t.tab), [8]);
  assert.deepEqual((await agent.tabs()).map((t) => t.tab), [8]);
  assert.equal(api.badges[7], "");
});

test("a click while the page is read counts", async () => {
  const pages = { 7: { url: A.url, title: "A", text: "# A", links: [] } };
  const api = fakeChrome({ 7: { ...A } }, pages);
  const agent = createAgent(api);
  await agent.toggle({ id: 7, ...A });
  const run = api.scripting.executeScript;
  api.scripting.executeScript = async (o) => {
    if (o.files) await agent.toggle({ id: 7, ...A });
    return run(o);
  };
  assert.deepEqual(await agent.page(7), { withheld: true });
  assert.deepEqual(await agent.tabs(), []);
  assert.equal(agent.connected(), false);
});

test("clicks on two tabs at once both count", async () => {
  const api = fakeChrome({ 7: { ...A }, 8: { ...A } });
  const agent = createAgent(api);
  await Promise.all([agent.toggle({ id: 7, ...A }), agent.toggle({ id: 8, ...A })]);
  assert.equal((await agent.tabs()).length, 2);
  await Promise.all([agent.toggle({ id: 7, ...A }), agent.forget(8)]);
  assert.deepEqual(await agent.tabs(), []);
  assert.equal(agent.connected(), false);
});

test("a click that is still being stored counts for a page and a list", async () => {
  const api = fakeChrome({ 7: { ...A } }, { 7: { url: A.url, title: "A", text: "# A", links: [] } });
  const agent = createAgent(api);
  const set = api.storage.session.set;
  for (const ask of [() => agent.page(7), () => agent.tabs()]) {
    api.storage.session.set = set;
    await agent.toggle({ id: 7, ...A });
    let store;
    api.storage.session.set = (o) => new Promise((done) => (store = () => done(set(o))));
    const click = agent.toggle({ id: 7, ...A });
    const answer = ask();
    await new Promise((r) => setTimeout(r, 5));
    store();
    assert.equal(await click, false);
    assert.deepEqual(await answer, ask.toString().includes("page") ? { withheld: true } : []);
  }
});

test("another site ends the allowance when the event has no url", async () => {
  // what the browser sends once activeTab has ended: a status only, and a tab without its url
  const tabs = { 7: { ...A } };
  const api = fakeChrome(tabs);
  const agent = createAgent(api);
  await agent.toggle({ id: 7, ...A });
  tabs[7] = {};
  await agent.onUpdated(7, { status: "loading" });
  assert.equal(agent.connected(), false);
  assert.equal(api.badges[7], "");
  tabs[7] = { ...A };
  assert.deepEqual(await agent.tabs(), []);
});

test("a new page on the same site keeps the allowance and shows the badge", async () => {
  const tabs = { 7: { ...A }, 8: { ...A } };
  const api = fakeChrome(tabs);
  const agent = createAgent(api);
  await agent.toggle({ id: 7, ...A });
  api.badges[7] = ""; // the browser clears it with the page
  tabs[7].url = "https://example.org/b";
  await agent.onUpdated(7, { status: "loading", url: tabs[7].url });
  assert.equal(api.badges[7], "ON");
  await agent.onUpdated(8, { status: "loading", url: A.url });
  assert.equal(api.badges[8], undefined, "a tab nobody allowed");
  // a click while the tab is looked up decides the badge
  const get = api.tabs.get;
  api.tabs.get = async (id) => {
    api.tabs.get = get;
    await agent.toggle({ id: 7, ...tabs[7] });
    return get(id);
  };
  await agent.onUpdated(7, { status: "loading", url: tabs[7].url });
  assert.equal(api.badges[7], "");
  assert.deepEqual(await agent.tabs(), []);
});

test("a click is for the site the tab shows", async () => {
  const B = { url: "https://other.example.net/", title: "B" };
  const tabs = { 7: { ...A } };
  const api = fakeChrome(tabs);
  const agent = createAgent(api);
  await agent.toggle({ id: 7, ...A });
  tabs[7] = { ...B };
  assert.equal(await agent.toggle({ id: 7, ...B }), true);
  assert.deepEqual(await agent.tabs(), [{ tab: 7, url: B.url, title: "B" }]);
  assert.equal(await agent.toggle({ id: 7, url: "chrome://settings/" }), false);
  assert.equal(agent.connected(), false);
});

test("a restarted service worker keeps the list and connects only while a tab is allowed", async () => {
  const api = fakeChrome({ 7: { ...A } });
  await createAgent(api).toggle({ id: 7, ...A });
  const second = createAgent(api);
  second.start();
  assert.equal((await second.tabs()).length, 1);
  assert.equal(second.connected(), true);
  const third = createAgent(api);
  third.start();
  assert.equal(await third.toggle({ id: 7, ...A }), false);
  assert.equal(third.connected(), false);
});

test("a change after a failed one still counts", async () => {
  const api = fakeChrome({ 7: { ...A } });
  const agent = createAgent(api);
  const set = api.storage.session.set;
  api.storage.session.set = async () => {
    throw new Error("storage");
  };
  await assert.rejects(agent.toggle({ id: 7, ...A }));
  api.storage.session.set = set;
  assert.equal(await agent.toggle({ id: 7, ...A }), true);
});

test("a lost host is tried again later while a tab is allowed", async () => {
  const api = fakeChrome({ 7: A });
  const agent = createAgent(api);
  agent.start();
  await agent.toggle({ id: 7, ...A });
  await api.connects[0].onDisconnect.fire();
  assert.equal(agent.connected(), false);
  assert.deepEqual(api.alarmsMade[0][0], "reconnect");
  await api.alarms.onAlarm.fire({ name: "reconnect" });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(api.connects.length, 2);
});
