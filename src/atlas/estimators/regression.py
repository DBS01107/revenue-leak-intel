"""Per-series demand-level regression (M5b, initial implementation).

Model for each store-SKU series i, with weekday/promo effects supplied as a fixed offset:

    E[y_it] = adj_it * exp(a_i + sum_h (b_ih cos(h w d_t) + c_ih sin(h w d_t)))

where d_t is the day of year and w = 2 pi / 365.25. The level uses no neighbouring days'
realized demand, so it cannot inherit the run-up before a stockout (the M5a
diagnosis). Fitted by penalized Poisson maximum likelihood (Newton / IRLS,
vectorized over series). Poisson weights give consistent mean estimates under negative-binomial
demand; dispersion is handled elsewhere.

Days with ``observed == False`` contribute nothing to the likelihood. This first version does
NOT yet model censored days (that is the next step); for now the caller decides which days
to leave out.

Penalties are Gaussian priors: harmonic coefficients ~ N(0, harmonic_sd^2); the intercept is
only weakly pulled toward ``intercept_prior`` so all-zero series stay finite.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np

_PERIOD_DAYS = 365.25
_MAX_STEP = 2.0  # cap on any coefficient change per Newton step (stability)


@dataclass(frozen=True)
class LevelRegression:
    """Result: multiplicative level [n_series, n_days] and coefficients [n_series, p]."""

    level: np.ndarray
    coef: np.ndarray
    n_iter: int

    def mu(self, adj: np.ndarray) -> np.ndarray:
        return self.level * adj


def harmonic_design(day_of_year: np.ndarray, n_harmonics: int) -> np.ndarray:
    """Design matrix [n_days, 1 + 2 * n_harmonics]: intercept, then cos/sin pairs."""
    angle = 2.0 * np.pi * np.asarray(day_of_year, dtype=float) / _PERIOD_DAYS
    cols = [np.ones_like(angle)]
    for h in range(1, n_harmonics + 1):
        cols.append(np.cos(h * angle))
        cols.append(np.sin(h * angle))
    return np.stack(cols, axis=1)


def fit_level_regression(
    counts: np.ndarray,
    adj: np.ndarray,
    observed: np.ndarray,
    day_of_year: np.ndarray,
    n_harmonics: int = 1,
    harmonic_sd: float = 0.5,
    intercept_sd: float = 10.0,
    max_iter: int = 50,
    tol: float = 1e-8,
) -> LevelRegression:
    """Penalized Poisson fit of the per-series level. counts/adj/observed are [n, t]."""
    if counts.shape != adj.shape or counts.shape != observed.shape:
        raise ValueError("counts, adj and observed must have the same shape")
    if (adj <= 0).any():
        raise ValueError("adj must be strictly positive")
    if harmonic_sd <= 0 or intercept_sd <= 0:
        raise ValueError("prior sds must be > 0")

    x = harmonic_design(day_of_year, n_harmonics)  # [t, p]
    p = x.shape[1]
    w_obs = observed.astype(float)

    # start at the pooled level so the first Newton step is well-behaved
    base = (counts * w_obs).sum() / max((adj * w_obs).sum(), 1e-12)
    prior_mean = np.zeros(p)
    prior_mean[0] = np.log(max(base, 1e-6))
    prior_prec = np.full(p, 1.0 / harmonic_sd**2)
    prior_prec[0] = 1.0 / intercept_sd**2

    coef = np.tile(prior_mean, (counts.shape[0], 1))
    n_iter = 0
    for n_iter in range(1, max_iter + 1):
        eta = coef @ x.T  # [n, t]
        m = adj * np.exp(np.clip(eta, -30.0, 30.0))
        grad = np.einsum("nt,tp->np", (counts - m) * w_obs, x) - prior_prec * (coef - prior_mean)
        hess = np.einsum("nt,tp,tq->npq", m * w_obs, x, x) + np.diag(prior_prec)
        step = np.linalg.solve(hess, grad[..., None])[..., 0]
        step = np.clip(step, -_MAX_STEP, _MAX_STEP)
        coef = coef + step
        if np.max(np.abs(step)) < tol:
            break

    level = np.exp(np.clip(coef @ x.T, -30.0, 30.0))
    return LevelRegression(level=level, coef=coef, n_iter=n_iter)


def fit_level_regression_crossfit(
    counts: np.ndarray,
    adj: np.ndarray,
    observed: np.ndarray,
    day_of_year: np.ndarray,
    n_blocks: int = 13,
    **fit_kwargs: float,
) -> np.ndarray:
    """Out-of-block level [n, t]: each block of consecutive days is predicted by a fit that
    never saw that block. Removes a day's (and its neighbours') own realized demand from the
    level used for that day. Returns the level (multiply by adj for expected demand).
    """
    n_days = counts.shape[1]
    if n_blocks < 2 or n_blocks > n_days:
        raise ValueError("n_blocks must be between 2 and the number of days")
    edges = np.linspace(0, n_days, n_blocks + 1).astype(int)
    level = np.empty(counts.shape, dtype=float)
    for lo, hi in itertools.pairwise(edges):
        train = observed.copy()
        train[:, lo:hi] = False
        fit = fit_level_regression(counts, adj, train, day_of_year, **fit_kwargs)
        level[:, lo:hi] = fit.level[:, lo:hi]
    return level
