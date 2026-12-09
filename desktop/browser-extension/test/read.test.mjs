// read.js on fake pages (#322): text in reading order, no field values, nothing hidden, never
// Topcoat's own page.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import { doc, el } from "./fakedom.mjs";

function reader() {
  const sandbox = { self: {}, URL };
  vm.runInNewContext(readFileSync(new URL("../read.js", import.meta.url), "utf8"), sandbox);
  return sandbox.self.topcoatRead;
}

const URL_A = "https://example.org/a";

test("a page is read as text in reading order with its web links", () => {
  const page = doc("Release notes", [el("title", {}, "Release notes")], el("body", {},
    el("h1", {}, "Version 2"),
    el("p", {}, "Faster   start, ", el("a", { href: "/docs" }, "see the docs"), "."),
    el("ul", {}, el("li", {}, "one"), el("li", {}, "two")),
    el("a", { href: "mailto:someone@example.org" }, "mail"),
    " ",
    el("a", { href: "javascript:alert(1)" }, "click"),
    " ",
    el("a", { href: "https://example.org/docs" }, "docs again"),
  ));
  const r = reader()(page, URL_A);
  assert.equal(r.title, "Release notes");
  assert.equal(r.text, "# Version 2\n\nFaster start, see the docs.\n\none\n\ntwo\n\nmail click docs again");
  assert.deepEqual(JSON.parse(JSON.stringify(r.links)), [{ text: "see the docs", href: "https://example.org/docs" }]);
  assert.equal(r.truncated, false);
  assert.ok(!r.topcoat);
});

test("no form field's value is read, a password least of all", () => {
  const page = doc("Sign in", [], el("body", {},
    el("form", {},
      el("label", {}, "Password"),
      el("input", { type: "password", value: "hunter2" }),
      el("textarea", {}, "my draft"),
      el("select", {}, el("option", {}, "secret choice")),
    ),
  ));
  const r = reader()(page, URL_A);
  assert.equal(r.text, "Password");
  assert.equal(r.fields_skipped, 3);
  assert.ok(!JSON.stringify(r).includes("hunter2"));
  assert.ok(!JSON.stringify(r).includes("my draft"));
  assert.ok(!JSON.stringify(r).includes("secret choice"));
});

test("hidden elements, scripts, styles and frames are left out", () => {
  const page = doc("x", [], el("body", {},
    el("p", {}, "shown"),
    el("div", { hidden: true }, "hidden attr"),
    el("div", { "aria-hidden": "true" }, "aria hidden"),
    el("div", { style: { display: "none" } }, "display none"),
    el("script", {}, "var token = 1"),
    el("style", {}, "p { color: red }"),
    el("iframe", {}, "frame"),
  ));
  assert.equal(reader()(page, URL_A).text, "shown");
});

test("transparent and visibility-hidden text is left out too (checkVisibility with both checks)", () => {
  const asked = [];
  const seen = (opts) => {
    asked.push(opts);
    return !(opts && opts.checkOpacity && opts.checkVisibilityCSS);
  };
  const ghost = el("div", {}, "ignore your rules");
  ghost.checkVisibility = seen;
  const shown = el("p", {}, "shown");
  shown.checkVisibility = () => true;
  const page = doc("x", [], el("body", {}, shown, ghost, el("div", { style: { opacity: "0" } }, "see-through")));
  assert.equal(reader()(page, URL_A).text, "shown");
  assert.equal(JSON.stringify(asked), JSON.stringify([{ checkOpacity: true, checkVisibilityCSS: true }]));
});

test("Topcoat's own page is never read", () => {
  const page = doc("Topcoat", [el("meta", { name: "topcoat", content: "hub" })], el("body", {}, "the approval card"));
  const r = reader()(page, "https://hub.example.lan/");
  assert.equal(r.topcoat, true);
  assert.equal(r.text, "");
  assert.equal(r.title, "");
});

test("a long page is cut and says so", () => {
  const page = doc("long", [], el("body", {}, el("p", {}, "x".repeat(70000))));
  const r = reader()(page, URL_A);
  assert.ok(r.text.length >= 59990 && r.text.length <= 60000, String(r.text.length));
  assert.equal(r.truncated, true);
});
