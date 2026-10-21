"""Experiment harness: simulate -> estimate -> score against sealed truth.

This is the ONLY place that reads truth. Estimators receive observations alone.
"""

from __future__ import annotations

import dataclasses
import logging

import numpy as np
import pandas as pd

from atlas.contract import validate_observations
from atlas.estimators import METHODS, estimate_lost_sales
from atlas.evaluation.metrics import evaluate
from atlas.simulator import SimConfig, simulate

log = logging.getLogger("atlas.evaluation")

ORACLE = "oracle_reference"  # uses truth; an upper-bound reference, NOT a real estimator


def run_one(cfg: SimConfig, half_window: int = 28) -> pd.DataFrame:
    """One simulated world -> one row of metrics per estimator (plus the oracle)."""
    if cfg.tier < 2:
        raise ValueError("evaluation needs tier >= 2 data")
    res = simulate(cfg)
    obs, truth = res.observations, res.truth
    validate_observations(obs, tier=cfg.tier).raise_if_errors()

    rows = []
    for method in METHODS:
        est = estimate_lost_sales(obs, method, half_window)
        rows.append({"estimator": method, **evaluate(est, truth)})

    # Oracle reference: true expected demand on flagged days, observed prices.
    base = estimate_lost_sales(obs, "naive_all", half_window)
    keys = ["store_id", "sku_id", "date"]
    joined = (
        base[keys + ["flagged"]]
        .merge(truth[keys + ["true_latent_rate"]], on=keys, validate="one_to_one")
        .merge(obs[keys + ["units_sold", "list_price", "discount_pct"]], on=keys, validate="one_to_one")
    )
    lost = np.where(
        joined["flagged"], np.maximum(joined["true_latent_rate"] - joined["units_sold"], 0.0), 0.0
    )
    price = joined["list_price"] * (1 - joined["discount_pct"])
    oracle = joined[keys + ["flagged"]].assign(est_lost_units=lost, est_lost_revenue=lost * price)
    rows.append({"estimator": ORACLE, **evaluate(oracle, truth)})

    out = pd.DataFrame(rows)
    out.insert(0, "seed", cfg.seed)
    return out


def run_experiment(cfg: SimConfig, seeds: list[int], half_window: int = 28) -> pd.DataFrame:
    frames = []
    for s in seeds:
        log.info("seed %d", s)
        frames.append(run_one(dataclasses.replace(cfg, seed=s), half_window))
    return pd.concat(frames, ignore_index=True)


def summarize(results: pd.DataFrame) -> pd.DataFrame:
    """Mean and standard deviation across seeds, per estimator."""
    metrics = [c for c in results.columns if c not in ("seed", "estimator")]
    g = results.groupby("estimator", sort=False)[metrics]
    mean, sd = g.mean(), g.std(ddof=1)
    out = mean.add_suffix("_mean").join(sd.add_suffix("_sd"))
    return out
