import { ApiClientError, createApi } from "./api.js";
import { makeH, mount } from "./h.js";
import { createViews } from "./views.js";

const NAV = [
  ["overview", "Overview"],
  ["opportunities", "Opportunities"],
  ["data", "Data"],
];
const PAGE_SIZE = 25;

export function parseRoute(hash) {
  const parts = String(hash ?? "")
    .replace(/^#\/?/, "")
    .split("/")
    .filter(Boolean)
    .map((p) => decodeURIComponent(p));
  const name = parts[0] ?? "overview";
  if (name === "opportunities" && parts.length >= 3) {
    return { name: "detail", store: parts[1], sku: parts[2] };
  }
  return { name: NAV.some(([n]) => n === name) ? name : "overview" };
}

export async function main(env) {
  const { h, s } = makeH(env.document);
  const views = createViews({ h, s });
  const api = createApi(env.fetch);
  const byId = (id) => env.document.getElementById(id);
  const els = { nav: byId("nav"), controls: byId("controls"), banner: byId("banner"), sim: byId("sim"), app: byId("app") };

  const state = {
    datasets: [],
    datasetId: null,
    method: "covariate_cond",
    granularity: "week",
    opp: { sort: "lost_revenue", store_id: "", sku_id: "", offset: 0 },
    uploadResult: null,
    busy: false,
  };
  let token = 0;

  const current = () => state.datasets.find((d) => d.dataset_id === state.datasetId) ?? null;
  const setBanner = (text) => mount(els.banner, text ? h("p", { class: "error", role: "alert" }, text) : null);

  async function loadDatasets() {
    state.datasets = (await api.datasets()).items;
    if (!current()) state.datasetId = state.datasets[0]?.dataset_id ?? null;
  }

  function renderChrome(route) {
    const active = route.name === "detail" ? "opportunities" : route.name;
    mount(
      els.nav,
      NAV.map(([name, label]) => h("a", { href: "#" + name, "aria-current": name === active ? "page" : null }, label)),
    );
    mount(
      els.controls,
      h(
        "label",
        null,
        "Dataset ",
        h(
          "select",
          { "aria-label": "Dataset", onChange: (e) => { state.datasetId = e.target.value; state.opp.offset = 0; render(); } },
          state.datasets.map((d) => h("option", { value: d.dataset_id, selected: d.dataset_id === state.datasetId }, d.name)),
        ),
      ),
      h(
        "label",
        null,
        "Method ",
        h(
          "select",
          { "aria-label": "Estimation method", onChange: (e) => { state.method = e.target.value; render(); } },
          [["covariate_cond", "Standard"], ["fraction_aware", "Sell-out timing (experimental)"]].map(([v, l]) => h("option", { value: v, selected: v === state.method }, l)),
        ),
      ),
    );
    const ds = current();
    mount(els.sim, ds && ds.is_synthetic ? h("p", { class: "sim-banner" }, "Simulated data: these figures are not real-world revenue impact.") : null);
  }

  function showError(err) {
    const message = err instanceof ApiClientError ? err.message : "Something went wrong: " + String(err?.message ?? err);
    setBanner(message);
    mount(els.app, h("p", { class: "muted" }, "Nothing to show."));
  }

  async function dataView(my) {
    const quality = state.datasetId ? await api.quality(state.datasetId) : null;
    if (my !== token) return;
    mount(
      els.app,
      views.data({
        datasets: state.datasets,
        selectedId: state.datasetId,
        quality,
        uploadResult: state.uploadResult,
        busy: state.busy,
        onSelect: (id) => { state.datasetId = id; render(); },
        onDelete: async (d) => {
          if (!env.confirm(`Delete "${d.name}" and its stored files? This cannot be undone.`)) return;
          try {
            await api.remove(d.dataset_id);
            state.uploadResult = null;
            await loadDatasets();
          } catch (err) {
            setBanner(err.message);
          }
          render();
        },
        onUpload: upload,
      }),
    );
  }

  async function upload({ name, tier, file, synthetic }) {
    if (!name || !file) {
      state.uploadResult = { kind: "error", message: "Enter a name and choose a CSV file." };
      render();
      return;
    }
    state.busy = true;
    state.uploadResult = null;
    render();
    try {
      const out = await api.upload(name, tier, file, synthetic);
      state.datasetId = out.dataset.dataset_id;
      state.uploadResult = { kind: "ok", message: `Uploaded "${out.dataset.name}": ${formatRows(out.dataset.n_rows)} rows.` };
      await loadDatasets();
    } catch (err) {
      const issues = [...(err.body?.quality?.errors ?? []), ...(err.body?.quality?.warnings ?? [])];
      state.uploadResult = { kind: "error", message: err.message, issues };
    }
    state.busy = false;
    render();
  }

  const formatRows = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ",");

  async function render() {
    const my = ++token;
    setBanner("");
    const route = parseRoute(env.getHash());
    renderChrome(route);
    try {
      if (route.name === "data" || !state.datasetId) {
        await dataView(my);
        return;
      }
      mount(els.app, h("p", { class: "muted", role: "status" }, "Loading…"));
      const id = state.datasetId;
      let node;
      let slot = null;
      if (route.name === "overview") {
        const [summary, series, leakage] = await Promise.all([
          api.summary(id, state.method),
          api.timeseries(id, state.method, state.granularity),
          api.leakage(id, state.method),
        ]);
        slot = h(
          "div",
          { class: "explanation-slot", "aria-live": "polite" },
          h("p", { class: "muted small", role: "status" }, "Writing the plain-language summary…"),
        );
        node = views.overview({ summary, series, leakage, slot, granularity: state.granularity, onGranularity: (g) => { state.granularity = g; render(); } });
      } else if (route.name === "opportunities") {
        const query = { method: state.method, sort: state.opp.sort, store_id: state.opp.store_id, sku_id: state.opp.sku_id, limit: PAGE_SIZE, offset: state.opp.offset };
        const list = await api.opportunities(id, query);
        node = views.opportunities({
          list,
          query: state.opp,
          onQuery: (q) => { Object.assign(state.opp, q); render(); },
          onOpen: (store, sku) => env.setHash(`opportunities/${encodeURIComponent(store)}/${encodeURIComponent(sku)}`),
        });
      } else {
        const detail = await api.detail(id, route.store, route.sku, state.method);
        node = views.detail({ detail, onBack: () => env.setHash("opportunities") });
      }
      if (my === token) mount(els.app, node);
      if (slot && my === token) {
        // Supplementary and possibly slow (a language model may write it): the page is already
        // showing, so fill the slot afterwards; if it fails the overview simply goes without it.
        try {
          const explanation = await api.explanation(id);
          if (my === token) mount(slot, views.explanationCard(explanation));
        } catch {
          if (my === token) mount(slot);
        }
      }
    } catch (err) {
      if (my === token) showError(err);
    }
  }

  env.onHashChange(render);
  try {
    await loadDatasets();
  } catch (err) {
    showError(err);
    return { render, state };
  }
  await render();
  return { render, state };
}

function browserEnv() {
  return {
    document,
    fetch: (...args) => fetch(...args),
    confirm: (message) => window.confirm(message),
    getHash: () => window.location.hash,
    setHash: (hash) => { window.location.hash = hash; },
    onHashChange: (cb) => window.addEventListener("hashchange", cb),
  };
}

if (typeof document !== "undefined" && typeof window !== "undefined") {
  main(browserEnv());
}
