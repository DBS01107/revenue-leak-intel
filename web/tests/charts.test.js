import assert from "node:assert/strict";
import { test } from "node:test";
import {
  evenIndices,
  lineChartGeometry,
  linearScale,
  monthTicks,
  niceTicks,
  pathBand,
  pathLine,
} from "../js/charts.js";

test("linearScale maps and inverts ranges", () => {
  const f = linearScale(0, 10, 100, 0);
  assert.equal(f(0), 100);
  assert.equal(f(10), 0);
  assert.equal(f(5), 50);
  assert.equal(linearScale(3, 3, 0, 10)(3), 0); // zero span does not divide by zero
});

test("niceTicks are round numbers covering the range", () => {
  assert.deepEqual(niceTicks(0, 100, 5), [0, 20, 40, 60, 80, 100]);
  const t = niceTicks(0, 13500, 5);
  assert.ok(t[0] === 0 && t[t.length - 1] <= 13500 + 1);
  assert.deepEqual(niceTicks(5, 5), [5]);
});

test("path builders produce SVG path data", () => {
  assert.equal(pathLine([0, 10], [5, 7]), "M0 5 L10 7");
  assert.equal(pathBand([0, 10], [1, 2], [3, 4]), "M0 1 L10 2 L10 4 L0 3 Z");
  assert.equal(pathBand([], [], []), "");
});

test("evenIndices and monthTicks", () => {
  assert.deepEqual(evenIndices(3, 6), [0, 1, 2]);
  assert.deepEqual(evenIndices(11, 3), [0, 5, 10]);
  assert.deepEqual(evenIndices(0, 3), []);
  const ticks = monthTicks(["2025-01-30", "2025-01-31", "2025-02-01", "2025-02-02", "2025-03-01"]);
  assert.deepEqual(ticks, [
    { index: 0, label: "Jan" },
    { index: 2, label: "Feb" },
    { index: 4, label: "Mar" },
  ]);
});

test("lineChartGeometry keeps the band around the line inside the plot", () => {
  const g = lineChartGeometry({
    n: 4,
    lines: { value: [10, 20, 30, 40] },
    band: { lo: [8, 16, 25, 30], hi: [12, 24, 36, 50] },
    width: 400,
    height: 200,
    margin: { top: 10, right: 10, bottom: 20, left: 40 },
  });
  assert.equal(g.xs.length, 4);
  assert.equal(g.xs[0], 40);
  assert.equal(g.xs[3], 390);
  assert.ok(g.paths.value.startsWith("M"));
  assert.ok(g.bandPath.endsWith("Z"));
  for (const t of g.yTicks) assert.ok(t.y <= g.plot.bottom + 0.01 && t.y >= g.plot.top - 0.01);
  assert.ok(g.y(50) >= g.plot.top - 0.01); // the largest band value fits
  const empty = lineChartGeometry({ n: 0, lines: { v: [] }, band: null, width: 100, height: 50,
    margin: { top: 1, right: 1, bottom: 1, left: 1 } });
  assert.equal(empty.paths.v, "");
});
