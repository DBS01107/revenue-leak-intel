# Findings

Everything here is measured on **simulated data** (the simulator's baseline scenario unless
noted). None of it is evidence about real retailers. Each section gives the command to reproduce
it. "Bias" is (estimate − truth) / truth, so negative means the estimator under-counts lost sales.

## 1. Censoring-aware estimation beats naive (RQ1)

20 simulated worlds, `results/rq1_baselines.csv`. Reproduce:
`python -m atlas.evaluation --config configs/baseline.yaml --seeds 20 --out results/my_run.csv`

| Estimator | Lost-units bias | Lost-revenue bias | Store-SKU WAPE | Store-SKU rank corr. |
|---|---|---|---|---|
| naive_all | −34.9% | −33.3% | 0.368 | 0.965 |
| drop_censored | −27.3% | −25.8% | 0.302 | 0.951 |
| censored_cond | −11.5% | −9.4% | 0.208 | 0.956 |
| **covariate_cond** (v1 default) | **−5.4%** | **−5.0%** | **0.167** | 0.960 |
| fraction_aware | −5.2% | −4.9% | 0.159 | 0.963 |
| oracle_reference (true mean, unconditional) | −16.0% | −16.2% | 0.197 | 0.972 |
| oracle_conditional (true mean and dispersion) | +0.2% | +0.5% | 0.140 | 0.975 |

What it means:

- Stockout days are selected for high realised demand, so "expected demand minus sales" is the wrong
  target. Even knowing the true mean, that target is 16% low. Conditioning on the sell-out
  (oracle_conditional) removes it. So the framework is right, and the remaining −5% comes from
  estimating the demand level.
- Day-level detection has precision about 0.44 and recall 1.0: many flagged days had no unmet demand.
- Store-SKU rank correlation (0.95-0.97) barely separates estimators; use WAPE and bias.
- Sell-out timing (`fraction_aware`) helps only slightly (−5.4% → −5.2%).

## 2. Simulator leaks we found and fixed

Twice an observable field revealed hidden truth and made an estimator look falsely perfect:
`in_stock_fraction` revealed exact demand, and it also revealed whether demand exceeded stock on
empty days. Both were fixed; the honest benefit of timing information is the small gain above.
Lesson: always test whether an observed field leaks the truth.

## 3. Why the demand level is too high on stockout days: the run-up

Level bias on flagged days compared with the TRUE latent rate, fitted to true complete demand
(no censoring at all), 10 worlds. Reproduce:
`python -m atlas.evaluation.diagnose --config configs/baseline.yaml --seeds 10`

| Level model | Flagged days | Unflagged days |
|---|---|---|
| symmetric ±28-day window (current) | +3.06% | −0.30% |
| only the 28 days before | **+6.66%** | −0.67% |
| only the 28 days after | **−0.22%** | +0.06% |
| before, with a 7-day gap | −0.70% | +0.04% |
| after, with a 7-day gap | −0.41% | +0.10% |
| production `covariate_cond` on observed data | −5.77% | −3.53% |

Stock runs out *because* the days just before sold a lot, so any window that includes them inherits
that run-up. The effect is concentrated in the last week before the stockout (this simulator
reviews inventory every 7 days). On observed data a second, opposite bias exists: the unflagged
neighbours are selected for low demand (about −5.8%). The EM variants remove the second and leave
the first, which is consistent with their +5% overshoot, though we have not proved that.
Caveat: one inventory-policy setting.

## 4. Interval calibration (RQ2)

10 worlds per scenario, `covariate_cond`. Reproduce:
`python -m atlas.evaluation.calibrate --config configs/baseline.yaml --seeds 10`

| Scenario | Store-SKU 90% coverage | Store-SKU z sd | Total 90% coverage | Lost-units bias |
|---|---|---|---|---|
| matched | 0.82 | 1.24 | 0.00 | −5.70% |
| dispersion_low (NB shape k = 2) | 0.80 | 1.26 | 0.00 | −7.71% |
| dispersion_high (k = 20) | 0.83 | 1.22 | 0.20 | −3.83% |
| more_supply_failures (failure prob 0.15) | 0.80 | 1.31 | 0.00 | −5.39% |
| slow_movers (median base rate 0.3) | 0.71 | 1.39 | 0.00 | −14.50% |

(Coverage is the fraction of intervals containing the truth; nominal 0.90. z sd should be 1.)

- Store-SKU posterior sd is about 20-25% too small.
- The total's *spread* across worlds is calibrated (z sd ≈ 1) but its *centre* is about 4 sd off, so
  total intervals cover almost nothing. Wider intervals alone cannot fix a systematic bias.
- `fraction_aware` is fragile to the arrival-time assumption: bias +7.2% (morning-heavy) and −14.9%
  (evening-heavy, coverage 0.73), while `covariate_cond` is unaffected.
- Slow movers are worst: 11% of series have a degenerate estimate (sd ≈ 0 where the level is 0).

## 5. Level-model experiments (parked, D14)

Oracle-data tests, 10 worlds, bias on flagged days and relative RMSE of the level versus the
true rate. "Drift" is the simulator's `level_drift_sigma` (log-level sd 0.15, 30-day half-life).
Reproduce: `python -m atlas.evaluation.diagnose --config configs/baseline.yaml --seeds 10 [--level-drift 0.15]`

| Level model | Bias, no drift | RMSE, no drift | Bias, drift | RMSE, drift |
|---|---|---|---|---|
| symmetric window (current) | +3.06% | 9.1% | +1.63% | 11.6% |
| per-series regression, in-sample | +1.59% | 6.2% | −0.86% | 11.7% |
| regression, cross-fitted by 28-day block | −0.27% | 6.9% | −3.03% | 14.0% |
| cross-fit × local multiplier (prior 30) | −0.95% | 9.1% | −2.76% | 12.7% |

- No model has both |bias| under 1% and tracking as good as the window in both worlds.
- With drift, rising demand causes stockouts, so flagged days sit on the upswing and every
  estimate lags (about −2% to −3%).
- Shrinking the regression intercept toward the pooled level (an ad-hoc script, not in the repo)
  made flagged-day bias worse (+1.59% → +7.31% at the strongest shrinkage), because real
  between-series spread dwarfs estimation noise.

## 6. Do the served intervals cover the truth?

API intervals (sd × 1.25 plus 10% model error) on lost **revenue**, 10 worlds per scenario.
Reproduce: `python -m atlas.evaluation.api_intervals --config configs/baseline.yaml --seeds 10`

| Scenario | Store-SKU coverage | Total coverage | Total bias | Total half-width |
|---|---|---|---|---|
| matched | 0.91 | 1.00 | −5.1% | ±16% |
| dispersion_low | 0.89 | 1.00 | −7.2% | ±16% |
| dispersion_high (k = 20) | 0.91 | 1.00 | −4.0% | ±16% |
| more_supply_failures | 0.89 | 1.00 | −5.2% | ±16% |
| slow_movers | **0.78** | **0.40** | −15.4% | ±15% |

In-sample (constants chosen on these scenarios), so this is a sanity check. Slow movers are not
covered; the API flags them with `confidence: low` and reports `low_confidence_revenue_share`.

## 7. The gap table: expected versus actual revenue, with a second cause (M8)

Simulation only. 10 worlds per scenario (seeds 0-9), 5 stores x 50 SKUs x 365 days. Reproduce:
`python -m atlas.evaluation.leakage --config configs/baseline.yaml --seeds 10 --out results/leakage_gap.csv`

New simulator knob: a demand shock (`shock_prob`, `shock_length_days`, `shock_multiplier`), a stand-in
for any non-stockout cause (competitor, local disruption, listing problem). Scenarios: `none`; `short_dip`
(30% of store-SKUs, 14 days at 50%); `long_dip` (30%, 56 days at 60%). The true gap splits exactly into
other cause + demand noise + stockout loss. The baseline is the same local window as the stockout
estimator, tried at half-window 28, 91 and 182 days.

All figures are percent of true expected revenue under normal conditions, means over worlds.

| | none, 28 | none, 91 | short, 28 | short, 91 | long, 28 | long, 91 |
|---|---|---|---|---|---|---|
| Expected-revenue bias | -3.9 | -4.2 | -4.2 | -4.5 | -5.5 | -5.9 |
| True gap | 7.1 | 7.1 | 7.0 | 7.0 | 8.2 | 8.2 |
| Estimated gap | 3.2 | 2.9 | 2.8 | 2.5 | 2.7 | 2.3 |
| Stockout loss bias (of true stockout loss) | -5.1 | -9.2 | -6.3 | -10.2 | -6.6 | -11.2 |
| Estimated "unexplained" | -3.4 | -3.5 | -3.3 | -3.3 | -3.2 | -3.3 |
| True other cause | 0.0 | 0.0 | 0.6 | 0.6 | 1.9 | 1.9 |
| Shocked store-SKU periods flagged (z > 2) | n/a | n/a | 1.5% | 9.3% | 0.6% | 15.5% |
| Clean store-SKU periods flagged | 0.1% | 0.8% | 0.1% | 0.7% | 0.1% | 0.7% |

(Half-window 182: shocked periods flagged 12.8% / 22.3% for short / long, clean flagged 1.8-2.1%, stockout
loss bias -12% to -14%. Full table in `results/leakage_gap.csv`.)

What this says, plainly:

- **The baseline runs about 4-6% low** even when nothing else is wrong. It is the same level bias as in
  section 3 (flagged and neighbouring days are selected for high demand). It halves the estimated gap
  (3.2% against a true 7.1%).
- **"Unexplained revenue" is a bias read-out, not a leakage estimate.** In worlds with no other cause it
  is -3.4% of expected revenue. The true other cause is 0.6% (short) or 1.9% (long), so the unexplained
  total cannot recover it (recovery ratio is negative). Do not show unexplained revenue as a currency
  amount.
- **As an alert it is specific but insensitive.** Per store-SKU and 28-day period, z > 2 almost never fires
  on clean series (0.1-0.8%) but catches only 1-16% of shocked periods. Part of that is power, not method
  (back-of-envelope): a typical store-SKU sells about 0.8 units a day, so a 14-day dip at half strength
  removes about 5-6 units, against a noise sd of about 5 units over a 28-day period. About 18% of periods have fewer than 5 expected units and are not judged at all.
- **A longer baseline window sees longer slumps but hurts the stockout estimate** (bias -5% at 28 days,
  -9% at 91, -12% at 182).
- **A shock does not wreck the stockout estimate.** Its bias moves by 1-2 points between `none` and the
  shock scenarios at the same window.
- **z is not calibrated.** Its sd on clean periods is 0.72 at half-window 28, 0.97 at 91 and 1.13 at
  182, and its mean is -0.22 (the baseline bias). The noise term ignores baseline uncertainty.
- **A defect found and fixed during this work:** slow series with expected demand near zero produced
  floating-point negative variances and z values in the hundreds of thousands. Expected units are now
  floored at zero and periods under 5 expected units get no z.
- **Ad hoc, not in the repo:** scoring each period against the fleet median (to cancel the common bias)
  lifted detection to 4-13% at half-window 28 (3 worlds) but also raised false alarms to about 1.5-1.8%,
  and added only 2-4 points at 91. Not a clear win; parked.

Limits: one shock shape, independent across store-SKUs, so we have not tested store-wide or SKU-wide
causes, where noise averages out and detection should be far better. One inventory policy.
Everything is simulation.

## 8. Store-wide and SKU-wide causes (M9)

Simulation only. 10 worlds per cell, 12 stores x 40 SKUs x 365 days. A shock hits 30% of units (stores or
SKUs) for 14 days; all series of an affected unit dip together. Reproduce:
`python -m atlas.evaluation.leakage_scope --config configs/baseline.yaml --seeds 10 --out results/leakage_scope.csv`

Unit-periods are 28 days. "Peer-relative" subtracts the median across units in the same period, to cancel
the common baseline bias from section 7. Alerts: raw is z > 2; peer-relative is above 3 robust standard
deviations of the peer-relative score. All figures are means over worlds.

Store scope (the dip is a real share of the store's revenue in the shocked period):

| | dip 10%, window 28 | dip 10%, window 91 | dip 30%, window 28 | dip 30%, window 91 |
|---|---|---|---|---|
| True lost revenue in shocked periods | 4.7% | 4.6% | 14.7% | 14.2% |
| Shocked periods flagged, raw z | 0% | 4% | 2.5% | 27.5% |
| Shocked periods flagged, peer-relative | 4% | 2% | 20% | 28% |
| Clean periods flagged, raw / peer-relative | 0% / 0.1% | 0.4% / 0.6% | 0% / 0.1% | 0.6% / 0.1% |
| True amount recovered, raw | -43% | -18% | 16% | 45% |
| True amount recovered, peer-relative | 31% | 52% | 36% | 68% |
| Spread of the peer-relative score on clean stores (points of %) | 3.2 | 4.1 | 3.2 | 4.1 |

SKU scope: raw detection 0-5% at a 10% dip and 4-22% at a 30% dip; peer-relative detection is 0% everywhere;
the peer-relative score on clean SKUs has a spread of 13-20 points, so its amounts (0.5x to 1.35x of the
truth, no pattern) mean nothing.

What this says, plainly:

- **The peer-relative score does remove the common baseline bias for stores.** On clean stores its mean is
  about 0 (raw unexplained is -3.7%). It does not for SKUs (mean -2.7 to -4.3 points).
- **That is not enough to detect realistic causes.** A 14-day, 30% store-wide dip (about 15% of the period's
  revenue) is flagged in only 20-28% of shocked store-periods, at best. Clean stores are rarely flagged
  (under 1%): specific, but insensitive, as in section 7.
- **Amounts are low-biased.** Peer-relative recovers 31-68% of the true amount, rising with the baseline
  window. That is consistent with the baseline absorbing part of the dip (the window contains dip days) but
  we did not isolate the cause.
- **A large dip is found.** In the unit tests' small worlds (a 90% store-wide dip) peer-relative detection is
  at least 75% with few false alarms and recovers 75-92% of the amount. So the machinery works; the baseline
  is not sharp enough for moderate dips.
- **SKU-wide causes are out of reach** with this baseline: SKU-level totals are too noisy.

Limits: one episode length (14 days), one episode per unit, shocks independent across units, one baseline
family, one inventory policy. Real causes can be longer and deeper than this, and also correlated across
units, which would break the peer median. Everything is simulation.

## 9. A baseline the event cannot contaminate, and a better alert statistic (M11)

Simulation only. This was a time-boxed experiment with a bar set in advance: with a peer-based baseline,
flag at least 70% of shocked store-periods at a 30% store-wide dip, with under 2% false alarms; if not,
stop and write it up. Reproduce (store scope, 20 worlds, then SKU scope, 10 worlds; results in
`results/leakage_peer.csv`):
`python -m atlas.evaluation.leakage_scope --config configs/baseline.yaml --seeds 20 --scopes store --baselines local,peer --half-windows 28 --out results/my_peer_store.csv`
`python -m atlas.evaluation.leakage_scope --config configs/baseline.yaml --seeds 10 --scopes sku --baselines local,peer --half-windows 28 --out results/my_peer_sku.csv`

Two changes were tried together:

- **Peer baseline** (`atlas.leakage.peer`): expected demand = store level x a SKU-by-day calendar learned
  from the same SKU in other stores, with the focal series left out, x a promo lift. Stockout days get
  no weight.
- **Combined z** (`atlas.leakage.alerts`): each series' period score (unexplained over noise sd) is summed
  across the store's series (Stouffer, so every SKU counts equally rather than the highest-revenue SKUs
  dominating), then compared with the other stores in the same period. Alert above 3 robust sds.

Store-wide dip, 14 days, 12 stores x 40 SKUs, 20 worlds (89 shocked store-periods per cell):

| | dip 10%, local | dip 10%, peer | dip 30%, local | dip 30%, peer |
|---|---|---|---|---|
| True lost revenue in shocked periods | 4.7% | 4.6% | 14.9% | 14.1% |
| Shocked periods flagged, combined z | 4.1% | 7.8% | 41.7% | **69.3%** |
| Clean periods flagged, combined z | 0.4% | 0.5% | 0.5% | 0.4% |
| Shocked periods flagged, old revenue-weighted score (section 8) | 6.4% | 1.8% | 24.0% | 41.6% |
| True amount recovered, peer-relative revenue | 27% | 71% | 38% | 90% |

SKU-wide dip, 10 worlds: combined-z detection is 0% at 10% and 7.2% (local) or 1.0% (peer) at 30%.

What this says, plainly:

- **Result against the bar: not met.** 69.3% against 70%, with false alarms far under 2%. With 89 shocked
  periods the standard error is about 5 points, so the result cannot be told apart from the bar either way.
  An earlier 5-world run showed 79%; that was noise, which is why the bar was checked on 20 worlds.
- **The statistic mattered as much as the baseline.** The same local baseline goes from 24% to 42% just by
  combining per-series scores instead of summing revenue. The peer baseline adds about 28 points on top.
- **Amounts improve a lot.** The peer baseline recovers 71-90% of the true lost amount (local: 27-38%),
  but this uses the revenue-weighted figure and is still low-biased.
- **A 10% dip is still invisible** (under 8% flagged).
- **The peer baseline is not fully clean.** In two test worlds its expectation on dip days was 93-96% as
  accurate (against the true normal rate) as on other days, versus 84-85% for the local window. The likely reason is that a store's own level is estimated
  over all days, dip days included. A robust level estimate is a specific, cheap idea we have not tried.
- **Blind spots by construction.** A SKU-wide or chain-wide event moves the peers too, so a peer baseline
  cannot see it (1% detection in the SKU-wide run).
- **This test is friendly.** The simulator has exactly the multiplicative store x SKU-day structure the
  peer baseline assumes. Real chains have store-specific local seasonality and events, so a pass here
  would have been necessary evidence, not sufficient.

Next: nothing to tune without a decision (D26). Parked, in order: robust level estimate; a prior-year
baseline (needs more than 365 days of history, which the simulator does not yet produce); real data.

## 10. Does uncertainty-aware prioritisation beat naive ranking? (M13, RQ3)

*Simulation only; initial implementation. Reproduce:*
`python -m atlas.evaluation.prioritise --config configs/baseline.yaml --worlds 20 --out results/prioritise.csv`

**Setup.** A manager can review the top N store-SKUs in each 28-day period (13 periods per world, about
125 candidates per period, 250 store-SKUs in total). Rankings come from the served API
(`/opportunities` with `from`/`to`). Capture = true lost revenue in the chosen N divided by the best possible N.
The bar was fixed before the run (D28): primary N=20, paired differences against the point estimate over
20 worlds per scenario, bootstrap CI at 97.5%.

**Capture at N=20 (mean over 20 worlds):**

| ranking | matched | slow_movers | level_drift | dispersion_low |
|---|---|---|---|---|
| flagged_days (count of stockout days) | 0.48 | 0.41 | 0.50 | 0.48 |
| lost_units | 0.82 | 0.75 | 0.83 | 0.80 |
| **point (API default)** | **0.95** | **0.88** | **0.95** | **0.94** |
| conservative (lower interval end) | 0.86 | 0.61 | 0.87 | 0.79 |
| shrunk (empirical Bayes) | 0.94 | 0.83 | 0.94 | 0.91 |

**Result against the bar: not supported; both aware rankings are harmful.** Paired difference to the point
estimate: conservative -0.087, -0.276, -0.084, -0.148; shrunk -0.010, -0.056, -0.007, -0.024. Every interval
excludes 0, all on the negative side. Other budgets (5, 10, 40) show the same order; shrunk is worst at N=5
(0.77 in the matched world).

- **What is solid in simulation.** Estimating lost revenue beats counting stockout days by about 47 points of
  capture at N=20, and beats ranking by units by 13-14 points. The model's point estimate captures 88-95% of
  what a perfect ranking would.
- **The conservative sort does real damage.** It is the API's only uncertainty-aware ordering, and in the
  slow-mover world it captures 61% against 88%.
- **Why (hypothesis, not tested here).** The interval's sd grows with the estimate (a 10% model-error term
  plus an sd that scales with the amount), so the lower end systematically demotes the largest losses, which
  are the ones a limited budget should reach first. Shrinkage assumes a normal prior, but losses are very
  skewed, so it also pulls the top items down. For a goal of "capture the most expected revenue" the point
  estimate is already the right score if it is roughly unbiased; the added uncertainty has nothing to add.
- **Limits.** The simulator matches the model class, so the point estimate is close to a ceiling (little
  headroom for any alternative to win). One objective only (revenue capture); a risk-averse or
  "act only where we are sure" objective was not tested, and RQ4 (what operators do) is untouched.

Decision: keep the point estimate as the default ranking (D28). No tuning was done after seeing the result.

## Not yet known

Real-world behaviour of any of this; slow-mover handling; the arrival profile in real stores;
whether operators act on the ranking (RQ4); whether any uncertainty-aware ranking helps on real data
(RQ3 failed in simulation, section 10); how partner exports differ from the contract.
