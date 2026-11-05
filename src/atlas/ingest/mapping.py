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


_EXP = r"([eE][-+]?\d+)?"
_PLAIN_NUM = re.compile(rf"^-?\d+(\.\d+)?{_EXP}$")  # 1234  12.5
_US_GROUPED = re.compile(rf"^-?\d{{1,3}}(,\d{{3}})+(\.\d+)?{_EXP}$")  # 1,234  1,234,567.50
_EU_PLAIN = re.compile(rf"^-?\d+(,\d+)?{_EXP}$")  # 1234  12,5
_EU_GROUPED = re.compile(rf"^-?\d{{1,3}}(\.\d{{3}})+(,\d+)?{_EXP}$")  # 1.234  1.234.567,50
_ONE_COMMA_GROUP = re.compile(r"^-?\d{1,3},\d{3}$")  # 1,234: thousands, or a decimal comma
_ONE_DOT_GROUP = re.compile(r"^-?[1-9]\d{0,2}\.\d{3}$")  # 1.234: a decimal, or thousands


def detect_number_format(values: pd.Series) -> tuple[str | None, str]:
    """("us" | "eu" | None, note) for one column of text numbers.

    "us" = decimal point, comma thousands; "eu" = decimal comma, dot thousands. None with a note
    starting "ambiguous" or "mixed" means the column cannot be read safely; None with "plain"
    means there is nothing to interpret. Never guesses: 12,50 is a decimal comma (thousands
    groups have exactly three digits), but 1,234 alone could be either.
    """
    text = values.astype("string").str.strip().dropna()
    text = text[text != ""]
    if text.empty:
        return None, "no numbers to inspect"
    us = eu = amb_comma = amb_dot = False
    for v in text.unique():
        if _ONE_COMMA_GROUP.match(v):
            amb_comma = True
        elif _ONE_DOT_GROUP.match(v):
            amb_dot = True
        elif _US_GROUPED.match(v) or (_PLAIN_NUM.match(v) and "." in v):
            us = True
        elif (_EU_PLAIN.match(v) and "," in v) or _EU_GROUPED.match(v):
            eu = True
    if us and eu:
        return None, "mixed: some values use a decimal comma and some a decimal point"
    if eu:
        return "eu", "decimal comma and dot thousands (for example 1.234,50)"
    if us:
        return "us", "decimal point (comma thousands)"
    if amb_comma or amb_dot:
        example = "1,234" if amb_comma else "1.234"
        return None, (
            f"ambiguous: values such as {example} could be thousands or a decimal; "
            "set number_format to 'us' or 'eu'"
        )
    return None, "plain numbers: nothing to interpret"


def resolve_number_format(columns: dict[str, pd.Series]) -> tuple[str | None, str]:
    """One number convention for a whole file. Certain evidence in one column settles the rest.

    A problem is reported as a note starting "mixed" or "ambiguous" (callers test the prefix).
    """
    found: dict[str, list[str]] = {"us": [], "eu": []}
    unsafe: list[tuple[str, str]] = []
    for name, col in columns.items():
        fmt, note = detect_number_format(col)
        if fmt is not None:
            found[fmt].append(name)
        elif note.startswith(("ambiguous", "mixed")):
            unsafe.append((name, note))
    if found["us"] and found["eu"]:
        return None, f"mixed: {found['us']} use decimal points but {found['eu']} use decimal commas"
    if found["eu"]:
        return "eu", f"decimal comma in {found['eu']}"
    if found["us"]:
        return "us", f"decimal point in {found['us']}"
    if unsafe:
        kind = "mixed" if any(n.startswith("mixed") for _, n in unsafe) else "ambiguous"
        details = "; ".join(f"{name}: {note.split(': ', 1)[1]}" for name, note in unsafe)
        return None, f"{kind}: {details}"
    return None, "plain numbers: nothing to interpret"


def _parse_numbers(col: pd.Series, fmt: str) -> pd.Series:
    """Strict parse: a value that does not fit the format becomes NaN (counted as unparseable)."""
    text = col.astype("string").str.strip()
    if fmt == "eu":
        ok = text.str.match(_EU_PLAIN) | text.str.match(_EU_GROUPED)
        cleaned = text.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
    else:
        ok = text.str.match(_PLAIN_NUM) | text.str.match(_US_GROUPED)
        cleaned = text.str.replace(",", "", regex=False)
    return pd.to_numeric(cleaned.where(ok.fillna(False)), errors="coerce")


class MappingError(ValueError):
    """The mapping spec itself is invalid (unknown field, missing source column, ...)."""


_DELIMITERS = (",", ";", "\t", "|")


def sniff_delimiter(header_line: str) -> str:
    """The field delimiter of a text export, read from its header line; refuses a tie.

    European spreadsheets export semicolon-separated files (the comma is the decimal mark).
    The delimiter that occurs most in the header wins; a header with none is a comma file with
    one column (it will fail the mapping with a clear message); a tie is refused, not guessed.
    """
    counts = {d: header_line.count(d) for d in _DELIMITERS}
    best = max(counts.values())
    if best == 0:
        return ","
    leaders = [d for d, n in counts.items() if n == best]
    if len(leaders) > 1:
        raise MappingError(
            f"cannot tell the delimiter of the header ({[repr(d) for d in leaders]} tie); "
            "re-export the file with one consistent delimiter"
        )
    return leaders[0]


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
        "number_format": None,
        "number_format_note": "no sample to inspect",
    }
    if sample is not None and "date" in suggested:
        out["date_format"], out["date_format_note"] = detect_date_format(sample[suggested["date"]])
    if sample is not None:
        numeric = {
            f: sample[src] for f, src in suggested.items() if f in (*_INT_FIELDS, *_FLOAT_FIELDS)
        }
        out["number_format"], out["number_format_note"] = resolve_number_format(numeric)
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
    if spec.get("number_format") not in (None, "us", "eu"):
        raise MappingError("number_format must be 'us' (1,234.50) or 'eu' (1.234,50)")
    aggregate = spec.get("aggregate")
    if aggregate not in (None, "sum_by_day"):
        raise MappingError("aggregate must be 'sum_by_day' when set")
    if aggregate == "sum_by_day":
        if tier != 1:
            raise MappingError(
                "aggregate 'sum_by_day' is for transaction exports (tier 1): stock levels are "
                "daily snapshots and cannot be summed; join them to daily sales first"
            )
        extra = sorted(set(mapping) - set(_ALWAYS_MAPPED))
        if extra:
            raise MappingError(
                f"aggregate 'sum_by_day' supports only {list(_ALWAYS_MAPPED)}; remove {extra} "
                "from the mapping (price, discount and promo cannot be summed safely)"
            )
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
        "hints": [],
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
    numeric = [n for n in (*_INT_FIELDS, *_FLOAT_FIELDS) if n in df.columns]
    number_format = spec.get("number_format")
    if number_format is None:
        number_format, note = resolve_number_format({n: df[n] for n in numeric})
        if note.startswith(("ambiguous", "mixed")):
            raise MappingError(f"cannot read the numbers safely ({note}); set number_format")
        if number_format == "eu":
            report["assumptions"].append(
                {
                    "code": "decimal_comma_detected",
                    "message": f"Numbers use decimal commas and dot thousands ({note}); read as "
                    "European format. Set number_format explicitly to silence this.",
                }
            )
    report["number_format"] = number_format or "us"
    for name in numeric:
        df[name] = _parse_numbers(df[name], report["number_format"])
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

    if spec.get("aggregate") == "sum_by_day":
        df = _aggregate_lines(df, report)
    elif df.duplicated(["store_id", "sku_id", "date"]).any():
        report["hints"].append(
            "Rows repeat the same store, SKU and date. If each row is a transaction line, set "
            '"aggregate": "sum_by_day" in the mapping (tier 1 only); otherwise the contract will '
            "reject the duplicates."
        )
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


def _aggregate_lines(df: pd.DataFrame, report: dict) -> pd.DataFrame:
    """Sum transaction lines into store-SKU-days. Returns (negative quantities) net off."""
    lines = len(df)
    returns = int((df["units_sold"] < 0).sum())
    out = (
        df.groupby(["store_id", "sku_id", "date"], sort=False)[["units_sold", "net_revenue"]]
        .sum()
        .reset_index()
    )
    report["aggregated_lines"] = lines
    message = (
        f"{lines} transaction lines were summed into {len(out)} store-SKU-days. A day with no "
        "lines is missing, not zero (unless fill_missing_days is zero_sales)."
    )
    if returns:
        message += f" {returns} lines with negative quantity (returns) were netted off."
    report["assumptions"].append({"code": "transactions_aggregated", "message": message})
    return out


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



__all__ = [
    "ALL_FIELDS",
    "MappingError",
    "apply_mapping",
    "detect_date_format",
    "detect_number_format",
    "resolve_number_format",
    "sniff_delimiter",
    "suggest_mapping",
]
