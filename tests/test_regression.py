import numpy as np
import pytest

from atlas.estimators.regression import (
    fit_level_regression,
    fit_level_regression_crossfit,
    harmonic_design,
    local_multiplier,
    window_sums,
)
from atlas.simulator import SimConfig, simulate


def _doy(n_days: int = 365) -> np.ndarray:
    return np.arange(1, n_days + 1)


def test_harmonic_design_shape_and_intercept() -> None:
    x = harmonic_design(_doy(10), 2)
    assert x.shape == (10, 5)
    assert np.all(x[:, 0] == 1.0)


def test_recovers_constant_rate() -> None:
    rng = np.random.default_rng(1)
    true_rate = np.array([[0.5], [3.0], [12.0]])
    counts = rng.poisson(np.repeat(true_rate, 365, axis=1)).astype(float)
    adj = np.ones_like(counts)
    fit = fit_level_regression(counts, adj, np.ones_like(counts, dtype=bool), _doy())
    est = fit.level.mean(axis=1)
    np.testing.assert_allclose(est, true_rate[:, 0], rtol=0.15)


def test_recovers_yearly_seasonality() -> None:
    rng = np.random.default_rng(2)
    doy = _doy()
    season = 1 + 0.4 * np.cos(2 * np.pi * doy / 365.25 + 1.0)
    rate = 8.0 * season
    counts = rng.poisson(np.tile(rate, (20, 1))).astype(float)
    fit = fit_level_regression(counts, np.ones_like(counts), np.ones_like(counts, dtype=bool), doy)
    rel_err = np.abs(fit.level.mean(axis=0) / (8.0 * season) - 1)
    assert rel_err.max() < 0.08


def test_offset_is_respected() -> None:
    rng = np.random.default_rng(3)
    adj = np.tile(np.array([0.5, 1.0, 1.5, 1.0, 0.5, 2.0, 1.5]), 53)[:365][None, :]
    counts = rng.poisson(4.0 * adj).astype(float)
    fit = fit_level_regression(counts, adj, np.ones_like(counts, dtype=bool), _doy())
    assert abs(fit.level.mean() / 4.0 - 1) < 0.1


def test_unobserved_days_are_ignored() -> None:
    rng = np.random.default_rng(4)
    counts = rng.poisson(5.0, size=(4, 365)).astype(float)
    observed = np.ones_like(counts, dtype=bool)
    observed[:, 100:200] = False
    poisoned = counts.copy()
    poisoned[:, 100:200] = 10_000.0  # would wreck the fit if it were used
    adj = np.ones_like(counts)
    a = fit_level_regression(counts, adj, observed, _doy())
    b = fit_level_regression(poisoned, adj, observed, _doy())
    np.testing.assert_allclose(a.level, b.level)


def test_all_zero_series_stays_finite_and_small() -> None:
    counts = np.zeros((2, 365))
    everyone = np.ones_like(counts, dtype=bool)
    fit = fit_level_regression(counts, np.ones_like(counts), everyone, _doy())
    assert np.isfinite(fit.level).all()
    assert fit.level.max() < 0.1


def test_bad_inputs_raise() -> None:
    c = np.ones((2, 5))
    with pytest.raises(ValueError):
        fit_level_regression(c, np.zeros_like(c), np.ones_like(c, dtype=bool), _doy(5))
    with pytest.raises(ValueError):
        fit_level_regression(c, np.ones((2, 4)), np.ones_like(c, dtype=bool), _doy(5))


def test_level_drift_off_is_a_noop_and_on_changes_only_truth_rate() -> None:
    base = SimConfig(seed=3, n_stores=2, n_skus=10, n_days=200)
    drifted = SimConfig.from_dict(
        {**base.to_dict(), "demand": {**base.to_dict()["demand"], "level_drift_sigma": 0.2}}
    )
    assert base.demand.level_drift_sigma == 0.0
    a, b = simulate(base), simulate(drifted)
    assert list(a.observations.columns) == list(b.observations.columns)
    ratio = b.truth["true_latent_rate"].to_numpy() / a.truth["true_latent_rate"].to_numpy()
    assert (ratio > 0).all()
    assert abs(np.log(ratio).std() - 0.2) < 0.06  # stationary sd of the log level
    assert not np.allclose(ratio, 1.0)


def test_crossfit_level_never_sees_its_own_block() -> None:
    rng = np.random.default_rng(5)
    counts = rng.poisson(5.0, size=(3, 364)).astype(float)
    adj = np.ones_like(counts)
    everyone = np.ones_like(counts, dtype=bool)
    base = fit_level_regression_crossfit(counts, adj, everyone, _doy(364), n_blocks=13)
    poisoned = counts.copy()
    poisoned[:, :28] = 10_000.0  # first block
    again = fit_level_regression_crossfit(poisoned, adj, everyone, _doy(364), n_blocks=13)
    np.testing.assert_allclose(base[:, :28], again[:, :28])  # that block's level is unchanged
    assert not np.allclose(base[:, 28:], again[:, 28:])  # other blocks do see it


def test_crossfit_rejects_bad_block_count() -> None:
    c = np.ones((2, 30))
    with pytest.raises(ValueError):
        fit_level_regression_crossfit(c, np.ones_like(c), np.ones_like(c, dtype=bool), _doy(30), 1)


def test_local_multiplier_tracks_a_level_shift_and_ignores_the_run_up() -> None:
    expected = np.full((1, 200), 5.0)
    counts = expected.copy()
    counts[:, 100:] = 7.5  # level steps up by 50% on day 100
    mult = local_multiplier(counts, expected, np.ones_like(counts, dtype=bool), prior_strength=1.0)
    assert mult[0, 20] < 1.05  # far before the step: about 1
    assert mult[0, 180] > 1.35  # long after: tracks the +50%
    # the 7 days before t are excluded: a spike just before day 150 must not move M[150]
    spiked = counts.copy()
    spiked[:, 143:150] += 100.0
    base = local_multiplier(counts, expected, np.ones_like(counts, dtype=bool))
    after = local_multiplier(spiked, expected, np.ones_like(counts, dtype=bool))
    assert base[0, 150] == after[0, 150]
    assert base[0, 120] != after[0, 120]
    np.testing.assert_allclose(window_sums(np.ones((1, 10)), -2, 0)[0, :3], [1, 2, 3])


def test_local_multiplier_without_data_is_one_and_validates() -> None:
    expected = np.full((2, 50), 3.0)
    none_observed = np.zeros_like(expected, dtype=bool)
    mult = local_multiplier(expected * 2, expected, none_observed)
    np.testing.assert_allclose(mult, 1.0)
    with pytest.raises(ValueError):
        local_multiplier(expected, expected, none_observed, prior_strength=0.0)
