"""Data contract for Atlas *observed* data at store x SKU x day grain.

Tiers (see docs/PROJECT_CHARTER.md):
  1 - sales only
  2 - stock-aware (adds end-of-day stock, optional in-stock fraction)
  3 - supply-aware (adds receipts and unit cost)

Rules enforced here:
  * A missing row means "unknown", never zero. Explicit rows carry explicit zeros.
  * Observations never contain estimates or ground truth.
  * Problems are reported, not silently repaired.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

KEY_COLUMNS: tuple[str, ...] = ("store_id", "sku_id", "date")

TIER1_COLUMNS: tuple[str, ...] = (
    "units_sold",
    "net_revenue",
    "list_price",
    "promo_flag",
    "discount_pct",
    "in_assortment",
)
TIER2_REQUIRED: tuple[str, ...] = ("on_hand_end_of_day",)
TIER2_OPTIONAL: tuple[str, ...] = ("in_stock_fraction",)
TIER3_COLUMNS: tuple[str, ...] = ("units_received", "unit_cost")


def required_columns(tier: int) -> tuple[str, ...]:
    """Columns that must be present for a given data tier (keys included)."""
    if tier not in (1, 2, 3):
        raise ValueError(f"tier must be 1, 2 or 3, got {tier!r}")
    cols = KEY_COLUMNS + TIER1_COLUMNS
    if tier >= 2:
        cols += TIER2_REQUIRED
    if tier >= 3:
        cols += TIER3_COLUMNS
    return cols


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    count: int = 0


@dataclass
class ValidationReport:
    errors: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def error_codes(self) -> set[str]:
        return {i.code for i in self.errors}

    def warning_codes(self) -> set[str]:
        return {i.code for i in self.warnings}

    def raise_if_errors(self) -> None:
        if self.errors:
            lines = [f"- {i.code}: {i.message} (count={i.count})" for i in self.errors]
            raise ValueError("Contract validation failed:\n" + "\n".join(lines))


def validate_observations(df: pd.DataFrame, tier: int = 1) -> ValidationReport:
    """Validate an observations table against the contract. Never mutates ``df``."""
    report = ValidationReport()
    needed = required_columns(tier)

    missing = [c for c in needed if c not in df.columns]
    if missing:
        report.errors.append(
            ValidationIssue("missing_column", f"missing required columns: {missing}", len(missing))
        )
        return report  # nothing else can be checked reliably

    null_counts = df[list(needed)].isna().sum()
    null_cols = {c: int(n) for c, n in null_counts.items() if n > 0}
    if null_cols:
        report.errors.append(
            ValidationIssue(
                "null_values", f"nulls in required columns: {null_cols}", sum(null_cols.values())
            )
        )

    if not pd.api.types.is_datetime64_any_dtype(df["date"]):
        report.errors.append(ValidationIssue("bad_date_dtype", "'date' must be a datetime column"))
        return report

    def flag(mask: pd.Series, code: str, message: str, *, warning: bool = False) -> None:
        n = int(mask.sum())
        if n:
            issue = ValidationIssue(code, message, n)
            (report.warnings if warning else report.errors).append(issue)

    flag(
        df.duplicated(list(KEY_COLUMNS), keep=False),
        "duplicate_key",
        "duplicate (store_id, sku_id, date) rows",
    )
    flag(df["units_sold"] < 0, "negative_units_sold", "units_sold must be >= 0")
    flag(df["net_revenue"] < 0, "negative_revenue", "net_revenue must be >= 0")
    flag(df["list_price"] <= 0, "nonpositive_list_price", "list_price must be > 0")
    flag(
        (df["discount_pct"] < 0) | (df["discount_pct"] > 1),
        "bad_discount_pct",
        "discount_pct must be within [0, 1]",
    )
    flag(
        (df["net_revenue"] > 0) & (df["units_sold"] == 0),
        "revenue_without_units",
        "net_revenue > 0 while units_sold == 0",
    )
    flag(
        (df["units_sold"] > 0) & (df["net_revenue"] == 0),
        "units_without_revenue",
        "units_sold > 0 while net_revenue == 0 (full discount or data error?)",
        warning=True,
    )
    flag(
        (df["discount_pct"] > 0) & (~df["promo_flag"].astype(bool)),
        "discount_without_promo_flag",
        "discount_pct > 0 while promo_flag is false",
        warning=True,
    )

    if tier >= 2:
        flag(df["on_hand_end_of_day"] < 0, "negative_on_hand", "on_hand_end_of_day must be >= 0")
        if "in_stock_fraction" in df.columns:
            flag(
                (df["in_stock_fraction"] < 0) | (df["in_stock_fraction"] > 1),
                "bad_in_stock_fraction",
                "in_stock_fraction must be within [0, 1]",
            )
    if tier >= 3:
        flag(df["units_received"] < 0, "negative_units_received", "units_received must be >= 0")
        flag(df["unit_cost"] <= 0, "nonpositive_unit_cost", "unit_cost must be > 0")

    _check_gaps(df, report)
    if tier >= 3:
        _check_stock_balance(df, report)
    return report


def _check_gaps(df: pd.DataFrame, report: ValidationReport) -> None:
    """Gaps in a store-SKU date range are 'unknown', not zero: report them."""
    g = df.groupby(["store_id", "sku_id"])["date"].agg(["min", "max", "size"])
    expected = (g["max"] - g["min"]).dt.days + 1
    missing_rows = int((expected - g["size"]).sum())
    if missing_rows > 0:
        report.warnings.append(
            ValidationIssue(
                "missing_rows",
                "date gaps inside store-SKU ranges; treated as unknown, not zero "
                "(legitimate only if the store was closed)",
                missing_rows,
            )
        )


def _check_stock_balance(df: pd.DataFrame, report: ValidationReport) -> None:
    """For consecutive days: end_t == end_(t-1) + received_t - sold_t (no shrinkage)."""
    d = df.sort_values(list(KEY_COLUMNS))
    g = d.groupby(["store_id", "sku_id"])
    prev_end = g["on_hand_end_of_day"].shift(1)
    prev_date = g["date"].shift(1)
    consecutive = (d["date"] - prev_date) == pd.Timedelta(days=1)
    expected_end = prev_end + d["units_received"] - d["units_sold"]
    mismatch = consecutive & (expected_end != d["on_hand_end_of_day"])
    n = int(mismatch.sum())
    if n:
        report.warnings.append(
            ValidationIssue(
                "stock_balance_mismatch",
                "end-of-day stock does not equal prior stock + receipts - sales "
                "(shrinkage, returns or data error?)",
                n,
            )
        )
