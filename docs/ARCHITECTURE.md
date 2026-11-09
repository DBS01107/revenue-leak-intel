# Architecture

## Data flow

```mermaid
flowchart LR
  P[Partner CSV export] -->|atlas.ingest: map and check| C[Contract observations]
  S[Simulator] -->|observations only| C
  S -. sealed ground truth .-> E[atlas.evaluation]
  C --> V[atlas.contract: validate]
  V --> ES[atlas.estimators: lost-sales methods]
  ES --> SV[atlas.api.service: money, intervals, confidence]
  SV --> A[HTTP API /v1 and web UI]
  ES --> E
```

Two tracks use the same estimators: the **product path** (top row) serves operators, and the
**evaluation path** compares estimates against the simulator's hidden truth.

## Direction: several causes of leakage

Atlas is revenue leakage intelligence; today only the stockout cause is implemented. The target
shape (expected revenue, gap, one module per cause, attribution with a residual, suggested
actions) is in [LEAKAGE_MODEL.md](LEAKAGE_MODEL.md). The diagram above shows what exists now.

## Concepts

- **Store-SKU-day panel.** The canonical grain. Missing row = unknown, never zero.
- **Data contract tiers.** T1 sales/price/promo/assortment; T2 + `on_hand_end_of_day`
  (optional `in_stock_fraction`); T3 + `units_received`, `unit_cost`. Observations and estimates
  live in separate tables.
- **Flagged day (how a stockout is detected).** A stockout is detected on a day with end-of-day stock of zero. Many flagged days had no unmet demand
  (detection precision about 0.44 in simulation), so estimates are expectations, not counts.
- **Censored demand.** Sales cannot exceed stock, so on flagged days we only know demand was at
  least what sold. The estimator uses E[D | D ≥ sold] − sold under a negative binomial.
- **Accounting layers.** The charter separates observed decline, estimated shortfall, suspected
  mechanism, attributable impact, potentially recoverable, realized recovery and net benefit. v1
  implements only the *estimated shortfall* (lost units, revenue, margin) and never mixes layers.
- **Sealed truth.** Ground truth (`true_*` columns, `truth.parquet`) is read only by
  `atlas.evaluation`.

## Modules

| Package | Responsibility | Notes |
|---|---|---|
| `atlas.contract` | `validate_observations(df, tier)` → report with errors and warnings | Duplicate keys, nulls, negatives, gaps, stock-balance mismatch |
| `atlas.simulator` | Seeded YAML-configured world: gamma-Poisson demand, weekday/yearly/promo effects, periodic-review inventory with lead time and supply failures | Optional `level_drift_sigma` stress knob; emits observations plus sealed truth |
| `atlas.estimators` | `panel.py` reshapes to arrays; `baselines.py` method ladder and `METHODS`; `censoring.py` negative-binomial conditional expectation (own lgamma, no SciPy); `covariates.py` weekday/promo model; `regression.py` experimental level models | Never imports evaluation; never reads `true_*` |
| `atlas.leakage` | `gap.py`: `build_gap` (expected vs actual revenue per store-SKU-day, stockout share, unexplained remainder; local or experimental peer baseline) and `aggregate_gap` (period/store/SKU totals; thin periods get no z); `peer.py` (experimental peer baseline); `alerts.py` (experimental combined-z screening) | Never reads `true_*`; tested |
| `atlas.evaluation` | `leakage` and `leakage_scope` (score the gap table against the true decomposition, per store-SKU and for store-wide or SKU-wide causes), `harness` (run methods across worlds), `metrics`, `calibrate` (7 stress scenarios), `diagnose` (level-bias analysis), `api_intervals` (coverage of served intervals) | Only package allowed to read truth |
| `atlas.ingest` | `apply_mapping`, `suggest_mapping`, `detect_date_format`, `detect_number_format`, `resolve_number_format`, `sniff_delimiter`, CLI | Never guesses (dates, numbers, delimiters); transaction lines aggregate only on request; every assumption is reported |
| `atlas.api` | `service.py` routes and builds responses; `mechanisms.py` lists leakage mechanisms and why each is or is not assessed; `uncertainty.py` interval policy; `server.py` and `static.py` stdlib HTTP; `contract_check.py` validates responses against `api/openapi.yaml` | Framework-free so a FastAPI wrapper is thin |
| `atlas.explain` | `facts.py` collects the only facts an explanation may use, from the served API; `narrate.py` writes a deterministic cited explanation; `verify.py` rejects any sentence with no citation, an unknown fact, a number its cited facts lack, an estimate not called one, or a banned certainty word; `llm.py` optionally lets a language model write the text (facts only, output verified, template fallback); `retrieval.py` searches the project docs (BM25, extractive) | Never reads `true_*`; the model never produces numbers; off by default; served by the API as `/explanation` (template by default; a model only when the server is started with `--explain-model`, D31) |
| `web/` | Static ES modules served by the API server | See `web/README.md` |

## Interfaces

- **API contract first.** `api/openapi.yaml` is the source of truth. Tests validate real
  responses against it with a dependency-free checker. `api/fixtures/` holds example responses
  generated from the same code.
- **Estimate object.** Every number the API returns is `{value, sd, lower, upper, interval_level,
  interval_basis}`. The interval policy (`atlas/api/uncertainty.py`) inflates the posterior sd by
  1.25 and adds a 10% model-error term. **Both constants are provisional**: chosen on the same
  simulated scenarios they are checked against.
- **Confidence labels.** `high`/`medium`/`low` from interval width, sales velocity and
  stockout-day count, with machine-readable reasons.

## Request lifecycle (`GET /v1/datasets/{id}/opportunities`)

1. `server.py` parses the URL and calls `service.handle_request`.
2. `Dataset.estimates(method)` runs the estimator once per method and caches the daily table,
   joined to observed price and cost.
3. Series are aggregated: sums of lost units/revenue, sd as the root of summed variances,
   then `make_estimate` applies the interval policy.
4. Rows are ranked, paginated and returned with caveats (including the synthetic-data notice).

## How to extend

- **New estimator:** see CONTRIBUTING. Add the name to `METHODS`, to `METHOD_INFO` in
  `service.py`, and to the `method` enum in `openapi.yaml`.
- **New data source:** write a mapping in `atlas.ingest` (or an adapter that outputs contract
  observations). Do not add source-specific code to estimators.
- **Persistence:** `DatasetStore` currently keeps datasets in memory and uploaded ones as CSV under
  `--data-dir`. A database or parquet store can replace it behind the same methods.

## Known limitations

- One real-world gap dominates everything else: **no real retailer data yet**.
- The estimator is biased low in simulation (about −5% overall, about −15% for slow movers);
  the API's ranges include an allowance for that, but it is a stop-gap.
- The stdlib server has no authentication, TLS or rate limiting. Run it locally or behind a
  trusted proxy only.
- Daily grain only; stockout detection is day-level.
