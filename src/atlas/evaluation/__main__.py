"""CLI: python -m atlas.evaluation --config configs/baseline.yaml --seeds 20"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

import pandas as pd

from atlas.evaluation.harness import run_experiment, summarize
from atlas.simulator import SimConfig


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score baseline estimators against sealed truth.")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--seeds", type=int, default=20, help="number of simulated worlds")
    parser.add_argument("--seed-start", type=int, default=0)
    parser.add_argument("--half-window", type=int, default=28)
    parser.add_argument("--dispersion", type=float, default=None, help="override NB size k (sensitivity analysis)")
    parser.add_argument("--methods", type=str, default=None, help="comma-separated subset of estimators")
    parser.add_argument("--out", type=Path, default=Path("results/rq1_baselines.csv"))
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    cfg = SimConfig.from_yaml(args.config)
    seeds = list(range(args.seed_start, args.seed_start + args.seeds))
    methods = tuple(args.methods.split(",")) if args.methods else None
    results = run_experiment(cfg, seeds, args.half_window, args.dispersion, methods)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.out, index=False)

    summary = summarize(results)
    show = [
        "units_bias_pct_mean", "units_bias_pct_sd", "revenue_bias_pct_mean",
        "row_wape_mean", "sku_wape_mean", "sku_rank_corr_mean", "precision_mean", "recall_mean",
    ]
    with pd.option_context("display.width", 200, "display.max_columns", 20, "display.float_format", "{:.3f}".format):
        print(f"\n{len(seeds)} simulated worlds, half_window={args.half_window}, config={args.config}")
        print(summary[show].to_string())
    print(f"\nper-seed results written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
