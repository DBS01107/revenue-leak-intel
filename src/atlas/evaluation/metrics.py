"""Metrics comparing estimates against sealed ground truth (evaluation only)."""

from __future__ import annotations

import numpy as np
import pandas as pd

KEYS = ["store_id", "sku_id", "date"]


def _safe_div(a: float, b: float) -> float:
    return float(a / b) if b else float("nan")


def evaluate(est: pd.DataFrame, truth: pd.DataFrame) -> dict[str, float]:
    """Score estimates (flagged, est_lost_units, est_lost_revenue) against truth.

    Metrics:
      units_bias_pct / revenue_bias_pct  total estimated vs total true loss
      row_wape       sum|est-true| / sum(true), per store-SKU-day, in units
      sku_wape       the same after summing each store-SKU's loss over the period
      sku_rank_corr  Spearman correlation of per-store-SKU lost revenue (prioritization)
      precision/recall  of the stockout flag against true_lost_units > 0
    """
    m = est.merge(truth, on=KEYS, how="inner", validate="one_to_one")
    if len(m) != len(truth) or len(m) != len(est):
        raise ValueError("estimates and truth do not cover the same store-SKU-days")

    true_u = m["true_lost_units"].to_numpy(dtype=float)
    est_u = m["est_lost_units"].to_numpy(dtype=float)
    true_r = m["true_lost_revenue"].to_numpy(dtype=float)
    est_r = m["est_lost_revenue"].to_numpy(dtype=float)

    by_sku = m.groupby(["store_id", "sku_id"]).agg(
        true_u=("true_lost_units", "sum"),
        est_u=("est_lost_units", "sum"),
        true_r=("true_lost_revenue", "sum"),
        est_r=("est_lost_revenue", "sum"),
    )
    if by_sku["true_r"].nunique() > 1 and by_sku["est_r"].nunique() > 1:
        rank_corr = float(by_sku["true_r"].rank().corr(by_sku["est_r"].rank()))
    else:
        rank_corr = float("nan")

    flagged = m["flagged"].to_numpy(dtype=bool)
    actual = true_u > 0
    tp = float((flagged & actual).sum())

    return {
        "total_true_lost_units": float(true_u.sum()),
        "total_est_lost_units": float(est_u.sum()),
        "units_bias_pct": 100 * _safe_div(est_u.sum() - true_u.sum(), true_u.sum()),
        "revenue_bias_pct": 100 * _safe_div(est_r.sum() - true_r.sum(), true_r.sum()),
        "row_wape": _safe_div(np.abs(est_u - true_u).sum(), true_u.sum()),
        "sku_wape": _safe_div(np.abs(by_sku["est_u"] - by_sku["true_u"]).sum(), by_sku["true_u"].sum()),
        "sku_rank_corr": rank_corr,
        "precision": _safe_div(tp, float(flagged.sum())),
        "recall": _safe_div(tp, float(actual.sum())),
    }
