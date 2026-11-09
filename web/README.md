# Atlas web UI

A small, **zero-build** front end: plain ES modules, no npm install, no bundler. The API server
serves it at `/`, so one command runs everything:

```bash
python -m atlas.api --config configs/baseline.yaml      # then open http://127.0.0.1:8000/
python -m atlas.api --no-demo --data-dir data/store     # empty, with uploads persisted
python -m atlas.api --config configs/baseline.yaml --no-web   # API only
```

## Screens

- **Overview**: an "In plain language" card (from `/v1/datasets/{id}/explanation`: cited sentences and the facts behind them; loaded after the rest of the page because a model may take seconds, and simply left out if that request fails), then "Where revenue is lost" (one card per leakage mechanism from `/v1/datasets/{id}/leakage`;
  unmeasured causes show "Not assessed", never a number), then stockout KPIs (lost revenue, units, margin, stockout days, low-confidence share), a trend chart with the
  estimated range, and the notes the API returns (including "Simulated data").
- **Opportunities**: ranked store-SKUs; sort by best estimate (default) or "most certain first" (lower bound; not a better ranking, see D28); filter by store/SKU; drill into a daily chart.
- **Data**: datasets, data-quality report, CSV upload (contract columns), delete for uploaded datasets.

## Layout

| File | Role |
|---|---|
| `index.html`, `styles.css` | Shell and styles (light/dark; no inline styles or scripts) |
| `js/h.js` | DOM builder that only creates text nodes, never `innerHTML` |
| `js/api.js` | Fetch wrapper and typed errors for each endpoint |
| `js/format.js` | Number/label formatting (pure) |
| `js/charts.js` | Chart geometry: scales, ticks, SVG paths (pure) |
| `js/views.js` | Turns API responses into DOM |
| `js/app.js` | Router (`#overview`, `#opportunities`, `#opportunities/<store>/<sku>`, `#data`) and state |
| `tests/` | Node tests, including a smoke test running the real app against `api/fixtures/` on a fake DOM |

## Tests

```bash
cd web && node --test        # Node 20+; nothing to install
```

The smoke test uses the example responses in `../api/fixtures/`, so if you change the API, regenerate
them (`python -m atlas.api --config configs/baseline.yaml --export-fixtures api/fixtures`) and re-run.
These tests run the real code under a fake DOM; **they are not a substitute for looking at the page in a browser.**

## Rules for this UI

- Never show a bare number: show the range next to every estimate.
- Always show the notes/caveats and the simulated-data banner when `is_synthetic` is true.
- Never build markup from strings (`innerHTML`); use `h()`. Uploaded dataset names are untrusted.
- Keep the Content-Security-Policy intact (see `src/atlas/api/static.py`): same-origin scripts and styles only.

## Replacing it with a framework

The contract is `api/openapi.yaml`; nothing in the API depends on this UI. A React/Next.js app can
replace `web/` without backend changes. Keep the rules above.
