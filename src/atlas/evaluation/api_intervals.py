"""Do the intervals the API actually serves cover the truth? (provisional-policy check)

Builds each simulated world into an API ``Dataset``, takes the same lost-revenue estimates
the endpoints return (store-SKU level and the dataset total), and checks them against sealed
truth under the calibration stress scenarios. The policy constants were chosen on these same
scenarios, so this is an in-sample sanity check, not validation.

Usage: python -m atlas.evaluation.api_intervals --config configs/baseline.yaml --seeds 10
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
import pandas as pd

from atlas.api.service import DEFAULT_METHOD, Dataset
from atlas.api.uncertainty import make_estimate
from atlas.evaluation.calibrate import SCENARIOS, apply_overrides
from atlas.simulator import SimConfig, simulate

KEYS = ["store_id", "sku_id", "date"]


def check_world(cfg: SimConfig, method: str = DEFAULT_METHOD) -> dict[str, float]:
    res = simulate(cfg)
    ds = Dataset("w", "w", True, cfg.tier, res.observations)
    est = ds.estimates(method)
    truth = res.truth[[*KEYS, "true_lost_revenue"]]
    m = est.merge(truth, on=KEYS, how="inner", validate="one_to_one")
    m = m.assign(var_rev=m["sd_revenue"] ** 2)
    g = m.groupby(["store_id", "sku_id"]).agg(
        est=("est_lost_revenue", "sum"),
        var=("var_rev", "sum"),
        true=("true_lost_revenue", "sum"),
        n_flag=("flagged", "sum"),
    )
    active = g[g["n_flag"] > 0]
    covered, widths = [], []
    for row in active.itertuples():
        e = make_estimate(float(row.est), math.sqrt(float(row.var)))
        covered.append(e["lower"] <= row.true <= e["upper"])
        widths.append((e["upper"] - e["lower"]) / max(float(row.true), 1e-9))
    total = make_estimate(float(g["est"].sum()), math.sqrt(float(g["var"].sum())))
    true_total = float(g["true"].sum())
    return {
        "sku_cov_90": float(np.mean(covered)),
        "sku_rel_width": float(np.median(widths)),
        "total_covered": float(total["lower"] <= true_total <= total["upper"]),
        "total_bias_pct": 100 * (float(g["est"].sum()) / true_total - 1),
        "total_rel_halfwidth_pct": 100 * (total["upper"] - total["lower"]) / 2 / true_total,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Coverage of the API's served intervals.")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--out", type=Path, default=Path("results/api_intervals.csv"))
    args = parser.parse_args(argv)

    base = SimConfig.from_yaml(args.config)
    rows = []
    for name, overrides in SCENARIOS.items():
        scen = apply_overrides(base, overrides)
        for seed in range(args.seeds):
            cfg = SimConfig.from_dict({**scen.to_dict(), "seed": seed})
            rows.append({"scenario": name, "seed": seed, **check_world(cfg)})
    per_world = pd.DataFrame(rows)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    per_world.to_csv(args.out, index=False)
    summary = per_world.groupby("scenario", sort=False).mean(numeric_only=True).drop(columns="seed")
    summary = summary.rename(columns={"total_covered": "total_cov_90"})
    with pd.option_context("display.width", 200, "display.float_format", "{:.2f}".format):
        print(f"\n{args.seeds} worlds per scenario; nominal interval level 0.90 (lost REVENUE)")
        print(summary.to_string())
    print(f"\nper-world results written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
