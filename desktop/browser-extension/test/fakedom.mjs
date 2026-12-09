// A tiny stand-in for the DOM: enough of Node and Element for read.js (fake pages, #322).
export function text(s) {
  return { nodeType: 3, nodeValue: s, get textContent() { return s; } };
}

export function el(tag, attrs = {}, ...kids) {
  const node = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    childNodes: kids.map((k) => (typeof k === "string" ? text(k) : k)),
    hidden: attrs.hidden === true,
    style: attrs.style || {},
    value: attrs.value,
    getAttribute: (n) => (n in attrs && typeof attrs[n] === "string" ? attrs[n] : null),
    get textContent() {
      return this.childNodes.map((c) => c.textContent).join("");
    },
  };
  return node;
}

export function doc(title, head, body) {
  const html = el("html", {}, el("head", {}, ...head), body);
  return { title, documentElement: html, body };
}
