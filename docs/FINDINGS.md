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

## Not yet known

Real-world behaviour of any of this; slow-mover handling; the arrival profile in real stores;
whether operators act on the ranking (RQ4); decision-level value of uncertainty-aware ranking
(RQ3); how partner exports differ from the contract.
