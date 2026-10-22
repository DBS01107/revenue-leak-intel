import dataclasses
import pathlib

import numpy as np
import pandas as pd
import pytest

from atlas.estimators import detect_stockouts, estimate_lost_sales, to_panel
from atlas.estimators.baselines import window_rate
from atlas.simulator import SimConfig, simulate

CFG = SimConfig(seed=3, n_stores=3, n_skus=25, n_days=150)


def test_window_rate_constant_series():
    v = np.full((2, 20), 3.0)
    inc = np.ones((2, 20), dtype=bool)
    assert np.allclose(window_rate(v, inc, 5), 3.0)


def test_window_rate_excludes_the_day_itself():
    v = np.array([[0.0, 0.0, 10.0, 0.0, 0.0]])
    inc = np.ones((1, 5), dtype=bool)
    r = window_rate(v, inc, 2)
    assert r[0, 2] == 0.0  # own spike not used
    assert np.isclose(r[0, 1], 10.0 / 3)  # window = days 0, 2, 3 (day 1 excluded)


def test_window_rate_ignores_excluded_days():
    v = np.array([[1.0, 1.0, 100.0, 1.0, 1.0]])
    inc = np.array([[True, True, False, True, True]])
    r = window_rate(v, inc, 3)
    assert np.allclose(r, 1.0)


def test_window_rate_falls_back_when_window_empty():
    v = np.array([[5.0, 0.0, 0.0, 0.0, 0.0, 0.0, 9.0]])
    inc = np.array([[True, False, False, False, False, False, True]])
    r = window_rate(v, inc, 1)  # most windows contain no included day
    assert not np.isnan(r).any()
    assert np.isclose(r[0, 3], 7.0)  # series mean of included days (5 and 9)


def test_window_rate_rejects_bad_window():
    with pytest.raises(ValueError):
        window_rate(np.ones((1, 3)), np.ones((1, 3), dtype=bool), 0)


def test_to_panel_requires_complete_grid():
    obs = simulate(CFG).observations
    gappy = obs.drop(index=obs.index[10])
    with pytest.raises(ValueError):
        to_panel(gappy, ["units_sold"])


def test_estimates_cover_every_input_row_without_nans():
    obs = simulate(CFG).observations
    est = estimate_lost_sales(obs, "drop_censored")
    assert len(est) == len(obs)
    assert not est[["est_demand", "est_lost_units", "est_lost_revenue"]].isna().any().any()
    assert (est["est_lost_units"] >= 0).all()
    keys = ["store_id", "sku_id", "date"]
    a = est[keys].sort_values(keys).reset_index(drop=True)
    b = obs[keys].sort_values(keys).reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b)


def test_lost_units_only_on_flagged_days():
    obs = simulate(CFG).observations
    est = estimate_lost_sales(obs, "naive_all")
    assert (est.loc[~est["flagged"], "est_lost_units"] == 0).all()


def test_estimators_require_tier2_data():
    obs = simulate(dataclasses.replace(CFG, tier=1)).observations
    with pytest.raises(ValueError):
        estimate_lost_sales(obs, "naive_all")


def test_unknown_method_rejected():
    obs = simulate(CFG).observations
    with pytest.raises(ValueError):
        estimate_lost_sales(obs, "magic")


def test_detect_stockouts_flags_zero_stock():
    assert detect_stockouts(np.array([0, 1, 5, 0])).tolist() == [True, False, False, True]


def test_estimators_do_not_touch_ground_truth():
    """Sealed-truth rule enforced in code: estimator sources never reference truth."""
    pkg = pathlib.Path(__file__).resolve().parents[1] / "src" / "atlas" / "estimators"
    for path in pkg.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "atlas.simulator" not in text, path.name
        assert "atlas.evaluation" not in text, path.name
        assert "true_" not in text, path.name
        assert "truth" not in text.replace("ground truth", ""), path.name


@pytest.mark.parametrize("method", ["fraction_aware", "fraction_em"])
def test_fraction_methods_require_fraction_column(method):
    obs = simulate(dataclasses.replace(CFG, emit_in_stock_fraction=False)).observations
    with pytest.raises(ValueError):
        estimate_lost_sales(obs, method)


def test_em_raises_the_demand_level_on_censored_days():
    """Filling censored days with expected demand must lift the level there, not lower it."""
    obs = simulate(CFG).observations
    base = estimate_lost_sales(obs, "covariate_cond")
    em = estimate_lost_sales(obs, "covariate_em")
    flagged = base["flagged"].to_numpy()
    assert em["est_demand"].to_numpy()[flagged].mean() > base["est_demand"].to_numpy()[flagged].mean()
    assert (em["est_lost_units"] >= 0).all()


@pytest.mark.parametrize(
    "method",
    ["censored_cond", "covariate_cond", "fraction_aware", "covariate_em", "fraction_em"],
)
def test_conditional_methods_return_sane_uncertainty(method):
    obs = simulate(CFG).observations
    est = estimate_lost_sales(obs, method)
    assert (est["est_lost_sd"] >= 0).all()
    assert (est.loc[~est["flagged"], "est_lost_units"] == 0).all()
    assert (est.loc[~est["flagged"], "est_lost_sd"] == 0).all()
    assert (est.loc[est["flagged"], "est_lost_units"] >= 0).all()


def test_dispersion_override_changes_conditional_estimates():
    obs = simulate(CFG).observations
    tight = estimate_lost_sales(obs, "censored_cond", k_dispersion=50.0)["est_lost_units"].sum()
    loose = estimate_lost_sales(obs, "censored_cond", k_dispersion=1.0)["est_lost_units"].sum()
    assert loose > tight  # heavier-tailed demand => more lost units given the same sales
