import assert from "node:assert/strict";
import { test } from "node:test";
import { makeH, mount } from "../js/h.js";
import { byTag, createFakeDocument } from "./fakedom.js";

test("markup in strings is text, never elements", () => {
  const doc = createFakeDocument([]);
  const { h } = makeH(doc);
  const evil = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
  const node = h("p", { title: evil }, evil, [evil, null, false], 7);
  assert.equal(byTag(node, "img").length, 0);
  assert.equal(byTag(node, "script").length, 0);
  assert.equal(node.textContent, evil + evil + "7");
  assert.equal(node.getAttribute("title"), evil); // stays an attribute value
});

test("attributes, events and svg namespace", () => {
  const doc = createFakeDocument([]);
  const { h, s } = makeH(doc);
  let clicked = 0;
  const button = h("button", { disabled: true, hidden: false, onClick: () => clicked++ }, "go");
  assert.equal(button.getAttribute("disabled"), "");
  assert.equal(button.getAttribute("hidden"), null);
  button.dispatch("click");
  assert.equal(clicked, 1);
  const svg = s("svg", { viewBox: "0 0 1 1" }, s("path", { d: "M0 0" }));
  assert.equal(svg.ns, "http://www.w3.org/2000/svg");
  assert.equal(svg.children[0].ns, "http://www.w3.org/2000/svg");
});

test("mount replaces children and drops null", () => {
  const doc = createFakeDocument(["root"]);
  const { h } = makeH(doc);
  const root = doc.getElementById("root");
  mount(root, h("p", null, "a"), null, [h("p", null, "b")]);
  assert.equal(root.children.length, 2);
  mount(root, h("p", null, "c"));
  assert.equal(root.textContent, "c");
});
