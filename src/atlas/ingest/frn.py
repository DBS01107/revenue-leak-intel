"""Adapter for FreshRetailNet-50K (public benchmark, D4 track): hourly sales + stockout labels.

Initial implementation. Not run on the real file by its author (no network in the sandbox):
the unit tests use a synthetic frame with the published schema. Run `profile` first.

    python -m atlas.ingest.frn profile data/frn/train.parquet --n-stores 20
    python -m atlas.ingest.frn run data/frn/train.parquet --n-stores 20 --detect closing_oos
    python -m atlas.ingest.frn convert data/frn/train.parquet --out data/frn/obs.csv

What the adapter does NOT guess (D19): the encoding of ``hours_stock_status`` and the hour
window behind ``stock_hour6_22_cnt`` are inferred by matching the file's own count column,
and the adapter refuses when no candidate (or more than one) matches. Everything it has to
assume is listed in the report.

Known mismatches with the Atlas contract (all reported as assumptions):
  * no on-hand quantity: ``on_hand_end_of_day`` is a 0/1 PROXY (0 = out of stock at close)
  * no price: ``list_price`` is 1.0, so "revenue" is in normalised sales units
  * ``sale_amount`` is globally normalised (not necessarily integer counts); the NB demand
    model assumes counts, so dispersion estimates on this file are on a different scale
  * perishables, 90-day series (the target market is durables, D13)
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from atlas.contract.schema import validate_observations
from atlas.estimators.baselines import estimate_lost_sales
from atlas.ingest.mapping import detect_date_format

FRN_COLUMNS: tuple[str, ...] = (
    "store_id",
    "product_id",
    "dt",
    "sale_amount",
    "hours_sale",
    "hours_stock_status",
    "stock_hour6_22_cnt",
    "discount",
)
DETECT_RULES: tuple[str, ...] = ("closing_oos", "any_oos")
RUN_METHODS: tuple[str, ...] = (
    "naive_all",
    "drop_censored",
    "censored_cond",
    "covariate_cond",
    "fraction_aware",
)
MATCH_THRESHOLD = 0.999
HOURS = 24


class FrnError(ValueError):
    """The file does not look like (or cannot safely be treated as) FreshRetailNet-50K."""


@dataclass(frozen=True)
class StockConvention:
    oos_value: int  # value of hours_stock_status that means "out of stock"
    start: int  # first hour of the window behind stock_hour6_22_cnt
    end: int  # one past the last hour of that window
    match_rate: float  # share of rows where the window count equals stock_hour6_22_cnt

    @property
    def n_hours(self) -> int:
        return self.end - self.start


def _stack(column: pd.Series, name: str) -> np.ndarray:
    """List column -> [n, 24] float array; refuses ragged or wrong-length rows."""
    try:
        arr = np.stack([np.asarray(v, dtype=float) for v in column.to_numpy()])
    except ValueError as err:
        raise FrnError(f"{name}: rows are not equal-length numeric sequences ({err})") from err
    if arr.ndim != 2 or arr.shape[1] != HOURS:
        raise FrnError(f"{name}: expected {HOURS} values per row, got shape {arr.shape}")
    if np.isnan(arr).any():
        raise FrnError(f"{name}: contains nulls; adapter will not fill them")
    return arr


def _require(df: pd.DataFrame) -> None:
    missing = [c for c in FRN_COLUMNS if c not in df.columns]
    if missing:
        raise FrnError(f"missing FreshRetailNet-50K columns: {missing}")
    nulls = {c: int(n) for c, n in df[list(FRN_COLUMNS)].isna().sum().items() if n > 0}
    if nulls:
        raise FrnError(f"nulls in required columns {nulls}; adapter will not fill them")


def infer_stock_convention(df: pd.DataFrame, sample: int = 200_000) -> StockConvention:
    """Find which encoding / hour window reproduces ``stock_hour6_22_cnt``. Refuses on doubt."""
    part = df.iloc[:sample] if len(df) > sample else df
    status = _stack(part["hours_stock_status"], "hours_stock_status")
    if not np.isin(status, (0.0, 1.0)).all():
        raise FrnError("hours_stock_status holds values other than 0/1; encoding unknown")
    target = part["stock_hour6_22_cnt"].to_numpy(dtype=float)

    results: list[StockConvention] = []
    for oos_value in (1, 0):
        for end in (22, 23):  # [6, 22) vs [6, 23)
            counts = (status[:, 6:end] == oos_value).sum(axis=1)
            rate = float((counts == target).mean())
            results.append(StockConvention(oos_value, 6, end, rate))
    results.sort(key=lambda c: c.match_rate, reverse=True)
    best, runner_up = results[0], results[1]
    if best.match_rate < MATCH_THRESHOLD:
        raise FrnError(
            f"no convention reproduces stock_hour6_22_cnt (best match {best.match_rate:.4f}); "
            "refusing to guess the stockout encoding"
        )
    if runner_up.match_rate >= MATCH_THRESHOLD:
        raise FrnError(
            "stockout encoding is ambiguous in this sample "
            f"({best} and {runner_up} both match); load more rows or set it explicitly"
        )
    return best


def to_observations(
    df: pd.DataFrame,
    convention: StockConvention | None = None,
    detect: str = "closing_oos",
) -> tuple[pd.DataFrame, dict]:
    """FreshRetailNet-50K frame -> tier-2 contract observations plus a report."""
    if detect not in DETECT_RULES:
        raise ValueError(f"detect must be one of {DETECT_RULES}, got {detect!r}")
    _require(df)
    fmt, note = detect_date_format(df["dt"])
    if fmt is not None or not note.startswith("ISO"):
        raise FrnError(f"dt is not plain ISO year-first dates ({note}); refusing to guess")

    conv = convention or infer_stock_convention(df)
    status = _stack(df["hours_stock_status"], "hours_stock_status")
    hours_sale = _stack(df["hours_sale"], "hours_sale")
    oos = status[:, conv.start : conv.end] == conv.oos_value  # [n, window]

    if detect == "closing_oos":
        flagged = oos[:, -1]
    else:
        flagged = oos.any(axis=1)
    first_oos = np.where(oos.any(axis=1), oos.argmax(axis=1), conv.n_hours)
    in_stock_fraction = first_oos / conv.n_hours

    sale = df["sale_amount"].to_numpy(dtype=float)
    discount = df["discount"].to_numpy(dtype=float)
    discount_pct = np.clip(1.0 - discount, 0.0, 1.0)
    out_of_range = int(((discount < 0) | (discount > 1)).sum())

    obs = pd.DataFrame(
        {
            "store_id": df["store_id"].to_numpy(),
            "sku_id": df["product_id"].to_numpy(),
            "date": pd.to_datetime(df["dt"]).to_numpy(),
            "units_sold": sale,
            "net_revenue": sale * (1.0 - discount_pct),
            "list_price": 1.0,
            "promo_flag": discount_pct > 0,
            "discount_pct": discount_pct,
            "in_assortment": True,
            "on_hand_end_of_day": np.where(flagged, 0, 1),
            "in_stock_fraction": in_stock_fraction,
        }
    )
    window_sales_oos = float(hours_sale[:, conv.start : conv.end][oos].sum())
    report = {
        "rows": len(obs),
        "series": int(obs.groupby(["store_id", "sku_id"]).ngroups),
        "date_min": str(obs["date"].min().date()),
        "date_max": str(obs["date"].max().date()),
        "convention": asdict(conv),
        "detect": detect,
        "flagged_share": float(flagged.mean()),
        "any_oos_share": float(oos.any(axis=1).mean()),
        "closing_oos_share": float(oos[:, -1].mean()),
        "oos_hour_share": float(oos.mean()),
        "discount_out_of_range_rows": out_of_range,
        "discount_zero_rows": int((discount == 0).sum()),  # mapped to 100% off: unverified
        "sales_in_oos_hours_share": window_sales_oos / max(float(hours_sale.sum()), 1e-12),
        "assumptions": [
            "on_hand_end_of_day is a 0/1 proxy (0 = out of stock at close), not a quantity",
            "list_price = 1.0; net_revenue is in normalised sales units, not currency",
            "units_sold = sale_amount, which is globally normalised (may be non-integer)",
            "in_stock_fraction = hours before the first out-of-stock hour / window hours",
            (
                f"stockout window = hours [{conv.start}, {conv.end}); out-of-stock value = "
                f"{conv.oos_value} (inferred from stock_hour6_22_cnt)"
            ),
            "discount_pct = clip(1 - discount, 0, 1)",
        ],
    }
    return obs, report


def profile(df: pd.DataFrame) -> dict:
    """Facts the experiment design depends on. Cheap, descriptive, no estimation."""
    _require(df)
    conv = infer_stock_convention(df)
    status = _stack(df["hours_stock_status"], "hours_stock_status")
    hours_sale = _stack(df["hours_sale"], "hours_sale")
    sale = df["sale_amount"].to_numpy(dtype=float)
    window = slice(conv.start, conv.end)
    oos = status[:, window] == conv.oos_value

    positive = sale[sale > 0]
    frac_integer = float((np.abs(positive - np.round(positive)) < 1e-9).mean()) if positive.size else 0.0
    quantiles = np.quantile(positive, [0.0, 0.01, 0.1, 0.5, 0.9]).tolist() if positive.size else []

    full = ~oos.any(axis=1)
    win_sales = hours_sale[:, window][full]
    tot = win_sales.sum(axis=1)
    keep = tot > 0
    cum = np.cumsum(win_sales[keep], axis=1) / tot[keep][:, None]
    observed_cum = cum.mean(axis=0) if keep.any() else np.full(conv.n_hours, np.nan)
    uniform_cum = (np.arange(conv.n_hours) + 1) / conv.n_hours

    ranges = df.groupby(["store_id", "product_id"])["dt"].agg(["min", "max", "size"])
    span = (pd.to_datetime(ranges["max"]) - pd.to_datetime(ranges["min"])).dt.days + 1
    return {
        "rows": len(df),
        "stores": int(df["store_id"].nunique()),
        "products": int(df["product_id"].nunique()),
        "series": len(ranges),
        "convention": asdict(conv),
        "series_length_min_max": [int(ranges["size"].min()), int(ranges["size"].max())],
        "series_gaps_total": int((span - ranges["size"]).sum()),
        "distinct_start_dates": int(ranges["min"].nunique()),
        "distinct_end_dates": int(ranges["max"].nunique()),
        "date_range": [str(df["dt"].min()), str(df["dt"].max())],
        "any_oos_day_share": float(oos.any(axis=1).mean()),
        "closing_oos_day_share": float(oos[:, -1].mean()),
        "oos_hour_share": float(oos.mean()),
        "zero_sale_day_share": float((sale == 0).mean()),
        "discount_zero_share": float((df["discount"] == 0).mean()),
        "discount_quantiles_0_1_10_50_90": np.quantile(
            df["discount"].to_numpy(dtype=float), [0.0, 0.01, 0.1, 0.5, 0.9]
        ).tolist(),
        "sale_amount_positive_integer_share": frac_integer,
        "sale_amount_positive_quantiles_0_1_10_50_90": quantiles,
        "daily_vs_hourly_sum_max_abs_diff": float(np.abs(hours_sale.sum(axis=1) - sale).max()),
        "oos_hours_with_sales_share": float((hours_sale[:, window][oos] > 0).mean())
        if oos.any()
        else 0.0,
        "intraday_cum_sales_share_in_stock_days": [round(float(x), 4) for x in observed_cum],
        "intraday_cum_uniform_reference": [round(float(x), 4) for x in uniform_cum],
        "intraday_max_gap_vs_uniform": float(np.nanmax(np.abs(observed_cum - uniform_cum))),
    }


def run_methods(obs: pd.DataFrame, methods: tuple[str, ...] = RUN_METHODS) -> pd.DataFrame:
    """Descriptive only: there is no ground truth for lost sales in this file."""
    rows = []
    sold = float(obs["units_sold"].sum())
    for method in methods:
        est = estimate_lost_sales(obs, method)
        lost = float(est["est_lost_units"].sum())
        rows.append(
            {
                "method": method,
                "flagged_days": int(est["flagged"].sum()),
                "est_lost_units": lost,
                "lost_as_pct_of_sold": 100 * lost / sold if sold else float("nan"),
            }
        )
    return pd.DataFrame(rows)


def load_frn(path: Path, n_stores: int | None = None) -> pd.DataFrame:
    """Read the parquet file, optionally only the first ``n_stores`` store ids (sorted)."""
    stores = np.sort(pd.read_parquet(path, columns=["store_id"])["store_id"].unique())
    if n_stores is not None:
        stores = stores[:n_stores]
    return pd.read_parquet(
        path, columns=list(FRN_COLUMNS), filters=[("store_id", "in", stores.tolist())]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m atlas.ingest.frn", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("profile", "run", "convert"):
        p = sub.add_parser(name)
        p.add_argument("parquet", type=Path)
        p.add_argument("--n-stores", type=int, default=20)
        if name != "profile":
            p.add_argument("--detect", choices=DETECT_RULES, default="closing_oos")
        if name == "convert":
            p.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        df = load_frn(args.parquet, args.n_stores)
        if args.cmd == "profile":
            print(json.dumps(profile(df), indent=2))
            return 0
        obs, report = to_observations(df, detect=args.detect)
        print(json.dumps(report, indent=2))
        quality = validate_observations(obs, tier=2)
        print("contract errors:", [(i.code, i.count) for i in quality.errors] or "none")
        print("contract warnings:", [(i.code, i.count) for i in quality.warnings] or "none")
        if not quality.ok:
            return 1
        if args.cmd == "convert":
            args.out.parent.mkdir(parents=True, exist_ok=True)
            obs.to_csv(args.out, index=False)
            print(f"wrote {args.out}")
            return 0
        print(run_methods(obs).to_string(index=False))
    except FrnError as err:
        print(f"REFUSED: {err}")
        return 1
    except ValueError as err:
        print(f"CANNOT RUN: {err}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
