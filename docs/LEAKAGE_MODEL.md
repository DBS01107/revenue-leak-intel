# Leakage model: what Atlas is and how it grows

Atlas is **revenue leakage intelligence**. It looks for where revenue fell short of what a
retailer should have expected, works out the reasons, and suggests what to look at or do next.
A human decides; Atlas never acts (D3). Stockouts are one cause of leakage, not the product
(D22). Today only the stockout cause is quantified, and everything below says which parts exist
and which are design intent.

## The model

```
observations ──> expected revenue ──> gap ──> mechanism modules ──> attribution ──> actions
 (contract)      (counterfactual)   (expected    (one per cause)     (with overlap     (human-reviewed
                                     - actual)                       rules and a       suggestions)
                                                                     residual)
```

1. **Expected revenue.** (v0 exists; see FINDINGS section 7.) What the store-SKU-day would have sold under normal conditions
   (available, no unusual disruption). This is a counterfactual, so it is never observed and
   must be estimated. Every mechanism depends on it, so its quality caps everything downstream.
2. **Gap.** Expected minus actual. Positive gaps are leakage candidates. Negative gaps (sold more
   than expected) are kept and shown, not clipped, so totals are not biased upward.
3. **Mechanism modules.** Each module tests one cause (for example stockout) and returns an
   estimate of how much of the gap that cause explains, with an interval, a confidence label,
   the evidence used, and the data tier it needs.
4. **Attribution.** Modules can claim the same gap (a stockout during a promotion). Overlap rules
   decide who gets what, nothing is counted twice, and whatever no module explains is reported
   as **unexplained**, never hidden or spread across causes.
5. **Actions.** Each attributed loss maps to a suggested investigation or fix with a rough value
   range and a recovery caveat (not all lost sales are recoverable). These are suggestions for a
   person to review, not commands.

## Accounting layers (from the charter) and where we are

| Layer | Meaning | Status |
|---|---|---|
| Observed decline | Actual revenue versus a reference | not built |
| Estimated shortfall | Expected minus actual from a model | v0 gap table (`atlas.leakage`); baseline biased low by 4-6% in simulation |
| Suspected mechanism | Which causes plausibly apply | stockout detection only |
| Attributable impact | The share of the shortfall a cause explains | stockout only; the "unexplained" remainder is a screening signal, not an amount (D23) |
| Potentially recoverable | The part an action could win back | not built |
| Realized recovery | What actually came back after an action | not built (needs partner data) |
| Net benefit | Recovery minus action cost | not built |

## Mechanism modules

| Mechanism | Needs | Status |
|---|---|---|
| Stockout (censored demand) | T2 | implemented; validated in simulation only; FRN run is descriptive (D21) |
| Promotion or price effects | T1 | candidate for the second module; not started (gated by D24) |
| Assortment changes (delisting, late listing) | T1 (`in_assortment`) | candidate; not started |
| Receiving or supply failures | T3 | candidate; not started |
| General demand shift (trend, seasonality) | T1 | belongs in the expected-revenue baseline and the residual |

A candidate is a possibility, not a commitment. We pick the second module by what the data
available to us can support and what a simulator can validate.

## Rules every module must follow

- **Declare what it needs.** A module whose data tier is missing returns "not assessable", not a
  zero.
- **Report uncertainty and confidence** in the same form as the stockout estimate.
- **Be testable.** A simulator scenario with hidden truth for the cause exists before the module
  is trusted. Real-data claims wait for real data (D4, D8).
- **Never claim causation it cannot support.** Observational data shows association with an
  assumed counterfactual; wording in the API and UI says "estimated" and "suspected".
- **Respect overlap rules** and leave a residual.

## Where this shows up in the product (D25)

The API (0.2) exposes this model as `GET /v1/datasets/{id}/leakage`: one entry per mechanism, stockout
`quantified`, the others `not_assessed` with a reason. The Overview screen renders it as "Where revenue is
lost".

## What simulation says about a second cause (D23, D24)

With the local-window baseline, a 30% store-wide dip over 14 days is flagged in at most 28% of shocked
store-periods; per store-SKU almost none are caught; amounts are low-biased; SKU-wide causes are out of
reach. So v1 serves stockout only and reports other causes as "not assessed". The next research step is a
baseline the event cannot contaminate (peer-based across stores, or prior-year). See FINDINGS sections 7-8.

A peer baseline plus a combined, peer-relative alert score (`atlas.leakage.peer`, `atlas.leakage.alerts`)
raised detection of a 30% store-wide dip to 69% with under 1% false alarms, narrowly missing the 70% bar
set in advance (D26), so the gate stays closed. SKU-wide and chain-wide causes remain invisible to it.
See FINDINGS section 9.

## Hard problems we have not solved

- The expected-revenue baseline is itself uncertain, and errors in it leak into every cause.
- Two causes acting together may not be separable from daily data; the residual absorbs this.
- Validation of causes needs ground truth. In simulation we control it; with real data we get at
  best partial labels (FRN) or operator confirmation (partner interviews, RQ4).
- Recovery is not equal to loss: some demand moves to other days or products.

## What this changes for v1 (D22)

Stays: stockout is the only quantified cause in v1, with the existing estimators, API and UI.
Changes: docs, naming and the data model are organised around expected revenue, gap, mechanisms,
attribution and actions, so a second cause plugs in without a rebuild. API and UI wording moves
to this framing in a later milestone, because changing the OpenAPI contract means regenerating
fixtures and the web tests.
