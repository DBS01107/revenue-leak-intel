"""Atlas read-only API service layer (initial implementation).

Pure functions: dataset store + request router returning (status, JSON-ready dict). No web
framework, so the same code backs the stdlib server today and a FastAPI app later. Uses
OBSERVED data and estimator output only; it never touches simulator ground truth.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from urllib.parse import unquote

import numpy as np
import pandas as pd

from atlas import __version__
from atlas.api.uncertainty import make_estimate
from atlas.contract import ValidationReport, validate_observations
from atlas.estimators import estimate_lost_sales

API_VERSION = "0.1.0"
DEFAULT_METHOD = "covariate_cond"

METHOD_INFO: dict[str, dict] = {
    "covariate_cond": {
        "method_id": "covariate_cond",
        "version": "1",
        "status": "stable",
        "is_default": True,
        "description": "Censoring-aware expected lost sales with weekday and promo adjustment.",
        "requires": ["on_hand_end_of_day"],
        "known_limitations": [
            "In simulation, totals run about 5-6% low (up to ~15% low for slow movers).",
            "Interval widths are provisional and include a model-error allowance.",
            "Stockout detection is day-level (end-of-day stock of zero).",
        ],
    },
    "fraction_aware": {
        "method_id": "fraction_aware",
        "version": "1",
        "status": "experimental",
        "is_default": False,
        "description": "As covariate_cond, plus sell-out timing from in_stock_fraction.",
        "requires": ["on_hand_end_of_day", "in_stock_fraction"],
        "known_limitations": [
            "Assumes uniform customer arrivals through the day; biased when that is wrong.",
            "Small gain over covariate_cond when the assumption holds.",
        ],
    },
}

CAVEATS_SYNTHETIC = "Synthetic data: figures are not real-world revenue impact."
CAVEATS_ESTIMATE = (
    "Lost revenue is an estimate of demand that went unserved because stock ran out; "
    "it is not a measured quantity."
)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass
class Dataset:
    dataset_id: str
    name: str
    is_synthetic: bool
    tier: int
    obs: pd.DataFrame
    report: ValidationReport = field(init=False)
    _cache: dict[str, pd.DataFrame] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self.report = validate_observations(self.obs, self.tier)

    def estimates(self, method: str) -> pd.DataFrame:
        """Per store-SKU-day estimates joined to the observed columns needed for money."""
        if method not in METHOD_INFO:
            raise ApiError(400, "unknown_method", f"unknown method {method!r}")
        if method == "fraction_aware" and "in_stock_fraction" not in self.obs.columns:
            raise ApiError(400, "method_unavailable", "fraction_aware needs in_stock_fraction")
        if method not in self._cache:
            self._cache[method] = self._build(method)
        return self._cache[method]

    def _build(self, method: str) -> pd.DataFrame:
        keys = ["store_id", "sku_id", "date"]
        est = estimate_lost_sales(self.obs, method)
        cols = [*keys, "units_sold", "net_revenue", "list_price", "discount_pct"]
        cols.append("on_hand_end_of_day")
        if "unit_cost" in self.obs.columns:
            cols.append("unit_cost")
        df = est.merge(self.obs[cols], on=keys, validate="one_to_one")
        price = df["list_price"] * (1.0 - df["discount_pct"])
        df["price_eff"] = price
        df["sd_revenue"] = df["est_lost_sd"] * price
        if "unit_cost" in df.columns:
            unit_margin = price - df["unit_cost"]
            df["est_lost_margin"] = df["est_lost_units"] * unit_margin
            df["sd_margin"] = df["est_lost_sd"] * unit_margin.abs()
        return df.sort_values(keys, kind="stable").reset_index(drop=True)


class DatasetStore:
    def __init__(self) -> None:
        self._items: dict[str, Dataset] = {}

    def add(self, ds: Dataset) -> None:
        self._items[ds.dataset_id] = ds

    def get(self, dataset_id: str) -> Dataset:
        if dataset_id not in self._items:
            raise ApiError(404, "dataset_not_found", f"no dataset {dataset_id!r}")
        return self._items[dataset_id]

    def all(self) -> list[Dataset]:
        return list(self._items.values())


# ---------------------------------------------------------------- aggregation helpers
def _sum_estimate(df: pd.DataFrame, value_col: str, sd_col: str, digits: int = 2) -> dict:
    value = float(df[value_col].sum())
    raw_sd = math.sqrt(float((df[sd_col] ** 2).sum()))
    return make_estimate(value, raw_sd, digits)


def _margin_estimate(df: pd.DataFrame) -> dict | None:
    if "est_lost_margin" not in df.columns:
        return None
    return _sum_estimate(df, "est_lost_margin", "sd_margin")


def _caveats(ds: Dataset) -> list[str]:
    out = [CAVEATS_ESTIMATE]
    if ds.is_synthetic:
        out.insert(0, CAVEATS_SYNTHETIC)
    return out


def _method_ref(method: str) -> dict:
    return {"method_id": method, "version": METHOD_INFO[method]["version"]}


def _confidence(
    lost_units: dict, mean_daily_units: float, flagged_days: int
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    value = lost_units["value"]
    rel = ((lost_units["upper"] - lost_units["lower"]) / 2.0 / value) if value > 0 else math.inf
    if mean_daily_units < 0.3:
        reasons.append("slow_mover")
    if flagged_days < 3:
        reasons.append("few_flagged_days")
    if rel > 0.6:
        reasons.append("wide_interval")
    if "slow_mover" in reasons or rel > 0.8:
        return "low", reasons
    if reasons or rel > 0.35:
        return "medium", reasons
    return "high", reasons


def _series_rows(df: pd.DataFrame) -> list[dict]:
    """One row per store-SKU that had at least one flagged day (estimates + confidence)."""
    rows = []
    for (store, sku), g in df.groupby(["store_id", "sku_id"], sort=True):
        flagged_days = int(g["flagged"].sum())
        if flagged_days == 0:
            continue
        units = _sum_estimate(g, "est_lost_units", "est_lost_sd")
        revenue = _sum_estimate(g, "est_lost_revenue", "sd_revenue")
        conf, reasons = _confidence(units, float(g["units_sold"].mean()), flagged_days)
        rows.append(
            {
                "store_id": store,
                "sku_id": sku,
                "flagged_days": flagged_days,
                "lost_units": units,
                "lost_revenue": revenue,
                "lost_margin": _margin_estimate(g),
                "confidence": conf,
                "confidence_reasons": reasons,
                "lost_revenue_value": revenue["value"],
                "lost_revenue_lower": revenue["lower"],
                "lost_units_value": units["value"],
            }
        )
    return rows


# ---------------------------------------------------------------- endpoint handlers
def health(_: DatasetStore, __: dict) -> dict:
    return {"status": "ok", "version": __version__, "api_version": API_VERSION}


def methods(_: DatasetStore, __: dict) -> dict:
    return {"items": list(METHOD_INFO.values())}


def list_datasets(store: DatasetStore, _: dict) -> dict:
    items = []
    for ds in store.all():
        o = ds.obs
        items.append(
            {
                "dataset_id": ds.dataset_id,
                "name": ds.name,
                "is_synthetic": ds.is_synthetic,
                "tier": ds.tier,
                "n_stores": int(o["store_id"].nunique()),
                "n_skus": int(o["sku_id"].nunique()),
                "start_date": o["date"].min().date().isoformat(),
                "end_date": o["date"].max().date().isoformat(),
                "n_rows": int(len(o)),
            }
        )
    return {"items": items}


def quality(ds: Dataset, _: dict) -> dict:
    def issues(items: list) -> list[dict]:
        return [{"code": i.code, "message": i.message, "count": int(i.count)} for i in items]

    return {
        "dataset_id": ds.dataset_id,
        "tier": ds.tier,
        "ok": bool(ds.report.ok),
        "errors": issues(ds.report.errors),
        "warnings": issues(ds.report.warnings),
    }


def summary(ds: Dataset, q: dict) -> dict:
    method = _param(q, "method", DEFAULT_METHOD)
    df = ds.estimates(method)
    flagged = df["flagged"]
    rows = _series_rows(df)
    total_rev = sum(r["lost_revenue_value"] for r in rows)
    low_rev = sum(r["lost_revenue_value"] for r in rows if r["confidence"] == "low")
    return {
        "dataset_id": ds.dataset_id,
        "is_synthetic": ds.is_synthetic,
        "method": _method_ref(method),
        "period": {
            "start": df["date"].min().date().isoformat(),
            "end": df["date"].max().date().isoformat(),
        },
        "observed_revenue": round(float(df["net_revenue"].sum()), 2),
        "lost_units": _sum_estimate(df, "est_lost_units", "est_lost_sd"),
        "lost_revenue": _sum_estimate(df, "est_lost_revenue", "sd_revenue"),
        "lost_margin": _margin_estimate(df),
        "flagged_days": int(flagged.sum()),
        "series_count": int(df.groupby(["store_id", "sku_id"]).ngroups),
        "series_with_stockouts": len(rows),
        "low_confidence_revenue_share": round(low_rev / total_rev, 4) if total_rev > 0 else 0.0,
        "caveats": _caveats(ds),
    }


def timeseries(ds: Dataset, q: dict) -> dict:
    method = _param(q, "method", DEFAULT_METHOD)
    gran = _param(q, "granularity", "week", allowed=("week", "month"))
    df = _filter(ds.estimates(method), q)
    dates = pd.DatetimeIndex(df["date"])
    if gran == "week":
        start = (dates - pd.to_timedelta(dates.dayofweek, unit="D")).normalize()
    else:
        start = dates.to_period("M").to_timestamp()
    df = df.assign(period_start=start)
    points = []
    for period, g in df.groupby("period_start", sort=True):
        points.append(
            {
                "period_start": period.date().isoformat(),
                "observed_revenue": round(float(g["net_revenue"].sum()), 2),
                "lost_revenue": _sum_estimate(g, "est_lost_revenue", "sd_revenue"),
                "flagged_days": int(g["flagged"].sum()),
            }
        )
    return {
        "dataset_id": ds.dataset_id,
        "method": _method_ref(method),
        "granularity": gran,
        "points": points,
    }


_INTERNAL_KEYS = ("lost_revenue_value", "lost_revenue_lower", "lost_units_value")
_SORTS = {
    "lost_revenue": "lost_revenue_value",
    "lost_revenue_lower": "lost_revenue_lower",
    "lost_units": "lost_units_value",
    "flagged_days": "flagged_days",
}


def opportunities(ds: Dataset, q: dict) -> dict:
    method = _param(q, "method", DEFAULT_METHOD)
    sort = _param(q, "sort", "lost_revenue", allowed=tuple(_SORTS))
    limit = _int_param(q, "limit", 50, 1, 500)
    offset = _int_param(q, "offset", 0, 0, 10**9)
    min_rev = _float_param(q, "min_lost_revenue", 0.0)
    df = _filter(ds.estimates(method), q)

    rows = [r for r in _series_rows(df) if r["lost_revenue"]["value"] >= min_rev]
    key = _SORTS[sort]
    rows.sort(key=lambda r: (-r[key], r["store_id"], r["sku_id"]))
    total = len(rows)
    page = rows[offset : offset + limit]
    items = []
    for i, r in enumerate(page):
        item = {k: v for k, v in r.items() if k not in _INTERNAL_KEYS}
        item["rank"] = offset + i + 1
        items.append(item)
    return {
        "dataset_id": ds.dataset_id,
        "method": _method_ref(method),
        "sort": sort,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
        "caveats": _caveats(ds),
    }


def opportunity_detail(ds: Dataset, q: dict, store_id: str, sku_id: str) -> dict:
    method = _param(q, "method", DEFAULT_METHOD)
    df = ds.estimates(method)
    g = df[(df["store_id"] == store_id) & (df["sku_id"] == sku_id)]
    if g.empty:
        raise ApiError(404, "series_not_found", f"no series {store_id}/{sku_id}")
    g = _filter(g, q)
    units = _sum_estimate(g, "est_lost_units", "est_lost_sd")
    flagged_days = int(g["flagged"].sum())
    conf, reasons = _confidence(units, float(g["units_sold"].mean()), flagged_days)
    days = [
        {
            "date": r.date.date().isoformat(),
            "units_sold": int(r.units_sold),
            "on_hand_end_of_day": int(r.on_hand_end_of_day),
            "flagged": bool(r.flagged),
            "expected_demand": round(float(r.est_demand), 3),
            "est_lost_units": round(float(r.est_lost_units), 3),
            "est_lost_revenue": round(float(r.est_lost_revenue), 2),
        }
        for r in g.itertuples(index=False)
    ]
    return {
        "dataset_id": ds.dataset_id,
        "method": _method_ref(method),
        "store_id": store_id,
        "sku_id": sku_id,
        "flagged_days": flagged_days,
        "lost_units": units,
        "lost_revenue": _sum_estimate(g, "est_lost_revenue", "sd_revenue"),
        "lost_margin": _margin_estimate(g),
        "confidence": conf,
        "confidence_reasons": reasons,
        "days": days,
        "caveats": _caveats(ds),
    }


# ---------------------------------------------------------------- param helpers
def _param(q: dict, name: str, default: str, allowed: tuple[str, ...] | None = None) -> str:
    val = q.get(name, [default])[0]
    if allowed is not None and val not in allowed:
        raise ApiError(400, "bad_parameter", f"{name} must be one of {list(allowed)}")
    return val


def _int_param(q: dict, name: str, default: int, lo: int, hi: int) -> int:
    raw = q.get(name, [str(default)])[0]
    try:
        val = int(raw)
    except ValueError:
        raise ApiError(400, "bad_parameter", f"{name} must be an integer") from None
    if not lo <= val <= hi:
        raise ApiError(400, "bad_parameter", f"{name} must be in [{lo}, {hi}]")
    return val


def _float_param(q: dict, name: str, default: float) -> float:
    raw = q.get(name, [str(default)])[0]
    try:
        return float(raw)
    except ValueError:
        raise ApiError(400, "bad_parameter", f"{name} must be a number") from None


def _filter(df: pd.DataFrame, q: dict) -> pd.DataFrame:
    if "store_id" in q:
        df = df[df["store_id"] == q["store_id"][0]]
    if "sku_id" in q:
        df = df[df["sku_id"] == q["sku_id"][0]]
    for name, op in (("from", np.greater_equal), ("to", np.less_equal)):
        if name in q:
            try:
                bound = pd.Timestamp(q[name][0])
            except ValueError:
                raise ApiError(400, "bad_parameter", f"{name} must be an ISO date") from None
            df = df[op(df["date"], bound)]
    return df


# ---------------------------------------------------------------- router
_ROUTES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^/v1/health$"), "health"),
    (re.compile(r"^/v1/methods$"), "methods"),
    (re.compile(r"^/v1/datasets$"), "datasets"),
    (re.compile(r"^/v1/datasets/(?P<ds>[^/]+)/quality$"), "quality"),
    (re.compile(r"^/v1/datasets/(?P<ds>[^/]+)/summary$"), "summary"),
    (re.compile(r"^/v1/datasets/(?P<ds>[^/]+)/timeseries$"), "timeseries"),
    (re.compile(r"^/v1/datasets/(?P<ds>[^/]+)/opportunities$"), "opportunities"),
    (
        re.compile(r"^/v1/datasets/(?P<ds>[^/]+)/opportunities/(?P<store>[^/]+)/(?P<sku>[^/]+)$"),
        "detail",
    ),
]


def handle_request(store: DatasetStore, method: str, path: str, query: dict) -> tuple[int, dict]:
    """Route one request. Never raises: errors become {"error": {...}} bodies."""
    try:
        if method != "GET":
            raise ApiError(405, "method_not_allowed", "this API is read-only (GET)")
        for pattern, name in _ROUTES:
            m = pattern.match(path)
            if not m:
                continue
            g = {k: unquote(v) for k, v in m.groupdict().items()}
            if name == "health":
                return 200, health(store, query)
            if name == "methods":
                return 200, methods(store, query)
            if name == "datasets":
                return 200, list_datasets(store, query)
            ds = store.get(g["ds"])
            if name == "detail":
                return 200, opportunity_detail(ds, query, g["store"], g["sku"])
            handler = {
                "quality": quality,
                "summary": summary,
                "timeseries": timeseries,
                "opportunities": opportunities,
            }[name]
            return 200, handler(ds, query)
        raise ApiError(404, "not_found", f"no route for {path}")
    except ApiError as err:
        return err.status, {"error": {"code": err.code, "message": err.message}}
    except Exception as err:
        return 500, {"error": {"code": "internal_error", "message": str(err)}}
