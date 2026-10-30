"""Interval calibration experiments (RQ2): do aggregated intervals cover the truth?

For each store-SKU we sum the per-day posterior means and variances of lost units and
form a normal interval (assumes days are conditionally independent given the fitted
model, which is itself an approximation). Coverage is then checked against sealed truth.

Scenarios are *stress tests* of the estimators' assumptions, not train/test splits: the
estimators never see the generator, but they do assume NB demand, uniform arrivals and a
window-based demand level, and each scenario breaks one of those or changes the regime.

Sign convention: z = (true - estimate) / sd, so z > 0 means the estimate was too low.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

from atlas.estimators import estimate_lost_sales
from atlas.simulator import SimConfig, simulate

KEYS = ["store_id", "sku_id", "date"]
LEVELS = (0.5, 0.8, 0.9, 0.95)
DEFAULT_METHODS = ("covariate_cond", "fraction_aware")
# z-scores are only meaningful where the model admits some uncertainty; series below this
# sd are reported separately as "degenerate" (overconfident: sd ~ 0 while loss may be > 0).
Z_MIN_SD = 0.1

SCENARIOS: dict[str, dict[str, float]] = {
    "matched": {},
    "dispersion_low": {"demand.overdispersion_shape": 2.0},
    "dispersion_high": {"demand.overdispersion_shape": 20.0},
    "arrivals_morning_heavy": {"demand.arrival_skew": 0.5},
    "arrivals_evening_heavy": {"demand.arrival_skew": 2.0},
    "more_supply_failures": {"inventory.supply_failure_prob": 0.15},
    "slow_movers": {"demand.base_rate_median": 0.3},
}


def apply_overrides(cfg: SimConfig, overrides: dict[str, float]) -> SimConfig:
    """Return a validated config with dotted-key overrides, e.g. 'demand.arrival_skew'."""
    d = cfg.to_dict()
    for dotted, value in overrides.items():
        section, _, key = dotted.partition(".")
        if not key or section not in d or not isinstance(d[section], dict) or key not in d[section]:
            raise ValueError(f"unknown override {dotted!r}")
        d[section][key] = value
    return SimConfig.from_dict(d)


def interval_metrics(est: pd.DataFrame, truth: pd.DataFrame) -> dict[str, float]:
    """Coverage of store-SKU and total lost-units intervals against truth."""
    m = est.merge(truth[[*KEYS, "true_lost_units"]], on=KEYS, how="inner", validate="one_to_one")
    if len(m) != len(truth) or len(m) != len(est):
        raise ValueError("estimates and truth do not cover the same store-SKU-days")
    m = m.assign(var=m["est_lost_sd"] ** 2)

    g = m.groupby(["store_id", "sku_id"]).agg(
        est=("est_lost_units", "sum"),
        var=("var", "sum"),
        true=("true_lost_units", "sum"),
        n_flag=("flagged", "sum"),
    )
    active = g[g["n_flag"] > 0]
    sd = np.sqrt(active["var"].to_numpy())
    err = active["true"].to_numpy() - active["est"].to_numpy()

    out: dict[str, float] = {"n_active_skus": float(len(active))}
    for level in LEVELS:
        z = NormalDist().inv_cdf((1 + level) / 2)
        covered = np.abs(err) <= z * sd + 1e-9
        out[f"sku_cov_{round(level * 100)}"] = float(covered.mean()) if len(active) else float("nan")

    pos = sd >= Z_MIN_SD
    out["sku_degenerate_frac"] = float((~pos).mean()) if len(active) else float("nan")
    zs = err[pos] / sd[pos]
    out["sku_z_mean"] = float(zs.mean()) if zs.size else float("nan")
    out["sku_z_sd"] = float(zs.std(ddof=1)) if zs.size > 1 else float("nan")
    z90 = NormalDist().inv_cdf(0.95)
    true_sum = float(active["true"].sum())
    out["sku_rel_width_90"] = float(2 * z90 * sd.sum() / true_sum) if true_sum > 0 else float("nan")

    tot_var = float(g["var"].sum())
    tot_err = float(g["true"].sum() - g["est"].sum())
    out["total_z"] = tot_err / np.sqrt(tot_var) if tot_var > 0 else float("nan")
    out["total_cov_90"] = float(abs(out["total_z"]) <= z90) if tot_var > 0 else float("nan")
    out["units_bias_pct"] = 100 * (-tot_err) / float(g["true"].sum()) if g["true"].sum() > 0 else float("nan")
    return out


def run_calibration(
    base: SimConfig,
    seeds: list[int],
    scenarios: list[str],
    methods: tuple[str, ...] = DEFAULT_METHODS,
    half_window: int = 28,
) -> pd.DataFrame:
    unknown = [s for s in scenarios if s not in SCENARIOS]
    if unknown:
        raise ValueError(f"unknown scenarios: {unknown}; choose from {sorted(SCENARIOS)}")
    rows = []
    for name in scenarios:
        cfg0 = apply_overrides(base, SCENARIOS[name])
        for seed in seeds:
            cfg = SimConfig.from_dict({**cfg0.to_dict(), "seed": seed})
            res = simulate(cfg)
            for method in methods:
                est = estimate_lost_sales(res.observations, method, half_window)
                rows.append(
                    {"scenario": name, "seed": seed, "estimator": method,
                     **interval_metrics(est, res.truth)}
                )
    return pd.DataFrame(rows)


def summarize_calibration(results: pd.DataFrame) -> pd.DataFrame:
    """Average over simulated worlds. total_z_sd is the spread of the total's z across worlds."""
    g = results.groupby(["scenario", "estimator"], sort=False)
    out = g[
        ["sku_cov_50", "sku_cov_80", "sku_cov_90", "sku_cov_95", "sku_degenerate_frac",
         "sku_z_mean", "sku_z_sd", "sku_rel_width_90", "total_cov_90", "units_bias_pct"]
    ].mean()
    out["total_z_mean"] = g["total_z"].mean()
    out["total_z_sd"] = g["total_z"].std(ddof=1)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Interval coverage under stress scenarios.")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--seed-start", type=int, default=0)
    parser.add_argument("--scenarios", type=str, default=None, help="comma-separated; default all")
    parser.add_argument("--methods", type=str, default=",".join(DEFAULT_METHODS))
    parser.add_argument("--out", type=Path, default=Path("results/calibration.csv"))
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    base = SimConfig.from_yaml(args.config)
    scenarios = args.scenarios.split(",") if args.scenarios else list(SCENARIOS)
    seeds = list(range(args.seed_start, args.seed_start + args.seeds))
    results = run_calibration(base, seeds, scenarios, tuple(args.methods.split(",")))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.out, index=False)
    summary = summarize_calibration(results)
    show = ["sku_cov_80", "sku_cov_90", "sku_degenerate_frac", "sku_z_mean", "sku_z_sd",
            "sku_rel_width_90", "total_cov_90", "total_z_mean", "total_z_sd", "units_bias_pct"]
    with pd.option_context("display.width", 220, "display.max_columns", 30,
                           "display.float_format", "{:.2f}".format):
        print(f"\n{len(seeds)} worlds per scenario; nominal coverage is 0.80 / 0.90; "
              f"z=(true-est)/sd should have mean 0, sd 1")
        print(summary[show].to_string())
    print(f"\nper-world results written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
