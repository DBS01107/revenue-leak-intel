// Number and label formatting. Currency is not labelled in v0.x (the data does not say).
export function formatNumber(x, digits = 0) {
  if (!Number.isFinite(x)) return "–";
  const fixed = Math.abs(x).toFixed(digits);
  const [whole, frac] = fixed.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const sign = x < 0 && Number(fixed) !== 0 ? "-" : "";
  return sign + grouped + (frac ? "." + frac : "");
}

export function formatCompact(x) {
  if (!Number.isFinite(x)) return "–";
  const abs = Math.abs(x);
  if (abs >= 1e6) return (x / 1e6).toFixed(2) + "M";
  if (abs >= 1e4) return (x / 1e3).toFixed(1) + "k";
  return formatNumber(x, abs >= 100 ? 0 : 1);
}

export function formatRange(est, fmt = formatCompact) {
  return fmt(est.lower) + "–" + fmt(est.upper);
}

export function formatPercent(fraction, digits = 1) {
  return Number.isFinite(fraction) ? (fraction * 100).toFixed(digits) + "%" : "–";
}

export const CONFIDENCE_LABELS = { high: "High", medium: "Medium", low: "Low" };

export const REASON_TEXT = {
  slow_mover: "Slow-moving item: few sales to learn from",
  few_flagged_days: "Only a few stockout days",
  wide_interval: "Wide estimated range",
};

export function reasonText(code) {
  return REASON_TEXT[code] ?? code;
}

export const SORT_LABELS = {
  lost_revenue: "Best estimate",
  lost_revenue_lower: "Most certain first (lower bound)",
  lost_units: "Lost units",
  flagged_days: "Stockout days",
};
