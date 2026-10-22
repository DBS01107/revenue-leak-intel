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
from atlas.estimators.censoring import conditional_lost
from atlas.evaluation.metrics import evaluate
from atlas.simulator import SimConfig, simulate

log = logging.getLogger("atlas.evaluation")

ORACLE = "oracle_reference"  # true expected demand, unconditional: reference, NOT an estimator
ORACLE_COND = "oracle_conditional"  # true mean and true dispersion + conditional expectation


def run_one(
    cfg: SimConfig,
    half_window: int = 28,
    k_dispersion: float | None = None,
    methods: tuple[str, ...] | None = None,
) -> pd.DataFrame:
    """One simulated world -> one row of metrics per estimator (plus the oracle)."""
    if cfg.tier < 2:
        raise ValueError("evaluation needs tier >= 2 data")
    res = simulate(cfg)
    obs, truth = res.observations, res.truth
    validate_observations(obs, tier=cfg.tier).raise_if_errors()

    rows = []
    needs_frac = ("fraction_aware", "fraction_em")
    wanted = METHODS if methods is None else methods
    unknown = set(wanted) - set(METHODS)
    if unknown:
        raise ValueError(f"unknown methods: {sorted(unknown)}")
    chosen = [m for m in wanted if m not in needs_frac or "in_stock_fraction" in obs.columns]
    for method in chosen:
        est = estimate_lost_sales(obs, method, half_window, k_dispersion)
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

    # Oracle with the right model class: true mean + true dispersion, conditional on censoring.
    idx = np.nonzero(joined["flagged"].to_numpy())[0]
    cond_lost = np.zeros(len(joined))
    m_c, _ = conditional_lost(
        joined["units_sold"].to_numpy()[idx],
        joined["true_latent_rate"].to_numpy()[idx],
        cfg.demand.overdispersion_shape,
    )
    cond_lost[idx] = m_c
    oracle_c = joined[keys + ["flagged"]].assign(est_lost_units=cond_lost, est_lost_revenue=cond_lost * price)
    rows.append({"estimator": ORACLE_COND, **evaluate(oracle_c, truth)})

    out = pd.DataFrame(rows)
    out.insert(0, "seed", cfg.seed)
    return out


def run_experiment(
    cfg: SimConfig,
    seeds: list[int],
    half_window: int = 28,
    k_dispersion: float | None = None,
    methods: tuple[str, ...] | None = None,
) -> pd.DataFrame:
    frames = []
    for s in seeds:
        log.info("seed %d", s)
        frames.append(run_one(dataclasses.replace(cfg, seed=s), half_window, k_dispersion, methods))
    return pd.concat(frames, ignore_index=True)


def summarize(results: pd.DataFrame) -> pd.DataFrame:
    """Mean and standard deviation across seeds, per estimator."""
    metrics = [c for c in results.columns if c not in ("seed", "estimator")]
    g = results.groupby("estimator", sort=False)[metrics]
    mean, sd = g.mean(), g.std(ddof=1)
    out = mean.add_suffix("_mean").join(sd.add_suffix("_sd"))
    return out
