"""Covariate-adjusted expected demand (observed data only).

Model: mu_t = level_t * weekday_factor[dow(t)] * (1 + promo_lift * discount_t)

Fitted in three steps, all from uncensored (not flagged) days so censoring does not
bias the factors:
  1. a rough level from unflagged, non-promo days;
  2. weekday factors (ratio of sales to level by weekday, normalized to mean 1) and a
     promo lift per unit of discount (least squares through the origin);
  3. a final level from sales divided by the fitted adjustments, using all unflagged days.

Limitations: no yearly seasonality beyond what the moving window absorbs, no trend term,
factors pooled across all store-SKUs (no per-SKU weekday shape).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from atlas.estimators.baselines import window_rate


@dataclass(frozen=True)
class CovariateFit:
    mu: np.ndarray  # [N, T] expected demand
    weekday_factor: np.ndarray  # [7], mean 1
    promo_lift: float  # extra demand multiplier per unit of discount (>= 0)


def fit_covariate_model(
    sold: np.ndarray,
    flagged: np.ndarray,
    discount: np.ndarray,
    dow: np.ndarray,
    half_window: int,
) -> CovariateFit:
    sold = sold.astype(float)
    promo = discount > 0
    clean = ~flagged

    # step 1: rough level from clean, non-promo days
    level0 = window_rate(sold, clean & ~promo, half_window)

    # step 2a: weekday factors
    use = clean & ~promo
    factors = np.ones(7)
    for g in range(7):
        sel = use & (dow[None, :] == g)
        denom = float(level0[sel].sum())
        factors[g] = float(sold[sel].sum()) / denom if denom > 0 else 1.0
    factors = factors / factors.mean()
    wk = factors[dow][None, :]

    # step 2b: promo lift by weighted least squares through the origin
    base = level0 * wk
    sel = clean & promo
    num = float((base[sel] * discount[sel] * (sold[sel] - base[sel])).sum())
    den = float((base[sel] ** 2 * discount[sel] ** 2).sum())
    lift = max(num / den, 0.0) if den > 0 else 0.0

    # step 3: final level from adjusted sales on all clean days
    adj = wk * (1.0 + lift * discount)
    level = window_rate(sold / adj, clean, half_window)
    return CovariateFit(mu=level * adj, weekday_factor=factors, promo_lift=lift)
