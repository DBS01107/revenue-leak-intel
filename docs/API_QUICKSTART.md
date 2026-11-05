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
| `/v1/datasets/{id}/leakage` | revenue leakage **by mechanism**: what is quantified and what is not assessed (works for any tier) |
| `/v1/datasets/{id}/summary` | headline cards for the stockout mechanism: lost revenue/units/margin with intervals |
| `/v1/datasets/{id}/timeseries?granularity=week` | trend chart (observed vs lost revenue) |
| `/v1/datasets/{id}/opportunities?sort=&limit=&offset=&store_id=&sku_id=` | ranked table |
| `/v1/datasets/{id}/opportunities/{store}/{sku}` | drill-down: daily series for one store-SKU |
| `/v1/datasets/{id}/quality` | data-contract validation report |

## Leakage by mechanism (API 0.2)

`GET /v1/datasets/{id}/leakage` returns one `MechanismResult` per leakage cause. Today only
`stockout` is `quantified` (tier 2+ data). Every other cause is `not_assessed` with a `reason_code`:
`data_tier_insufficient` (the dataset lacks the columns) or `no_validated_method` (Atlas has no method
that passed testing; see `docs/FINDINGS.md` sections 7-8).

- **Not assessed means not measured. It is never zero.** Its amounts are `null`; do not render a number,
  a zero, or a bar for it.
- `accounting_layer` says what kind of number an amount is (`estimated_shortfall` today).
- `suggested_actions` are things for a person to investigate, not commands.
- `mechanism_id` is an open set: show unknown ids generically instead of failing.

### Changes in 0.2.0 (additive: 0.1 clients keep working)

- New endpoint `/v1/datasets/{id}/leakage`.
- New required field `mechanism` (always `"stockout"` for now) on the summary, timeseries,
  opportunities and opportunity-detail responses.
- `api_version` is `0.2.0`. No field was removed, renamed or re-typed, and no number changed.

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

## Upload and persistence (v0.2)

Run with persistence and no demo data:

    python -m atlas.api --no-demo --data-dir data/store --port 8000

Upload a CSV of contract observations (tier 1, 2 or 3 columns; one contiguous daily range per store-SKU):

    curl -X POST "http://127.0.0.1:8000/v1/datasets?name=Pilot%20Store&tier=3" \
         -H "Content-Type: text/csv" --data-binary @observations.csv

- `201` -> `{dataset, quality}`; the dataset is real (`is_synthetic: false`) and survives restarts.
- `422 contract_violation` -> body includes the full `quality` report (what to fix).
- `422 unsupported_shape` -> e.g. missing dates; v1 rejects gaps rather than guessing.
- `409 dataset_exists` (same file uploaded twice), `413` (over 50 MB).
- Tier 1 uploads are accepted but estimates return `422 tier_insufficient` (need stock data).
- `DELETE /v1/datasets/{id}` removes an uploaded dataset and its stored files.

## Importing a partner's file (v0.3)

Real exports rarely use our column names. The offline tool checks a file and writes a
contract-ready CSV; nothing touches the server until you upload.

    cd ~/Desktop/projects/atlas/revenue-leak-intel
    # 1. propose a mapping from the header and write a skeleton to edit
    python -m atlas.ingest suggest partner.csv --tier 2 --write mapping.json
    # 2. open mapping.json and fix any wrong columns. date_format is filled in when the dates are
    #    unambiguous; if suggest prints DATE FORMAT: ambiguous, ask the retailer whether dates are
    #    day/month or month/day, then set "date_format" (e.g. "%d/%m/%Y"). Check refuses to guess.
    # 3. check it; --out writes the mapped contract CSV if (and only if) it can be imported
    python -m atlas.ingest check partner.csv --mapping mapping.json --tier 2 --out mapped.csv
    # 4. upload exactly as before
    curl -s -X POST "http://127.0.0.1:8000/v1/datasets?name=Pilot&tier=2" \
      -H "Content-Type: text/csv" --data-binary @mapped.csv | python -m json.tool

`check` prints rows in/out, dropped rows, every assumption (for example "list_price derived"),
the data-quality report and `can import: YES/NO`. Exit code 0 = importable, 1 = not, 2 = bad mapping.

`mapping.json` fields: `columns` (contract field -> source column), optional `date_format`
(Python strptime), `number_format`, `aggregate`, and `fill_missing_days`: `reject` (default) or
`zero_sales`. Use `zero_sales`
only if the retailer confirms an absent row means no sales; it is listed as an assumption.
Unmapped optional fields (price, discount, promo, assortment) are derived or defaulted, and
each is listed under assumptions. The API also accepts `mapping=<url-encoded JSON>` and
`dry_run=true` on `POST /v1/datasets`, and `POST /v1/imports/suggest`, for the frontend.

### Number formats, delimiters and transaction exports (API 0.3)

The importer never guesses how to read a number (D19, D27):

- **Delimiter.** Read from the header line: comma, semicolon, tab or pipe, whichever occurs most.
  A tie is refused. Semicolon files (the European spreadsheet default) and a leading byte-order
  mark are fine.
- **Number format.** `us` is `1,234.50`; `eu` is `1.234,50`. With no `number_format` set, it is
  detected: `12,50` is a decimal comma (thousands groups have exactly three digits), `1,234,567`
  and `1,234.50` are US. A file where it cannot be told, for example only `1,234` and `2,500`, is
  **refused** with a message asking you to set `number_format`; so is a file that mixes both.
  Detected decimal commas are listed under assumptions. A value that does not fit the format is
  dropped and counted, never silently corrected (`12,50` read as US is dropped, not 1250).
- **Transaction lines.** If each row is a sale line (several per store, SKU and day, with returns as
  negative quantities), set `"aggregate": "sum_by_day"` for a tier 1 import. Only store, SKU, date,
  units and revenue may be mapped then, because price, discount and promo cannot be summed. The
  report lists the line count and the returns netted off. Without it, repeated days are rejected
  and the report carries a hint pointing here.
- **Simulated files.** Add `synthetic=true` to the upload (or tick the box in the Data screen) so
  the app labels the numbers as simulated. Uploads are otherwise treated as real.

## Web UI

`python -m atlas.api --config configs/baseline.yaml` also serves the web UI at
`http://127.0.0.1:8000/` (see `web/README.md`). Use `--no-web` for API only.
