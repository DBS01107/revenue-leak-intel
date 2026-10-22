import math

import numpy as np
import pytest

from atlas.estimators.censoring import conditional_lost, estimate_dispersion, lgamma, nb_log_pmf


def _ref_posterior(s, mu, k, f=None, dmax=600):
    """Slow pure-python reference for the posterior mean/sd of lost units."""
    logs = []
    ds = list(range(int(s), int(s) + dmax))
    for d in ds:
        lp = (
            math.lgamma(d + k) - math.lgamma(k) - math.lgamma(d + 1)
            + k * (math.log(k) - math.log(k + mu)) + d * (math.log(mu) - math.log(k + mu))
        )
        if f is not None and 0 < f < 1 and s >= 1:
            lp += (s - 1) * math.log(f) + (d - s) * math.log1p(-f) - (
                math.lgamma(s) + math.lgamma(d - s + 1) - math.lgamma(d + 1)
            )
        logs.append(lp)
    mx = max(logs)
    w = [math.exp(x - mx) for x in logs]
    z = sum(w)
    w = [x / z for x in w]
    mean = sum(wi * (d - s) for wi, d in zip(w, ds))
    var = sum(wi * (d - s) ** 2 for wi, d in zip(w, ds)) - mean**2
    return mean, math.sqrt(max(var, 0))


def test_lgamma_matches_math_lgamma():
    x = np.array([0.2, 0.5, 1.0, 1.5, 2.0, 5.0, 10.0, 50.5, 300.0])
    ref = np.array([math.lgamma(v) for v in x])
    assert np.allclose(lgamma(x), ref, atol=1e-7)


def test_nb_pmf_sums_to_one():
    d = np.arange(0, 400, dtype=float)
    p = np.exp(nb_log_pmf(d, np.array(3.0), 5.0)).sum()
    assert np.isclose(p, 1.0, atol=1e-8)


def test_zero_sold_gives_unconditional_mean():
    mean, _ = conditional_lost(np.array([0.0]), np.array([2.0]), 5.0)
    assert np.isclose(mean[0], 2.0, atol=1e-3)


@pytest.mark.parametrize("s,mu,k", [(3, 2.0, 5.0), (1, 0.7, 2.0), (8, 4.0, 10.0)])
def test_conditional_lost_matches_reference(s, mu, k):
    mean, sd = conditional_lost(np.array([float(s)]), np.array([mu]), k)
    rm, rs = _ref_posterior(s, mu, k)
    assert np.isclose(mean[0], rm, atol=1e-3)
    assert np.isclose(sd[0], rs, atol=1e-3)


@pytest.mark.parametrize("s,mu,k,f", [(3, 2.0, 5.0, 0.4), (1, 1.5, 3.0, 0.1), (6, 3.0, 8.0, 0.9)])
def test_fraction_posterior_matches_reference(s, mu, k, f):
    mean, sd = conditional_lost(np.array([float(s)]), np.array([mu]), k, np.array([f]))
    rm, rs = _ref_posterior(s, mu, k, f)
    assert np.isclose(mean[0], rm, atol=1e-3)
    assert np.isclose(sd[0], rs, atol=1e-3)


def test_full_day_in_stock_means_zero_loss():
    mean, sd = conditional_lost(np.array([4.0]), np.array([3.0]), 5.0, np.array([1.0]))
    assert mean[0] == 0 and sd[0] == 0


def test_zero_fraction_equals_no_timing_information():
    a, _ = conditional_lost(np.array([0.0]), np.array([2.0]), 5.0, np.array([0.0]))
    b, _ = conditional_lost(np.array([0.0]), np.array([2.0]), 5.0, None)
    assert np.allclose(a, b)


def test_earlier_sellout_implies_more_lost_sales():
    s, mu, k = np.array([3.0, 3.0]), np.array([2.0, 2.0]), 5.0
    mean, _ = conditional_lost(s, mu, k, np.array([0.1, 0.9]))
    assert mean[0] > mean[1]


def test_invalid_dispersion_rejected():
    with pytest.raises(ValueError):
        conditional_lost(np.array([1.0]), np.array([1.0]), 0.0)


def test_empty_input_is_fine():
    mean, sd = conditional_lost(np.array([]), np.array([]), 5.0)
    assert mean.size == 0 and sd.size == 0


def test_dispersion_recovered_from_uncensored_nb_data():
    rng = np.random.default_rng(0)
    mu = np.full(200_000, 3.0)
    g = rng.gamma(5.0, 1 / 5.0, size=mu.size)
    sold = rng.poisson(mu * g)
    k_hat = estimate_dispersion(sold, mu, np.ones(mu.size, dtype=bool))
    assert 4.0 < k_hat < 6.2
