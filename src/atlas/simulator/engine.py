"""Simulation engine: latent demand -> inventory dynamics -> censored sales.

Produces two separate outputs:
  * observations: what a retailer would hand Atlas (the data contract)
  * truth: hidden ground truth, used only by the evaluation harness

Status: initial implementation (v0). Known simplifications are listed in
docs/ (see M1 notes): no substitution, no price effects beyond promo lift,
no store closures, constant assortment, promos not targeted at expected winners.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from atlas.simulator.config import SimConfig

CAUSES: tuple[str, ...] = ("none", "supply_failure", "promo_demand", "policy_undershoot")
_NONE, _SUPPLY, _PROMO, _POLICY = range(4)

# Columns that exist only in the truth table; must never appear in observations.
TRUTH_ONLY_COLUMNS: tuple[str, ...] = (
    "true_latent_rate",
    "true_demand",
    "true_lost_units",
    "true_lost_revenue",
    "true_lost_margin",
    "true_in_stock_fraction",
    "stockout_cause",
    "true_normal_rate",
    "true_shock_active",
)


@dataclass
class SimulationResult:
    config: SimConfig
    observations: pd.DataFrame
    truth: pd.DataFrame


def _level_drift(cfg: SimConfig, shape: tuple[int, int, int]) -> np.ndarray:
    """Mean-one multiplicative local level: exp of a mean-reverting (AR(1)) log-level.

    Uses its own RNG stream (child 1 of the seed), so the main draws are never shifted and
    worlds with level_drift_sigma == 0 are unchanged.
    """
    t_dim = shape[2]
    sigma = cfg.demand.level_drift_sigma
    phi = 0.5 ** (1.0 / cfg.demand.level_drift_halflife_days)
    rng_drift = np.random.default_rng(np.random.SeedSequence(cfg.seed).spawn(2)[1])
    eps = rng_drift.standard_normal(shape)
    x = np.empty(shape)
    x[:, :, 0] = sigma * eps[:, :, 0]
    innovation_sd = sigma * np.sqrt(1.0 - phi**2)
    for t in range(1, t_dim):
        x[:, :, t] = phi * x[:, :, t - 1] + innovation_sd * eps[:, :, t]
    return np.exp(x - sigma**2 / 2.0)


def _demand_shock(cfg: SimConfig, shape: tuple[int, int, int]) -> np.ndarray:
    """Boolean [S, K, T]: days on which a store-SKU's demand is depressed by a shock episode.

    Own RNG stream (child 2 of the seed), so the main draws never shift and worlds with
    shock_prob == 0 are unchanged.
    """
    s_dim, k_dim, t_dim = shape
    dem = cfg.demand
    rng_shock = np.random.default_rng(np.random.SeedSequence(cfg.seed).spawn(3)[2])
    latest_start = max(t_dim - dem.shock_length_days, 1)
    if dem.shock_scope == "store_sku":  # draw order kept as in the first release
        has = rng_shock.random((s_dim, k_dim)) < dem.shock_prob
        start = rng_shock.integers(0, latest_start, size=(s_dim, k_dim))
    else:
        n_units = s_dim if dem.shock_scope == "store" else k_dim
        has_u = rng_shock.random(n_units) < dem.shock_prob
        start_u = rng_shock.integers(0, latest_start, size=n_units)
        if dem.shock_scope == "store":
            has = np.broadcast_to(has_u[:, None], (s_dim, k_dim))
            start = np.broadcast_to(start_u[:, None], (s_dim, k_dim))
        else:
            has = np.broadcast_to(has_u[None, :], (s_dim, k_dim))
            start = np.broadcast_to(start_u[None, :], (s_dim, k_dim))
    day = np.arange(t_dim)[None, None, :]
    begin = start[:, :, None]
    return has[:, :, None] & (day >= begin) & (day < begin + dem.shock_length_days)


def simulate(cfg: SimConfig) -> SimulationResult:
    rng = np.random.default_rng(cfg.seed)
    S, K, T = cfg.n_stores, cfg.n_skus, cfg.n_days
    dem, promo, inv, pr = cfg.demand, cfg.promo, cfg.inventory, cfg.pricing
    dates = pd.date_range(cfg.start_date, periods=T, freq="D")

    # ---- static attributes ------------------------------------------------
    sku_rate = dem.base_rate_median * np.exp(dem.base_rate_sigma * rng.standard_normal(K))
    store_scale = np.exp(dem.store_scale_sigma * rng.standard_normal(S))
    base = np.outer(store_scale, sku_rate)  # [S, K] units/day

    list_price = np.maximum(
        np.round(pr.list_price_median * np.exp(pr.list_price_sigma * rng.standard_normal(K)), 2),
        0.5,
    )  # [K]
    cost_ratio = rng.uniform(pr.cost_ratio_min, pr.cost_ratio_max, K)
    unit_cost = np.round(list_price * cost_ratio, 2)  # [K]

    # ---- latent demand ----------------------------------------------------
    dow = dates.dayofweek.to_numpy()
    weekday = 1 + dem.weekday_amplitude * np.cos(2 * np.pi * (dow - dem.weekday_peak) / 7)  # [T]
    doy = dates.dayofyear.to_numpy()
    phase = rng.uniform(0, 2 * np.pi, K)
    yearly = 1 + dem.yearly_amplitude * np.cos(2 * np.pi * doy[None, :] / 365.25 + phase[:, None])  # [K, T]

    n_weeks = -(-T // 7)
    starts = rng.random((S, K, n_weeks)) < promo.weekly_start_prob
    disc_week = rng.uniform(promo.discount_min, promo.discount_max, (S, K, n_weeks))
    promo_flag = np.repeat(starts, 7, axis=2)[:, :, :T]
    discount = np.repeat(disc_week, 7, axis=2)[:, :, :T] * promo_flag  # [S, K, T]

    rate = (
        base[:, :, None]
        * weekday[None, None, :]
        * yearly[None, :, :]
        * (1 + promo.lift_per_discount * discount)
    )  # latent expected demand [S, K, T]
    if dem.level_drift_sigma > 0:
        rate = rate * _level_drift(cfg, (S, K, T))
    normal_rate = rate  # expected demand under normal conditions (no shock)
    shock_active = np.zeros((S, K, T), dtype=bool)
    if dem.shock_prob > 0:
        shock_active = _demand_shock(cfg, (S, K, T))
        rate = np.where(shock_active, rate * dem.shock_multiplier, rate)
    gamma = rng.gamma(dem.overdispersion_shape, 1 / dem.overdispersion_shape, size=(S, K, T))
    demand = rng.poisson(rate * gamma).astype(np.int64)  # true demand (negative binomial)

    # ---- inventory policy randomness (drawn up front for clarity) ---------
    believed_rate = base * np.exp(inv.forecast_error_sigma * rng.standard_normal((S, K)))
    cover_days = inv.review_period_days + inv.lead_time_days + inv.safety_days
    order_up_to = np.ceil(believed_rate * cover_days).astype(np.int64)  # [S, K]
    offset = rng.integers(0, inv.review_period_days, size=(S, K))
    failure_draw = rng.random((S, K, T)) < inv.supply_failure_prob
    # separate stream for intra-day sell-out timing, so it never shifts the draws above
    rng_time = np.random.default_rng(np.random.SeedSequence(cfg.seed).spawn(1)[0])

    # ---- day-by-day dynamics ---------------------------------------------
    L, R, delay = inv.lead_time_days, inv.review_period_days, inv.failure_delay_days
    horizon = T + L + delay + 1
    arrivals = np.zeros((S, K, horizon), dtype=np.int64)
    failed_window = np.zeros((S, K, horizon), dtype=bool)
    on_order = np.zeros((S, K), dtype=np.int64)

    sold = np.zeros((S, K, T), dtype=np.int64)
    end_stock = np.zeros((S, K, T), dtype=np.int64)
    received = np.zeros((S, K, T), dtype=np.int64)
    in_stock_frac = np.ones((S, K, T), dtype=float)

    prev_end = order_up_to.copy()  # initial stock = order-up-to level
    for t in range(T):
        arr = arrivals[:, :, t]
        on_order -= arr
        start = prev_end + arr
        d = demand[:, :, t]
        s_t = np.minimum(d, start)
        end = start - s_t

        sold[:, :, t] = s_t
        end_stock[:, :, t] = end
        received[:, :, t] = arr
        # Fraction of the day the item was available (an observable, like a stock-out time).
        #   start == 0            -> out of stock all day: 0, whatever demand did
        #   d <  start            -> stock lasted to close: 1
        #   d >= start (start>0)  -> stock ran out when the start-th customer arrived. With d
        #     uniform arrival times that is Beta(start, d - start + 1), a random draw, NOT
        #     start/d (which would leak demand). d == start is included: stock hit zero
        #     but nothing was lost, and the field must not reveal that.
        frac = np.ones((S, K), dtype=float)
        frac[start == 0] = 0.0
        sells_out = (d >= start) & (start > 0)
        if sells_out.any():
            u = rng_time.beta(start[sells_out], d[sells_out] - start[sells_out] + 1)
            # u is the sell-out moment in "customer-arrival" time; convert to clock time
            frac[sells_out] = u ** (1.0 / dem.arrival_skew)
        in_stock_frac[:, :, t] = frac

        due = ((t - offset) % R) == 0
        qty = np.where(due, np.maximum(order_up_to - (end + on_order), 0), 0)
        place = qty > 0
        fail = failure_draw[:, :, t] & place
        arrive_idx = t + L + np.where(fail, delay, 0)
        si, ki = np.nonzero(place)
        np.add.at(arrivals, (si, ki, arrive_idx[si, ki]), qty[si, ki])
        on_order += qty
        for s_i, k_i in zip(*np.nonzero(fail)):
            failed_window[s_i, k_i, t + L : t + L + delay] = True

        prev_end = end

    lost = demand - sold  # true lost units (censored demand)

    # ---- ground-truth cause labels (v0 rule, documented) ------------------
    cause = np.full((S, K, T), _NONE, dtype=np.int8)
    stockout = lost > 0
    cause[stockout] = _POLICY
    cause[stockout & promo_flag] = _PROMO
    cause[stockout & failed_window[:, :, :T]] = _SUPPLY  # a delayed order was outstanding
    cause_str = np.array(CAUSES, dtype=object)[cause]

    # ---- assemble tables --------------------------------------------------
    store_ids = np.array([f"S{i + 1:03d}" for i in range(S)])
    sku_ids = np.array([f"K{i + 1:04d}" for i in range(K)])
    keys = pd.DataFrame(
        {
            "store_id": np.repeat(store_ids, K * T),
            "sku_id": np.tile(np.repeat(sku_ids, T), S),
            "date": np.tile(dates.to_numpy(), S * K),
        }
    )

    lp = np.broadcast_to(list_price[None, :, None], (S, K, T))
    uc = np.broadcast_to(unit_cost[None, :, None], (S, K, T))
    price_eff = lp * (1 - discount)

    obs = keys.copy()
    obs["units_sold"] = sold.ravel()
    obs["net_revenue"] = np.round(sold * price_eff, 2).ravel()
    obs["list_price"] = lp.ravel()
    obs["promo_flag"] = promo_flag.ravel()
    obs["discount_pct"] = np.round(discount, 4).ravel()
    obs["in_assortment"] = True
    if cfg.tier >= 2:
        obs["on_hand_end_of_day"] = end_stock.ravel()
        if cfg.emit_in_stock_fraction:
            obs["in_stock_fraction"] = in_stock_frac.ravel()
    if cfg.tier >= 3:
        obs["units_received"] = received.ravel()
        obs["unit_cost"] = uc.ravel()

    truth = keys.copy()
    truth["true_latent_rate"] = rate.ravel()
    truth["true_demand"] = demand.ravel()
    truth["true_lost_units"] = lost.ravel()
    truth["true_lost_revenue"] = np.round(lost * price_eff, 2).ravel()
    truth["true_lost_margin"] = np.round(lost * (price_eff - uc), 2).ravel()
    truth["true_in_stock_fraction"] = in_stock_frac.ravel()
    truth["stockout_cause"] = pd.Categorical(cause_str.ravel(), categories=list(CAUSES))
    truth["true_normal_rate"] = normal_rate.ravel()
    truth["true_shock_active"] = shock_active.ravel()

    return SimulationResult(config=cfg, observations=obs, truth=truth)
