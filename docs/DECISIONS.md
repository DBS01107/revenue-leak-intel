# Decision log

Decisions D1-D13 come from the project charter (draft v0.1). D14 onward were made during
implementation. "Provisional" means we expect to revisit it when real data arrives.

| ID | Decision | Why | Status |
|---|---|---|---|
| D1 | Core problem v1: revenue lost to stockouts (censored demand), with calibrated uncertainty, avoidable vs unavoidable | Sharpest well-defined problem with testable ground truth in simulation | Accepted, refined by D22 (avoidable/unavoidable split not built yet) |
| D2 | Churn and pricing out of v1 | Scope control | Accepted, see D22 for what "out of v1" means |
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
| D21 | FreshRetailNet-50K is the first public benchmark file (method validity only), through `atlas.ingest.frn`; the adapter infers the stockout encoding from the file's own count column and refuses on doubt; profile first, descriptive run second, no accuracy claims | Only public data found with verified stockout labels; it is perishables (see D13), normalised, and has no price or on-hand | Accepted; see `docs/DATASET_ASSESSMENT.md` |
| D22 | Atlas is revenue leakage intelligence: expected revenue, gap, causes, attribution, suggested actions. Stockout is the first cause module, not the whole product. v1 quantifies stockout only; the architecture and roadmap are organised for several causes; a second cause is chosen later by what data and simulation can support | The product goal is to find where revenue was lost versus expectation, why, and what to do. Quantifying one cause in v1 keeps the final submission achievable. Options considered: (a) broaden v1 to include a second cause now (more ambitious, higher risk of unvalidated claims); (b) stockout-only v1 inside a leakage architecture (chosen) | Accepted; see `docs/LEAKAGE_MODEL.md`. Would change if real data arrives early or a second cause proves cheap to validate |
| D23 | The v0 gap table (`atlas.leakage`) reports expected vs actual revenue with the stockout estimate and an "unexplained" remainder, at period level only. Unexplained is a screening signal (z-style alert per store-SKU period), not a currency estimate, and carries no calibration claim. Thin periods (under 5 expected units) get no z | Evaluation (FINDINGS section 7) shows the baseline runs 4-6% low, which dominates the unexplained total; alerts are specific but insensitive. Options: (a) hide the gap until the baseline is fixed; (b) ship it as a labelled screening signal (chosen); (c) fleet-relative scoring (tested ad hoc, not clearly better) | Accepted. Would change if a baseline with bias under 1% that tracks level changes is found (D14) or if store-wide scenarios show good detection |
| D24 | v1 quantifies and serves the stockout cause only. Non-stockout causes are not estimated, alerted or shown as amounts from the local-window baseline; the gap table stays an internal experimental module. The roadmap item for a second cause is gated on a baseline that is not contaminated by the event (peer-based across stores, or prior-year) | FINDINGS sections 7 and 8: the baseline is 4-6% low, unexplained is a bias read-out, and a 30% store-wide dip over 14 days is flagged in at most 28% of shocked periods. Options: (a) show gap and alerts anyway with caveats (risks false confidence); (b) keep the framing and architecture, serve only stockout plus an honest "not assessed" for other causes (chosen); (c) build a peer-based baseline now (time-boxed research, next) | Accepted. Would change if a peer-based or prior-year baseline detects 30% dips reliably |

## Research questions and status

| RQ | Question | Status |
|---|---|---|
| Primary | How accurate and well-calibrated can stockout lost revenue be estimated from daily observational data, and how sensitive to baseline assumptions? | Measured in simulation only (FINDINGS §1-§4) |
| RQ1 | Does a censoring-aware estimator beat naive ones? | Supported in simulation (bias −34.9% → −5.4%) |
| RQ2 | Are intervals calibrated, including under shifts? | Measured; store-SKU intervals under-cover and totals miss because of bias; repaired provisionally (D16) |
| RQ3 | Does uncertainty-aware prioritisation beat naive ranking? | **Not tested yet** (the API offers a conservative sort; no decision-level test) |
| RQ4 | Does the ranking match what operators act on? | **Not tested yet** (needs operator interviews) |
