"""Score the gap table when a non-stockout cause hits a whole store or a whole SKU.

    python -m atlas.evaluation.leakage_scope --config configs/baseline.yaml --seeds 10 \
        --out results/leakage_scope.csv

Why: per store-SKU the gap table is nearly blind to a cause (FINDINGS section 7), partly because
one series has too little volume. A store-wide or SKU-wide cause sums many series, so noise
averages out. The remaining problem is the baseline bias, which is common to every unit, so we
also score a PEER-RELATIVE version: a unit-period's unexplained % minus the median across
units in the same period. Only atlas.evaluation may read truth.

Unit = store (scope "store") or SKU (scope "sku"); period = 28 days; only full periods count.
  positive: at least POSITIVE_SHARE of the unit-period's rows sit inside a shock
  clean:    a unit that never had a shock
  other unit-periods (shocks that touch only a few days) are in neither group.
Unit-periods under 5 expected units are dropped before the peer median is taken.
"""

from __future__ import annotations

import argparse
import dataclasses
from pathlib import Path

import numpy as np
import pandas as pd

from atlas.contract import validate_observations
from atlas.evaluation.leakage import PERIOD, true_components, with_demand
from atlas.leakage import aggregate_gap, build_gap, flag_alerts, unit_scores
from atlas.simulator import SimConfig, simulate

SCOPES: tuple[str, ...] = ("store", "sku")
UNIT = {"store": "store_id", "sku": "sku_id"}
BASELINES: tuple[str, ...] = ("local", "peer")
MULTIPLIERS: tuple[float, ...] = (0.9, 0.7)
HALF_WINDOWS: tuple[int, ...] = (28, 91)
SHOCK = {"shock_prob": 0.3, "shock_length_days": 14}
POSITIVE_SHARE = 0.25
RAW_ALERT_Z = 2.0
REL_ALERT = 3.0  # in robust standard deviations of the peer-relative score
MAD_TO_SD = 1.4826


def score_scope(
    obs: pd.DataFrame,
    truth: pd.DataFrame,
    scope: str,
    half_window: int,
    baseline: str = "local",
) -> dict:
    unit = UNIT[scope]
    full = true_components(build_gap(obs, half_window=half_window, baseline=baseline), truth)
    est = full.drop(columns=[c for c in full.columns if c.startswith("true_")])
    per = aggregate_gap(est, by=(unit,), freq=PERIOD)
    truth_p = (
        full.groupby([unit, pd.Grouper(key="date", freq=PERIOD)])
        .agg(active=("true_shock_active", "mean"), true_other=("true_other_revenue", "sum"))
        .reset_index()
    )
    per = per.merge(truth_p, on=[unit, "date"], validate="one_to_one")
    per = per[per["days"] == per.groupby(unit)["days"].transform("max")]  # full periods only
    per = per[per["assessable"]].copy()  # units too thin to judge would give infinite percentages

    per["u_pct"] = 100 * per["unexplained_revenue"] / per["expected_revenue"]
    per["rel"] = per["u_pct"] - per.groupby("date")["u_pct"].transform("median")
    scale = MAD_TO_SD * float((per["rel"] - per["rel"].median()).abs().median())
    per["excess_revenue"] = per["rel"] / 100 * per["expected_revenue"]

    positive = per["active"] >= POSITIVE_SHARE
    clean = per.groupby(unit)["active"].transform("max") == 0
    raw_alert = per["unexplained_over_noise_sd"] > RAW_ALERT_Z
    rel_alert = (per["rel"] > REL_ALERT * scale) if scale > 0 else pd.Series(False, index=per.index)
    other_pos = float(per.loc[positive, "true_other"].sum())

    def rate(mask: pd.Series, alert: pd.Series) -> float:
        return float(alert[mask].mean()) if mask.any() else np.nan

    # precision-weighted score (Stouffer) compared with peers; see atlas.leakage.alerts
    scores = flag_alerts(unit_scores(est, unit=unit)).merge(
        truth_p[[unit, "date", "active"]], on=[unit, "date"], validate="one_to_one"
    )
    judged = scores["z_relative"].notna()
    z_pos = judged & (scores["active"] >= POSITIVE_SHARE)
    z_clean = judged & (scores.groupby(unit)["active"].transform("max") == 0)

    return {
        "tpr_z": rate(z_pos, scores["alert"]),
        "fpr_z": rate(z_clean, scores["alert"]),
        "z_positive_mean": float(scores.loc[z_pos, "z_relative"].mean()) if z_pos.any() else np.nan,
        "z_clean_sd": float(scores.loc[z_clean, "z_relative"].std()),
        "z_periods_positive": int(z_pos.sum()),
        "units_positive_periods": int(positive.sum()),
        "units_clean_periods": int(clean.sum()),
        "tpr_raw": rate(positive, raw_alert),
        "fpr_raw": rate(clean, raw_alert),
        "tpr_rel": rate(positive, rel_alert),
        "fpr_rel": rate(clean, rel_alert),
        "recovery_raw": float(per.loc[positive, "unexplained_revenue"].sum()) / other_pos
        if other_pos > 0
        else np.nan,
        "recovery_rel": float(per.loc[positive, "excess_revenue"].sum()) / other_pos
        if other_pos > 0
        else np.nan,
        "true_other_pct_of_positive_expected": 100 * other_pos
        / float(per.loc[positive, "expected_revenue"].sum())
        if positive.any()
        else np.nan,
        "clean_u_pct_mean": float(per.loc[clean, "u_pct"].mean()),
        "clean_rel_mean": float(per.loc[clean, "rel"].mean()),
        "clean_rel_sd": float(per.loc[clean, "rel"].std()),
    }


def run_experiment(
    cfg: SimConfig,
    seeds: list[int],
    scopes: tuple[str, ...] = SCOPES,
    multipliers: tuple[float, ...] = MULTIPLIERS,
    half_windows: tuple[int, ...] = HALF_WINDOWS,
    baselines: tuple[str, ...] = ("local",),
) -> pd.DataFrame:
    """The peer baseline ignores the window (only the stockout estimate uses it): one run."""
    rows = []
    for scope in scopes:
        for mult in multipliers:
            for seed in seeds:
                world = with_demand(
                    dataclasses.replace(cfg, seed=seed),
                    shock_scope=scope,
                    shock_multiplier=mult,
                    **SHOCK,
                )
                res = simulate(world)
                validate_observations(res.observations, tier=world.tier).raise_if_errors()
                for baseline in baselines:
                    for hw in half_windows if baseline == "local" else half_windows[:1]:
                        rows.append(
                            {"baseline": baseline, "scope": scope, "multiplier": mult,
                             "seed": seed, "half_window": hw}
                            | score_scope(res.observations, res.truth, scope, hw, baseline)
                        )
    return pd.DataFrame(rows)


def summarize(results: pd.DataFrame) -> pd.DataFrame:
    keys = ["baseline", "scope", "multiplier", "half_window"]
    metrics = [c for c in results.columns if c not in (*keys, "seed")]
    return results.groupby(keys, sort=False)[metrics].mean()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score store-wide and SKU-wide causes.")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--seed-start", type=int, default=0)
    parser.add_argument("--n-stores", type=int, default=12, help="stores per world (store scope needs many)")
    parser.add_argument("--n-skus", type=int, default=40)
    parser.add_argument("--half-windows", type=str, default=",".join(map(str, HALF_WINDOWS)))
    parser.add_argument("--baselines", type=str, default="local", help="local, peer or local,peer")
    parser.add_argument("--scopes", type=str, default=",".join(SCOPES))
    parser.add_argument("--multipliers", type=str, default=",".join(map(str, MULTIPLIERS)))
    parser.add_argument("--out", type=Path, default=Path("results/leakage_scope.csv"))
    args = parser.parse_args(argv)

    cfg = dataclasses.replace(
        SimConfig.from_yaml(args.config), n_stores=args.n_stores, n_skus=args.n_skus
    )
    seeds = list(range(args.seed_start, args.seed_start + args.seeds))
    results = run_experiment(
        cfg,
        seeds,
        scopes=tuple(args.scopes.split(",")),
        baselines=tuple(args.baselines.split(",")),
        multipliers=tuple(float(x) for x in args.multipliers.split(",")),
        half_windows=tuple(int(x) for x in args.half_windows.split(",")),
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.out, index=False)
    show = [
        "true_other_pct_of_positive_expected", "tpr_z", "fpr_z", "z_periods_positive", "z_positive_mean",
        "z_clean_sd", "tpr_raw", "fpr_raw", "tpr_rel", "fpr_rel",
        "recovery_raw", "recovery_rel", "clean_u_pct_mean", "clean_rel_mean", "clean_rel_sd",
        "units_positive_periods", "units_clean_periods",
    ]
    with pd.option_context("display.width", 250, "display.max_columns", 30,
                           "display.float_format", "{:.3f}".format):
        print(f"\n{len(seeds)} worlds per cell; {args.n_stores} stores x {args.n_skus} SKUs; means\n")
        print(summarize(results)[show].T)
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
