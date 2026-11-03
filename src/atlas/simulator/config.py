"""Simulator configuration. Every knob lives here; same config + seed => same data."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


@dataclass(frozen=True)
class DemandConfig:
    base_rate_median: float = 0.8  # median units/day for a typical SKU (many are slower)
    base_rate_sigma: float = 1.0  # lognormal spread across SKUs (heavy tail => slow movers)
    store_scale_sigma: float = 0.3  # lognormal spread across stores
    weekday_amplitude: float = 0.25  # strength of weekday pattern, in [0, 1)
    weekday_peak: int = 5  # 0=Mon ... 6=Sun
    yearly_amplitude: float = 0.2  # strength of yearly seasonality, in [0, 1)
    overdispersion_shape: float = 5.0  # gamma shape; smaller => lumpier demand
    # Intraday arrival profile: share of the day's customers arrived by clock fraction x is
    # x ** arrival_skew. 1.0 = uniform; < 1 = morning-heavy; > 1 = evening-heavy. Only affects
    # the in_stock_fraction field (clock time of sell-out), never demand or sales.
    arrival_skew: float = 1.0
    # Slow-moving local demand level (stress scenario). Each store-SKU gets a mean-reverting
    # log-level multiplier with stationary sd `level_drift_sigma` and the given half-life.
    # 0 = off: output is then identical to a world without this option.
    level_drift_sigma: float = 0.0
    level_drift_halflife_days: float = 30.0
    # Non-stockout leakage (stress scenario): with probability `shock_prob` a store-SKU has one
    # episode of `shock_length_days` days in which demand is multiplied by `shock_multiplier`
    # (a competitor opening, a local disruption, a listing problem). 0 = off: output is then
    # identical to a world without this option (separate RNG stream).
    shock_prob: float = 0.0
    shock_length_days: int = 21
    shock_multiplier: float = 0.6
    # Who a shock hits: "store_sku" (independent per series), "store" (all SKUs in an affected
    # store share one episode) or "sku" (an affected SKU dips in every store at the same time).
    shock_scope: str = "store_sku"

    def __post_init__(self) -> None:
        _require(self.base_rate_median > 0, "demand.base_rate_median must be > 0")
        _require(self.base_rate_sigma >= 0, "demand.base_rate_sigma must be >= 0")
        _require(self.store_scale_sigma >= 0, "demand.store_scale_sigma must be >= 0")
        _require(0 <= self.weekday_amplitude < 1, "demand.weekday_amplitude must be in [0, 1)")
        _require(0 <= self.weekday_peak <= 6, "demand.weekday_peak must be in 0..6")
        _require(0 <= self.yearly_amplitude < 1, "demand.yearly_amplitude must be in [0, 1)")
        _require(self.overdispersion_shape > 0, "demand.overdispersion_shape must be > 0")
        _require(self.arrival_skew > 0, "demand.arrival_skew must be > 0")
        _require(self.level_drift_sigma >= 0, "demand.level_drift_sigma must be >= 0")
        _require(self.level_drift_halflife_days > 0, "demand.level_drift_halflife_days must be > 0")
        _require(0 <= self.shock_prob <= 1, "demand.shock_prob must be in [0, 1]")
        _require(self.shock_length_days >= 1, "demand.shock_length_days must be >= 1")
        _require(0 <= self.shock_multiplier <= 1, "demand.shock_multiplier must be in [0, 1]")
        _require(
            self.shock_scope in ("store_sku", "store", "sku"),
            "demand.shock_scope must be 'store_sku', 'store' or 'sku'",
        )


@dataclass(frozen=True)
class PromoConfig:
    weekly_start_prob: float = 0.08  # chance a store-SKU runs a promo in a given week
    discount_min: float = 0.10
    discount_max: float = 0.30
    lift_per_discount: float = 4.0  # demand multiplier = 1 + lift_per_discount * discount

    def __post_init__(self) -> None:
        _require(0 <= self.weekly_start_prob <= 1, "promo.weekly_start_prob must be in [0, 1]")
        _require(0 <= self.discount_min <= self.discount_max < 1, "promo discounts must satisfy 0 <= min <= max < 1")
        _require(self.lift_per_discount >= 0, "promo.lift_per_discount must be >= 0")


@dataclass(frozen=True)
class InventoryConfig:
    review_period_days: int = 7  # how often each store-SKU reviews stock and orders
    lead_time_days: int = 3  # normal supplier lead time (>= 1)
    safety_days: float = 4.0  # extra days of believed demand held as safety stock
    forecast_error_sigma: float = 0.3  # lognormal error in the retailer's believed demand rate
    supply_failure_prob: float = 0.05  # chance an order is delayed
    failure_delay_days: int = 10  # extra delay when an order fails

    def __post_init__(self) -> None:
        _require(self.review_period_days >= 1, "inventory.review_period_days must be >= 1")
        _require(self.lead_time_days >= 1, "inventory.lead_time_days must be >= 1")
        _require(self.safety_days >= 0, "inventory.safety_days must be >= 0")
        _require(self.forecast_error_sigma >= 0, "inventory.forecast_error_sigma must be >= 0")
        _require(0 <= self.supply_failure_prob <= 1, "inventory.supply_failure_prob must be in [0, 1]")
        _require(self.failure_delay_days >= 1, "inventory.failure_delay_days must be >= 1")


@dataclass(frozen=True)
class PricingConfig:
    list_price_median: float = 15.0
    list_price_sigma: float = 0.8
    cost_ratio_min: float = 0.5  # unit cost as a fraction of list price
    cost_ratio_max: float = 0.8

    def __post_init__(self) -> None:
        _require(self.list_price_median > 0, "pricing.list_price_median must be > 0")
        _require(self.list_price_sigma >= 0, "pricing.list_price_sigma must be >= 0")
        _require(0 < self.cost_ratio_min <= self.cost_ratio_max < 1, "pricing cost ratios must satisfy 0 < min <= max < 1")


@dataclass(frozen=True)
class SimConfig:
    seed: int = 42
    n_stores: int = 5
    n_skus: int = 50
    n_days: int = 365
    start_date: date = date(2025, 1, 1)
    tier: int = 3  # which contract tier of observed data to emit (1, 2 or 3)
    emit_in_stock_fraction: bool = True  # optional tier-2 field
    demand: DemandConfig = field(default_factory=DemandConfig)
    promo: PromoConfig = field(default_factory=PromoConfig)
    inventory: InventoryConfig = field(default_factory=InventoryConfig)
    pricing: PricingConfig = field(default_factory=PricingConfig)

    def __post_init__(self) -> None:
        _require(isinstance(self.seed, int), "seed must be an integer")
        _require(self.n_stores >= 1, "n_stores must be >= 1")
        _require(self.n_skus >= 1, "n_skus must be >= 1")
        _require(self.n_days >= 1, "n_days must be >= 1")
        _require(self.tier in (1, 2, 3), "tier must be 1, 2 or 3")

    # ---- (de)serialization -------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SimConfig:
        data = dict(data)
        nested = {
            "demand": DemandConfig,
            "promo": PromoConfig,
            "inventory": InventoryConfig,
            "pricing": PricingConfig,
        }
        for key, sub_cls in nested.items():
            if key in data:
                data[key] = _build(sub_cls, data[key] or {})
        if isinstance(data.get("start_date"), str):
            data["start_date"] = date.fromisoformat(data["start_date"])
        return _build(cls, data)

    @classmethod
    def from_yaml(cls, path: str | Path) -> SimConfig:
        with open(path, "r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        return cls.from_dict(raw)

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        d["start_date"] = self.start_date.isoformat()
        return d

    def sha256(self) -> str:
        blob = json.dumps(self.to_dict(), sort_keys=True).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()


def _build(cls: type, data: Any) -> Any:
    """Build a dataclass from a dict, rejecting unknown keys (catches config typos)."""
    if isinstance(data, cls):
        return data
    if not isinstance(data, dict):
        raise TypeError(f"expected a mapping for {cls.__name__}, got {type(data).__name__}")
    allowed = {f.name for f in dataclasses.fields(cls)}
    unknown = set(data) - allowed
    if unknown:
        raise ValueError(f"unknown {cls.__name__} option(s): {sorted(unknown)}")
    return cls(**data)
