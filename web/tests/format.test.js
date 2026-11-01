import assert from "node:assert/strict";
import { test } from "node:test";
import { formatCompact, formatNumber, formatPercent, formatRange, reasonText } from "../js/format.js";

test("formatNumber groups thousands and handles negatives and non-finite", () => {
  assert.equal(formatNumber(116026.98), "116,027");
  assert.equal(formatNumber(1234567), "1,234,567");
  assert.equal(formatNumber(-1234.5, 1), "-1,234.5");
  assert.equal(formatNumber(-0.2), "0");
  assert.equal(formatNumber(NaN), "–");
});

test("formatCompact picks k and M units", () => {
  assert.equal(formatCompact(96459.49), "96.5k");
  assert.equal(formatCompact(1730246), "1.73M");
  assert.equal(formatCompact(512), "512");
  assert.equal(formatCompact(7.25), "7.3");
});

test("formatRange and formatPercent", () => {
  assert.equal(formatRange({ lower: 96459.49, upper: 135594.48 }), "96.5k–135.6k");
  assert.equal(formatPercent(0.0641), "6.4%");
  assert.equal(formatPercent(undefined), "–");
});

test("reasonText falls back to the raw code", () => {
  assert.match(reasonText("slow_mover"), /Slow-moving/);
  assert.equal(reasonText("new_code"), "new_code");
});
