"""Baseline lost-sales estimators (v0). Observed data only.

Shared pipeline:
  1. DETECT: a store-SKU-day is flagged as a stockout day when end-of-day stock is 0.
  2. BASELINE: estimate expected demand for that day from OTHER days in a centered
     window (the day's own sales are never used). This is a retrospective estimate,
     not a forecast, so using days on both sides is legitimate.
  3. QUANTIFY: lost units = max(expected demand - units sold, 0) on flagged days, else 0.

Methods form an ablation ladder; each adds one idea to the previous one:
  naive_all        window mean over all days (ignores censoring)
  drop_censored    window mean over unflagged days only
  censored_cond    + lost = E[D | D >= sold] - sold under a negative binomial (selection fix)
  covariate_cond   + weekday and promo adjustment of expected demand
  fraction_aware   + sell-out timing (in_stock_fraction) via a Bayesian update (needs the
                   optional tier-2 field; assumes uniform intra-day arrivals)
  covariate_em     covariate_cond, but the demand level is re-estimated with the censored
                   days' expected demand filled in, iterated (EM-style) so that flagged,
                   high-demand days no longer drag the baseline down
  fraction_em      covariate_em + sell-out timing

Status of the EM methods: EXPERIMENTAL. In the simulator they flip the sign of the
remaining bias (about -5% to about +5%) instead of removing it, because the window-based
level model itself runs about 4% high on flagged days even when fitted to complete true
demand. They are kept for research (see docs) but are not recommended as the default.

The first two compute lost = max(expected - sold, 0); the last three use the conditional
expectation and also return a posterior sd (est_lost_sd) for uncertainty work.

Known limitations (deliberate, to be addressed by later models): no weekday,
seasonality or promo adjustment; the flag also catches days stock hit exactly zero
at close with no unmet demand; revenue only (no margin yet).
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd

from atlas.estimators.censoring import conditional_lost, estimate_dispersion
from atlas.estimators.panel import to_panel

METHODS: tuple[str, ...] = (
    "naive_all",
    "drop_censored",
    "censored_cond",
    "covariate_cond",
    "fraction_aware",
    "covariate_em",
    "fraction_em",
)

EM_METHODS: tuple[str, ...] = ("covariate_em", "fraction_em")
EM_MAX_ITER = 5
EM_TOL = 5e-3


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


def _covariate_fitter(
    discount: np.ndarray, dow: np.ndarray, half_window: int
) -> Callable[[np.ndarray, np.ndarray], np.ndarray]:
    """Closure: (values, flagged) -> covariate-adjusted expected demand [N, T]."""
    from atlas.estimators.covariates import fit_covariate_model  # lazy: avoids a cycle

    def fit(values: np.ndarray, flags: np.ndarray) -> np.ndarray:
        return fit_covariate_model(values, flags, discount, dow, half_window).mu

    return fit


def estimate_lost_sales(
    obs: pd.DataFrame,
    method: str,
    half_window: int = 28,
    k_dispersion: float | None = None,
) -> pd.DataFrame:
    """One row per store-SKU-day: est_demand (prior mean), est_lost_units, est_lost_sd,
    est_lost_revenue, flagged. ``k_dispersion`` overrides the estimated NB size
    (used for sensitivity analysis)."""
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r}; choose from {METHODS}")
    if "on_hand_end_of_day" not in obs.columns:
        raise ValueError("estimators need tier >= 2 data (on_hand_end_of_day is missing)")
    use_frac = method in ("fraction_aware", "fraction_em")
    if use_frac and "in_stock_fraction" not in obs.columns:
        raise ValueError(f"{method} needs the optional in_stock_fraction column")

    cols = ["units_sold", "on_hand_end_of_day", "list_price", "discount_pct"]
    if use_frac:
        cols.append("in_stock_fraction")
    panel = to_panel(obs, cols)
    sold = panel.arrays["units_sold"].astype(float)
    discount = panel.arrays["discount_pct"].astype(float)
    flagged = detect_stockouts(panel.arrays["on_hand_end_of_day"])
    dow = panel.dates.dayofweek.to_numpy()

    fitter: Callable[[np.ndarray, np.ndarray], np.ndarray] | None = None
    if method in ("naive_all", "drop_censored"):
        include = np.ones_like(flagged, dtype=bool) if method == "naive_all" else ~flagged
        mu = window_rate(sold, include, half_window)
    elif method == "censored_cond":
        mu = window_rate(sold, ~flagged, half_window)
    else:
        fitter = _covariate_fitter(discount, dow, half_window)
        mu = fitter(sold, flagged)

    est_lost = np.zeros_like(sold)
    est_sd = np.zeros_like(sold)
    out_flag = flagged.copy()
    if method in ("naive_all", "drop_censored"):
        est_lost = np.where(flagged, np.maximum(mu - sold, 0.0), 0.0)
    else:
        idx = np.nonzero(flagged)
        frac = panel.arrays["in_stock_fraction"].astype(float)[idx] if use_frac else None
        n_iter = EM_MAX_ITER if method in EM_METHODS else 0
        for it in range(n_iter + 1):
            k = k_dispersion if k_dispersion is not None else estimate_dispersion(sold, mu, ~flagged)
            mean, sd = conditional_lost(sold[idx], mu[idx], k, frac)
            if it == n_iter:
                break
            # E-step: fill censored days with expected demand; M-step: refit on "complete" data
            filled = sold.copy()
            filled[idx] = sold[idx] + mean
            new_mu = fitter(filled, np.zeros_like(flagged))
            rel = np.abs(new_mu[idx] - mu[idx]) / np.maximum(mu[idx], 1e-9)
            change = float(rel.max()) if rel.size else 0.0
            mu = new_mu
            if change < EM_TOL:
                mean, sd = conditional_lost(sold[idx], mu[idx], k, frac)
                break
        est_lost[idx], est_sd[idx] = mean, sd
        if use_frac:  # timing says stock lasted the whole day => not a loss event
            out_flag = flagged & (panel.arrays["in_stock_fraction"].astype(float) < 1.0)

    price = panel.arrays["list_price"].astype(float) * (1.0 - discount)
    return panel.to_long(
        {
            "flagged": out_flag,
            "est_demand": mu,
            "est_lost_units": est_lost,
            "est_lost_sd": est_sd,
            "est_lost_revenue": est_lost * price,
        }
    )
