"""Conditional lost-sales estimation under censoring (observed data only).

Why this exists: a stockout happens *because* realized demand was high, so the right
quantity is not E[D] - sold but E[D | D >= sold] - sold (demand given that it exceeded
what we could sell). We model daily demand as negative binomial (gamma-Poisson) with
mean ``mu`` and size ``k`` and compute that conditional expectation exactly on a grid.

If the fraction of the day the item was in stock is also observed, we add a second
piece of evidence. Assuming customers arrive uniformly over the day, the moment stock
runs out is the s-th of d arrival times, i.e. Beta(s, d - s + 1) distributed. Bayes then
combines the NB prior over d with that likelihood.

Assumptions (stated, not hidden): NB demand, uniform intra-day arrivals, no
substitution, sold = min(demand, stock). The uniform-arrival assumption is only used by
the fraction-aware path.
"""

from __future__ import annotations

import numpy as np

_LOG_2PI_HALF = 0.5 * np.log(2 * np.pi)


def lgamma(x: np.ndarray) -> np.ndarray:
    """log Gamma(x) for x > 0, vectorized (shift + Stirling series; no scipy needed)."""
    x = np.asarray(x, dtype=float)
    prod_log = np.zeros_like(x)
    for i in range(6):
        prod_log += np.log(x + i)
    z = x + 6.0
    stirling = (z - 0.5) * np.log(z) - z + _LOG_2PI_HALF + 1 / (12 * z) - 1 / (360 * z**3) + 1 / (1260 * z**5)
    return stirling - prod_log


def nb_log_pmf(d: np.ndarray, mu: np.ndarray, k: float) -> np.ndarray:
    """log P(D = d) for NB with mean mu and size k (variance mu + mu^2 / k)."""
    mu = np.maximum(mu, 1e-12)
    return (
        lgamma(d + k) - lgamma(np.asarray(k, dtype=float)) - lgamma(d + 1.0)
        + k * (np.log(k) - np.log(k + mu))
        + d * (np.log(mu) - np.log(k + mu))
    )


def _grid_size(mu: np.ndarray, k: float) -> int:
    mu_max = float(np.max(mu)) if mu.size else 1.0
    sd_max = float(np.sqrt(mu_max + mu_max**2 / k))
    return int(np.clip(np.ceil(mu_max + 12 * sd_max) + 40, 60, 3000))


def conditional_lost(
    sold: np.ndarray,
    mu: np.ndarray,
    k: float,
    frac: np.ndarray | None = None,
    max_cells: int = 2_000_000,
) -> tuple[np.ndarray, np.ndarray]:
    """Posterior mean and sd of lost units for censored store-SKU-days.

    sold, mu, frac are 1-D arrays over the rows to score (typically flagged days).
      * frac is None            -> posterior = NB prior truncated to d >= sold
      * 0 < frac < 1 and sold>=1 -> prior x Beta(frac; sold, d - sold + 1), d >= sold
        (d == sold is allowed: stock can hit zero with nothing lost)
      * frac >= 1               -> stock lasted all day: lost = 0 exactly
      * frac <= 0 or sold == 0  -> no timing information: prior truncated to d >= sold

    Rows are processed in order of increasing ``mu`` so each batch gets a grid sized for
    its own rows (a few fast sellers would otherwise inflate the grid for everyone).
    """
    if k <= 0:
        raise ValueError("dispersion k must be > 0")
    sold = np.asarray(sold, dtype=float)
    mu = np.asarray(mu, dtype=float)
    n = len(sold)
    mean = np.zeros(n)
    sd = np.zeros(n)
    if n == 0:
        return mean, sd
    f = None if frac is None else np.asarray(frac, dtype=float)

    order = np.argsort(mu, kind="stable")
    lo = 0
    while lo < n:
        # grow the batch until the grid for its largest mu would exceed the cell budget
        g = _grid_size(mu[order[lo : lo + 1]], k)
        hi = lo + 1
        while hi < n:
            g_next = _grid_size(mu[order[hi : hi + 1]], k)
            if (hi - lo + 1) * g_next > max_cells:
                break
            g, hi = g_next, hi + 1
        rows = order[lo:hi]
        lo = hi

        s, m = sold[rows], mu[rows]
        j = np.arange(g, dtype=float)[None, :]
        d = s[:, None] + j  # candidate true demand, d >= s
        logw = nb_log_pmf(d, m[:, None], k)

        if f is not None:
            ff = f[rows]
            use_timing = (ff > 0) & (ff < 1) & (s >= 1)
            if use_timing.any():
                su, du, fu = s[use_timing][:, None], d[use_timing], ff[use_timing][:, None]
                beta_ll = (
                    (su - 1) * np.log(fu)
                    + (du - su) * np.log1p(-fu)
                    - (lgamma(su) + lgamma(du - su + 1) - lgamma(du + 1))
                )
                logw[use_timing] = logw[use_timing] + beta_ll

        logw -= logw.max(axis=1, keepdims=True)
        w = np.exp(logw)
        w /= w.sum(axis=1, keepdims=True)
        e = (w * j).sum(axis=1)
        v = np.maximum((w * j**2).sum(axis=1) - e**2, 0.0)
        if f is not None:
            not_censored = f[rows] >= 1
            e = np.where(not_censored, 0.0, e)
            v = np.where(not_censored, 0.0, v)
        mean[rows], sd[rows] = e, np.sqrt(v)
    return mean, sd


def estimate_dispersion(
    sold: np.ndarray, mu: np.ndarray, mask: np.ndarray, k_min: float = 0.2, k_max: float = 1000.0
) -> float:
    """Method-of-moments NB size from uncensored days: E[(s-mu)^2] = mu + mu^2 / k.

    Biased toward more dispersion when mu ignores real structure, and slightly toward
    less when high-demand days were censored away. Treated as an assumption; the
    harness supports overriding it to measure sensitivity.
    """
    s = np.asarray(sold, dtype=float)[mask]
    m = np.asarray(mu, dtype=float)[mask]
    keep = m > 0
    s, m = s[keep], m[keep]
    den = float((m**2).sum())
    if den <= 0:
        return k_max
    inv_k = float(((s - m) ** 2 - m).sum()) / den
    if inv_k <= 1.0 / k_max:
        return k_max
    return float(np.clip(1.0 / inv_k, k_min, k_max))
