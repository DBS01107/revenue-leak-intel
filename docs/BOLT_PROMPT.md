# Atlas front end: prompts for Bolt

How to use this file (for the team, not for Bolt):

1. Open a new Bolt project. Paste **Part A** (the master brief) as the first message. It tells Bolt to build **Phase 1 only**.
2. When Phase 1 looks right, paste the phase prompts from **Part B** one at a time (Phase 2, 3, 4, 5).
3. Follow **Part C** to bring the result into this repo (`frontend/`).

Everything between the lines `BEGIN BRIEF` and `END BRIEF` is the text to paste. The brief is long on purpose: the honesty rules in it are part of the product and are easy to lose if Bolt is left to improvise.

Status: initial version, written against API 0.5.0 (`api/openapi.yaml`). Not yet tried in Bolt.

---

## Part A: master brief (paste first)

BEGIN BRIEF

# Build the front end for "Atlas", a revenue leakage intelligence web app

You are building a production-quality single-page web app (React 18 + TypeScript + Vite + Tailwind CSS) for **Atlas**. Atlas is decision-support software for retailers: it estimates **where revenue fell short of expectation, why, and what to check**. A person decides; the app never takes actions. The backend already exists (a read-mostly JSON API, described below). **Do not build or mock a backend and do not invent endpoints or fields.** Build only the front end against the contract in this message.

Build in phases. **In this message, build Phase 1 only** (foundation + the Overview page, listed at the end). I will send the next phases later. Keep the code organised so later phases slot in without rewrites.

## 1. What the product is, in one paragraph

Atlas takes a retailer's daily sales data per store and per SKU ("store-SKU") and estimates how much revenue was lost to **stockouts** (demand that could not be served because the shelf was empty). It reports every figure as an **estimate with a range**. Other causes of revenue shortfall (promotions and pricing, assortment changes, supply failures, general demand shift) are **not measured yet**, and the app must say so plainly instead of showing zero. Today's demo data is **simulated**, and every screen must say so when the API says so.

Audience: retail executives, regional managers, store managers, analysts, and a university project panel. Tone: calm, precise, consulting-grade. No hype, no marketing language, no emojis.

## 2. Non-negotiable honesty rules (these override any design preference)

These rules protect users from over-trusting the numbers. Implement them in code (shared components and one `copy.ts` file for all user-facing wording), not just in styling.

1. **Never show a bare estimate.** Every money or unit estimate is shown with its range, e.g. `116,027` with `Estimated range 96,459 – 135,594`. In tables use `7,903 (6,026 – 9,780)`. Use the word "estimated" (or "est.") next to every estimate.
2. **Ranges are provisional.** The API field `interval_basis` is `normal_provisional`. Say "estimated range" and show `interval_level` as a percentage, e.g. "90% estimated range (provisional)". Never say "guaranteed", "confidence interval", or "95% sure".
3. **Simulated data banner.** When `is_synthetic` is true, show a persistent amber banner on every page of that dataset: "Simulated data: these figures are for demonstration and are not real-world revenue impact." The banner cannot be dismissed.
4. **Not measured is not zero.** Mechanisms with `status: "not_assessed"` are shown with a distinct "Not measured" style (dashed border, muted, no number, no bar, no percentage, no zero, no progress indicator). Show `reason` and what it `requires`. Never sum them, rank them, or draw them on a chart.
5. **Null margin means hide margin.** `lost_margin` can be `null` (no unit cost in the data). Then do not render any margin UI at all, and do not show a placeholder zero.
6. **Currency is unknown.** The API does not say what currency the data uses. Never show a currency symbol. Format money as plain numbers and put a small note "Amounts are in the dataset's own currency" once on the Overview page and in the About page.
7. **Decision support only.** No buttons that act on the retailer's behalf, no "fix it" or "auto-order". Suggested actions are shown under the heading "Things to check", worded as questions or checks, never commands, and never with a promised outcome. In text that you write (everything in `copy.ts`), never use the words "recover", "recoverable", "savings", "ROI", "guaranteed", "caused by", "forecast" or "predict", and never present a forward-looking number. Atlas estimates a shortfall in the past; it does not prove a cause or promise an outcome. Text returned by the API (caveats, mechanism descriptions, explanation sentences) is shown as it is and is not subject to this word list, because the server already checks it.
8. **Ranking labels.** The default ranking is by point estimate. The API also offers `sort=lost_revenue_lower` (orders by the lower end of the range). Label it exactly **"Most certain first (lower bound)"**. Never call it "better", "safer", "smart", or "recommended". (In simulation it captured less lost revenue than the default ranking.)
9. **Confidence badges.** Each opportunity has `confidence` (`high`, `medium`, `low`) and `confidence_reasons`. Show a badge (text plus icon, never colour alone) and map reasons to plain words: `slow_mover` → "Slow-selling item", `few_flagged_days` → "Few out-of-stock days", `wide_interval` → "Wide range of uncertainty". Say "Confidence is a provisional label" in its tooltip.
10. **Explanations are text.** The plain-language summary comes from the API as sentences plus the facts they cite. Render sentence text as plain text only (never `dangerouslySetInnerHTML`, never markdown). Never edit or re-word the sentences. Show the cited fact ids as small numbered chips and let the user expand "Facts behind this summary" to see each fact's `note`, `value` and `source`. Label the writer: `source: "template"` → "Written from a fixed template"; `source: "llm"` → "Written by a language model and checked against the data". If `fallback_reason` is set, show it in a small muted line ("Why the template was used: …").
11. **No derived claims in the browser beyond simple formatting.** You may compute shares such as lost ÷ (observed + lost) only when you label them "of revenue without stockouts (estimated)". Do not compute your own forecasts, trends extrapolations, savings, or rankings.
12. **Sentence case, plain words.** Use "store-SKU" for a store and SKU pair. Use "flagged store-SKU days" (not "days") for the count of store-SKU days flagged as out of stock.

## 3. Tech stack and project rules

- Vite + React 18 + TypeScript (strict) + Tailwind CSS. React Router v6. TanStack Query v5 for all data fetching. Recharts for charts. lucide-react for icons. Vitest + React Testing Library for tests. No other UI framework, no state library (React state and URL search params are enough), no CSS-in-JS.
- All API access lives in `src/api/` (see section 5). Components never call `fetch` directly.
- All user-facing wording lives in `src/lib/copy.ts` (one place to review for honesty). Formatting helpers live in `src/lib/format.ts`.
- No `localStorage` use except for the theme preference (`atlas.theme`) and the last selected dataset id (`atlas.dataset`). No cookies, analytics, tracking, external fonts or external scripts. Use the system font stack (Inter is fine only if bundled locally).
- Never call any AI or language-model API from the browser. The server owns that.
- No authentication. No multi-user features. No backend code.
- Config through Vite env vars: `VITE_API_BASE_URL` (default `http://127.0.0.1:8000`) and `VITE_USE_MOCKS` (default `false`).
- Responsive: desktop-first, fully usable at 375 px width. Light and dark themes (follow `prefers-color-scheme`, with a toggle in the header). Keyboard accessible, visible focus rings, semantic tables with `<th scope>`, ARIA labels on charts and badges, contrast at least WCAG AA, never rely on colour alone.
- Provide loading skeletons, empty states, and error states for every data region. A failed region must not break the rest of the page.
- Keep files small (under about 250 lines each) and typed. No `any`.

## 4. Visual design direction

Calm analyst workspace, not a marketing site. Neutral slate greys with one accent (deep teal or indigo, pick one and use it sparingly). Plenty of white space, 12 px rounded cards with thin borders, no heavy shadows, no gradients. Numbers use tabular figures (`font-variant-numeric: tabular-nums`) and are right-aligned in tables. Large KPI numbers, small muted captions underneath. Semantic colours: amber for the simulated-data banner and warnings, a muted red only for flagged out-of-stock markers, grey hatched/dashed style for "Not measured". Range display: a thin horizontal range bar with a marker for the point estimate, plus the text range next to it.

Layout: left sidebar (collapses to a top bar with a menu on mobile) with the product name "Atlas" and the subtitle "Revenue leakage intelligence", navigation, and at the bottom the API status (from `/v1/health`: version and api_version). A top header holds the **dataset switcher** (dropdown of datasets, showing name, and a "Simulated" tag when `is_synthetic`) and the theme toggle. Leave the right side of pages free for a future "Ask why" panel; do not build it now.

Navigation items (routes in section 6): Overview, Where to look, Stores and SKUs, Data, About the numbers. Items belonging to later phases may appear in the sidebar from Phase 1 but must show a "Coming in the next build" empty page until built.

## 5. API contract (authoritative; do not deviate)

Base URL from `VITE_API_BASE_URL`. All responses are JSON. Errors have the shape `{"error": {"code": string, "message": string}}` plus, sometimes, `quality` and `mapping_report`. Error codes you must handle with friendly messages: `not_found` (404), `tier_insufficient` (422: "This dataset has no stock-level data, so stockouts cannot be estimated"), `method_unavailable` (400), `bad_parameter` (400), `contract_violation` (422, includes `quality`), `bad_mapping` (400), `too_large` (413), and `internal_error` (500). Network failure → "Cannot reach the Atlas server at <base url>".

Endpoints (all `GET` unless noted; `{id}` = dataset id):

| Path | Purpose |
|---|---|
| `/v1/health` | `{status, version, api_version}` |
| `/v1/methods` | estimation methods and known limitations |
| `/v1/datasets` | list of datasets (`POST` uploads a CSV, see Phase 4) |
| `/v1/datasets/{id}` | one dataset (`DELETE` removes an uploaded one; the demo dataset is protected, 403) |
| `/v1/datasets/{id}/quality` | data-contract validation report |
| `/v1/datasets/{id}/summary` | headline stockout figures |
| `/v1/datasets/{id}/leakage` | every leakage mechanism with its status |
| `/v1/datasets/{id}/explanation?top=3` | cited plain-language summary (tier 2+; can take several seconds) |
| `/v1/datasets/{id}/timeseries?granularity=week or month&store_id&sku_id&from&to` | observed and estimated lost revenue per period |
| `/v1/datasets/{id}/breakdown?by=store or sku&sort=lost_revenue or flagged_days&store_id&sku_id&from&to&limit&offset` | lost revenue per store or per SKU |
| `/v1/datasets/{id}/opportunities?sort&store_id&sku_id&from&to&min_lost_revenue&limit&offset` | ranked store-SKUs. `sort` is one of `lost_revenue` (default), `lost_revenue_lower`, `lost_units`, `flagged_days` |
| `/v1/datasets/{id}/opportunities/{store_id}/{sku_id}?from&to` | one store-SKU with its daily series |
| `POST /v1/imports/suggest?tier=` | CSV body, returns a suggested column mapping |

Most data endpoints also accept `method` (default `covariate_cond`; `fraction_aware` only works if the data has `in_stock_fraction`). Do not expose the method choice anywhere except an "Advanced" control on the About page (Phase 4).

TypeScript types (put these in `src/api/types.ts` exactly; add nothing speculative):

```ts
export type Confidence = 'high' | 'medium' | 'low';
export type ConfidenceReason = 'slow_mover' | 'few_flagged_days' | 'wide_interval';

export interface Estimate {
  value: number; sd: number; lower: number; upper: number;
  interval_level: number;            // e.g. 0.9
  interval_basis: 'normal_provisional';
}
export interface MethodRef { method_id: string; version: string }
export interface Period { start: string; end: string }   // ISO dates

export interface Health { status: 'ok'; version: string; api_version: string }

export interface MethodInfo {
  method_id: string; version: string; status: 'stable' | 'experimental';
  is_default: boolean; description: string; requires: string[]; known_limitations: string[];
}
export interface MethodList { items: MethodInfo[] }

export interface DatasetInfo {
  dataset_id: string; name: string; is_synthetic: boolean;
  uploaded: boolean;                 // only uploaded datasets can be deleted
  tier: 1 | 2 | 3; n_stores: number; n_skus: number;
  start_date: string; end_date: string; n_rows: number;
}
export interface DatasetList { items: DatasetInfo[] }

export interface Issue { code: string; message: string; count: number }
export interface Quality {
  dataset_id: string; tier: number; ok: boolean; errors: Issue[]; warnings: Issue[];
}

export interface Summary {
  dataset_id: string; mechanism: string; is_synthetic: boolean; method: MethodRef;
  period: Period; observed_revenue: number;
  lost_units: Estimate; lost_revenue: Estimate;
  lost_margin: Estimate | null;      // null without unit cost
  flagged_days: number;              // flagged store-SKU days
  series_count: number; series_with_stockouts: number;
  low_confidence_revenue_share: number;   // 0..1
  caveats: string[];
}

export interface MechanismResult {
  mechanism_id: string;              // stockout, promo_price, assortment, supply, demand_shift today
  name: string; description: string;
  status: 'quantified' | 'not_assessed';
  reason_code: 'data_tier_insufficient' | 'no_validated_method' | null;
  reason: string | null; requires: string[];
  method: MethodRef | null; accounting_layer: 'estimated_shortfall' | null;
  lost_units: Estimate | null; lost_revenue: Estimate | null; lost_margin: Estimate | null;
  flagged_days: number | null; series_with_stockouts: number | null;
  low_confidence_revenue_share: number | null;
  suggested_actions: string[];       // things to check; empty when not assessed
}
export interface LeakageSummary {
  dataset_id: string; is_synthetic: boolean; period: Period; observed_revenue: number;
  mechanisms: MechanismResult[]; caveats: string[];
}

export interface ExplanationSentence { text: string; cites: string[] }
export interface ExplanationFact {
  id: string; kind: 'money' | 'units' | 'count' | 'share' | 'label' | 'flag';
  value: string | number | boolean; note: string; source: string; estimate: boolean;
}
export interface Explanation {
  dataset_id: string; source: 'template' | 'llm'; fallback_reason: string | null;
  sentences: ExplanationSentence[]; facts: ExplanationFact[];
}

export interface TimePoint {
  period_start: string; observed_revenue: number; lost_revenue: Estimate; flagged_days: number;
}
export interface Timeseries {
  dataset_id: string; mechanism: string; method: MethodRef;
  granularity: 'week' | 'month'; points: TimePoint[];
}

export interface Opportunity {
  rank: number; store_id: string; sku_id: string; flagged_days: number;
  lost_units: Estimate; lost_revenue: Estimate; lost_margin: Estimate | null;
  confidence: Confidence; confidence_reasons: ConfidenceReason[];
}
export interface OpportunityList {
  dataset_id: string; mechanism: string; method: MethodRef; sort: string;
  total: number; limit: number; offset: number; items: Opportunity[]; caveats: string[];
}
export interface DayRecord {
  date: string; units_sold: number; on_hand_end_of_day: number; flagged: boolean;
  expected_demand: number; est_lost_units: number; est_lost_revenue: number;
}
export interface OpportunityDetail {
  dataset_id: string; mechanism: string; method: MethodRef; store_id: string; sku_id: string;
  flagged_days: number; lost_units: Estimate; lost_revenue: Estimate; lost_margin: Estimate | null;
  confidence: Confidence; confidence_reasons: string[]; days: DayRecord[]; caveats: string[];
}

export interface BreakdownItem {
  rank: number; id: string;          // store id (by=store) or SKU id (by=sku)
  series_count: number; series_with_stockouts: number; flagged_days: number;
  observed_revenue: number; lost_units: Estimate; lost_revenue: Estimate;
  lost_margin: Estimate | null; share_of_lost_revenue: number | null;   // 0..1
}
export interface Breakdown {
  dataset_id: string; mechanism: string; method: MethodRef; by: 'store' | 'sku'; sort: string;
  total: number; limit: number; offset: number; items: BreakdownItem[]; caveats: string[];
}

export interface ApiErrorBody {
  error: { code: string; message: string };
  quality?: Quality;
  mapping_report?: unknown;
}
```

### API client requirements (`src/api/`)

- `client.ts`: one `request<T>(path, params?, init?)` function. Builds the URL from `VITE_API_BASE_URL`, drops `undefined` params, throws a typed `ApiError` (`status`, `code`, `message`, `body`) for non-2xx responses and for network failures. Supports `AbortSignal`.
- `endpoints.ts`: one typed function per endpoint (`getHealth`, `listDatasets`, `getSummary`, `getLeakage`, `getExplanation`, `getTimeseries`, `getBreakdown`, `listOpportunities`, `getOpportunity`, `getQuality`, `getMethods`, and later `suggestMapping`, `uploadDataset`, `deleteDataset`).
- `hooks.ts`: TanStack Query hooks around those functions. Default `staleTime` 60 s, retry once for GET errors except 4xx. The explanation hook must NOT block page render, must have a 60-second timeout, must not retry, and its failure must hide the card quietly (or show "Plain-language summary unavailable").
- `mock.ts`: when `VITE_USE_MOCKS=true`, `request` is served from JSON files in `public/mock/` instead of the network: `health.json`, `methods.json`, `datasets.json`, `quality.json`, `summary.json`, `leakage.json`, `explanation.json`, `timeseries_week.json`, `breakdown_store.json`, `breakdown_sku.json`, `opportunities_top20.json`, `opportunity_detail.json`. These files are real API responses that I will add to `public/mock/` myself. Mock rules: `/timeseries` returns `timeseries_week.json` for any granularity; `/breakdown?by=store|sku` returns the matching file; `/opportunities` returns `opportunities_top20.json` with client-side `sort`, `limit`, `offset`, `store_id` and `sku_id` applied; `/opportunities/{store}/{sku}` returns `opportunity_detail.json`. Show a small "Mock data" tag in the header whenever mock mode is on. **If a mock file is missing, show a clear error panel naming the missing file. Do not invent data.** For Phase 1 only, so the preview works before I add the files, also include a tiny clearly-labelled built-in sample (3 opportunities, 12 weekly points, 3 stores, the 5 mechanisms with only stockouts quantified, a 4-sentence explanation) used ONLY when a mock file is missing, with a visible "Built-in sample, not real data" note.

## 6. Routes

- `/` → redirect to `/d/<first dataset id>` (or the last selected one).
- `/d/:datasetId` Overview (Phase 1)
- `/d/:datasetId/opportunities` Where to look (Phase 2)
- `/d/:datasetId/opportunities/:storeId/:skuId` store-SKU detail (Phase 2)
- `/d/:datasetId/breakdown` Stores and SKUs, with `?by=store|sku` (Phase 3)
- `/d/:datasetId/stores/:storeId` Store view (Phase 3)
- `/d/:datasetId/quality` Data quality (Phase 4)
- `/data` Datasets and upload (Phase 4)
- `/about` About the numbers (Phase 4)

Filters, sort, pagination and the selected granularity live in the URL search params so views are shareable and the back button works.

## 7. Formatting rules (`src/lib/format.ts`, unit-tested)

- Money and units: whole numbers with thousands separators (`Intl.NumberFormat`), no currency symbol. Negative values, if any, with a minus sign.
- Shares from the API (0..1): percentage with one decimal (`6.4%`). Show `null` shares as "n/a".
- Ranges: `96,459 – 135,594` (en dash, spaces).
- Dates: `1 Jan 2025` for display; ISO in URLs and tooltips. Periods: `1 Jan 2025 – 31 Dec 2025`.
- Interval level: `0.9` → `90%`.
- Large KPI values may be abbreviated only in compact tables (`116k`), never on the Overview KPI cards.

## 8. Phase 1 scope (build this now)

1. Project scaffold, Tailwind setup, theme (light/dark), layout shell (sidebar, header, dataset switcher, theme toggle, API status, simulated-data banner, mock tag), routing for all routes above (unbuilt ones show "Coming in the next build").
2. The whole `src/api/` layer and `src/lib/{format,copy}.ts` as specified, with Vitest tests for formatting and for the honesty rules (see section 10).
3. **Overview page** (`/d/:datasetId`) in this order:
   1. Page title (dataset name), period, and a one-line note "Amounts are in the dataset's own currency".
   2. **In plain language** card (explanation endpoint, loads after the rest of the page; placeholder "Writing the plain-language summary…"; sentences with numbered cite chips; "Facts behind this summary" disclosure; writer label; `fallback_reason` line). Hide quietly on failure or `tier_insufficient`.
   3. **KPI row** from `/summary`: "Estimated revenue lost to stockouts" (value + range + range bar + "90% estimated range (provisional)"), "Estimated units not sold" (value + range), "Estimated lost margin" (only if not null), "Flagged store-SKU days", "Store-SKUs with a stockout" shown as `X of Y`, "Share of estimated loss in low-confidence items". Add a small derived line under the lost-revenue KPI: "about 6.3% of revenue without stockouts (estimated)" computed as lost ÷ (observed + lost) with the label from rule 11.
   4. **Revenue drivers** from `/leakage`: one card per mechanism. Stockouts (`quantified`): name, estimate with range, flagged days, `suggested_actions` under "Things to check". Every `not_assessed` mechanism: the "Not measured" style from rule 4 with its `reason` and `requires`. A header line "X of Y possible causes measured so far", with X and Y counted from the list (the demo has 1 of 5). Do not draw a chart that mixes measured and not-measured causes.
   5. **Trend** from `/timeseries` with a Week / Month toggle (URL param): two stacked charts sharing the x axis. Top: observed revenue (line). Bottom: estimated lost revenue per period as a line with a shaded band between `lower` and `upper`, plus flagged days as light bars on a secondary axis. Tooltips show date, value, range, flagged store-SKU days. Add a text alternative (a collapsed data table).
   6. **Top 5 store-SKUs** (from `/opportunities?limit=5`) as a compact table with confidence badges and a link "See all opportunities" (route exists but shows the placeholder until Phase 2).
   7. **Caveats** (from `/summary`, `caveats`) in a quiet panel at the bottom.
4. A README in the project explaining env vars, mock mode, scripts (`dev`, `build`, `test`, `lint`) and the folder structure.

Do not build Phases 2 to 5 yet. Do not invent extra pages, metrics, charts or features (no forecasts, no "recommendations" with numbers, no alerts, no chat box).

## 9. Folder structure

```
src/
  api/        types.ts client.ts endpoints.ts hooks.ts mock.ts
  components/ layout/ (Shell, Sidebar, Header, DatasetSwitcher, SyntheticBanner, ThemeToggle)
              ui/ (Card, Kpi, RangeBar, Badge, ConfidenceBadge, NotMeasuredCard, EmptyState, ErrorPanel, Skeleton, DataTable)
              charts/ (TrendCharts)
              overview/ (PlainLanguageCard, KpiRow, DriversPanel, TopOpportunities, CaveatsPanel)
  lib/        format.ts copy.ts
  pages/      Overview.tsx Placeholder.tsx (others added later)
  test/       format.test.ts honesty.test.tsx
```

## 10. Tests required in Phase 1 (Vitest + React Testing Library)

- `format.ts`: money, units, share (one decimal), range with en dash, date, interval level.
- A `not_assessed` mechanism renders "Not measured", renders no digits (no "0"), and no chart element.
- With `is_synthetic: true` the banner text is present on the Overview.
- An estimate component always renders its range text next to the value.
- With `lost_margin: null` no element mentioning margin is rendered.
- The explanation sentences render as plain text: a sentence containing `<b>x</b>` shows the literal characters.
- A test that iterates over every exported string in `copy.ts` and fails if any contains a word from the list in rule 7 or a currency symbol (`$ € £ ₹ ¥`). Do not scan API-provided text.

## 11. Acceptance checklist (check these before you finish the phase)

- [ ] No bare estimate anywhere; every estimate has a range and the word "estimated".
- [ ] Not-measured causes show no number and no zero.
- [ ] The simulated banner appears when `is_synthetic` is true and cannot be dismissed.
- [ ] No currency symbol anywhere.
- [ ] No forbidden words from rule 7 in `copy.ts`.
- [ ] No `any`, no `dangerouslySetInnerHTML`, no direct `fetch` outside `src/api/client.ts`.
- [ ] The explanation loads after the page and its failure does not affect the page.
- [ ] Works at 375 px and in light and dark mode; keyboard navigation works.
- [ ] `npm run build`, `npm run test` and `npm run lint` pass.

When done, reply with a short summary of what you built, what you assumed, and anything in this brief you could not satisfy.

END BRIEF

---

## Part B: phase prompts (paste one at a time, after the previous phase works)

### Phase 2: Where to look and store-SKU detail

BEGIN PHASE 2

Phase 2. Same brief, same honesty rules (section 2), same API contract. Build the **Where to look** page and the **store-SKU detail** page. Do not change Phase 1 behaviour except to wire the existing "See all opportunities" link and the top-5 rows to the new routes.

**Where to look** (`/d/:datasetId/opportunities`), subtitle "Store-SKUs ranked by estimated lost revenue":
- Table from `/opportunities` with columns: rank, store, SKU, estimated lost revenue (value, range text, small range bar), estimated lost units (value and range), flagged store-SKU days, estimated lost margin (column only if any row has non-null margin), confidence badge (with reasons in a tooltip and as text on narrow screens).
- Filters (all in URL params): store id (text with suggestions from the current page if convenient), SKU id, date range (`from`/`to`), minimum estimated lost revenue. A "Clear filters" button.
- Sort control with exactly these options and labels: "Estimated lost revenue (default)" = `lost_revenue`; "Most certain first (lower bound)" = `lost_revenue_lower`; "Estimated lost units" = `lost_units`; "Flagged store-SKU days" = `flagged_days`. Under the "Most certain first" option show helper text: "Orders by the low end of each range. In simulation this ranking captured less lost revenue than the default, so use it to see which estimates are best supported, not to find the biggest losses."
- Pagination using `limit` (25/50/100) and `offset`, showing "Showing 1–50 of 233". Row click or Enter opens the detail page. Preserve filters when returning.
- Above the table: the `caveats` from the response.
- A "Things to check" box using `suggested_actions` of the stockout mechanism from `/leakage`.

**Store-SKU detail** (`/d/:datasetId/opportunities/:storeId/:skuId`):
- Header: store id, SKU id, confidence badge with reasons, and a back link preserving the list's filters.
- KPI cards: estimated lost revenue (range), estimated lost units (range), flagged store-SKU days, estimated lost margin (only if not null).
- Date-range filter (`from`/`to` in URL) that refetches the detail.
- Chart (Recharts, composed): daily units sold (bars), end-of-day stock on hand (step line), expected demand (dashed line), and light red background bands on flagged days. Tooltip: date, units sold, on hand, expected demand, estimated lost units, estimated lost revenue. A text alternative table collapsed under the chart.
- A "Flagged days" table (date, units sold, on hand, expected demand, estimated lost units, estimated lost revenue) with pagination or virtual scrolling if over 100 rows, and a CSV download of the visible table built in the browser.
- `caveats` panel. Explain in one sentence (in `copy.ts`): "Expected demand is what Atlas estimates would have sold had the shelf not been empty; it is an estimate of past demand, not a look ahead."
- Not-found state for a store-SKU with no series (404 `series_not_found`).

Add tests: sort option labels, the helper text for "Most certain first", URL param round-trip for filters, margin column hidden when all margins are null, 404 state. Re-run the acceptance checklist.

END PHASE 2

### Phase 3: Stores and SKUs, store view

BEGIN PHASE 3

Phase 3. Same brief, same honesty rules, same API contract. Build **Stores and SKUs** and the **Store view**.

**Stores and SKUs** (`/d/:datasetId/breakdown`, tabs "By store" and "By SKU" bound to `?by=store|sku`):
- Table from `/breakdown` with columns: rank, id, estimated lost revenue (value, range text, range bar), share of estimated loss (`share_of_lost_revenue`, one decimal, shown as an inline bar; "n/a" for null), flagged store-SKU days, "Store-SKUs with a stockout" shown as `X of Y`, observed revenue, estimated lost margin (only if not null).
- Sort control: "Estimated lost revenue" (`lost_revenue`) and "Flagged store-SKU days" (`flagged_days`). Pagination with `limit`/`offset`. Date-range filter.
- Above the table, one sentence of context built from the response: the number of groups and, for the top group, its share. Wording must say "estimated".
- Note under the table: "Groups with no flagged days are listed with 0 estimated loss: stockouts are measured for them. Other causes are not measured for any group." Put this text in `copy.ts`.
- By-store rows link to the Store view; by-SKU rows link to the Where-to-look table filtered by `sku_id`.
- A horizontal bar chart of the top 10 groups by estimated lost revenue with error bars from `lower` to `upper`, plus a text alternative.

**Store view** (`/d/:datasetId/stores/:storeId`):
- Header with the store id and the dataset period.
- KPI cards for this store (from `/breakdown?by=store&store_id=...`): estimated lost revenue (range), share of the network's estimated loss, flagged store-SKU days, store-SKUs with a stockout as `X of Y`, margin only if not null.
- Trend chart for this store (from `/timeseries?store_id=...`, same two-chart layout as the Overview, with the week/month toggle).
- "Top store-SKUs in this store" (from `/opportunities?store_id=...&limit=10`) with confidence badges and a link to see all.
- "Things to check" box from the stockout mechanism's `suggested_actions`, introduced with: "General checks for stockouts. They are not specific to this store." Do not write store-specific advice, targets, or "what to do tomorrow"; Atlas does not produce those yet.
- Empty state when the store has no flagged days: "No stockout days were flagged for this store in this period."

Tests: tab-to-URL binding, the "n/a" share, the 0-loss note, store view makes no claims beyond the API fields. Re-run the acceptance checklist.

END PHASE 3

### Phase 4: Data, upload, quality, About

BEGIN PHASE 4

Phase 4. Same brief, same honesty rules, same API contract. Build **Data** (datasets, upload wizard), **Data quality**, and **About the numbers**.

**Data** (`/data`):
- Table of datasets from `/v1/datasets`: name, "Simulated" tag, uploaded or built-in, tier (with a plain-words legend: Tier 1 = sales, price, promotion; Tier 2 = adds end-of-day stock on hand; Tier 3 = adds units received and unit cost), stores, SKUs, period, rows. Actions: open, view data quality, and delete (only if `uploaded`, with a confirm dialog explaining it removes the stored files; `403` for the built-in dataset is shown as "The demo dataset cannot be deleted").
- **Upload wizard** (`/data/upload`), four steps with a progress indicator and the ability to go back:
  1. Choose a CSV file (max 50 MB, checked in the browser), enter a dataset name, choose the tier (1, 2, 3), and a checkbox "This file is simulated or synthetic" (sets `synthetic=true`). Short help text on the three tiers.
  2. **Column mapping.** POST the CSV to `/v1/imports/suggest?tier=` and show the suggestion: a table of contract fields (required ones marked) with a dropdown of the file's columns for each, pre-filled from `suggested_mapping`; show `missing_required`, `unmatched_columns`, the detected `date_format` and `number_format` with their notes, and let the user override date format (strptime string), number format (`us` or `eu`), `aggregate` ("sum transaction lines into days", tier 1 only) and `fill_missing_days` (`reject` or `zero_sales`; explain that `zero_sales` assumes a missing day means no sales and is an assumption). If the CSV already uses contract column names, allow "Use the file as it is" (omit the mapping).
  3. **Dry run.** POST to `/v1/datasets?...&dry_run=true` with the mapping as URL-encoded JSON in `mapping`. Show `can_import`, the `mapping_report` (what was mapped, every item in `assumptions`, `hints`, rows in/out/dropped, filled days), `shape_error` if any, and the quality report (errors and warnings with counts). Importing is disabled unless `can_import` is true. Make assumptions visually prominent: Atlas never guesses silently.
  4. **Import.** POST the same request without `dry_run`. On `201` show a success panel with the quality report and links to the new dataset's Overview. On `409`, `413`, `422` or `400` show the API's message and any `quality` or `mapping_report` it returns.
  Mapping JSON shape: `{"columns": {"<contract_field>": "<source column>"}, "date_format": "%d/%m/%Y", "number_format": "us" or "eu", "aggregate": "sum_by_day", "fill_missing_days": "reject" or "zero_sales"}`; omit keys the user left on default. Contract fields: `store_id, sku_id, date, units_sold, net_revenue, list_price, promo_flag, discount_pct, in_assortment` (tier 1), `on_hand_end_of_day` and optionally `in_stock_fraction` (tier 2), `units_received, unit_cost` (tier 3).
- Files are sent as the raw request body with `Content-Type: text/csv`.

**Data quality** (`/d/:datasetId/quality`): errors and warnings from `/quality` as two lists (code, message, count), an overall "Passes the data contract" or "Does not pass" status, and a short explanation that missing rows are treated as unknown, never as zero.

**About the numbers** (`/about`): static explanatory content from `copy.ts` plus live data from `/v1/methods` and `/v1/health`:
- "What Atlas measures today": estimated revenue lost to stockouts, with ranges. "What it does not measure yet": promotion and pricing effects, assortment changes, supply failures, general demand shift, forward-looking estimates, and quantified recommendations. State plainly these are not built.
- "How reliable are the numbers": estimates were validated in simulation only; no real retailer data has been tested yet; ranges are provisional; ranking by the low end of the range was tested and did not capture more lost revenue than ranking by the point estimate.
- Methods table from `/v1/methods` (id, version, status stable/experimental, default, description, requires, known limitations). An "Advanced" control to choose a method that is stored in a URL param `method` and passed to all data hooks; disabled with an explanation when a method is unavailable for the dataset (`method_unavailable`).
- Version info from `/v1/health`.

Tests: wizard step gating (cannot import unless `can_import`), mapping JSON built correctly, delete confirm, `uploaded=false` datasets have no delete button, About page lists the not-measured items. Re-run the acceptance checklist.

END PHASE 4

### Phase 5: polish, accessibility, hardening

BEGIN PHASE 5

Phase 5. No new features. Harden and polish what exists:
- Accessibility pass: landmarks, heading order, focus management on route change, table captions, chart text alternatives, reduced-motion support, colour contrast in both themes. Run an automated check (axe via `vitest-axe` or similar) on the main pages and fix findings.
- Performance: route-level code splitting, memoised heavy charts, no unnecessary refetches, large tables paginated.
- Error and empty states reviewed on every page, including offline, 404 dataset, `tier_insufficient`, and `method_unavailable`.
- A scan test that fails if any string in `copy.ts` contains a currency symbol or a word from the list in rule 7 (API-provided text is excluded), and a test that fails if an estimate component is rendered without its range.
- Consistent copy review: move any remaining string literals into `copy.ts`.
- Make sure `npm run build` outputs a static `dist/` that works when served from any path (use relative asset paths).
- Update the README with a "Connecting to the real API" section (env vars, CORS note: the server allows any origin) and the test commands.
- List anything in the brief you could not satisfy.

END PHASE 5

---

## Part C: bringing the result into this repo

1. In Bolt, download the project as a zip (or use its GitHub export). Unzip it into `frontend/` at the repo root so that `frontend/package.json` exists.
2. Copy the real API responses so mock mode shows real data: `mkdir -p frontend/public/mock && cp api/fixtures/*.json frontend/public/mock/` (the file names match what the brief expects).
3. Create `frontend/.env.local` with `VITE_API_BASE_URL=http://127.0.0.1:8000` and `VITE_USE_MOCKS=false`.
4. Start the API without the old UI: `python -m atlas.api --config configs/baseline.yaml --no-web`. Then in `frontend/`: `npm install`, `npm run dev` (Vite serves on port 5173; the API sends `Access-Control-Allow-Origin: *`).
5. Run `npm run test`, `npm run lint` and `npm run build`; paste the results in the next chat.
6. Bolt's preview runs on an https page. Browsers may block it from calling `http://127.0.0.1:8000` (mixed content / local-network rules, which differ by browser). Use mock mode inside Bolt and the real API only on your own machine.
7. Do not commit `frontend/node_modules`, `frontend/dist` or `frontend/.env.local` (they are in `.gitignore`).
