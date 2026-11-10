# Atlas: revenue leakage intelligence

Atlas finds where a retailer's revenue fell short of what it should have been, works out the
likely reasons, and points to what is worth fixing first. It is decision support: a human decides
what to do; Atlas never takes actions. Stockouts are the first cause Atlas quantifies; the
design is built so other causes of leakage can be added (see
[docs/LEAKAGE_MODEL.md](docs/LEAKAGE_MODEL.md)).

> **Status: early alpha.** Built as a final-year engineering project that is also meant to become a
> real product. There is **no real retailer data yet**. Every number in this repository comes from
> a simulator and must never be presented as real-world revenue impact. Uncertainty ranges are
> provisional.

## The problem in one paragraph (first cause: stockouts)

When a product sells out, sales stop, so the sales history under-states demand ("censored demand").
Naively comparing sales before and after a stockout therefore misses a lot of lost revenue, and
worse, stockout days are exactly the days with unusually high demand. Atlas models this
explicitly (a negative-binomial demand model conditioned on the sell-out) and reports lost units,
revenue and margin per store-SKU with a range and a confidence label.

Scope of v1: stockout is the only cause that is quantified. Other causes are on the roadmap, not
built. Not planned for v1: churn, price optimisation, cannibalisation, autonomous actions, online
learning, multi-tenancy.

## Try it in five minutes

Requires Python 3.11+.

```bash
git clone https://github.com/DBS01107/revenue-leak-intel.git
cd revenue-leak-intel
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest                                   # the full suite should pass
python -m atlas.api --config configs/baseline.yaml
```

Then open **http://127.0.0.1:8000/**. The server simulates one retail world (about 5 stores × 50
SKUs × a year) and serves the web UI plus the JSON API from it. You will see a "Simulated data"
banner: that is deliberate.

Other things to try:

| Goal | Command |
|---|---|
| Compare estimators against sealed ground truth | `python -m atlas.evaluation --config configs/baseline.yaml --seeds 20 --out results/my_run.csv` |
| Score the expected-revenue gap table against truth (with a non-stockout cause) | `python -m atlas.evaluation.leakage --config configs/baseline.yaml --seeds 10 --out results/my_leakage.csv` |
| Score store-wide and SKU-wide causes against truth | `python -m atlas.evaluation.leakage_scope --config configs/baseline.yaml --seeds 10 --out results/my_scope.csv` |
| Stress-test interval coverage (7 scenarios) | `python -m atlas.evaluation.calibrate --config configs/baseline.yaml --seeds 10` |
| Serve the API with model-written explanations (opt-in; needs a key and a provider, see the quickstart) | `python -m atlas.api --config configs/baseline.yaml --explain-model MODEL` |
| Explain the demo findings in plain language, with citations | `python -m atlas.explain --config configs/baseline.yaml` (add `--ask "what does not assessed mean"` to search the docs instead) |
| Generate a dataset to disk | `python -m atlas.simulator --config configs/baseline.yaml --out data/baseline` |
| Check a partner's CSV against the contract | `python -m atlas.ingest suggest file.csv --tier 2 --write mapping.json` then `python -m atlas.ingest check ...` |
| Run the web UI tests (needs Node 20+) | `cd web && node --test` |

Use `--out` on evaluation commands so you do not overwrite the recorded results in `results/`.

## How it fits together

```
partner CSV --(atlas.ingest)--> contract observations --(atlas.contract validates)-->
   estimators --(atlas.api.service: money, intervals, confidence)--> HTTP API + web UI
simulator --> observations (what a retailer would give us)
          \--> sealed truth --> atlas.evaluation ONLY (estimators can never see it)
```

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the module map and rules.

## Repository map

| Path | What is there |
|---|---|
| `src/atlas/contract/` | The data contract: tiers 1-3, validation report |
| `src/atlas/simulator/` | Configurable, seeded retail simulator with sealed ground truth |
| `src/atlas/estimators/` | Stockout detection and the ladder of lost-sales estimators |
| `src/atlas/leakage/` | Expected-revenue baseline and gap table (observed data only; v0) |
| `src/atlas/evaluation/` | Harness, calibration, diagnostics: the only code allowed to read truth |
| `src/atlas/ingest/` | Map a partner export onto the contract, with a report of every assumption |
| `src/atlas/api/` | Service layer, uncertainty policy, stdlib HTTP server |
| `api/openapi.yaml`, `api/fixtures/` | The API contract and example responses |
| `web/` | Zero-build web UI (plain ES modules) |
| `frontend/` | Planned: React + TypeScript product front end, generated from [docs/BOLT_PROMPT.md](docs/BOLT_PROMPT.md) and then integrated (not in the repo yet) |
| `configs/` | Simulator scenario configs |
| `docs/` | Architecture, decisions, findings, API quickstart, partner data request, dataset assessment |
| `tests/` | pytest suite |

## Key ideas

- **Data contract, three tiers.** T1 sales, price, promo, assortment. T2 adds end-of-day stock
  (needed to detect stockouts). T3 adds deliveries and unit cost (needed for margin). A missing row
  means *unknown*, never zero.
- **Sealed truth.** Only `atlas.evaluation` may read the simulator's ground truth; a test scans the
  estimator source to enforce it. Twice a simulator leak made an estimator look falsely perfect,
  so this rule is not negotiable.
- **Estimator ladder.** Each method adds one idea: `naive_all` → `drop_censored` →
  `censored_cond` → `covariate_cond` (v1 default) → `fraction_aware` (experimental).
- **Honest numbers.** Every estimate has a range; every response says whether the data is
  synthetic; each store-SKU carries a confidence label.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): modules, data flow, how to extend
- [docs/FINDINGS.md](docs/FINDINGS.md): what we measured, with the command that reproduces each result
- [docs/DECISIONS.md](docs/DECISIONS.md): the decision log
- [docs/API_QUICKSTART.md](docs/API_QUICKSTART.md): run the server, upload and import data
- [docs/PARTNER_DATA_REQUEST.md](docs/PARTNER_DATA_REQUEST.md): what we ask a pilot retailer for
- [docs/LEAKAGE_MODEL.md](docs/LEAKAGE_MODEL.md): what Atlas is, how causes plug in, what exists today
- [docs/STATUS.md](docs/STATUS.md): plain-language page on what is validated and what is not
- [docs/DATASET_ASSESSMENT.md](docs/DATASET_ASSESSMENT.md): public datasets for the benchmark track (what is verified, what is not)
- [web/README.md](web/README.md): the web UI
- [docs/BOLT_PROMPT.md](docs/BOLT_PROMPT.md): the brief and phase prompts for generating the new front end
- [CONTRIBUTING.md](CONTRIBUTING.md): how to contribute

## License

Not yet chosen. Please open an issue before sending large contributions; a licence will be added
before outside contributions are merged.
