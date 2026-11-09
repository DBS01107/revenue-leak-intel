// Runs the real app code against the real API example responses under a fake DOM.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { main } from "../js/app.js";
import { buttonByText, byTag, createFakeDocument, findAll } from "./fakedom.js";

const fixture = (name) =>
  JSON.parse(readFileSync(new URL(`../../api/fixtures/${name}.json`, import.meta.url), "utf8"));
const FX = {
  datasets: fixture("datasets"),
  quality: fixture("quality"),
  summary: fixture("summary"),
  leakage: fixture("leakage"),
  explanation: fixture("explanation"),
  timeseries: fixture("timeseries_week"),
  opportunities: fixture("opportunities_top20"),
  detail: fixture("opportunity_detail"),
};
const DS = FX.datasets.items[0].dataset_id;

function makeEnv({ datasets = FX.datasets, overrides = {} } = {}) {
  const document = createFakeDocument(["nav", "controls", "banner", "sim", "app"]);
  const calls = [];
  let hash = "";
  let listener = null;
  const reply = (status, body) => ({ ok: status < 400, status, json: async () => body });
  const fetchFn = async (url, opts = {}) => {
    const method = opts.method ?? "GET";
    calls.push(`${method} ${url}`);
    for (const [pattern, handler] of Object.entries(overrides)) {
      if (new RegExp(pattern).test(`${method} ${url}`)) return handler(url, opts, reply);
    }
    const path = url.split("?")[0];
    if (method === "GET" && path === "/v1/datasets") return reply(200, datasets);
    if (path.endsWith("/quality")) return reply(200, FX.quality);
    if (path.endsWith("/summary")) return reply(200, FX.summary);
    if (path.endsWith("/leakage")) return reply(200, FX.leakage);
    if (path.endsWith("/explanation")) return reply(200, FX.explanation);
    if (path.endsWith("/timeseries")) return reply(200, FX.timeseries);
    if (path.endsWith("/opportunities")) return reply(200, FX.opportunities);
    if (path.includes("/opportunities/")) return reply(200, FX.detail);
    return reply(404, { error: { code: "not_found", message: "no route " + path } });
  };
  const env = {
    document,
    fetch: fetchFn,
    confirm: () => true,
    getHash: () => hash,
    setHash: (h) => {
      hash = "#" + h;
      env.pending = listener();
    },
    onHashChange: (cb) => { listener = cb; },
    pending: null,
    calls,
  };
  return env;
}

const el = (env, id) => env.document.getElementById(id);

test("overview renders KPIs, the simulated-data banner and a chart", async () => {
  const env = makeEnv();
  await main(env);
  const text = el(env, "app").textContent;
  assert.match(text, /Lost revenue \(estimate\)/);
  assert.match(text, /116,027/);
  assert.match(text, /estimated range 96\.5k–135\.6k/);
  assert.match(el(env, "sim").textContent, /Simulated data/);
  assert.ok(byTag(el(env, "app"), "path").length >= 2); // band + line
  assert.match(el(env, "app").textContent, /not a guarantee/);
});

test("overview shows leakage by cause: stockouts quantified, the rest grouped as not assessed", async () => {
  const env = makeEnv();
  await main(env);
  const app = el(env, "app");
  const hasClass = (name) => (n) => (n.attrs.class ?? "").split(" ").includes(name);
  assert.match(app.textContent, /Where revenue is lost/);
  const measured = FX.leakage.mechanisms.filter((m) => m.status === "quantified");
  const unmeasured = FX.leakage.mechanisms.filter((m) => m.status !== "quantified");
  assert.equal(findAll(app, hasClass("mechanism")).length, measured.length);
  assert.ok(findAll(findAll(app, hasClass("mechanism"))[0], hasClass("estimate")).length > 0); // the check below can fail
  const [panel] = findAll(app, hasClass("not-assessed"));
  for (const m of unmeasured) assert.ok(panel.textContent.includes(m.name), m.name);
  assert.match(panel.textContent, /not the same as zero/);
  assert.equal(findAll(panel, hasClass("estimate")).length, 0); // no figure on an unmeasured cause
  assert.equal(findAll(panel, (n) => n.tag === "svg").length, 0); // and no bar
  assert.equal(panel.textContent.split("No validated method yet").length - 1, 1); // reason shown once
  assert.match(app.textContent, /does not mean they cost nothing/);
  assert.ok(env.calls.some((c) => c.includes("/leakage")));
  assert.match(app.textContent, /replenishment timing/); // suggested investigations are shown
});

test("when nothing is quantified (for example tier 1 data) only the not-assessed panel appears", async () => {
  const none = structuredClone(FX.leakage);
  for (const m of none.mechanisms) {
    Object.assign(m, { status: "not_assessed", reason_code: "data_tier_insufficient", reason: "Needs tier 2 data; this dataset is tier 1.", lost_revenue: null, lost_units: null, lost_margin: null, method: null, accounting_layer: null, suggested_actions: [] });
  }
  const env = makeEnv({ overrides: { "/leakage": (_u, _o, reply) => reply(200, none) } });
  await main(env);
  const app = el(env, "app");
  assert.equal(findAll(app, (n) => (n.attrs.class ?? "").split(" ").includes("mechanism")).length, 0);
  assert.match(findAll(app, (n) => (n.attrs.class ?? "").split(" ").includes("not-assessed"))[0].textContent, /Stockouts/);
});

test("a failing leakage request reaches the banner instead of showing a half page", async () => {
  const env = makeEnv({ overrides: { "/leakage": (_u, _o, reply) => reply(500, { error: { code: "internal_error", message: "leak boom" } }) } });
  await main(env);
  assert.match(el(env, "banner").textContent, /leak boom/);
});

test("opportunities table, drill-down and back", async () => {
  const env = makeEnv();
  await main(env);
  env.setHash("opportunities");
  await env.pending;
  const rows = byTag(el(env, "app"), "tr").filter((r) => byTag(r, "td").length === 7);
  assert.equal(rows.length, FX.opportunities.items.length);
  assert.match(rows[0].textContent, /S004/);
  assert.match(el(env, "app").textContent, /Showing 1–20 of 233/);

  buttonByText(rows[0], "Details").dispatch("click");
  await env.pending;
  const first = FX.opportunities.items[0];
  assert.match(el(env, "app").textContent, new RegExp(`Store ${first.store_id} · SKU ${first.sku_id}`));
  const flagged = findAll(el(env, "app"), (n) => n.attrs.class === "flag").length;
  assert.equal(flagged, FX.detail.days.filter((d) => d.flagged).length);
  assert.ok(env.calls.some((c) => c.includes(`/opportunities/${first.store_id}/${first.sku_id}`)));

  buttonByText(el(env, "app"), "← Back to opportunities").dispatch("click");
  await env.pending;
  assert.match(el(env, "app").textContent, /Opportunities/);
});

test("sort and filter send the right query", async () => {
  const env = makeEnv();
  await main(env);
  env.setHash("opportunities");
  await env.pending;
  const app = el(env, "app");
  const [sortSel] = findAll(app, (n) => n.attrs.id === "opp-sort");
  const [storeIn] = findAll(app, (n) => n.attrs.id === "opp-store");
  sortSel.value = "lost_revenue_lower";
  storeIn.value = " S004 ";
  findAll(app, (n) => n.tag === "form")[0].dispatch("submit");
  await new Promise((r) => setTimeout(r, 0));
  await env.pending;
  const last = env.calls.filter((c) => c.includes("/opportunities?")).at(-1);
  assert.match(last, /sort=lost_revenue_lower/);
  assert.match(last, /store_id=S004/);
});

test("uploaded dataset names cannot inject markup", async () => {
  const evil = '<img src=x onerror="alert(1)">';
  const datasets = { items: [{ ...FX.datasets.items[0], name: evil, uploaded: true, is_synthetic: false }] };
  const env = makeEnv({ datasets });
  await main(env);
  env.setHash("data");
  await env.pending;
  const everything = [el(env, "controls"), el(env, "app"), el(env, "sim")];
  for (const root of everything) assert.equal(byTag(root, "img").length, 0);
  assert.ok(el(env, "app").textContent.includes(evil)); // shown as plain text
  assert.equal(el(env, "sim").textContent, ""); // not synthetic: no simulated banner
});

test("upload: contract violation shows the issues; success selects the new dataset", async () => {
  const bad = { error: { code: "contract_violation", message: "data contract violated" },
    quality: { ok: false, errors: [{ code: "missing_column", message: "missing required columns: ['x']", count: 1 }], warnings: [] } };
  let accept = false;
  const env = makeEnv({
    overrides: {
      "^POST /v1/datasets": (_u, _o, reply) =>
        accept
          ? reply(201, { dataset: { ...FX.datasets.items[0], dataset_id: "new-1", name: "New", n_rows: 1234, uploaded: true }, quality: FX.quality })
          : reply(422, bad),
    },
  });
  await main(env);
  env.setHash("data");
  await env.pending;
  const app = () => el(env, "app");
  const fill = (name, file) => {
    findAll(app(), (n) => n.attrs.id === "up-name")[0].value = name;
    findAll(app(), (n) => n.attrs.id === "up-file")[0].files = file ? [file] : null;
    findAll(app(), (n) => n.tag === "form")[0].dispatch("submit");
  };
  fill("", null);
  await new Promise((r) => setTimeout(r, 0));
  assert.match(app().textContent, /Enter a name and choose a CSV file/);

  fill("Bad", { name: "b.csv" });
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
  assert.match(app().textContent, /data contract violated/);
  assert.match(app().textContent, /missing_column: missing required columns/);

  accept = true;
  fill("New", { name: "n.csv" });
  for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
  assert.match(app().textContent, /Uploaded "New": 1,234 rows/);
});

test("upload sends synthetic=true only when the box is ticked", async () => {
  const urls = [];
  const env = makeEnv({
    overrides: {
      "^POST /v1/datasets": (u, _o, reply) => {
        urls.push(u);
        return reply(201, { dataset: { ...FX.datasets.items[0], dataset_id: "s-1", name: "S", n_rows: 10, uploaded: true }, quality: FX.quality });
      },
    },
  });
  await main(env);
  env.setHash("data");
  await env.pending;
  const submit = async (ticked) => {
    const app = el(env, "app");
    findAll(app, (n) => n.attrs.id === "up-name")[0].value = "S";
    findAll(app, (n) => n.attrs.id === "up-file")[0].files = [{ name: "s.csv" }];
    findAll(app, (n) => n.attrs.id === "up-synthetic")[0].checked = ticked;
    findAll(app, (n) => n.tag === "form")[0].dispatch("submit");
    for (let i = 0; i < 6; i++) await new Promise((r) => setTimeout(r, 0));
  };
  await submit(false);
  await submit(true);
  assert.equal(urls.length, 2);
  assert.ok(!urls[0].includes("synthetic"));
  assert.ok(urls[1].includes("synthetic=true"));
});

test("API and network failures become a readable banner", async () => {
  const env = makeEnv({ overrides: { "/summary": (_u, _o, reply) => reply(500, { error: { code: "internal_error", message: "boom" } }) } });
  await main(env);
  assert.match(el(env, "banner").textContent, /boom/);

  const offline = makeEnv();
  offline.fetch = async () => { throw new TypeError("fetch failed"); };
  await main(offline);
  assert.match(el(offline, "banner").textContent, /Cannot reach the Atlas API/);
});

test("overview opens with a plain-language summary that shows its citations and facts", async () => {
  const env = makeEnv();
  await main(env);
  const app = el(env, "app");
  const hasClass = (name) => (n) => (n.attrs.class ?? "").split(" ").includes(name);
  const [card] = findAll(app, hasClass("explanation"));
  assert.match(card.textContent, /In plain language/);
  assert.match(card.textContent, /This is simulated data/);
  assert.equal(findAll(card, hasClass("ex-sentence")).length, FX.explanation.sentences.length);
  assert.match(card.textContent, /\[F2, F3, F5, F6, F7, F8\]/); // citations are visible and ordered
  assert.match(card.textContent, /not by a language model/);
  assert.equal(byTag(card, "tr").length, FX.explanation.facts.length);
  assert.match(card.textContent, /Facts behind this summary/);
  const rows = byTag(card, "tr");
  assert.equal(rows.filter((r) => r.textContent.includes("(estimate)")).length, FX.explanation.facts.filter((f) => f.estimate).length);
  const shareRow = rows.find((r) => r.textContent.includes("estimated loss as a share"));
  assert.match(shareRow.textContent, /6\.3%/); // shares are shown as percentages, not raw fractions
  assert.doesNotMatch(shareRow.textContent, /0\.06/);
  assert.match(card.textContent, /not assessed, and are not counted as zero/);
  assert.ok(env.calls.some((c) => c.includes("/explanation")));
});

test("a failing explanation request does not break the overview", async () => {
  const env = makeEnv({ overrides: { "/explanation": (_u, _o, reply) => reply(500, { error: { code: "internal_error", message: "ex boom" } }) } });
  await main(env);
  const app = el(env, "app");
  assert.match(app.textContent, /Lost revenue \(estimate\)/);
  assert.doesNotMatch(app.textContent, /In plain language/);
  assert.doesNotMatch(app.textContent, /Writing the plain-language summary/); // no placeholder left behind
  assert.equal(el(env, "banner").textContent, "");
});

test("explanation text is rendered as text, never as markup", async () => {
  const hostile = structuredClone(FX.explanation);
  hostile.sentences[0].text = "<img src=x onerror=alert(1)> estimated";
  hostile.facts[0].note = "<script>alert(1)</script>";
  const env = makeEnv({ overrides: { "/explanation": (_u, _o, reply) => reply(200, hostile) } });
  await main(env);
  const app = el(env, "app");
  assert.equal(byTag(app, "img").length, 0);
  assert.equal(byTag(app, "script").length, 0);
  assert.match(app.textContent, /<img src=x onerror=alert\(1\)> estimated/);
});

test("the summary says so when a language model wrote it", async () => {
  const llm = { ...structuredClone(FX.explanation), source: "llm" };
  const env = makeEnv({ overrides: { "/explanation": (_u, _o, reply) => reply(200, llm) } });
  await main(env);
  assert.match(el(env, "app").textContent, /Written with a language model; every sentence was checked/);
  assert.doesNotMatch(el(env, "app").textContent, /not by a language model/);
});

test("the overview shows before the summary arrives, then the summary fills in", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const env = makeEnv({ overrides: { "/explanation": async (_u, _o, reply) => { await gate; return reply(200, FX.explanation); } } });
  const done = main(env);
  const app = el(env, "app");
  for (let i = 0; i < 50 && !/Lost revenue \(estimate\)/.test(app.textContent); i++) await new Promise((r) => setImmediate(r));
  assert.match(app.textContent, /Lost revenue \(estimate\)/); // the page is already usable
  assert.match(app.textContent, /Writing the plain-language summary/);
  assert.doesNotMatch(app.textContent, /In plain language/);
  release();
  await done;
  assert.match(app.textContent, /In plain language/);
  assert.doesNotMatch(app.textContent, /Writing the plain-language summary/);
});

test("moving to another page while the summary is pending leaves that page untouched", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const env = makeEnv({ overrides: { "/explanation": async (_u, _o, reply) => { await gate; return reply(200, FX.explanation); } } });
  const done = main(env);
  const app = el(env, "app");
  for (let i = 0; i < 50 && !/Writing the plain-language summary/.test(app.textContent); i++) await new Promise((r) => setImmediate(r));
  env.setHash("opportunities"); // the user moves on while the summary is still being written
  await env.pending;
  release();
  await done;
  assert.doesNotMatch(app.textContent, /In plain language/);
});
