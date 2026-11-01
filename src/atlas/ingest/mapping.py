"""Column mapping from a partner export to contract observations (initial implementation).

Principles: never silently invent data. Everything derived or assumed is listed in the report
with a code; rows that cannot be parsed are dropped and counted; a missing day is never
treated as zero sales unless the caller explicitly asks (fill_missing_days = "zero_sales").
"""

from __future__ import annotations

import re

import pandas as pd

from atlas.contract.schema import (
    KEY_COLUMNS,
    TIER1_COLUMNS,
    TIER2_OPTIONAL,
    TIER2_REQUIRED,
    TIER3_COLUMNS,
)

ALL_FIELDS = (*KEY_COLUMNS, *TIER1_COLUMNS, *TIER2_REQUIRED, *TIER2_OPTIONAL, *TIER3_COLUMNS)
_ALWAYS_MAPPED = ("store_id", "sku_id", "date", "units_sold", "net_revenue")
_INT_FIELDS = ("units_sold", "on_hand_end_of_day", "units_received")
_FLOAT_FIELDS = ("net_revenue", "list_price", "discount_pct", "in_stock_fraction", "unit_cost")
_BOOL_FIELDS = ("promo_flag", "in_assortment")
_TRUE = {"1", "true", "t", "yes", "y"}
_FALSE = {"0", "false", "f", "no", "n"}

_SYNONYMS: dict[str, tuple[str, ...]] = {
    "store_id": ("storeid", "store", "storecode", "outlet", "branch", "location", "shop"),
    "sku_id": ("skuid", "sku", "item", "itemcode", "product", "productid", "article", "material"),
    "date": ("date", "day", "businessdate", "salesdate", "txndate", "transactiondate"),
    "units_sold": ("unitssold", "units", "qty", "quantity", "qtysold", "quantitysold", "salesqty"),
    "net_revenue": ("netrevenue", "netsales", "revenue", "sales", "salesamount", "netamount"),
    "list_price": ("listprice", "price", "mrp", "unitprice", "regularprice"),
    "discount_pct": ("discountpct", "discount", "discountpercent"),
    "promo_flag": ("promoflag", "promo", "promotion", "onpromo"),
    "in_assortment": ("inassortment", "assortment", "listed", "active"),
    "on_hand_end_of_day": (
        "onhandendofday", "onhand", "stock", "stockonhand", "closingstock",
        "endstock", "eodstock", "inventory", "endinginventory", "soh",
    ),
    "in_stock_fraction": ("instockfraction", "instockshare"),
    "units_received": ("unitsreceived", "received", "receipts", "goodsreceived", "grn"),
    "unit_cost": ("unitcost", "cost", "costprice"),
}


_ISO_DATE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}([ T].*)?$")
_SLASH_DATE = re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})")


def detect_date_format(values: pd.Series) -> tuple[str | None, str]:
    """Return (strptime format or None, note). None means unambiguous ISO or undecidable."""
    text = values.astype("string").str.strip().dropna()
    text = text[text != ""]
    if text.empty:
        return None, "no dates to inspect"
    if text.str.match(_ISO_DATE).all():
        return None, "ISO year-first dates: no format needed"
    parts = text.str.extract(_SLASH_DATE).dropna()
    if len(parts) != len(text):
        return None, "dates are in a mixed or unusual layout: set date_format explicitly"
    first, second = parts[0].astype(int), parts[1].astype(int)
    sep = "/" if text.str.contains("/", regex=False).all() else None
    if sep is None:
        return None, "unusual separator: set date_format explicitly"
    day_first, month_first = bool((first > 12).any()), bool((second > 12).any())
    if day_first and not month_first:
        return "%d/%m/%Y", "day/month/year (some first parts exceed 12)"
    if month_first and not day_first:
        return "%m/%d/%Y", "month/day/year (some second parts exceed 12)"
    return None, "dates are ambiguous (day/month vs month/day): set date_format explicitly"


class MappingError(ValueError):
    """The mapping spec itself is invalid (unknown field, missing source column, ...)."""


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def suggest_mapping(
    columns: list[str], tier: int = 2, sample: pd.DataFrame | None = None
) -> dict:
    """Heuristic header matching (exact after normalisation). A SUGGESTION to confirm.

    If a text sample of the file is given, also inspects the date column for its format.
    """
    by_norm: dict[str, str] = {}
    for col in columns:
        by_norm.setdefault(_norm(col), col)
    suggested: dict[str, str] = {}
    used: set[str] = set()
    for field_name, synonyms in _SYNONYMS.items():
        for syn in synonyms:
            src = by_norm.get(syn)
            if src is not None and src not in used:
                suggested[field_name] = src
                used.add(src)
                break
    missing = [f for f in _required_to_map(tier) if f not in suggested]
    out = {
        "columns": list(columns),
        "suggested_mapping": suggested,
        "missing_required": missing,
        "unmatched_columns": [c for c in columns if c not in used],
        "date_format": None,
        "date_format_note": "date column not identified",
    }
    if sample is not None and "date" in suggested:
        out["date_format"], out["date_format_note"] = detect_date_format(sample[suggested["date"]])
    return out


def _required_to_map(tier: int) -> tuple[str, ...]:
    out = list(_ALWAYS_MAPPED)
    if tier >= 2:
        out.append("on_hand_end_of_day")
    if tier >= 3:
        out.extend(TIER3_COLUMNS)
    return tuple(out)


def _output_columns(tier: int, has_fraction: bool) -> list[str]:
    cols = [*KEY_COLUMNS, *TIER1_COLUMNS]
    if tier >= 2:
        cols += [*TIER2_REQUIRED, *(TIER2_OPTIONAL if has_fraction else ())]
    if tier >= 3:
        cols += list(TIER3_COLUMNS)
    return cols


def _validate_spec(spec: dict, raw_columns: list[str], tier: int) -> dict[str, str]:
    mapping = spec.get("columns")
    if not isinstance(mapping, dict) or not mapping:
        raise MappingError("mapping needs a non-empty 'columns' object: {contract_field: source}")
    unknown = sorted(set(mapping) - set(ALL_FIELDS))
    if unknown:
        raise MappingError(f"unknown contract fields: {unknown}")
    absent = sorted({v for v in mapping.values() if v not in raw_columns})
    if absent:
        raise MappingError(f"source columns not found in the file: {absent}")
    missing = [f for f in _required_to_map(tier) if f not in mapping]
    if missing:
        raise MappingError(f"required fields not mapped for tier {tier}: {missing}")
    if len(set(mapping.values())) != len(mapping):
        raise MappingError("a source column is mapped to more than one field")
    fill = spec.get("fill_missing_days", "reject")
    if fill not in ("reject", "zero_sales"):
        raise MappingError("fill_missing_days must be 'reject' or 'zero_sales'")
    return mapping


def _parse_bool(col: pd.Series) -> pd.Series:
    low = col.astype("string").str.strip().str.lower()
    out = pd.Series(pd.NA, index=col.index, dtype="boolean")
    out[low.isin(_TRUE)] = True
    out[low.isin(_FALSE)] = False
    return out


def apply_mapping(raw: pd.DataFrame, spec: dict, tier: int) -> tuple[pd.DataFrame, dict]:
    """Map a raw export (read as text) to contract observations plus a report."""
    mapping = _validate_spec(spec, list(raw.columns), tier)
    report: dict = {
        "mapped": dict(mapping),
        "assumptions": [],
        "rows_in": len(raw),
        "rows_dropped": {},
        "filled_days": 0,
        "unmapped_source_columns": [c for c in raw.columns if c not in mapping.values()],
    }
    df = raw[list(mapping.values())].rename(columns={v: k for k, v in mapping.items()}).copy()

    for key in ("store_id", "sku_id"):
        df[key] = df[key].astype("string").str.strip()
    date_format = spec.get("date_format")
    if date_format is None:
        _, note = detect_date_format(df["date"])
        if "ISO" not in note and note != "no dates to inspect":
            raise MappingError(
                f"date_format is required for these dates ({note}); "
                "for example '%d/%m/%Y' or '%m/%d/%Y'"
            )
    df["date"] = pd.to_datetime(df["date"], format=date_format, errors="coerce")
    df["date"] = df["date"].dt.normalize()
    for name in (*_INT_FIELDS, *_FLOAT_FIELDS):
        if name in df.columns:
            text = df[name].astype("string").str.replace(",", "", regex=False).str.strip()
            df[name] = pd.to_numeric(text, errors="coerce")
    for name in _BOOL_FIELDS:
        if name in df.columns:
            df[name] = _parse_bool(df[name])

    must_parse = (*KEY_COLUMNS, *_INT_FIELDS, "net_revenue", *_BOOL_FIELDS)
    required_now = [c for c in must_parse if c in df.columns]
    bad = df[required_now].isna().any(axis=1) | df["store_id"].eq("") | df["sku_id"].eq("")
    for name in _INT_FIELDS:
        if name in df.columns:
            bad |= df[name].notna() & (df[name] % 1 != 0)
    if bad.any():
        report["rows_dropped"]["unparseable_or_non_integer"] = int(bad.sum())
        df = df[~bad]

    _add_derived(df, mapping, report)
    df = df.sort_values(["store_id", "sku_id", "date"], kind="stable").reset_index(drop=True)
    if spec.get("fill_missing_days", "reject") == "zero_sales":
        df = _fill_zero_sales(df, report)

    cols = _output_columns(tier, "in_stock_fraction" in df.columns)
    out = df[cols].copy()
    for name in _INT_FIELDS:
        if name in out.columns and out[name].notna().all():
            out[name] = out[name].astype("int64")
    for name in _BOOL_FIELDS:
        out[name] = out[name].astype(bool)
    out["store_id"] = out["store_id"].astype(str)
    out["sku_id"] = out["sku_id"].astype(str)
    report["rows_out"] = len(out)
    return out, report


def _add_derived(df: pd.DataFrame, mapping: dict[str, str], report: dict) -> None:
    if "list_price" not in mapping:
        unit_price = df["net_revenue"] / df["units_sold"].where(df["units_sold"] > 0)
        df["list_price"] = unit_price.groupby([df["store_id"], df["sku_id"]]).transform(
            lambda s: s.ffill().bfill()
        )
        report["assumptions"].append(
            {
                "code": "list_price_derived",
                "message": "list_price not provided: derived as net_revenue / units_sold on "
                "days with sales, carried across other days. Discounts are not separated out.",
            }
        )
    if "discount_pct" not in mapping:
        df["discount_pct"] = 0.0
        report["assumptions"].append(
            {"code": "assumed_no_discount", "message": "discount_pct not provided: set to 0."}
        )
    if "promo_flag" not in mapping:
        df["promo_flag"] = False
        report["assumptions"].append(
            {"code": "assumed_no_promos", "message": "promo_flag not provided: set to False."}
        )
    if "in_assortment" not in mapping:
        df["in_assortment"] = True
        report["assumptions"].append(
            {
                "code": "assumed_all_in_assortment",
                "message": "in_assortment not provided: every row treated as in assortment.",
            }
        )


def _fill_zero_sales(df: pd.DataFrame, report: dict) -> pd.DataFrame:
    """Insert missing days inside each series' own date range as zero-sales days.

    Only valid if the retailer confirms an absent row means no sales (and the store was open).
    End-of-day stock is carried forward from the previous day.
    """
    parts = []
    filled = 0
    for (store, sku), g in df.groupby(["store_id", "sku_id"], sort=False):
        full = pd.date_range(g["date"].min(), g["date"].max(), freq="D")
        g = g.set_index("date")
        if len(full) != len(g):
            g = g.reindex(full)
            gap = g["units_sold"].isna()
            filled += int(gap.sum())
            g["store_id"], g["sku_id"] = store, sku
            for name in ("units_sold", "net_revenue", "units_received"):
                if name in g.columns:
                    g.loc[gap, name] = 0
            carried = ("on_hand_end_of_day", "list_price", "unit_cost", "in_stock_fraction")
            for name in carried:
                if name in g.columns:
                    g[name] = g[name].ffill().bfill()
            g["discount_pct"] = g["discount_pct"].fillna(0.0)
            g["promo_flag"] = g["promo_flag"].fillna(False)
            g["in_assortment"] = g["in_assortment"].fillna(True)
        parts.append(g.rename_axis("date").reset_index())
    report["filled_days"] = filled
    if filled:
        report["assumptions"].append(
            {
                "code": "missing_days_filled_as_zero_sales",
                "message": f"{filled} missing store-SKU-days were inserted as zero-sales days "
                "with stock carried forward. Confirm with the retailer that an absent row means "
                "no sales and that the store was open.",
            }
        )
    return pd.concat(parts, ignore_index=True) if parts else df



__all__ = ["ALL_FIELDS", "MappingError", "apply_mapping", "detect_date_format", "suggest_mapping"]
