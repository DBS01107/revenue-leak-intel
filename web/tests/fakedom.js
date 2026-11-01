// Minimal fake DOM, just enough to run the Atlas UI under node (no browser needed).
export class FakeText {
  constructor(text) {
    this.isText = true;
    this.text = text;
  }
  get textContent() {
    return this.text;
  }
}

export class FakeNode {
  constructor(tag, ns = null) {
    this.tag = tag;
    this.ns = ns;
    this.attrs = {};
    this.children = [];
    this.listeners = {};
    this.value = "";
    this.files = null;
  }
  setAttribute(name, value) {
    this.attrs[name] = String(value);
    if (name === "value") this.value = String(value);
  }
  getAttribute(name) {
    return this.attrs[name] ?? null;
  }
  appendChild(child) {
    this.children.push(child);
    return child;
  }
  replaceChildren(...nodes) {
    this.children = [];
    nodes.forEach((n) => this.appendChild(n));
  }
  addEventListener(type, fn) {
    (this.listeners[type] ??= []).push(fn);
  }
  dispatch(type, event = {}) {
    for (const fn of this.listeners[type] ?? []) {
      fn({ preventDefault() {}, target: this, ...event });
    }
  }
  get textContent() {
    return this.children.map((c) => c.textContent).join("");
  }
}

export function createFakeDocument(ids) {
  const registry = Object.fromEntries(ids.map((id) => [id, new FakeNode("div")]));
  return {
    createElement: (tag) => new FakeNode(tag),
    createElementNS: (ns, tag) => new FakeNode(tag, ns),
    createTextNode: (text) => new FakeText(text),
    getElementById: (id) => registry[id] ?? null,
  };
}

export function* walk(node) {
  yield node;
  for (const child of node.children ?? []) yield* walk(child);
}

export const findAll = (root, predicate) => [...walk(root)].filter((n) => !n.isText && predicate(n));
export const byTag = (root, tag) => findAll(root, (n) => n.tag === tag);
export const buttonByText = (root, text) =>
  findAll(root, (n) => n.tag === "button" && n.textContent === text)[0];
