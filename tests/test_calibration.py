import numpy as np
import pandas as pd
import pytest

from atlas.evaluation.calibrate import (
    SCENARIOS,
    apply_overrides,
    interval_metrics,
    run_calibration,
    summarize_calibration,
)
from atlas.simulator import SimConfig


def _synthetic(sd_scale: float = 1.0, n: int = 4000, seed: int = 0):
    """Single-day series whose truth is exactly Normal(mean, sd): perfectly calibrated at 1.0."""
    rng = np.random.default_rng(seed)
    mean = rng.uniform(2.0, 10.0, n)
    sd = rng.uniform(1.0, 3.0, n)
    keys = pd.DataFrame(
        {"store_id": "S1", "sku_id": [f"K{i}" for i in range(n)], "date": pd.Timestamp("2025-01-01")}
    )
    truth = keys.assign(true_lost_units=mean + sd * rng.standard_normal(n))
    est = keys.assign(est_lost_units=mean, est_lost_sd=sd * sd_scale, flagged=True)
    return est, truth


def test_calibrated_intervals_cover_at_nominal_rate():
    m = interval_metrics(*_synthetic())
    assert 0.88 < m["sku_cov_90"] < 0.92
    assert 0.78 < m["sku_cov_80"] < 0.82
    assert 0.95 < m["sku_z_sd"] < 1.05
    assert abs(m["sku_z_mean"]) < 0.06
    assert m["sku_degenerate_frac"] == 0.0


def test_overconfident_intervals_undercover():
    m = interval_metrics(*_synthetic(sd_scale=0.5))
    assert m["sku_cov_90"] < 0.75
    assert m["sku_z_sd"] > 1.8


def test_degenerate_series_are_reported_not_infinite():
    est, truth = _synthetic(n=200)
    est.loc[:9, "est_lost_sd"] = 0.0  # ten series claim zero uncertainty
    m = interval_metrics(est, truth)
    assert np.isclose(m["sku_degenerate_frac"], 10 / 200)
    assert np.isfinite(m["sku_z_mean"]) and np.isfinite(m["sku_z_sd"])


def test_interval_metrics_requires_matching_coverage():
    est, truth = _synthetic(n=50)
    with pytest.raises(ValueError):
        interval_metrics(est.iloc[:-1], truth)


def test_overrides_apply_and_validate():
    cfg = apply_overrides(SimConfig(), {"demand.arrival_skew": 0.5, "inventory.supply_failure_prob": 0.2})
    assert cfg.demand.arrival_skew == 0.5 and cfg.inventory.supply_failure_prob == 0.2
    with pytest.raises(ValueError):
        apply_overrides(SimConfig(), {"demand.not_a_knob": 1.0})
    with pytest.raises(ValueError):
        apply_overrides(SimConfig(), {"demand.arrival_skew": -1.0})  # fails config validation


def test_all_named_scenarios_are_valid_configs():
    for overrides in SCENARIOS.values():
        apply_overrides(SimConfig(), overrides)


def test_run_calibration_smoke_and_summary():
    base = SimConfig(n_stores=2, n_skus=15, n_days=120)
    res = run_calibration(base, [0, 1], ["matched", "slow_movers"], ("covariate_cond",))
    assert set(res["scenario"]) == {"matched", "slow_movers"}
    assert len(res) == 4
    for col in ("sku_cov_90", "total_z", "units_bias_pct", "sku_degenerate_frac"):
        assert col in res.columns
    summary = summarize_calibration(res)
    assert {"total_z_mean", "total_z_sd"} <= set(summary.columns)


def test_unknown_scenario_rejected():
    with pytest.raises(ValueError):
        run_calibration(SimConfig(n_days=60), [0], ["nope"])
