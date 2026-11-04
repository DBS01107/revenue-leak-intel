"""Expected-revenue baseline and the revenue gap table. Initial implementation (v0).

Per store-SKU-day:

    expected_revenue = expected_units * price        (baseline: what normal conditions give)
    gap_revenue      = expected_revenue - actual_revenue
    stockout_revenue = estimated lost revenue on stockout days (the one cause quantified so far)
    unexplained      = gap_revenue - stockout_revenue

Sign convention: positive means revenue below expectation. Negative gaps are kept, not clipped,
so aggregate totals stay unbiased.

Read this before using the numbers:
  * The baseline is the local-window estimate used for stockouts (half_window days either
    side, covariates for weekday and promo). It is a counterfactual, not an observation.
  * A day-level gap is mostly demand noise, and flagged days are selected for high demand, so
    day-level "unexplained" is negative on stockout days by construction. The gap is meaningful
    only when summed over a period, a store-SKU, a SKU or a store.
  * A baseline built from a window around each day absorbs any slump longer than about the
    window: a long slump looks like "normal" and shows up as no gap. A longer half_window sees
    longer slumps but reacts to real level changes more slowly.
  * noise_sd_revenue covers demand noise only (negative binomial). It does NOT include the
    uncertainty of the baseline itself, so unexplained / noise_sd is not a calibrated z-score.
    docs/FINDINGS.md reports how far off it is in simulation.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from atlas.estimators.baselines import detect_stockouts, estimate_lost_sales
from atlas.estimators.censoring import estimate_dispersion
from atlas.estimators.panel import to_panel
from atlas.leakage.peer import peer_expected_units

# A period with fewer expected units than this is too thin to judge: its z is left undefined
# (NaN) instead of dividing by a near-zero noise estimate.
MIN_EXPECTED_UNITS = 5.0

_SUM_COLUMNS: tuple[str, ...] = (
    "days",
    "flagged_days",
    "actual_units",
    "expected_units",
    "actual_revenue",
    "expected_revenue",
    "gap_revenue",
    "stockout_revenue",
    "unexplained_revenue",
    "noise_var_revenue",
)


def build_gap(
    obs: pd.DataFrame,
    method: str = "covariate_cond",
    half_window: int = 28,
    k_dispersion: float | None = None,
    baseline: str = "local",
) -> pd.DataFrame:
    """One row per store-SKU-day with expected vs actual revenue and the stockout share.

    ``baseline`` is "local" (window around each day, default) or "peer" (same SKU in other
    stores; experimental, see atlas.leakage.peer). The stockout estimate always uses the
    local-window estimator; ``half_window`` only affects that and the local baseline.
    """
    if baseline not in ("local", "peer"):
        raise ValueError(f"baseline must be 'local' or 'peer', got {baseline!r}")
    est = estimate_lost_sales(obs, method, half_window, k_dispersion)
    panel = to_panel(obs, ["units_sold", "on_hand_end_of_day", "list_price", "discount_pct"])
    n, t = panel.shape
    sold = panel.arrays["units_sold"].astype(float)
    price = panel.arrays["list_price"].astype(float) * (1.0 - panel.arrays["discount_pct"].astype(float))
    flagged = detect_stockouts(panel.arrays["on_hand_end_of_day"])

    aligned = (
        np.array_equal(est["sku_id"].to_numpy(), np.repeat(panel.keys["sku_id"].to_numpy(), t))
        and np.array_equal(est["date"].to_numpy(), np.tile(panel.dates.to_numpy(), n))
    )
    if not aligned:  # estimator output must line up with the panel; refuse rather than misjoin
        raise ValueError("estimator output is not aligned with the observation panel")
    if baseline == "peer":
        mu = peer_expected_units(
            sold, flagged, panel.arrays["discount_pct"].astype(float), panel.keys["sku_id"].to_numpy()
        )
    else:
        mu = est["est_demand"].to_numpy(dtype=float).reshape(n, t)
    mu = np.maximum(mu, 0.0)  # the fit can give -1e-16
    lost_revenue = est["est_lost_revenue"].to_numpy(dtype=float).reshape(n, t)

    k = k_dispersion if k_dispersion is not None else estimate_dispersion(sold, mu, ~flagged)
    expected_revenue = mu * price
    actual_revenue = sold * price
    gap = expected_revenue - actual_revenue
    return panel.to_long(
        {
            "price": price,
            "flagged": est["flagged"].to_numpy().reshape(n, t),
            "actual_units": sold,
            "expected_units": mu,
            "actual_revenue": actual_revenue,
            "expected_revenue": expected_revenue,
            "gap_revenue": gap,
            "stockout_revenue": lost_revenue,
            "unexplained_revenue": gap - lost_revenue,
            "noise_var_revenue": price**2 * (mu + mu**2 / k),
        }
    )


def aggregate_gap(
    gap: pd.DataFrame,
    by: tuple[str, ...] = ("store_id", "sku_id"),
    freq: str | None = None,
    min_expected_units: float = MIN_EXPECTED_UNITS,
) -> pd.DataFrame:
    """Sum the gap over groups (``by``) and optionally time bins (``freq``, e.g. "28D").

    ``assessable`` is False for rows with fewer than ``min_expected_units`` expected units;
    their ``unexplained_over_noise_sd`` is NaN (too little volume to judge).
    """
    frame = gap.assign(days=1, flagged_days=gap["flagged"].astype(int))
    cols = list(_SUM_COLUMNS)
    group_keys: list = list(by)
    if freq is not None:
        group_keys.append(pd.Grouper(key="date", freq=freq))
    if group_keys:
        out = frame.groupby(group_keys, sort=True)[cols].sum().reset_index()
    else:
        out = frame[cols].sum().to_frame().T
    out["noise_sd_revenue"] = np.sqrt(out["noise_var_revenue"])
    out["assessable"] = (out["expected_units"] >= min_expected_units) & (out["noise_sd_revenue"] > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        out["unexplained_over_noise_sd"] = np.where(
            out["assessable"], out["unexplained_revenue"] / out["noise_sd_revenue"], np.nan
        )
        out["gap_pct_of_expected"] = np.where(
            out["expected_revenue"] > 0, 100 * out["gap_revenue"] / out["expected_revenue"], np.nan
        )
    return out.drop(columns=["noise_var_revenue"])
