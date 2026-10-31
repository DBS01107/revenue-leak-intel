# Atlas API quickstart (v0.1, for the frontend)

The contract is `api/openapi.yaml` (OpenAPI 3.1). Example responses are in `api/fixtures/`.
Build against the fixtures first; switch to the live server when you want real query behaviour.

## Run the demo server (simulated data, read-only)

    cd ~/Desktop/projects/atlas/revenue-leak-intel
    python -m atlas.api --config configs/baseline.yaml --port 8000

Starts in a few seconds (it simulates one world, then serves it). CORS is open for local dev.
Dataset id: `demo-baseline`. Try: `http://127.0.0.1:8000/v1/datasets/demo-baseline/summary`.

Regenerate fixtures after a contract change:

    python -m atlas.api --config configs/baseline.yaml --export-fixtures api/fixtures

## Endpoints (all GET)

| Path | Use it for |
|---|---|
| `/v1/health`, `/v1/methods`, `/v1/datasets` | app shell, method info, dataset picker |
| `/v1/datasets/{id}/summary` | headline cards: lost revenue/units/margin with intervals |
| `/v1/datasets/{id}/timeseries?granularity=week` | trend chart (observed vs lost revenue) |
| `/v1/datasets/{id}/opportunities?sort=&limit=&offset=&store_id=&sku_id=` | ranked table |
| `/v1/datasets/{id}/opportunities/{store}/{sku}` | drill-down: daily series for one store-SKU |
| `/v1/datasets/{id}/quality` | data-contract validation report |

## Rules the UI must follow

1. **Never show a bare number.** Every estimate is an `Estimate` (`value`, `lower`, `upper`);
   show the range or an uncertainty cue next to the value.
2. **Show `caveats` and `is_synthetic`.** If `is_synthetic` is true, label the whole screen
   "Simulated data". Synthetic figures are never real-world impact.
3. **Show `confidence`** on each opportunity (`high`/`medium`/`low`) and surface
   `confidence_reasons` (for example `slow_mover`) on hover or in the drill-down.
4. **`lost_margin` can be `null`** (dataset has no unit cost). Hide the margin UI then.
5. **Ranking:** default is by point estimate; offer "conservative" (`sort=lost_revenue_lower`).
6. **Intervals are provisional** (`interval_basis: normal_provisional`). Do not call them
   "90% guaranteed". Say "estimated range".
7. Errors are `{"error": {"code", "message"}}` with a 4xx/5xx status.

## Known limits of v0.1

Read-only; one demo dataset; no upload, auth or recommended actions yet. Currency is not
labelled. Estimates cover revenue lost to stockouts only (no churn, pricing or substitution).
