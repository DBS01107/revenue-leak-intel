"""Atlas read-only API service layer (initial implementation).

Pure functions: dataset store + request router returning (status, JSON-ready dict). No web
framework, so the same code backs the stdlib server today and a FastAPI app later. Uses
OBSERVED data and estimator output only; it never touches simulator ground truth.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import numpy as np
import pandas as pd

from atlas import __version__
from atlas.api.mechanisms import (
    EXTRA_CAVEATS,
    MECHANISMS,
    STOCKOUT_ACTIONS,
    unavailable_reason,
)
from atlas.api.uncertainty import make_estimate
from atlas.contract import ValidationReport, validate_observations
from atlas.estimators import estimate_lost_sales, to_panel
from atlas.explain import explain as build_explanation
from atlas.explain.llm import Completer
from atlas.ingest import MappingError, apply_mapping, sniff_delimiter, suggest_mapping

API_VERSION = "0.5.0"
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

MAX_UPLOAD_BYTES = 50 * 1024 * 1024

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
    uploaded: bool = False
    report: ValidationReport = field(init=False)
    _cache: dict[str, pd.DataFrame] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self.report = validate_observations(self.obs, self.tier)

    def estimates(self, method: str) -> pd.DataFrame:
        """Per store-SKU-day estimates joined to the observed columns needed for money."""
        if method not in METHOD_INFO:
            raise ApiError(400, "unknown_method", f"unknown method {method!r}")
        if "on_hand_end_of_day" not in self.obs.columns:
            raise ApiError(
                422, "tier_insufficient", "estimates need tier 2+ data (on_hand_end_of_day)"
            )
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
    """In-memory datasets; uploaded ones are also persisted under ``data_dir`` (CSV + meta)."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self._items: dict[str, Dataset] = {}
        self.data_dir = data_dir
        # Optional language-model writer for /explanation (None = template only). Off by default.
        self.explain_complete: Completer | None = None
        self._explanations: dict[tuple, dict] = {}
        # After a failed model call (rate limit, outage) the model is left alone for a while,
        # instead of being retried, and failing again, on every page load.
        self.clock = time.monotonic
        self.explain_paused_until = 0.0

    def cached_explanation(self, key: tuple) -> dict | None:
        return self._explanations.get(key)

    def remember_explanation(self, key: tuple, body: dict) -> None:
        if len(self._explanations) >= 64:  # small bound; the key already changes with the facts
            self._explanations.clear()
        self._explanations[key] = body

    def add(self, ds: Dataset) -> None:
        self._items[ds.dataset_id] = ds

    def get(self, dataset_id: str) -> Dataset:
        if dataset_id not in self._items:
            raise ApiError(404, "dataset_not_found", f"no dataset {dataset_id!r}")
        return self._items[dataset_id]

    def all(self) -> list[Dataset]:
        return list(self._items.values())

    def persist(self, ds: Dataset) -> None:
        if self.data_dir is None:
            return
        folder = self.data_dir / ds.dataset_id
        folder.mkdir(parents=True, exist_ok=True)
        ds.obs.to_csv(folder / "observations.csv", index=False)
        meta = {"name": ds.name, "tier": ds.tier, "is_synthetic": ds.is_synthetic}
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    def remove(self, dataset_id: str) -> None:
        ds = self.get(dataset_id)
        if not ds.uploaded:
            raise ApiError(403, "protected_dataset", "only uploaded datasets can be deleted")
        del self._items[dataset_id]
        if self.data_dir is not None:
            shutil.rmtree(self.data_dir / dataset_id, ignore_errors=True)

    def load_persisted(self) -> int:
        """Load datasets saved by earlier runs; returns how many were loaded."""
        if self.data_dir is None or not self.data_dir.exists():
            return 0
        loaded = 0
        for folder in sorted(self.data_dir.iterdir()):
            meta_path, csv_path = folder / "meta.json", folder / "observations.csv"
            if not (meta_path.exists() and csv_path.exists()):
                continue
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            obs = pd.read_csv(csv_path, parse_dates=["date"])
            self.add(
                Dataset(
                    folder.name, meta["name"], bool(meta["is_synthetic"]), int(meta["tier"]),
                    obs, uploaded=True,
                )
            )
            loaded += 1
        return loaded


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


def _dataset_info(ds: Dataset) -> dict:
    o = ds.obs
    return {
        "dataset_id": ds.dataset_id,
        "name": ds.name,
        "is_synthetic": ds.is_synthetic,
        "uploaded": ds.uploaded,
        "tier": ds.tier,
        "n_stores": int(o["store_id"].nunique()),
        "n_skus": int(o["sku_id"].nunique()),
        "start_date": o["date"].min().date().isoformat(),
        "end_date": o["date"].max().date().isoformat(),
        "n_rows": len(o),
    }


def list_datasets(store: DatasetStore, _: dict) -> dict:
    return {"items": [_dataset_info(ds) for ds in store.all()]}


def _quality_body(ds: Dataset) -> dict:
    def issues(items: list) -> list[dict]:
        return [{"code": i.code, "message": i.message, "count": int(i.count)} for i in items]

    return {
        "dataset_id": ds.dataset_id,
        "tier": ds.tier,
        "ok": bool(ds.report.ok),
        "errors": issues(ds.report.errors),
        "warnings": issues(ds.report.warnings),
    }


def _read_upload(body: bytes | None, text: bool) -> pd.DataFrame:
    if not body:
        raise ApiError(400, "empty_body", "send the file as a CSV request body")
    if len(body) > MAX_UPLOAD_BYTES:
        raise ApiError(413, "too_large", f"uploads are limited to {MAX_UPLOAD_BYTES} bytes")
    try:
        if text:
            header = body.split(b"\n", 1)[0].decode("utf-8-sig", errors="replace")
            return pd.read_csv(
                io.BytesIO(body),
                dtype=str,
                keep_default_na=False,
                sep=sniff_delimiter(header),
                encoding="utf-8-sig",  # Excel exports start with a byte-order mark
            )
        return pd.read_csv(io.BytesIO(body), parse_dates=["date"])
    except (ValueError, KeyError, pd.errors.ParserError) as err:
        raise ApiError(400, "unreadable_csv", f"could not read CSV: {err}") from None


def suggest_import(q: dict, body: bytes | None) -> dict:
    """POST /v1/imports/suggest: propose a column mapping from a file's header (to confirm)."""
    tier = _int_param(q, "tier", 2, 1, 3)
    raw = _read_upload(body, text=True)
    return suggest_mapping(list(raw.columns), tier, sample=raw)


def upload_dataset(store: DatasetStore, q: dict, body: bytes | None) -> tuple[int, dict]:
    """POST /v1/datasets: CSV body; ?name= and ?tier= required.

    Optional ?mapping=<JSON> maps a partner export onto the contract; ?dry_run=true reports
    what would happen (mapping report + data quality) without storing anything. Uploads are
    treated as real data unless ?synthetic=true says the file is simulated (D8): that turns on
    the synthetic notice everywhere the numbers appear.
    """
    name = _param(q, "name", "").strip()
    if not name:
        raise ApiError(400, "bad_parameter", "name is required")
    tier = _int_param(q, "tier", 0, 1, 3) if "tier" in q else 0
    if tier == 0:
        raise ApiError(400, "bad_parameter", "tier is required (1, 2 or 3)")
    dry_run = _param(q, "dry_run", "false", allowed=("true", "false")) == "true"
    synthetic = _param(q, "synthetic", "false", allowed=("true", "false")) == "true"
    mapping_json = q.get("mapping", [None])[0]

    mapping_report = None
    if mapping_json is None:
        obs = _read_upload(body, text=False)
    else:
        try:
            spec = json.loads(mapping_json)
        except json.JSONDecodeError as err:
            raise ApiError(400, "bad_mapping", f"mapping is not valid JSON: {err}") from None
        raw = _read_upload(body, text=True)
        try:
            obs, mapping_report = apply_mapping(raw, spec, tier)
        except MappingError as err:
            raise ApiError(400, "bad_mapping", str(err)) from None

    digest = hashlib.sha256(body or b"").hexdigest()[:8]
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "dataset"
    ds = Dataset(f"{slug}-{digest}", name, synthetic, tier, obs, uploaded=True)
    if not dry_run and ds.dataset_id in {d.dataset_id for d in store.all()}:
        raise ApiError(409, "dataset_exists", f"dataset {ds.dataset_id!r} already exists")

    shape_error = None
    if ds.report.ok:
        try:
            to_panel(obs, ["units_sold"])
        except ValueError as err:
            shape_error = str(err)
    if dry_run:
        return 200, {
            "dry_run": True,
            "dataset_id": ds.dataset_id,
            "can_import": ds.report.ok and shape_error is None,
            "shape_error": shape_error,
            "mapping_report": mapping_report,
            "quality": _quality_body(ds),
        }
    if not ds.report.ok:
        err_body: dict = {
            "error": {"code": "contract_violation", "message": "data contract violated"},
            "quality": _quality_body(ds),
        }
        if mapping_report is not None:
            err_body["mapping_report"] = mapping_report
        return 422, err_body
    if shape_error is not None:
        raise ApiError(422, "unsupported_shape", shape_error)
    store.add(ds)
    store.persist(ds)
    out: dict = {"dataset": _dataset_info(ds), "quality": _quality_body(ds)}
    if mapping_report is not None:
        out["mapping_report"] = mapping_report
    return 201, out


def get_dataset(ds: Dataset, _: dict) -> dict:
    return _dataset_info(ds)


def delete_dataset(store: DatasetStore, dataset_id: str) -> dict:
    store.remove(dataset_id)
    return {"deleted": dataset_id}


def quality(ds: Dataset, _: dict) -> dict:
    return _quality_body(ds)


def _stockout_headline(df: pd.DataFrame) -> dict:
    """Stockout figures shared by /summary and /leakage."""
    rows = _series_rows(df)
    total_rev = sum(r["lost_revenue_value"] for r in rows)
    low_rev = sum(r["lost_revenue_value"] for r in rows if r["confidence"] == "low")
    return {
        "lost_units": _sum_estimate(df, "est_lost_units", "est_lost_sd"),
        "lost_revenue": _sum_estimate(df, "est_lost_revenue", "sd_revenue"),
        "lost_margin": _margin_estimate(df),
        "flagged_days": int(df["flagged"].sum()),
        "series_with_stockouts": len(rows),
        "low_confidence_revenue_share": round(low_rev / total_rev, 4) if total_rev > 0 else 0.0,
    }


def summary(ds: Dataset, q: dict) -> dict:
    method = _param(q, "method", DEFAULT_METHOD)
    df = ds.estimates(method)
    head = _stockout_headline(df)
    return {
        "dataset_id": ds.dataset_id,
        "mechanism": "stockout",
        "is_synthetic": ds.is_synthetic,
        "method": _method_ref(method),
        "period": {
            "start": df["date"].min().date().isoformat(),
            "end": df["date"].max().date().isoformat(),
        },
        "observed_revenue": round(float(df["net_revenue"].sum()), 2),
        "lost_units": head["lost_units"],
        "lost_revenue": head["lost_revenue"],
        "lost_margin": head["lost_margin"],
        "flagged_days": head["flagged_days"],
        "series_count": int(df.groupby(["store_id", "sku_id"]).ngroups),
        "series_with_stockouts": head["series_with_stockouts"],
        "low_confidence_revenue_share": head["low_confidence_revenue_share"],
        "caveats": _caveats(ds),
    }


def _mechanism_result(spec: dict, ds: Dataset, method: str) -> dict:
    """One entry of /leakage: quantified (stockout, tier 2+) or not_assessed with a reason."""
    base = {
        "mechanism_id": spec["mechanism_id"],
        "name": spec["name"],
        "description": spec["description"],
        "requires": list(spec["requires"]),
        "method": None,
        "accounting_layer": None,
        "lost_units": None,
        "lost_revenue": None,
        "lost_margin": None,
        "flagged_days": None,
        "series_with_stockouts": None,
        "low_confidence_revenue_share": None,
        "suggested_actions": [],
    }
    if spec["mechanism_id"] == "stockout" and ds.tier >= spec["min_tier"]:
        head = _stockout_headline(ds.estimates(method))
        return base | head | {
            "status": "quantified",
            "reason_code": None,
            "reason": None,
            "method": _method_ref(method),
            "accounting_layer": "estimated_shortfall",
            "suggested_actions": list(STOCKOUT_ACTIONS),
        }
    code, reason = unavailable_reason(spec, ds.tier)
    return base | {"status": "not_assessed", "reason_code": code, "reason": reason}


def leakage(ds: Dataset, q: dict) -> dict:
    """GET /v1/datasets/{id}/leakage: revenue leakage by mechanism, honest about what is measured."""
    method = _param(q, "method", DEFAULT_METHOD)
    if method not in METHOD_INFO:
        raise ApiError(400, "unknown_method", f"unknown method {method!r}")
    obs = ds.obs
    return {
        "dataset_id": ds.dataset_id,
        "is_synthetic": ds.is_synthetic,
        "period": {
            "start": obs["date"].min().date().isoformat(),
            "end": obs["date"].max().date().isoformat(),
        },
        "observed_revenue": round(float(obs["net_revenue"].sum()), 2),
        "mechanisms": [_mechanism_result(spec, ds, method) for spec in MECHANISMS],
        "caveats": [*_caveats(ds), *EXTRA_CAVEATS],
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
        "mechanism": "stockout",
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
        "mechanism": "stockout",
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
        "mechanism": "stockout",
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


_BREAKDOWN_SORTS = {"lost_revenue": "lost_revenue_value", "flagged_days": "flagged_days"}


def breakdown(ds: Dataset, q: dict) -> dict:
    """Lost revenue summed per store or per SKU (the drill-down between the headline and a store-SKU).

    Every group's interval is built the same way as the headline's (independent daily errors,
    same provisional policy), so group figures and the headline are comparable. A group with no
    flagged day is listed with a loss of 0: stockouts are measured for it, unlike the causes
    that are not assessed.
    """
    method = _param(q, "method", DEFAULT_METHOD)
    by = _param(q, "by", "store", allowed=("store", "sku"))
    sort = _param(q, "sort", "lost_revenue", allowed=tuple(_BREAKDOWN_SORTS))
    limit = _int_param(q, "limit", 50, 1, 500)
    offset = _int_param(q, "offset", 0, 0, 10**9)
    df = _filter(ds.estimates(method), q)
    key = "store_id" if by == "store" else "sku_id"
    total_lost = float(df["est_lost_revenue"].sum())
    rows = []
    for group_id, g in df.groupby(key, sort=True):
        revenue = _sum_estimate(g, "est_lost_revenue", "sd_revenue")
        hit = g[g["flagged"].astype(bool)]
        rows.append(
            {
                "id": str(group_id),
                "series_count": int(g[["store_id", "sku_id"]].drop_duplicates().shape[0]),
                "series_with_stockouts": int(hit[["store_id", "sku_id"]].drop_duplicates().shape[0]),
                "flagged_days": int(g["flagged"].sum()),
                "observed_revenue": round(float(g["net_revenue"].sum()), 2),
                "lost_units": _sum_estimate(g, "est_lost_units", "est_lost_sd"),
                "lost_revenue": revenue,
                "lost_margin": _margin_estimate(g),
                "share_of_lost_revenue": round(revenue["value"] / total_lost, 4) if total_lost > 0 else None,
                "lost_revenue_value": revenue["value"],
            }
        )
    sort_key = _BREAKDOWN_SORTS[sort]
    rows.sort(key=lambda r: (-r[sort_key], r["id"]))
    items = []
    for i, r in enumerate(rows[offset : offset + limit]):
        item = {k: v for k, v in r.items() if k != "lost_revenue_value"}
        item["rank"] = offset + i + 1
        items.append(item)
    return {
        "dataset_id": ds.dataset_id,
        "mechanism": "stockout",
        "method": _method_ref(method),
        "by": by,
        "sort": sort,
        "total": len(rows),
        "limit": limit,
        "offset": offset,
        "items": items,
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


EXPLAIN_PAUSE_SECONDS = 60.0


def explanation(ds: Dataset, q: dict, store: DatasetStore) -> dict:
    """GET /v1/datasets/{id}/explanation: a cited plain-language summary of the stockout findings.

    Built from this API's own summary, leakage and opportunities responses. By default a
    deterministic template writes the text. If the server was started with a language model, the
    model writes it and a verifier checks every sentence (one retry, then the template is used).
    Every sentence lists the facts it cites.
    """
    top = _int_param(q, "top", 3, 1, 10)
    served = {"summary": summary, "leakage": leakage, "opportunities": opportunities}

    def get(path: str, query: dict) -> dict:
        return served[path.rsplit("/", 1)[1]](ds, query)

    complete = store.explain_complete
    reason_override: str | None = None
    key = None
    if complete is None:
        expl = build_explanation(get, ds.dataset_id, top)
    else:
        # A model call is slow and costs money: reuse it while the facts behind it are unchanged.
        facts_key = json.dumps(
            [get(f"/v1/datasets/{ds.dataset_id}/{name}", params) for name, params in
             (("summary", {}), ("leakage", {}), ("opportunities", {"limit": [str(top)]}))],
            sort_keys=True,
        )
        key = (ds.dataset_id, top, hashlib.sha256(facts_key.encode()).hexdigest())
        cached = store.cached_explanation(key)
        if cached is not None:
            return cached
        paused_for = store.explain_paused_until - store.clock()
        if paused_for > 0:
            expl = build_explanation(get, ds.dataset_id, top)
            reason_override = f"model paused for {paused_for:.0f}s after a failed call; template used"
        else:
            expl = build_explanation(get, ds.dataset_id, top, complete)
            if (expl.fallback_reason or "").startswith("model call failed"):
                store.explain_paused_until = store.clock() + EXPLAIN_PAUSE_SECONDS
    body = {
        "dataset_id": ds.dataset_id,
        "source": expl.source,
        "fallback_reason": reason_override or expl.fallback_reason,
        "sentences": [
            {"text": s.text, "cites": sorted(s.cites, key=lambda c: int(c[1:]))}
            for s in expl.sentences
        ],
        "facts": [
            {"id": f.id, "kind": f.kind, "value": f.value, "note": f.note, "source": f.source,
             "estimate": f.estimate}
            for f in expl.facts
        ],
    }
    if complete is not None and expl.source == "llm":
        store.remember_explanation(key, body)  # fallbacks are not kept: a failure may be transient
    return body


# ---------------------------------------------------------------- router
_ID = r"(?P<ds>[^/]+)"
_ROUTES: list[tuple[re.Pattern[str], str, tuple[str, ...]]] = [
    (re.compile(r"^/v1/health$"), "health", ("GET",)),
    (re.compile(r"^/v1/methods$"), "methods", ("GET",)),
    (re.compile(r"^/v1/datasets$"), "datasets", ("GET", "POST")),
    (re.compile(r"^/v1/imports/suggest$"), "suggest", ("POST",)),
    (re.compile(rf"^/v1/datasets/{_ID}$"), "dataset", ("GET", "DELETE")),
    (re.compile(rf"^/v1/datasets/{_ID}/quality$"), "quality", ("GET",)),
    (re.compile(rf"^/v1/datasets/{_ID}/summary$"), "summary", ("GET",)),
    (re.compile(rf"^/v1/datasets/{_ID}/leakage$"), "leakage", ("GET",)),
    (re.compile(rf"^/v1/datasets/{_ID}/explanation$"), "explanation", ("GET",)),
    (re.compile(rf"^/v1/datasets/{_ID}/timeseries$"), "timeseries", ("GET",)),
    (re.compile(rf"^/v1/datasets/{_ID}/breakdown$"), "breakdown", ("GET",)),
    (re.compile(rf"^/v1/datasets/{_ID}/opportunities$"), "opportunities", ("GET",)),
    (
        re.compile(rf"^/v1/datasets/{_ID}/opportunities/(?P<store>[^/]+)/(?P<sku>[^/]+)$"),
        "detail",
        ("GET",),
    ),
]
_DS_HANDLERS = {
    "dataset": get_dataset,
    "quality": quality,
    "summary": summary,
    "leakage": leakage,
    "timeseries": timeseries,
    "breakdown": breakdown,
    "opportunities": opportunities,
}


def handle_request(
    store: DatasetStore, method: str, path: str, query: dict, body: bytes | None = None
) -> tuple[int, dict]:
    """Route one request. Never raises: errors become {"error": {...}} bodies."""
    try:
        for pattern, name, allowed in _ROUTES:
            m = pattern.match(path)
            if not m:
                continue
            if method not in allowed:
                raise ApiError(405, "method_not_allowed", f"{method} not allowed on {path}")
            g = {k: unquote(v) for k, v in m.groupdict().items()}
            if name == "health":
                return 200, health(store, query)
            if name == "methods":
                return 200, methods(store, query)
            if name == "suggest":
                return 200, suggest_import(query, body)
            if name == "datasets":
                if method == "POST":
                    return upload_dataset(store, query, body)
                return 200, list_datasets(store, query)
            if name == "dataset" and method == "DELETE":
                return 200, delete_dataset(store, g["ds"])
            ds = store.get(g["ds"])
            if name == "detail":
                return 200, opportunity_detail(ds, query, g["store"], g["sku"])
            if name == "explanation":
                return 200, explanation(ds, query, store)
            return 200, _DS_HANDLERS[name](ds, query)
        raise ApiError(404, "not_found", f"no route for {path}")
    except ApiError as err:
        return err.status, {"error": {"code": err.code, "message": err.message}}
    except Exception as err:  # noqa: BLE001 - last-resort guard so the server never crashes
        return 500, {"error": {"code": "internal_error", "message": str(err)}}
