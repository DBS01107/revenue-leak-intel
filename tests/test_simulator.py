import dataclasses

import numpy as np
import pandas as pd
import pytest

from atlas.contract import validate_observations
from atlas.simulator import (
    TRUTH_ONLY_COLUMNS,
    InventoryConfig,
    SimConfig,
    simulate,
)

SMALL = SimConfig(seed=7, n_stores=3, n_skus=20, n_days=120)


def test_same_seed_gives_identical_data():
    a = simulate(SMALL)
    b = simulate(SMALL)
    pd.testing.assert_frame_equal(a.observations, b.observations)
    pd.testing.assert_frame_equal(a.truth, b.truth)


def test_different_seed_gives_different_data():
    a = simulate(SMALL)
    b = simulate(dataclasses.replace(SMALL, seed=8))
    assert not a.observations["units_sold"].equals(b.observations["units_sold"])


def test_shapes_and_keys():
    r = simulate(SMALL)
    assert len(r.observations) == 3 * 20 * 120
    assert len(r.truth) == len(r.observations)
    keys = ["store_id", "sku_id", "date"]
    pd.testing.assert_frame_equal(r.observations[keys], r.truth[keys])


def test_censoring_identity_holds():
    t = simulate(SMALL).truth
    obs = simulate(SMALL).observations
    assert (t["true_lost_units"] >= 0).all()
    assert (obs["units_sold"].to_numpy() <= t["true_demand"].to_numpy()).all()
    assert (obs["units_sold"].to_numpy() + t["true_lost_units"].to_numpy()
            == t["true_demand"].to_numpy()).all()


def test_truth_only_columns_never_in_observations():
    r = simulate(SMALL)
    assert not set(TRUTH_ONLY_COLUMNS) & set(r.observations.columns)
    assert set(TRUTH_ONLY_COLUMNS) <= set(r.truth.columns)


@pytest.mark.parametrize("tier", [1, 2, 3])
def test_observations_satisfy_contract_for_each_tier(tier):
    r = simulate(dataclasses.replace(SMALL, tier=tier))
    report = validate_observations(r.observations, tier=tier)
    assert report.ok, report.errors
    # the simulator's stock dynamics must also reconcile exactly
    assert "stock_balance_mismatch" not in report.warning_codes()
    assert "missing_rows" not in report.warning_codes()


def test_lower_tiers_hide_columns():
    t1 = simulate(dataclasses.replace(SMALL, tier=1)).observations
    assert "on_hand_end_of_day" not in t1.columns
    t2 = simulate(dataclasses.replace(SMALL, tier=2, emit_in_stock_fraction=False)).observations
    assert "on_hand_end_of_day" in t2.columns and "in_stock_fraction" not in t2.columns


def test_stockouts_occur_at_a_plausible_rate():
    t = simulate(SMALL).truth
    rate = float((t["true_lost_units"] > 0).mean())
    assert 0.0 < rate < 0.5


def test_no_supply_failures_means_no_supply_failure_cause():
    cfg = dataclasses.replace(SMALL, inventory=InventoryConfig(supply_failure_prob=0.0))
    t = simulate(cfg).truth
    assert (t["stockout_cause"] != "supply_failure").all()


def test_cause_is_none_exactly_when_nothing_was_lost():
    t = simulate(SMALL).truth
    lost = t["true_lost_units"].to_numpy() > 0
    none = (t["stockout_cause"] == "none").to_numpy()
    assert (lost == ~none).all()


def test_in_stock_fraction_semantics():
    """0 when empty all day; 1 only if stock lasted to close; strictly between otherwise."""
    r = simulate(SMALL)
    o = r.observations
    frac = o["in_stock_fraction"].to_numpy()
    empty_all_day = ((o["units_sold"] == 0) & (o["on_hand_end_of_day"] == 0)).to_numpy()
    assert (frac[empty_all_day] == 0.0).all()  # NOT 1.0 just because no one came
    stock_left = (o["on_hand_end_of_day"] > 0).to_numpy()
    assert (frac[stock_left] == 1.0).all()
    assert ((frac[~stock_left & ~empty_all_day] > 0) & (frac[~stock_left & ~empty_all_day] <= 1)).all()


def test_fraction_does_not_reveal_whether_demand_exceeded_stock():
    """Zero-stock-at-close days with and without lost sales must both have fraction < 1."""
    r = simulate(SMALL)
    o, t = r.observations, r.truth
    out_at_close = ((o["on_hand_end_of_day"] == 0) & (o["units_sold"] >= 1)).to_numpy()
    frac = o["in_stock_fraction"].to_numpy()
    lost = (t["true_lost_units"] > 0).to_numpy()
    assert (frac[out_at_close] < 1.0).all()
    assert (out_at_close & ~lost).sum() > 0  # exact-clear days exist and look the same


@pytest.mark.parametrize(
    "bad",
    [
        {"n_days": 0},
        {"tier": 4},
        {"n_stores": 0},
    ],
)
def test_invalid_config_is_rejected(bad):
    with pytest.raises(ValueError):
        SimConfig(**bad)


def test_unknown_config_key_is_rejected():
    with pytest.raises(ValueError):
        SimConfig.from_dict({"n_stor": 3})  # typo must not be silently ignored


def test_config_roundtrip_and_hash_stable():
    d = SMALL.to_dict()
    again = SimConfig.from_dict(d)
    assert again == SMALL
    assert again.sha256() == SMALL.sha256()


def test_in_stock_fraction_does_not_reveal_true_demand_exactly():
    """Regression: sold / in_stock_fraction must be a noisy estimate of demand, not exact."""
    r = simulate(SMALL)
    o, t = r.observations, r.truth
    m = ((t["true_lost_units"] > 0) & (o["units_sold"] > 0)).to_numpy()
    assert m.sum() > 20
    recovered = o["units_sold"].to_numpy()[m] / o["in_stock_fraction"].to_numpy()[m]
    err = np.abs(recovered - t["true_demand"].to_numpy()[m])
    assert (err > 1e-6).mean() > 0.9


def test_in_stock_fraction_valid_range():
    frac = simulate(SMALL).truth["true_in_stock_fraction"].to_numpy()
    assert ((frac >= 0) & (frac <= 1)).all()


def test_arrival_skew_changes_only_the_sell_out_clock_time():
    base = simulate(SMALL)
    morning = simulate(dataclasses.replace(SMALL, demand=dataclasses.replace(SMALL.demand, arrival_skew=0.5)))
    evening = simulate(dataclasses.replace(SMALL, demand=dataclasses.replace(SMALL.demand, arrival_skew=2.0)))
    # demand, sales and stock are untouched
    for other in (morning, evening):
        pd.testing.assert_series_equal(base.observations["units_sold"], other.observations["units_sold"])
        pd.testing.assert_series_equal(
            base.observations["on_hand_end_of_day"], other.observations["on_hand_end_of_day"]
        )
    out = (base.observations["on_hand_end_of_day"] == 0) & (base.observations["units_sold"] >= 1)

    def mean_frac(result):
        return result.observations.loc[out, "in_stock_fraction"].mean()

    assert mean_frac(morning) < mean_frac(base) < mean_frac(evening)  # morning-heavy arrivals sell out earlier on the clock


def test_arrival_skew_must_be_positive():
    with pytest.raises(ValueError):
        SimConfig(demand=dataclasses.replace(SMALL.demand, arrival_skew=0.0))
