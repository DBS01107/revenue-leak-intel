"""Reshape long observations into [series, day] arrays for vectorized estimators.

Assumption (explicit, v0): every store-SKU series covers the same contiguous daily
date range with no gaps. Real data with gaps must be regularized first; we raise
rather than guess, because a missing row means "unknown", not zero.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from atlas.contract import KEY_COLUMNS


@dataclass
class Panel:
    keys: pd.DataFrame  # [N] store_id, sku_id, one row per series
    dates: pd.DatetimeIndex  # [T]
    arrays: dict[str, np.ndarray]  # each [N, T]

    @property
    def shape(self) -> tuple[int, int]:
        return len(self.keys), len(self.dates)

    def to_long(self, columns: dict[str, np.ndarray]) -> pd.DataFrame:
        """Long frame (store_id, sku_id, date + given [N, T] arrays), sorted by key."""
        n, t = self.shape
        out = pd.DataFrame(
            {
                "store_id": np.repeat(self.keys["store_id"].to_numpy(), t),
                "sku_id": np.repeat(self.keys["sku_id"].to_numpy(), t),
                "date": np.tile(self.dates.to_numpy(), n),
            }
        )
        for name, arr in columns.items():
            if arr.shape != (n, t):
                raise ValueError(f"column {name!r} has shape {arr.shape}, expected {(n, t)}")
            out[name] = arr.ravel()
        return out


def to_panel(obs: pd.DataFrame, columns: list[str]) -> Panel:
    missing = [c for c in list(KEY_COLUMNS) + columns if c not in obs.columns]
    if missing:
        raise ValueError(f"observations missing columns: {missing}")
    if obs.duplicated(list(KEY_COLUMNS)).any():
        raise ValueError("duplicate (store_id, sku_id, date) keys")

    d = obs.sort_values(list(KEY_COLUMNS), kind="stable")
    dates = pd.DatetimeIndex(np.sort(d["date"].unique()))
    expected_days = (dates[-1] - dates[0]).days + 1
    if len(dates) != expected_days:
        raise ValueError("dates are not a contiguous daily range")

    sizes = d.groupby(["store_id", "sku_id"], sort=True).size()
    if (sizes != len(dates)).any():
        raise ValueError(
            "every store-SKU series must have one row for every date in the range "
            "(missing rows are unknown, not zero); regularize the data first"
        )

    keys = sizes.index.to_frame(index=False)
    n, t = len(keys), len(dates)
    arrays = {c: d[c].to_numpy().reshape(n, t) for c in columns}
    return Panel(keys=keys, dates=dates, arrays=arrays)
