// Views: functions that turn API responses into DOM nodes. All text goes through h()/s(),
// which only create text nodes, so nothing from the API is ever parsed as HTML.
import { evenIndices, lineChartGeometry, monthTicks } from "./charts.js";
import {
  CONFIDENCE_LABELS,
  SORT_LABELS,
  formatCompact,
  formatNumber,
  formatPercent,
  formatRange,
  reasonText,
} from "./format.js";

const CHART = { width: 720, height: 260, margin: { top: 12, right: 14, bottom: 28, left: 56 } };

export function createViews({ h, s }) {
  const badge = (level) =>
    h("span", { class: "badge badge-" + level }, CONFIDENCE_LABELS[level] ?? level);

  const estimateBlock = (est, { digits = 0 } = {}) =>
    h(
      "div",
      { class: "estimate" },
      h("span", { class: "value" }, formatNumber(est.value, digits)),
      h("span", { class: "range" }, "estimated range " + formatRange(est)),
    );

  const kpi = (title, ...body) =>
    h("section", { class: "kpi" }, h("h3", null, title), ...body);

  const notes = (caveats) =>
    caveats && caveats.length
      ? h("aside", { class: "notes", "aria-label": "Notes" }, h("ul", null, caveats.map((c) => h("li", null, c))))
      : null;

  function marginKpi(est) {
    return est
      ? kpi("Lost margin", estimateBlock(est))
      : kpi("Lost margin", h("p", { class: "muted" }, "Not available: the dataset has no unit cost (tier 3)."));
  }

  function axisLabels({ geometry, labels, ticks }) {
    const { plot, yTicks } = geometry;
    const out = [];
    for (const t of yTicks) {
      out.push(s("line", { class: "grid", x1: plot.left, x2: plot.right, y1: t.y, y2: t.y }));
      out.push(s("text", { class: "tick", x: plot.left - 6, y: t.y + 4, "text-anchor": "end" }, formatCompact(t.value)));
    }
    for (const { index, label } of ticks) {
      out.push(s("text", { class: "tick", x: geometry.xs[index], y: plot.bottom + 18, "text-anchor": "middle" }, label));
    }
    return out;
  }

  function chartFrame(title, caption, svgChildren, ariaLabel) {
    return h(
      "figure",
      { class: "chart" },
      h("figcaption", null, title),
      s(
        "svg",
        { viewBox: `0 0 ${CHART.width} ${CHART.height}`, role: "img", "aria-label": ariaLabel, class: "chart-svg" },
        ...svgChildren,
      ),
      caption ? h("p", { class: "muted small" }, caption) : null,
    );
  }

  function lostRevenueChart(points, granularity) {
    const labels = points.map((p) => p.period_start);
    const geometry = lineChartGeometry({
      n: points.length,
      lines: { value: points.map((p) => p.lost_revenue.value) },
      band: { lo: points.map((p) => p.lost_revenue.lower), hi: points.map((p) => p.lost_revenue.upper) },
      ...CHART,
    });
    const ticks = evenIndices(points.length, 6).map((i) => ({ index: i, label: labels[i] }));
    const total = points.reduce((a, p) => a + p.lost_revenue.value, 0);
    return chartFrame(
      `Estimated lost revenue per ${granularity}`,
      "Line: best estimate. Shaded area: estimated range (provisional, not a guarantee).",
      [
        s("path", { class: "band", d: geometry.bandPath }),
        ...axisLabels({ geometry, labels, ticks }),
        s("path", { class: "line", d: geometry.paths.value }),
      ],
      `Line chart of estimated lost revenue per ${granularity}, ${points.length} points, total about ${formatNumber(total)}.`,
    );
  }

  function mechanismCard(m) {
    return h(
      "section",
      { class: "kpi mechanism" },
      h("h3", null, m.name),
      estimateBlock(m.lost_revenue),
      h("p", { class: "muted small" }, `estimated lost revenue · ${m.series_with_stockouts} store-SKUs affected`),
      m.suggested_actions.length
        ? h("ul", { class: "actions" }, m.suggested_actions.map((a) => h("li", null, a)))
        : null,
    );
  }

  // Causes Atlas did not measure: grouped by reason so one sentence is not repeated per cause.
  // Never a number, a zero or a bar.
  function notAssessedPanel(items) {
    const groups = new Map();
    for (const m of items) groups.set(m.reason, [...(groups.get(m.reason) ?? []), m.name]);
    return h(
      "section",
      { class: "panel not-assessed", "aria-label": "Causes not assessed" },
      h("h3", null, "Not assessed"),
      h("p", { class: "muted small" }, "These causes were not measured. That is not the same as zero."),
      [...groups].map(([reason, names]) =>
        h("p", { class: "na-group" }, h("strong", null, names.join(", ")), h("br"), h("span", { class: "muted small" }, reason)),
      ),
    );
  }

  // Plain-language summary written from the API's own facts; every sentence shows what it cites.
  const factText = (f) => {
    if (f.kind === "share") return formatPercent(f.value);
    if (["money", "units", "count"].includes(f.kind)) return formatNumber(f.value);
    if (f.kind === "flag") return f.value ? "yes" : "no";
    return String(f.value);
  };

  function explanationCard(expl) {
    const writer =
      expl.source === "template"
        ? "Written by Atlas from the figures below, not by a language model."
        : "Written with a language model; every sentence was checked against the figures below.";
    return h(
      "section",
      { class: "panel explanation", "aria-label": "Plain-language summary" },
      h("h3", null, "In plain language"),
      expl.sentences.map((sentence) =>
        h("p", { class: "ex-sentence" }, sentence.text, " ", h("span", { class: "cite muted small" }, `[${sentence.cites.join(", ")}]`)),
      ),
      h("p", { class: "muted small" }, writer + " Bracketed ids point to the facts."),
      h(
        "details",
        null,
        h("summary", null, "Facts behind this summary"),
        h(
          "table",
          { class: "facts" },
          h(
            "tbody",
            null,
            expl.facts.map((f) =>
              h("tr", null, h("th", { scope: "row" }, f.id), h("td", null, f.note + (f.estimate ? " (estimate)" : "")), h("td", { class: "num" }, factText(f))),
            ),
          ),
        ),
      ),
    );
  }

  // Revenue leakage by cause.
  function mechanisms(leakage, shownCaveats) {
    const measured = leakage.mechanisms.filter((m) => m.status === "quantified");
    const unmeasured = leakage.mechanisms.filter((m) => m.status !== "quantified");
    const extra = leakage.caveats.filter((c) => !shownCaveats.includes(c));
    return h(
      "section",
      { class: "mechanisms", "aria-label": "Revenue leakage by cause" },
      h("h2", null, "Where revenue is lost"),
      measured.length ? h("div", { class: "kpis" }, measured.map(mechanismCard)) : null,
      unmeasured.length ? notAssessedPanel(unmeasured) : null,
      notes(extra),
    );
  }

  function overview({ summary, series, leakage, slot, granularity, onGranularity }) {
    const select = h(
      "select",
      { "aria-label": "Chart granularity", onChange: (e) => onGranularity(e.target.value) },
      ["week", "month"].map((g) => h("option", { value: g, selected: g === granularity }, g === "week" ? "Weekly" : "Monthly")),
    );
    return h(
      "div",
      { class: "view" },
      h("h2", null, "Overview"),
      h("p", { class: "muted" }, `${summary.period.start} to ${summary.period.end} · method ${summary.method.method_id}`),
      notes(summary.caveats),
      slot ?? null,
      leakage ? mechanisms(leakage, summary.caveats) : null,
      h("h2", null, "Stockouts in detail"),
      h(
        "div",
        { class: "kpis" },
        kpi("Lost revenue (estimate)", estimateBlock(summary.lost_revenue)),
        kpi("Lost units (estimate)", estimateBlock(summary.lost_units)),
        marginKpi(summary.lost_margin),
        kpi("Observed revenue", h("div", { class: "estimate" }, h("span", { class: "value" }, formatNumber(summary.observed_revenue)))),
        kpi(
          "Stockout days",
          h("div", { class: "estimate" }, h("span", { class: "value" }, formatNumber(summary.flagged_days))),
          h("p", { class: "muted small" }, `${summary.series_with_stockouts} of ${summary.series_count} store-SKUs had at least one`),
        ),
        kpi(
          "Low-confidence share",
          h("div", { class: "estimate" }, h("span", { class: "value" }, formatPercent(summary.low_confidence_revenue_share))),
          h("p", { class: "muted small" }, "of the estimated lost revenue comes from low-confidence items"),
        ),
      ),
      h("div", { class: "toolbar" }, h("label", null, "Show ", select)),
      lostRevenueChart(series.points, series.granularity),
    );
  }

  function opportunities({ list, query, onQuery, onOpen }) {
    const sort = h(
      "select",
      { id: "opp-sort", "aria-label": "Sort by" },
      Object.entries(SORT_LABELS).map(([value, label]) => h("option", { value, selected: value === list.sort }, label)),
    );
    const store = h("input", { id: "opp-store", type: "text", placeholder: "e.g. S004", value: query.store_id ?? "", "aria-label": "Store id" });
    const sku = h("input", { id: "opp-sku", type: "text", placeholder: "e.g. K0031", value: query.sku_id ?? "", "aria-label": "SKU id" });
    const form = h(
      "form",
      {
        class: "toolbar",
        onSubmit: (e) => {
          e.preventDefault();
          onQuery({ sort: sort.value, store_id: store.value.trim(), sku_id: sku.value.trim(), offset: 0 });
        },
      },
      h("label", null, "Sort ", sort),
      h("label", null, "Store ", store),
      h("label", null, "SKU ", sku),
      h("button", { type: "submit" }, "Apply"),
    );
    const first = list.total === 0 ? 0 : list.offset + 1;
    const last = list.offset + list.items.length;
    const rows = list.items.map((item) =>
      h(
        "tr",
        null,
        h("td", { class: "num" }, item.rank),
        h("td", null, item.store_id),
        h("td", null, item.sku_id),
        h(
          "td",
          { class: "num" },
          h("div", { class: "value" }, formatNumber(item.lost_revenue.value)),
          h("div", { class: "range" }, formatRange(item.lost_revenue)),
        ),
        h("td", { title: item.confidence_reasons.map(reasonText).join("; ") }, badge(item.confidence)),
        h("td", { class: "num" }, item.flagged_days),
        h("td", null, h("button", { type: "button", onClick: () => onOpen(item.store_id, item.sku_id) }, "Details")),
      ),
    );
    return h(
      "div",
      { class: "view" },
      h("h2", null, "Opportunities"),
      h("p", { class: "muted" }, "Store-SKUs ranked by estimated lost revenue. Ranges are provisional estimates, not guarantees."),
      notes(list.caveats),
      form,
      h(
        "div",
        { class: "table-wrap" },
        h(
          "table",
          null,
          h("caption", null, `Showing ${first}–${last} of ${list.total}`),
          h(
            "thead",
            null,
            h("tr", null, ["Rank", "Store", "SKU", "Lost revenue (range)", "Confidence", "Stockout days", ""].map((c) => h("th", { scope: "col" }, c))),
          ),
          h("tbody", null, rows.length ? rows : h("tr", null, h("td", { colspan: 7 }, "No store-SKUs match."))),
        ),
      ),
      h(
        "div",
        { class: "toolbar" },
        h("button", { type: "button", disabled: list.offset === 0, onClick: () => onQuery({ offset: Math.max(0, list.offset - list.limit) }) }, "Previous"),
        h("button", { type: "button", disabled: last >= list.total, onClick: () => onQuery({ offset: list.offset + list.limit }) }, "Next"),
      ),
    );
  }

  function dailyChart(days) {
    const dates = days.map((d) => d.date);
    const geometry = lineChartGeometry({
      n: days.length,
      lines: { sold: days.map((d) => d.units_sold), expected: days.map((d) => d.expected_demand) },
      band: null,
      ...CHART,
    });
    const colWidth = Math.max(1, (geometry.plot.right - geometry.plot.left) / Math.max(days.length - 1, 1));
    const flags = days.flatMap((d, i) =>
      d.flagged
        ? [s("rect", { class: "flag", x: geometry.xs[i] - colWidth / 2, y: geometry.plot.top, width: colWidth, height: geometry.plot.bottom - geometry.plot.top })]
        : [],
    );
    const flaggedCount = days.filter((d) => d.flagged).length;
    return chartFrame(
      "Daily units: sold vs expected demand",
      "Solid line: units sold. Dashed line: expected demand. Shaded columns: days stock ran out.",
      [...flags, ...axisLabels({ geometry, labels: dates, ticks: monthTicks(dates) }), s("path", { class: "line", d: geometry.paths.sold }), s("path", { class: "line dashed", d: geometry.paths.expected })],
      `Daily line chart of units sold and expected demand; ${flaggedCount} stockout days shaded.`,
    );
  }

  function detail({ detail: d, onBack }) {
    return h(
      "div",
      { class: "view" },
      h("button", { type: "button", class: "link", onClick: onBack }, "← Back to opportunities"),
      h("h2", null, `Store ${d.store_id} · SKU ${d.sku_id}`),
      h(
        "p",
        null,
        "Confidence: ",
        badge(d.confidence),
        d.confidence_reasons.length ? h("ul", { class: "reasons" }, d.confidence_reasons.map((r) => h("li", null, reasonText(r)))) : null,
      ),
      notes(d.caveats),
      h(
        "div",
        { class: "kpis" },
        kpi("Lost revenue (estimate)", estimateBlock(d.lost_revenue)),
        kpi("Lost units (estimate)", estimateBlock(d.lost_units)),
        marginKpi(d.lost_margin),
        kpi("Stockout days", h("div", { class: "estimate" }, h("span", { class: "value" }, formatNumber(d.flagged_days)))),
      ),
      dailyChart(d.days),
    );
  }

  const issueRows = (items, kind) =>
    items.map((i) => h("tr", null, h("td", null, kind), h("td", null, i.code), h("td", null, i.message), h("td", { class: "num" }, i.count)));

  function qualityBlock(q) {
    const rows = [...issueRows(q.errors, "Error"), ...issueRows(q.warnings, "Warning")];
    return h(
      "section",
      { class: "panel" },
      h("h3", null, "Data quality"),
      h("p", null, q.ok ? "Passes the data contract." : "Does not pass the data contract."),
      rows.length
        ? h("div", { class: "table-wrap" }, h("table", null, h("thead", null, h("tr", null, ["Level", "Code", "Message", "Count"].map((c) => h("th", { scope: "col" }, c)))), h("tbody", null, rows)))
        : h("p", { class: "muted" }, "No errors or warnings."),
    );
  }

  function uploadResultBlock(result) {
    if (!result) return null;
    return h(
      "div",
      { class: "result result-" + result.kind, role: "alert" },
      h("p", null, result.message),
      result.issues && result.issues.length
        ? h("ul", null, result.issues.map((i) => h("li", null, `${i.code}: ${i.message}`)))
        : null,
    );
  }

  function data({ datasets, selectedId, quality, uploadResult, busy, onSelect, onDelete, onUpload }) {
    const name = h("input", { id: "up-name", type: "text", required: true, "aria-label": "Dataset name" });
    const tier = h(
      "select",
      { id: "up-tier", "aria-label": "Data tier" },
      [["1", "Tier 1: sales only"], ["2", "Tier 2: + end-of-day stock"], ["3", "Tier 3: + deliveries and unit cost"]].map(([v, l]) => h("option", { value: v, selected: v === "2" }, l)),
    );
    const file = h("input", { id: "up-file", type: "file", accept: ".csv,text/csv", required: true, "aria-label": "CSV file" });
    const synthetic = h("input", { id: "up-synthetic", type: "checkbox", "aria-label": "This file is simulated data" });
    const rows = datasets.map((d) =>
      h(
        "tr",
        null,
        h("td", null, d.name, d.is_synthetic ? h("span", { class: "badge badge-sim" }, "Simulated") : null),
        h("td", { class: "num" }, d.tier),
        h("td", { class: "num" }, `${d.n_stores} × ${d.n_skus}`),
        h("td", null, `${d.start_date} → ${d.end_date}`),
        h("td", { class: "num" }, formatNumber(d.n_rows)),
        h(
          "td",
          null,
          h("button", { type: "button", disabled: d.dataset_id === selectedId, onClick: () => onSelect(d.dataset_id) }, d.dataset_id === selectedId ? "Selected" : "Select"),
          d.uploaded ? h("button", { type: "button", class: "danger", onClick: () => onDelete(d) }, "Delete") : null,
        ),
      ),
    );
    return h(
      "div",
      { class: "view" },
      h("h2", null, "Data"),
      h("section", { class: "panel" }, h("h3", null, "Datasets"), h("div", { class: "table-wrap" }, h("table", null, h("thead", null, h("tr", null, ["Name", "Tier", "Stores × SKUs", "Period", "Rows", ""].map((c) => h("th", { scope: "col" }, c)))), h("tbody", null, rows.length ? rows : h("tr", null, h("td", { colspan: 6 }, "No datasets yet. Upload a CSV below.")))))),
      quality ? qualityBlock(quality) : null,
      h(
        "section",
        { class: "panel" },
        h("h3", null, "Upload a CSV"),
        h("p", { class: "muted" }, "Columns must follow the Atlas data contract, one row per store, SKU and day. For files with other column names, use the import tool first (see docs/API_QUICKSTART.md)."),
        h(
          "form",
          {
            class: "stack",
            onSubmit: (e) => {
              e.preventDefault();
              onUpload({ name: name.value.trim(), tier: tier.value, file: file.files && file.files[0], synthetic: synthetic.checked === true });
            },
          },
          h("label", null, "Name ", name),
          h("label", null, "Tier ", tier),
          h("label", null, "File ", file),
          h("label", null, synthetic, " This file is simulated (synthetic) data"),
          h("p", { class: "muted small" }, "Leave this unticked for real retailer data. Ticking it labels every figure from the file as simulated."),
          h("button", { type: "submit", disabled: busy }, busy ? "Uploading…" : "Upload"),
        ),
        uploadResultBlock(uploadResult),
      ),
    );
  }

  return { overview, opportunities, detail, data, badge, explanationCard };
}
