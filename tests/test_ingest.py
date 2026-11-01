import contextlib
import io
import json
import pathlib
import tempfile

import pandas as pd
import pytest

from atlas.contract import validate_observations
from atlas.ingest import MappingError, apply_mapping, detect_date_format, suggest_mapping
from atlas.ingest.__main__ import main
from atlas.simulator import SimConfig, simulate

CFG = SimConfig(seed=21, n_stores=2, n_skus=4, n_days=40)

PARTNER_COLUMNS = {
    "store_id": "Store Code",
    "sku_id": "Item",
    "date": "Business Date",
    "units_sold": "Qty",
    "net_revenue": "Net Sales",
    "list_price": "MRP",
    "promo_flag": "On Promo",
    "discount_pct": "Disc %",
    "in_assortment": "Active",
    "on_hand_end_of_day": "Closing Stock",
    "units_received": "GRN Qty",
    "unit_cost": "Cost",
}


def _partner_export() -> tuple[pd.DataFrame, pd.DataFrame]:
    """The simulator's observations dressed up like a messy partner export (all text)."""
    obs = simulate(CFG).observations
    raw = pd.DataFrame(
        {
            PARTNER_COLUMNS["store_id"]: " " + obs["store_id"] + " ",
            PARTNER_COLUMNS["sku_id"]: obs["sku_id"],
            PARTNER_COLUMNS["date"]: obs["date"].dt.strftime("%d/%m/%Y"),
            PARTNER_COLUMNS["units_sold"]: obs["units_sold"].astype(str),
            PARTNER_COLUMNS["net_revenue"]: obs["net_revenue"].map("{:,.2f}".format),
            PARTNER_COLUMNS["list_price"]: obs["list_price"].map("{:.4f}".format),
            PARTNER_COLUMNS["promo_flag"]: obs["promo_flag"].map({True: "Y", False: "N"}),
            PARTNER_COLUMNS["discount_pct"]: obs["discount_pct"].astype(str),
            PARTNER_COLUMNS["in_assortment"]: obs["in_assortment"].map({True: "Yes", False: "No"}),
            PARTNER_COLUMNS["on_hand_end_of_day"]: obs["on_hand_end_of_day"].astype(str),
            PARTNER_COLUMNS["units_received"]: obs["units_received"].astype(str),
            PARTNER_COLUMNS["unit_cost"]: obs["unit_cost"].map("{:.4f}".format),
            "Internal Note": "x",
        }
    )
    return obs, raw


def _spec(**extra: object) -> dict:
    return {"columns": dict(PARTNER_COLUMNS), "date_format": "%d/%m/%Y", **extra}


def test_messy_export_maps_back_to_the_contract() -> None:
    obs, raw = _partner_export()
    out, report = apply_mapping(raw, _spec(), tier=3)
    assert report["rows_dropped"] == {}
    assert report["assumptions"] == []
    assert report["unmapped_source_columns"] == ["Internal Note"]
    assert validate_observations(out, 3).ok
    cols = ["units_sold", "on_hand_end_of_day", "units_received", "store_id", "sku_id"]
    pd.testing.assert_frame_equal(out[cols], obs[cols], check_dtype=False)
    assert (out["date"].values == obs["date"].values).all()
    assert abs(out["net_revenue"].sum() - obs["net_revenue"].sum()) < 0.01 * len(obs)


def test_missing_optional_columns_become_listed_assumptions() -> None:
    _, raw = _partner_export()
    cols = {
        k: v for k, v in PARTNER_COLUMNS.items()
        if k not in ("list_price", "discount_pct", "promo_flag", "in_assortment")
    }  # fmt: skip
    out, report = apply_mapping(raw, {"columns": cols, "date_format": "%d/%m/%Y"}, tier=3)
    codes = {a["code"] for a in report["assumptions"]}
    assert codes == {
        "list_price_derived", "assumed_no_discount", "assumed_no_promos",
        "assumed_all_in_assortment",
    }  # fmt: skip
    assert (out["discount_pct"] == 0).all()
    assert out["list_price"].notna().all()
    assert (out["list_price"] > 0).all()
    assert validate_observations(out, 3).ok


def test_unparseable_rows_are_dropped_and_counted() -> None:
    _, raw = _partner_export()
    raw.loc[0, "Business Date"] = "not a date"
    raw.loc[1, "Qty"] = "abc"
    raw.loc[2, "Qty"] = "2.5"
    out, report = apply_mapping(raw, _spec(), tier=3)
    assert report["rows_dropped"] == {"unparseable_or_non_integer": 3}
    assert report["rows_out"] == len(raw) - 3
    assert len(out) == len(raw) - 3


def test_bad_mappings_are_rejected_clearly() -> None:
    _, raw = _partner_export()
    cols = dict(PARTNER_COLUMNS)
    with pytest.raises(MappingError, match="unknown contract fields"):
        apply_mapping(raw, {"columns": {**cols, "colour": "Item"}}, 3)
    with pytest.raises(MappingError, match="not found in the file"):
        apply_mapping(raw, {"columns": {**cols, "unit_cost": "Nope"}}, 3)
    without = {k: v for k, v in cols.items() if k != "on_hand_end_of_day"}
    with pytest.raises(MappingError, match="required fields not mapped"):
        apply_mapping(raw, {"columns": without}, 2)
    with pytest.raises(MappingError, match="more than one field"):
        apply_mapping(raw, {"columns": {**cols, "unit_cost": "Qty"}}, 3)
    with pytest.raises(MappingError, match="fill_missing_days"):
        apply_mapping(raw, _spec(fill_missing_days="guess"), 3)
    with pytest.raises(MappingError, match="non-empty"):
        apply_mapping(raw, {}, 3)


def test_missing_days_are_not_invented_unless_asked() -> None:
    _, raw = _partner_export()
    gone = raw.index[[15, 16, 17]]  # three days of one series
    gappy = raw.drop(index=gone)
    out, report = apply_mapping(gappy, _spec(), tier=3)
    assert report["filled_days"] == 0
    warnings = {w.code: w.count for w in validate_observations(out, 3).warnings}
    assert warnings.get("missing_rows") == 3  # the gap stays visible to the contract

    filled, report = apply_mapping(gappy, _spec(fill_missing_days="zero_sales"), tier=3)
    assert report["filled_days"] == 3
    assert len(filled) == len(raw)
    assert any(a["code"] == "missing_days_filled_as_zero_sales" for a in report["assumptions"])
    series = filled[(filled["store_id"] == "S001") & (filled["sku_id"] == "K0001")]
    assert series["date"].diff().dropna().eq(pd.Timedelta(days=1)).all()
    assert validate_observations(filled, 3).ok


def test_filled_days_are_zero_sales_with_stock_carried_forward() -> None:
    obs, raw = _partner_export()
    first = obs[(obs["store_id"] == "S001") & (obs["sku_id"] == "K0001")].reset_index()
    gone_idx = int(first.loc[20, "index"])
    out, _ = apply_mapping(raw.drop(index=gone_idx), _spec(fill_missing_days="zero_sales"), 3)
    day = first.loc[20, "date"]
    row = out[(out["store_id"] == "S001") & (out["sku_id"] == "K0001") & (out["date"] == day)]
    assert len(row) == 1
    assert row["units_sold"].iloc[0] == 0
    assert row["net_revenue"].iloc[0] == 0
    assert row["on_hand_end_of_day"].iloc[0] == first.loc[19, "on_hand_end_of_day"]


def test_suggest_mapping_recognises_common_headers() -> None:
    headers = ["Store Code", "Item", "Business Date", "Qty", "Net Sales"]
    headers += ["Closing Stock", "Remarks"]
    s = suggest_mapping(headers, tier=2)
    assert s["suggested_mapping"] == {
        "store_id": "Store Code",
        "sku_id": "Item",
        "date": "Business Date",
        "units_sold": "Qty",
        "net_revenue": "Net Sales",
        "on_hand_end_of_day": "Closing Stock",
    }
    assert s["missing_required"] == []
    assert s["unmatched_columns"] == ["Remarks"]
    partial = suggest_mapping(["store", "sku", "date", "qty"], tier=3)
    assert set(partial["missing_required"]) == {
        "net_revenue", "on_hand_end_of_day", "units_received", "unit_cost",
    }  # fmt: skip


def test_cli_suggest_then_check_writes_an_uploadable_csv() -> None:
    _, raw = _partner_export()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = pathlib.Path(tmp)
        csv_path, map_path, out_path = (tmp_dir / n for n in ("p.csv", "m.json", "out.csv"))
        raw.to_csv(csv_path, index=False)
        with contextlib.redirect_stdout(io.StringIO()):
            assert main(["suggest", str(csv_path), "--tier", "3", "--write", str(map_path)]) == 0
        skeleton = json.loads(map_path.read_text())
        assert skeleton["columns"]["units_sold"] == "Qty"
        skeleton["date_format"] = "%d/%m/%Y"
        skeleton["columns"] = dict(PARTNER_COLUMNS)
        map_path.write_text(json.dumps(skeleton))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(
                ["check", str(csv_path), "--mapping", str(map_path), "--tier", "3",
                 "--out", str(out_path)]
            )  # fmt: skip
        assert code == 0
        assert "can import: YES" in buf.getvalue()
        written = pd.read_csv(out_path, parse_dates=["date"])
        assert validate_observations(written, 3).ok

        skeleton["columns"]["unit_cost"] = "No Such Column"
        map_path.write_text(json.dumps(skeleton))
        with contextlib.redirect_stdout(io.StringIO()) as bad:
            assert main(["check", str(csv_path), "--mapping", str(map_path), "--tier", "3"]) == 2
        assert "MAPPING PROBLEM" in bad.getvalue()


def test_detect_date_format() -> None:
    s = pd.Series
    assert detect_date_format(s(["2025-01-02", "2025-01-03"]))[0] is None
    assert "ISO" in detect_date_format(s(["2025-01-02"]))[1]
    assert detect_date_format(s(["01/01/2025", "13/01/2025"]))[0] == "%d/%m/%Y"
    assert detect_date_format(s(["01/01/2025", "01/13/2025"]))[0] == "%m/%d/%Y"
    fmt, note = detect_date_format(s(["01/02/2025", "03/04/2025"]))
    assert fmt is None
    assert "ambiguous" in note


def test_ambiguous_dates_without_a_format_are_refused_not_guessed() -> None:
    _, raw = _partner_export()
    spec = _spec()
    spec["date_format"] = None
    with pytest.raises(MappingError, match="date_format is required"):
        apply_mapping(raw, spec, tier=3)
    # ISO dates need no format
    raw_iso = raw.copy()
    raw_iso["Business Date"] = pd.to_datetime(raw["Business Date"], format="%d/%m/%Y").dt.strftime(
        "%Y-%m-%d"
    )
    out, report = apply_mapping(raw_iso, spec, tier=3)
    assert report["rows_dropped"] == {}
    assert len(out) == len(raw)


def test_suggest_reports_the_detected_date_format() -> None:
    _, raw = _partner_export()
    result = suggest_mapping(list(raw.columns), tier=3, sample=raw)
    assert result["date_format"] == "%d/%m/%Y"
