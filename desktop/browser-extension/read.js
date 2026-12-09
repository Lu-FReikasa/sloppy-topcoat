// Reads one page for Topcoat (#322, D131). Injected into an allowed tab by agent.js, then called as
// `self.topcoatRead(document, location.href)`; a classic script, so it also runs in a test's
// sandbox with a fake document.
//
// What it gives: the visible text in reading order (headings marked with #, blocks on lines of
// their own), the page's web links, and how many form fields it left out. What it never gives: the
// value of any form field (so never a password), scripts, styles, hidden elements, frames, and
// anything of a page that carries Topcoat's own marker (<meta name="topcoat">).
(function () {
  "use strict";
  var MAX_TEXT = 60000;
  var MAX_LINKS = 60;
  var MAX_LINK_TEXT = 120;
  var MAX_LINK_URL = 1000;
  var SKIP = [
    "SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "SVG", "CANVAS", "IFRAME", "FRAME", "OBJECT",
    "EMBED", "HEAD", "VIDEO", "AUDIO", "MAP", "DIALOG",
  ];
  var FIELDS = ["INPUT", "TEXTAREA", "SELECT", "OPTION", "OPTGROUP", "DATALIST", "OUTPUT"];
  var BLOCK = [
    "ADDRESS", "ARTICLE", "ASIDE", "BLOCKQUOTE", "BR", "DD", "DIV", "DL", "DT", "FIELDSET",
    "FIGCAPTION", "FIGURE", "FOOTER", "FORM", "HEADER", "HR", "LI", "MAIN", "NAV", "OL", "P",
    "PRE", "SECTION", "TABLE", "TD", "TH", "TR", "UL", "H1", "H2", "H3", "H4", "H5", "H6",
  ];

  function attr(el, name) {
    return typeof el.getAttribute === "function" ? el.getAttribute(name) : null;
  }

  function hidden(el) {
    if (el.hidden || attr(el, "aria-hidden") === "true" || attr(el, "inert") !== null) return true;
    // text a person cannot see (transparent or visibility: hidden) is a classic place for
    // instructions aimed at the model: leave it out like display: none
    if (typeof el.checkVisibility === "function") {
      return !el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
    }
    var style = el.style || {};
    return style.display === "none" || style.visibility === "hidden" || String(style.opacity) === "0";
  }

  function children(node) {
    return node.childNodes ? Array.prototype.slice.call(node.childNodes) : [];
  }

  /** Topcoat's own pages carry <meta name="topcoat">: never read. */
  function topcoatPage(doc) {
    var stack = [doc.documentElement || doc];
    while (stack.length) {
      var n = stack.pop();
      if (n.nodeType === 1 && String(n.tagName).toUpperCase() === "META" && attr(n, "name") === "topcoat") {
        return true;
      }
      stack.push.apply(stack, children(n));
    }
    return false;
  }

  function webLink(href, base) {
    try {
      var u = new URL(href, base);
      if ((u.protocol === "https:" || u.protocol === "http:") && u.href.length <= MAX_LINK_URL) return u.href;
    } catch (e) {
      // not an address
    }
    return null;
  }

  function squash(s) {
    return String(s || "").replace(/[\u0000-\u0008\u000b-\u001f\u007f]/g, "").replace(/\s+/g, " ");
  }

  function read(doc, url) {
    var title = squash(doc.title).trim();
    if (topcoatPage(doc)) return { url: url, title: "", text: "", links: [], topcoat: true };
    var parts = [];
    var length = 0;
    var truncated = false;
    var links = [];
    var seen = {};
    var fields = 0;

    function put(s) {
      if (truncated || !s) return;
      if (length + s.length > MAX_TEXT) {
        s = s.slice(0, MAX_TEXT - length);
        truncated = true;
      }
      parts.push(s);
      length += s.length;
    }

    function walk(node) {
      if (truncated) return;
      if (node.nodeType === 3) {
        put(squash(node.nodeValue));
        return;
      }
      if (node.nodeType !== 1 && node.nodeType !== 11) return;
      var tag = node.nodeType === 1 ? String(node.tagName).toUpperCase() : "";
      if (FIELDS.indexOf(tag) >= 0) {
        fields += 1; // no value is ever read, so neither is a password
        return;
      }
      if (SKIP.indexOf(tag) >= 0 || (node.nodeType === 1 && hidden(node))) return;
      var block = BLOCK.indexOf(tag) >= 0;
      if (block) put("\n");
      var level = /^H([1-6])$/.exec(tag);
      if (level) put("#".repeat(Number(level[1])) + " ");
      if (tag === "A") {
        var href = webLink(node.href || attr(node, "href"), url);
        if (href && !seen[href]) {
          seen[href] = true;
          if (links.length < MAX_LINKS) {
            links.push({ text: squash(node.textContent).trim().slice(0, MAX_LINK_TEXT), href: href });
          } else {
            truncated = true;
          }
        }
      }
      children(node).forEach(walk);
      if (node.shadowRoot) children(node.shadowRoot).forEach(walk);
      if (block) put("\n");
    }

    walk(doc.body || doc.documentElement || doc);
    var text = parts
      .join("")
      .split("\n")
      .map(function (line) {
        return line.trim();
      })
      .join("\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
    return { url: url, title: title, text: text, links: links, fields_skipped: fields, truncated: truncated };
  }

  self.topcoatRead = read;
})();
