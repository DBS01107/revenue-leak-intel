"""Baseline lost-sales estimators (v0). Observed data only.

Shared pipeline:
  1. DETECT: a store-SKU-day is flagged as a stockout day when end-of-day stock is 0.
  2. BASELINE: estimate expected demand for that day from OTHER days in a centered
     window (the day's own sales are never used). This is a retrospective estimate,
     not a forecast, so using days on both sides is legitimate.
  3. QUANTIFY: lost units = max(expected demand - units sold, 0) on flagged days, else 0.

Methods differ only in step 2:
  naive_all      - window mean over all days (ignores censoring)
  drop_censored  - window mean over unflagged days only

Known limitations (deliberate, to be addressed by later models): no weekday,
seasonality or promo adjustment; the flag also catches days stock hit exactly zero
at close with no unmet demand; revenue only (no margin yet).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from atlas.estimators.panel import to_panel

METHODS: tuple[str, ...] = ("naive_all", "drop_censored")


def detect_stockouts(on_hand_end_of_day: np.ndarray) -> np.ndarray:
    return on_hand_end_of_day == 0


def window_rate(values: np.ndarray, include: np.ndarray, half_window: int) -> np.ndarray:
    """Mean of ``values`` over included days in [t-W, t+W], excluding day t itself.

    ``values``/``include`` are [N, T]. Where a window has no included day, falls back to
    the series' overall included mean, then to the global included mean, then 0.
    """
    if half_window < 1:
        raise ValueError("half_window must be >= 1")
    n, t = values.shape
    inc = include.astype(float)
    v = values.astype(float) * inc

    cs_v = np.concatenate([np.zeros((n, 1)), np.cumsum(v, axis=1)], axis=1)
    cs_n = np.concatenate([np.zeros((n, 1)), np.cumsum(inc, axis=1)], axis=1)
    idx = np.arange(t)
    lo = np.clip(idx - half_window, 0, t - 1)
    hi = np.clip(idx + half_window, 0, t - 1)
    sum_win = cs_v[:, hi + 1] - cs_v[:, lo] - v  # exclude day t itself
    cnt_win = cs_n[:, hi + 1] - cs_n[:, lo] - inc

    tot_n = cs_n[:, -1]
    tot_v = cs_v[:, -1]
    with np.errstate(divide="ignore", invalid="ignore"):
        row_mean = np.where(tot_n > 0, tot_v / np.maximum(tot_n, 1), np.nan)
        global_mean = tot_v.sum() / tot_n.sum() if tot_n.sum() > 0 else 0.0
        local = np.where(cnt_win > 0, sum_win / np.maximum(cnt_win, 1), np.nan)
    fallback = np.where(np.isnan(row_mean), global_mean, row_mean)[:, None]
    return np.where(np.isnan(local), fallback, local)


def estimate_lost_sales(obs: pd.DataFrame, method: str, half_window: int = 28) -> pd.DataFrame:
    """Return one row per store-SKU-day with est_demand, est_lost_units, est_lost_revenue."""
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r}; choose from {METHODS}")

    needed = ["units_sold", "on_hand_end_of_day", "list_price", "discount_pct"]
    if "on_hand_end_of_day" not in obs.columns:
        raise ValueError("estimators need tier >= 2 data (on_hand_end_of_day is missing)")
    panel = to_panel(obs, needed)
    sold = panel.arrays["units_sold"].astype(float)
    flagged = detect_stockouts(panel.arrays["on_hand_end_of_day"])

    include = np.ones_like(flagged, dtype=bool) if method == "naive_all" else ~flagged
    est_demand = window_rate(sold, include, half_window)
    est_lost = np.where(flagged, np.maximum(est_demand - sold, 0.0), 0.0)

    price = panel.arrays["list_price"].astype(float) * (1.0 - panel.arrays["discount_pct"].astype(float))
    return panel.to_long(
        {
            "flagged": flagged,
            "est_demand": est_demand,
            "est_lost_units": est_lost,
            "est_lost_revenue": est_lost * price,
        }
    )
