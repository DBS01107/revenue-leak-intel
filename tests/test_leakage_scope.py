"""Store-wide and SKU-wide shocks: simulator scopes and the scope scoring (sealed truth)."""

import numpy as np
import pytest

from atlas.evaluation.leakage import with_demand
from atlas.evaluation.leakage_scope import score_scope
from atlas.simulator import SimConfig, simulate


def world(seed: int, scope: str, multiplier: float = 0.1, n_stores: int = 12, n_skus: int = 20):
    cfg = SimConfig.from_dict({"seed": seed, "n_stores": n_stores, "n_skus": n_skus, "n_days": 150})
    return simulate(
        with_demand(
            cfg,
            shock_prob=0.35,
            shock_length_days=14,
            shock_multiplier=multiplier,
            shock_scope=scope,
        )
    )


def shock_days(res) -> "np.ndarray":
    grid = res.truth.groupby(["store_id", "sku_id"])["true_shock_active"].sum().unstack()
    return grid.to_numpy()


def test_store_scope_shares_one_episode_across_skus_in_a_store() -> None:
    grid = shock_days(world(2, "store", n_stores=8, n_skus=10))
    assert (np.ptp(grid, axis=1) == 0).all()  # same days for every SKU of a store
    assert 0 < (grid[:, 0] > 0).sum() < 8


def test_sku_scope_shares_one_episode_across_stores_for_a_sku() -> None:
    grid = shock_days(world(2, "sku", n_stores=8, n_skus=10))
    assert (np.ptp(grid, axis=0) == 0).all()  # same days in every store for a SKU
    assert 0 < (grid[0, :] > 0).sum() < 10


def test_unknown_scope_is_rejected() -> None:
    cfg = SimConfig.from_dict({"n_stores": 2, "n_skus": 2, "n_days": 30})
    with pytest.raises(ValueError, match="shock_scope"):
        with_demand(cfg, shock_scope="region")


@pytest.mark.parametrize("seed", [1, 2])
def test_a_large_store_wide_dip_is_found_and_sized(seed: int) -> None:
    res = world(seed, "store", multiplier=0.1)
    out = score_scope(res.observations, res.truth, "store", half_window=91)
    assert out["units_positive_periods"] > 0
    never_shocked = int((shock_days(res).max(axis=1) == 0).sum())
    assert out["units_clean_periods"] == never_shocked * (150 // 28)  # full 28-day periods only
    assert out["tpr_rel"] >= 0.75
    assert out["fpr_rel"] <= 0.1
    assert 0.5 < out["recovery_rel"] < 1.2
    assert abs(out["clean_rel_mean"]) < 1.5  # the peer median removes the common baseline bias
    assert out["clean_u_pct_mean"] < -1.5  # while the raw unexplained % still carries it
