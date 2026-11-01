// Pure chart geometry (no DOM): scales, ticks and SVG path strings. Easy to unit test.
export function linearScale(d0, d1, r0, r1) {
  const span = d1 - d0 || 1;
  return (v) => r0 + ((v - d0) / span) * (r1 - r0);
}

export function niceTicks(min, max, count = 5) {
  if (!(max > min)) return [min];
  const rough = (max - min) / Math.max(count - 1, 1);
  const pow = 10 ** Math.floor(Math.log10(rough));
  const frac = rough / pow;
  const step = (frac < 1.5 ? 1 : frac < 3 ? 2 : frac < 7 ? 5 : 10) * pow;
  const ticks = [];
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-9; v += step) {
    ticks.push(Number(v.toPrecision(12)));
  }
  return ticks;
}

const fix = (n) => Number(n.toFixed(2));

export function pathLine(xs, ys) {
  return xs.map((x, i) => (i === 0 ? "M" : "L") + fix(x) + " " + fix(ys[i])).join(" ");
}

export function pathBand(xs, upper, lower) {
  if (xs.length === 0) return "";
  const top = xs.map((x, i) => (i === 0 ? "M" : "L") + fix(x) + " " + fix(upper[i]));
  const bottom = xs.map((x, i) => "L" + fix(x) + " " + fix(lower[i])).reverse();
  return [...top, ...bottom, "Z"].join(" ");
}

export function evenIndices(n, count) {
  if (n <= 0) return [];
  if (n <= count) return Array.from({ length: n }, (_, i) => i);
  return Array.from({ length: count }, (_, i) => Math.round((i * (n - 1)) / (count - 1)));
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// Indices where the calendar month changes in a list of ISO dates (YYYY-MM-DD).
export function monthTicks(dates) {
  const out = [];
  let last = "";
  dates.forEach((d, i) => {
    const key = d.slice(0, 7);
    if (key !== last) out.push({ index: i, label: MONTHS[Number(d.slice(5, 7)) - 1] });
    last = key;
  });
  return out;
}

/**
 * Geometry for a line chart with an optional uncertainty band.
 * spec: { n, lines: {name: number[]}, band: {lo: number[], hi: number[]} | null,
 *         width, height, margin: {top,right,bottom,left} }
 * x positions are evenly spaced by index.
 */
export function lineChartGeometry(spec) {
  const { n, lines, band, width, height, margin } = spec;
  const plot = {
    left: margin.left,
    right: width - margin.right,
    top: margin.top,
    bottom: height - margin.bottom,
  };
  const all = Object.values(lines).flat();
  if (band) all.push(...band.lo, ...band.hi);
  const yMax = Math.max(0, ...all.filter(Number.isFinite));
  const ticks = niceTicks(0, yMax * 1.05 || 1, 5);
  const top = ticks[ticks.length - 1] || 1;
  const x = linearScale(0, Math.max(n - 1, 1), plot.left, plot.right);
  const y = linearScale(0, top, plot.bottom, plot.top);
  const xs = Array.from({ length: n }, (_, i) => x(i));
  const paths = {};
  for (const [name, values] of Object.entries(lines)) {
    paths[name] = pathLine(xs, values.map(y));
  }
  return {
    plot,
    x,
    y,
    xs,
    yTicks: ticks.map((value) => ({ value, y: y(value) })),
    paths,
    bandPath: band ? pathBand(xs, band.hi.map(y), band.lo.map(y)) : "",
  };
}
