// Tiny DOM builder. It NEVER uses innerHTML: every string child becomes a text node, so
// dataset names, SKU ids and error messages coming from the API cannot inject markup.
const SVG_NS = "http://www.w3.org/2000/svg";

function build(doc, el, attrs, children) {
  for (const [key, value] of Object.entries(attrs ?? {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on") && typeof value === "function") {
      el.addEventListener(key.slice(2).toLowerCase(), value);
    } else {
      el.setAttribute(key, value === true ? "" : String(value));
    }
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.appendChild(typeof child === "object" ? child : doc.createTextNode(String(child)));
  }
  return el;
}

export function makeH(doc) {
  return {
    h: (tag, attrs, ...children) => build(doc, doc.createElement(tag), attrs, children),
    s: (tag, attrs, ...children) => build(doc, doc.createElementNS(SVG_NS, tag), attrs, children),
  };
}

export function mount(el, ...nodes) {
  el.replaceChildren(...nodes.flat(Infinity).filter((n) => n !== null && n !== undefined));
}
