"""Peer-based expected demand: a baseline that a store-specific event cannot contaminate.

EXPERIMENTAL (D24 gate). Model, per store-SKU series n of SKU k on day t:

    expected[n, t] = level[n] * calendar[k, t] * (1 + lift * discount[n, t])

``calendar[k, t]`` is learned from the SAME SKU in OTHER stores, with the series itself left
out, so a dip confined to one store never shifts its own baseline. ``level[n]`` is the series'
own long-run scale and ``lift`` is one chain-wide promo response.

What this assumes (and a real chain may not satisfy):
  * a multiplicative store x (SKU, day) structure: the same weekday/seasonal/holiday pattern
    reaches every store that carries the SKU (the simulator is built this way, so a pass in
    simulation is necessary evidence, not sufficient evidence)
  * events that are chain-wide or SKU-wide are NOT detectable: they move the peers too
  * stockout days carry no weight in the fit (their sales are censored)
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def peer_expected_units(
    sold: np.ndarray,
    flagged: np.ndarray,
    discount: np.ndarray,
    sku_ids: np.ndarray,
    n_iter: int = 15,
    pseudo: float = 1.0,
) -> np.ndarray:
    """Expected units per series-day, shape [n_series, n_days]. Observed data only."""
    t = sold.shape[1]
    sku_idx, uniq = pd.factorize(sku_ids)
    n_sku = len(uniq)
    w = (~flagged).astype(float)
    x = sold.astype(float)
    d = discount.astype(float)

    def per_sku(a: np.ndarray) -> np.ndarray:
        out = np.zeros((n_sku, t))
        np.add.at(out, sku_idx, a)
        return out

    f = np.ones((n_sku, t))
    lift = 0.0
    for _ in range(n_iter):
        m = 1.0 + lift * d
        level = (w * x).sum(1) / np.maximum((w * f[sku_idx] * m).sum(1), 1e-12)
        f = (per_sku(w * x) + pseudo) / (per_sku(w * level[:, None] * m) + pseudo)
        f /= np.maximum(f.mean(axis=1, keepdims=True), 1e-12)
        base = level[:, None] * f[sku_idx]
        z = base * d
        denom = float((w * z * z).sum())
        lift = max(float((w * (x - base) * z).sum()) / denom, 0.0) if denom > 0 else 0.0

    m = 1.0 + lift * d
    level = (w * x).sum(1) / np.maximum((w * f[sku_idx] * m).sum(1), 1e-12)
    own_num = w * x
    own_den = w * level[:, None] * m
    num_loo = np.maximum(per_sku(own_num)[sku_idx] - own_num, 0.0)
    den_loo = np.maximum(per_sku(own_den)[sku_idx] - own_den, 0.0)
    f_loo = (num_loo + pseudo) / (den_loo + pseudo)  # peers only: the series itself is left out
    return level[:, None] * f_loo * m
