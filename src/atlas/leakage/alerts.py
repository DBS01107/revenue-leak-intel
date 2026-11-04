"""Screening alerts for a store (or a SKU) over a period. EXPERIMENTAL (D24 gate, see D26).

Per series (store-SKU) and period, ``unexplained / noise sd`` is a z-like score. A unit (a
store, or a SKU across stores) combines its series' scores with a Stouffer sum, which weights
every series equally instead of letting the few highest-revenue SKUs dominate, then is compared
with its peers in the same period, which removes the baseline bias common to everyone.

    z_combined = sum(z_i) / sqrt(m)                 over the unit's assessable series
    z_relative = z_combined - median over units in the same period
    alert      = z_relative > k * robust_sd(z_relative)

Read before use:
  * a screening signal, not an amount in currency (D23, D24)
  * needs at least ``min_units`` units per period (the peer median) and ``min_series`` series
    per unit; otherwise the score is NaN (not judged)
  * assumes the cause hits some units and not most of them: a chain-wide event moves the
    median too and is invisible by construction
  * the sum assumes the series' errors are roughly independent
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from atlas.leakage.gap import MIN_EXPECTED_UNITS, aggregate_gap

MAD_TO_SD = 1.4826


def unit_scores(
    gap: pd.DataFrame,
    unit: str = "store_id",
    freq: str = "28D",
    min_series: int = 5,
    min_units: int = 5,
    min_expected_units: float = MIN_EXPECTED_UNITS,
) -> pd.DataFrame:
    """One row per unit and period: n_series, z_combined, z_relative (NaN when not judged)."""
    per = aggregate_gap(gap, by=("store_id", "sku_id"), freq=freq, min_expected_units=min_expected_units)
    per = per[per["days"] == per.groupby(["store_id", "sku_id"])["days"].transform("max")]  # full periods
    per = per[per["assessable"]]
    out = (
        per.groupby([unit, "date"])["unexplained_over_noise_sd"]
        .agg(z_sum="sum", n_series="count")
        .reset_index()
    )
    judged = out["n_series"] >= min_series
    out["z_combined"] = np.where(judged, out["z_sum"] / np.sqrt(out["n_series"].clip(lower=1)), np.nan)
    peers = out.groupby("date")["z_combined"]
    enough = peers.transform("count") >= min_units
    out["z_relative"] = np.where(enough, out["z_combined"] - peers.transform("median"), np.nan)
    return out.drop(columns=["z_sum"])


def robust_sd(values: pd.Series) -> float:
    """Median-absolute-deviation estimate of the spread; ignores NaN."""
    v = values.dropna()
    return MAD_TO_SD * float((v - v.median()).abs().median()) if len(v) else float("nan")


def flag_alerts(scores: pd.DataFrame, k: float = 3.0) -> pd.DataFrame:
    """Add ``alert`` (z_relative above k robust sds of all z_relative values) and ``z_scale``."""
    scale = robust_sd(scores["z_relative"])
    flagged = scores.assign(z_scale=scale)
    flagged["alert"] = (scale > 0) & (flagged["z_relative"] > k * scale)
    return flagged
