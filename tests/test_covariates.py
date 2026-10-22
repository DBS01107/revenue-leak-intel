import numpy as np

from atlas.estimators.covariates import fit_covariate_model


def test_recovers_weekday_factors_and_promo_lift():
    rng = np.random.default_rng(1)
    n, t = 80, 280
    true_f = np.array([0.8, 0.9, 1.0, 1.0, 1.1, 1.3, 0.9])
    true_f = true_f / true_f.mean()
    dow = np.arange(t) % 7
    disc = np.where(rng.random((n, t)) < 0.1, rng.uniform(0.1, 0.3, (n, t)), 0.0)
    level = rng.uniform(3.0, 8.0, size=(n, 1))
    mu = level * true_f[dow][None, :] * (1 + 4.0 * disc)
    sold = rng.poisson(mu).astype(float)
    fit = fit_covariate_model(sold, np.zeros((n, t), dtype=bool), disc, dow, half_window=28)
    assert np.allclose(fit.weekday_factor, true_f, atol=0.06)
    assert abs(fit.promo_lift - 4.0) < 0.8
    assert fit.weekday_factor.mean() == np.float64(1.0) or abs(fit.weekday_factor.mean() - 1) < 1e-9


def test_no_promos_gives_zero_lift_and_finite_mu():
    rng = np.random.default_rng(2)
    sold = rng.poisson(2.0, size=(10, 100)).astype(float)
    fit = fit_covariate_model(
        sold, np.zeros((10, 100), dtype=bool), np.zeros((10, 100)), np.arange(100) % 7, 28
    )
    assert fit.promo_lift == 0.0
    assert np.isfinite(fit.mu).all()
