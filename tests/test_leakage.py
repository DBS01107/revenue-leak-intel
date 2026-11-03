"""Leakage gap table, the demand-shock simulator knob, and the sealed-truth rule."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import atlas.leakage
from atlas.evaluation.leakage import score_world, true_components, with_demand
from atlas.leakage import aggregate_gap, build_gap
from atlas.simulator import SimConfig, simulate
from atlas.simulator.engine import TRUTH_ONLY_COLUMNS


def small(seed: int = 3, **demand: float) -> SimConfig:
    cfg = SimConfig.from_dict({"seed": seed, "n_stores": 3, "n_skus": 20, "n_days": 120})
    return with_demand(cfg, **demand) if demand else cfg


def test_gap_table_identities() -> None:
    gap = build_gap(simulate(small()).observations)
    assert np.allclose(gap["gap_revenue"], gap["expected_revenue"] - gap["actual_revenue"])
    assert np.allclose(gap["unexplained_revenue"], gap["gap_revenue"] - gap["stockout_revenue"])
    assert (gap["stockout_revenue"] >= 0).all()
    assert (gap.loc[~gap["flagged"], "stockout_revenue"] == 0).all()
    assert len(gap) == 3 * 20 * 120


def test_negative_gaps_are_kept_not_clipped() -> None:
    gap = build_gap(simulate(small()).observations)
    assert (gap["gap_revenue"] < 0).any()


def test_aggregation_sums_match_and_group_levels_agree() -> None:
    gap = build_gap(simulate(small()).observations)
    total = aggregate_gap(gap, by=())
    by_sku = aggregate_gap(gap, by=("sku_id",))
    by_period = aggregate_gap(gap, by=("store_id", "sku_id"), freq="28D")
    for table in (by_sku, by_period):
        assert np.isclose(table["gap_revenue"].sum(), total["gap_revenue"].iloc[0])
        assert np.isclose(table["unexplained_revenue"].sum(), total["unexplained_revenue"].iloc[0])
    assert by_period["days"].sum() == len(gap)
    # noise adds in quadrature, so a total's sd is below the sum of its parts' sds
    assert total["noise_sd_revenue"].iloc[0] < by_sku["noise_sd_revenue"].sum()


def test_leakage_package_never_reads_ground_truth() -> None:
    """Sealed-truth rule in code: the leakage sources never reference truth."""
    for path in Path(atlas.leakage.__file__).parent.glob("*.py"):
        assert "truth" not in path.read_text().replace("ground truth", ""), path.name


def test_shock_knob_is_inert_when_off() -> None:
    base = simulate(small())
    other_knobs = simulate(small(shock_length_days=40, shock_multiplier=0.1))  # prob still 0
    pd.testing.assert_frame_equal(base.observations, other_knobs.observations)
    assert not base.truth["true_shock_active"].any()
    assert np.array_equal(base.truth["true_normal_rate"], base.truth["true_latent_rate"])


def test_shock_episode_shape_and_truth_only_columns() -> None:
    res = simulate(small(shock_prob=0.5, shock_length_days=14, shock_multiplier=0.5))
    truth = res.truth
    days = truth.groupby(["store_id", "sku_id"])["true_shock_active"].sum()
    assert set(days.unique()) <= {0, 14}  # one full episode or none
    assert 0.2 < (days > 0).mean() < 0.8
    on = truth[truth["true_shock_active"]]
    assert np.allclose(on["true_latent_rate"], 0.5 * on["true_normal_rate"])
    off = truth[~truth["true_shock_active"]]
    assert np.allclose(off["true_latent_rate"], off["true_normal_rate"])
    assert not set(TRUTH_ONLY_COLUMNS) & set(res.observations.columns)
    assert {"true_normal_rate", "true_shock_active"} <= set(TRUTH_ONLY_COLUMNS)


@pytest.mark.parametrize(
    "bad", [{"shock_prob": 1.5}, {"shock_length_days": 0}, {"shock_multiplier": 1.2}]
)
def test_shock_config_is_validated(bad: dict) -> None:
    with pytest.raises(ValueError):
        small(**bad)


def test_true_decomposition_is_an_exact_identity() -> None:
    res = simulate(small(shock_prob=0.4, shock_length_days=21, shock_multiplier=0.5))
    gap = true_components(build_gap(res.observations), res.truth)
    parts = gap["true_other_revenue"] + gap["true_noise_revenue"] + gap["true_stockout_revenue"]
    assert np.allclose(gap["true_gap_revenue"], parts)


def test_strong_shock_is_visible_and_clean_series_stay_quiet() -> None:
    cfg = SimConfig.from_dict({"seed": 5, "n_stores": 4, "n_skus": 40, "n_days": 200})
    res = simulate(with_demand(cfg, shock_prob=0.5, shock_length_days=28, shock_multiplier=0.1))
    out = score_world(res.observations, res.truth, half_window=91)
    assert out["periods_positive"] > 0
    assert out["z_mean_positive"] > out["z_mean_clean"] + 0.5
    assert out["alert_rate_positive"] > out["alert_rate_clean"]
    assert out["unexplained_pct_of_expected"] > 0 or out["true_other_pct_of_expected"] > 0


def test_noise_scale_and_percent_columns_are_consistent() -> None:
    gap = build_gap(simulate(small(seed=8)).observations)
    ok = gap.loc[~gap["flagged"] & (gap["expected_units"] > 0.2)]
    standardized = (ok["actual_revenue"] - ok["expected_revenue"]) / np.sqrt(ok["noise_var_revenue"])
    assert 0.5 < standardized.var() < 1.6  # demand noise is on the right scale
    total = aggregate_gap(gap, by=())
    pct = 100 * total["gap_revenue"].iloc[0] / total["expected_revenue"].iloc[0]
    assert np.isclose(total["gap_pct_of_expected"].iloc[0], pct)


def test_thin_periods_are_not_judged_and_expected_units_never_negative() -> None:
    gap = build_gap(simulate(small(seed=11)).observations)
    assert (gap["expected_units"] >= 0).all()
    thin = gap.assign(expected_units=1e-3, noise_var_revenue=1e-9)  # a near-dead series
    table = aggregate_gap(thin, by=("store_id", "sku_id"))
    assert not table["assessable"].any()
    assert table["unexplained_over_noise_sd"].isna().all()
    rich = aggregate_gap(gap, by=())
    assert rich["assessable"].all() and np.isfinite(rich["unexplained_over_noise_sd"]).all()
