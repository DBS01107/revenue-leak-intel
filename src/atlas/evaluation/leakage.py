"""Score the expected-revenue baseline and gap decomposition against sealed truth.

    python -m atlas.evaluation.leakage --config configs/baseline.yaml --seeds 5 \
        --out results/leakage_gap.csv

Question: when something other than a stockout depresses sales, does the gap table show it as
"unexplained" without distorting the stockout estimate? And when nothing else is wrong, does it
stay quiet? Only atlas.evaluation may read truth.

Exact identity used for scoring (all in revenue, price taken from observations):
    normal_rate - sold = (normal_rate - latent_rate)      other cause (the shock), in expectation
                       + (latent_rate - demand)           demand noise
                       + (demand - sold)                  stockout loss, realised
"""

from __future__ import annotations

import argparse
import dataclasses
from pathlib import Path

import numpy as np
import pandas as pd

from atlas.contract import validate_observations
from atlas.leakage import aggregate_gap, build_gap
from atlas.simulator import SimConfig, simulate

KEYS = ["store_id", "sku_id", "date"]
SCENARIOS: dict[str, dict] = {
    "none": {},
    "short_dip": {"shock_prob": 0.3, "shock_length_days": 14, "shock_multiplier": 0.5},
    "long_dip": {"shock_prob": 0.3, "shock_length_days": 56, "shock_multiplier": 0.6},
}
HALF_WINDOWS: tuple[int, ...] = (28, 91, 182)
PERIOD = "28D"
ALERT_Z = 2.0


def with_demand(cfg: SimConfig, **changes: float) -> SimConfig:
    return dataclasses.replace(cfg, demand=dataclasses.replace(cfg.demand, **changes))


def true_components(gap: pd.DataFrame, truth: pd.DataFrame) -> pd.DataFrame:
    """Attach the true revenue decomposition (sealed truth) to the gap table."""
    cols = KEYS + [
        "true_normal_rate",
        "true_latent_rate",
        "true_demand",
        "true_lost_units",
        "true_shock_active",
    ]
    joined = gap.merge(truth[cols], on=KEYS, validate="one_to_one")
    price = joined["price"]
    return joined.assign(
        true_expected_revenue=joined["true_normal_rate"] * price,
        true_gap_revenue=joined["true_normal_rate"] * price - joined["actual_revenue"],
        true_other_revenue=(joined["true_normal_rate"] - joined["true_latent_rate"]) * price,
        true_noise_revenue=(joined["true_latent_rate"] - joined["true_demand"]) * price,
        true_stockout_revenue=joined["true_lost_units"] * price,
    )


def score_world(obs: pd.DataFrame, truth: pd.DataFrame, half_window: int) -> dict:
    gap = true_components(build_gap(obs, half_window=half_window), truth)
    exp_true = float(gap["true_expected_revenue"].sum())
    stock_true = float(gap["true_stockout_revenue"].sum())
    other_true = float(gap["true_other_revenue"].sum())
    unexplained = float(gap["unexplained_revenue"].sum())
    out = {
        "expected_bias_pct": 100 * (float(gap["expected_revenue"].sum()) - exp_true) / exp_true,
        "stockout_bias_pct": 100 * (float(gap["stockout_revenue"].sum()) - stock_true) / stock_true
        if stock_true > 0
        else np.nan,
        "gap_pct_of_expected_est": 100 * float(gap["gap_revenue"].sum()) / exp_true,
        "gap_pct_of_expected_true": 100 * float(gap["true_gap_revenue"].sum()) / exp_true,
        "unexplained_pct_of_expected": 100 * unexplained / exp_true,
        "true_other_pct_of_expected": 100 * other_true / exp_true,
        "unexplained_error_pct_of_expected": 100
        * (unexplained - other_true - float(gap["true_noise_revenue"].sum()))
        / exp_true,
        "other_recovery_ratio": unexplained / other_true if other_true > 0 else np.nan,
    }
    # period x store-SKU detection: shocked periods vs series that never had a shock
    est_p = aggregate_gap(gap.drop(columns=[c for c in gap.columns if c.startswith("true_")]),
                          by=("store_id", "sku_id"), freq=PERIOD)
    shock_days = (
        gap.assign(shock=gap["true_shock_active"].astype(int))
        .groupby(["store_id", "sku_id", pd.Grouper(key="date", freq=PERIOD)])["shock"]
        .sum()
        .reset_index()
    )
    per = est_p.merge(shock_days, on=["store_id", "sku_id", "date"], validate="one_to_one")
    series_shocked = per.groupby(["store_id", "sku_id"])["shock"].transform("sum") > 0
    positive = per["shock"] >= 0.5 * per["days"]
    clean = ~series_shocked
    z = per["unexplained_over_noise_sd"]
    ok = per["assessable"]
    pos, neg = positive & ok, clean & ok
    out.update(
        {
            "periods_positive": int(positive.sum()),
            "assessable_share_positive": float(ok[positive].mean()) if positive.any() else np.nan,
            "assessable_share_clean": float(ok[clean].mean()),
            "z_mean_positive": float(z[pos].mean()) if pos.any() else np.nan,
            "z_mean_clean": float(z[neg].mean()),
            "z_sd_clean": float(z[neg].std()),
            "alert_rate_positive": float((z[pos] > ALERT_Z).mean()) if pos.any() else np.nan,
            "alert_rate_clean": float((z[neg] > ALERT_Z).mean()),
        }
    )
    return out


def run_experiment(
    cfg: SimConfig, seeds: list[int], half_windows: tuple[int, ...] = HALF_WINDOWS
) -> pd.DataFrame:
    rows = []
    for name, knobs in SCENARIOS.items():
        for seed in seeds:
            scenario_cfg = with_demand(dataclasses.replace(cfg, seed=seed), **knobs)
            res = simulate(scenario_cfg)
            validate_observations(res.observations, tier=scenario_cfg.tier).raise_if_errors()
            for hw in half_windows:
                rows.append({"scenario": name, "seed": seed, "half_window": hw}
                            | score_world(res.observations, res.truth, hw))
    return pd.DataFrame(rows)


def summarize(results: pd.DataFrame) -> pd.DataFrame:
    metrics = [c for c in results.columns if c not in ("scenario", "seed", "half_window")]
    return results.groupby(["scenario", "half_window"], sort=False)[metrics].mean()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the leakage gap table against sealed truth.")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--seed-start", type=int, default=0)
    parser.add_argument("--half-windows", type=str, default=",".join(map(str, HALF_WINDOWS)))
    parser.add_argument("--out", type=Path, default=Path("results/leakage_gap.csv"))
    args = parser.parse_args(argv)

    cfg = SimConfig.from_yaml(args.config)
    seeds = list(range(args.seed_start, args.seed_start + args.seeds))
    half_windows = tuple(int(x) for x in args.half_windows.split(","))
    results = run_experiment(cfg, seeds, half_windows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.out, index=False)
    show = [
        "expected_bias_pct", "stockout_bias_pct", "gap_pct_of_expected_est",
        "gap_pct_of_expected_true", "unexplained_pct_of_expected", "true_other_pct_of_expected",
        "other_recovery_ratio", "z_mean_positive", "z_mean_clean", "z_sd_clean",
        "alert_rate_positive", "alert_rate_clean", "assessable_share_positive",
        "assessable_share_clean",
    ]
    with pd.option_context("display.width", 250, "display.max_columns", 30,
                           "display.float_format", "{:.3f}".format):
        print(f"\n{len(seeds)} worlds per scenario; means across worlds\n")
        print(summarize(results)[show].T)
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
