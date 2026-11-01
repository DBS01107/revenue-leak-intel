# Decision log

Decisions D1-D13 come from the project charter (draft v0.1). D14 onward were made during
implementation. "Provisional" means we expect to revisit it when real data arrives.

| ID | Decision | Why | Status |
|---|---|---|---|
| D1 | Core problem v1: revenue lost to stockouts (censored demand), with calibrated uncertainty, avoidable vs unavoidable | Sharpest well-defined problem with testable ground truth in simulation | Accepted (avoidable/unavoidable split not built yet) |
| D2 | Churn and pricing out of v1 | Scope control | Accepted |
| D3 | No autonomous actions; human in the loop | Trust and safety | Accepted |
| D4 | Two evaluation tracks: public benchmark (method validity) and partner data (product validity) | Simulated results alone are not evidence | Accepted (neither track has run on real data yet) |
| D5 | Data contract is first-class, with three tiers | Real data is messy; make requirements explicit | Accepted |
| D6 | Plan by exit criteria, not calendar dates | Honest scheduling | Accepted |
| D7 | Configurable simulator with sealed ground truth and stress scenarios | Only way to measure error before real data | Accepted |
| D8 | Synthetic results never presented as real-world impact | Integrity | Accepted, enforced in API responses and UI |
| D9 | Neural networks are a stretch goal only | Interpretability and effort | Accepted |
| D10 | OpenAPI contract before models; simulator-backed mocks for the frontend | Parallel work | Accepted, done |
| D11 | Partner outreach starts now | Real data is the bottleneck | Accepted; see `docs/PARTNER_DATA_REQUEST.md` |
| D12 | Canonical grain: store × SKU × day (+ optional in-stock fraction) | Matches typical retail exports | Accepted |
| D13 | General retail first, not perishables | Simpler dynamics | Accepted |
| D14 | Park level-model research (regression, cross-fit, local multiplier) | No model cleared both the bias and tracking tests under baseline and drift; see FINDINGS §5 | Accepted; revisit with real data |
| D15 | `covariate_cond` is the v1 default estimator; `fraction_aware` is experimental; EM variants are research-only | Best bias and robustness; `fraction_aware` breaks when arrival timing is wrong | Accepted |
| D16 | Interval policy: sd × 1.25 plus a 10% model-error term, 90% normal interval, labelled `normal_provisional` | Posterior sd was too small and the total's error is systematic bias | **Provisional**: chosen in-sample on simulated scenarios |
| D17 | Stdlib HTTP server for now; FastAPI deferred until a deployment needs auth, TLS or concurrency | No infrastructure without a concrete need; service layer is framework-free | Accepted |
| D18 | Uploaded datasets persist as CSV plus a small meta file | Simple, inspectable, testable everywhere | Provisional (parquet later) |
| D19 | The importer never guesses: ambiguous dates are refused, missing days are never zero-filled unless explicitly requested, and every assumption is reported | Wrong silent assumptions corrupt estimates | Accepted |
| D20 | Zero-build web UI served by the API server; no `innerHTML`; strict CSP; the contract lets a React app replace it later | Works offline, no toolchain, safe by construction | Accepted |

## Research questions and status

| RQ | Question | Status |
|---|---|---|
| Primary | How accurate and well-calibrated can stockout lost revenue be estimated from daily observational data, and how sensitive to baseline assumptions? | Measured in simulation only (FINDINGS §1-§4) |
| RQ1 | Does a censoring-aware estimator beat naive ones? | Supported in simulation (bias −34.9% → −5.4%) |
| RQ2 | Are intervals calibrated, including under shifts? | Measured; store-SKU intervals under-cover and totals miss because of bias; repaired provisionally (D16) |
| RQ3 | Does uncertainty-aware prioritisation beat naive ranking? | **Not tested yet** (the API offers a conservative sort; no decision-level test) |
| RQ4 | Does the ranking match what operators act on? | **Not tested yet** (needs operator interviews) |
