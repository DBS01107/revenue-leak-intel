"""Importer safety: number formats, transaction lines, hints (D19: never guess)."""

import contextlib
import io
import json
import pathlib
import tempfile

import pandas as pd
import pytest

from atlas.contract import validate_observations
from atlas.ingest import (
    MappingError,
    apply_mapping,
    detect_number_format,
    resolve_number_format,
    sniff_delimiter,
    suggest_mapping,
)
from atlas.ingest.__main__ import main

TX_MAP = {
    "store_id": "Store",
    "sku_id": "Item",
    "date": "When",
    "units_sold": "Qty",
    "net_revenue": "Amount",
}


def series(*values: str) -> pd.Series:
    return pd.Series(list(values), dtype="string")


@pytest.mark.parametrize(
    "values, fmt, note_starts",
    [
        (("1,234.50", "12.5"), "us", "decimal point"),
        (("1,234,567",), "us", "decimal point"),
        (("0.125", "7"), "us", "decimal point"),
        (("12,50", "3,5"), "eu", "decimal comma"),
        (("1.234,50",), "eu", "decimal comma"),
        (("1.234.567",), "eu", "decimal comma"),
        (("1,2345",), "eu", "decimal comma"),
        (("100", "25", ""), None, "plain"),
        (("1,234",), None, "ambiguous"),
        (("1.234", "2.500"), None, "ambiguous"),
        (("12,5", "12.5"), None, "mixed"),
        (("", ""), None, "no numbers"),
    ],
)
def test_number_format_detection(values: tuple[str, ...], fmt: str | None, note_starts: str) -> None:
    got_fmt, note = detect_number_format(series(*values))
    assert got_fmt == fmt
    assert note.startswith(note_starts), note


def test_certain_evidence_in_one_column_settles_an_ambiguous_one() -> None:
    fmt, _ = resolve_number_format({"units": series("1,234"), "revenue": series("12,50")})
    assert fmt == "eu"  # 1,234 units is read as 1.234 only because revenue is certainly European
    fmt, note = resolve_number_format({"units": series("12,5"), "revenue": series("1,234.50")})
    assert fmt is None and note.startswith("mixed")
    fmt, note = resolve_number_format({"units": series("1,234")})
    assert fmt is None and note.startswith("ambiguous")


def tx_lines(revenue: tuple[str, ...] = ("10.00", "20.00", "10.00", "-10.00")) -> pd.DataFrame:
    """Transaction lines for two series over 5 days; day 1 of series K1 has a return."""
    rows = []
    for sku in ("K1", "K2"):
        for day in range(5):
            stamp = f"2025-03-{day + 1:02d}"
            rows += [
                ("S1", sku, f"{stamp} 09:15:00", "1", revenue[0]),
                ("S1", sku, f"{stamp} 12:40:00", "2", revenue[1]),
                ("S1", sku, f"{stamp} 18:05:00", "1", revenue[2]),
            ]
    rows.append(("S1", "K1", "2025-03-01 19:00:00", "-1", revenue[3]))  # a return
    return pd.DataFrame(rows, columns=list(TX_MAP.values()))


def test_decimal_comma_is_read_as_a_decimal_not_as_thousands() -> None:
    raw = tx_lines(revenue=("10,00", "20,50", "10,00", "-10,00"))
    out, report = apply_mapping(raw, {"columns": TX_MAP, "aggregate": "sum_by_day"}, tier=1)
    assert report["number_format"] == "eu"
    assert any(a["code"] == "decimal_comma_detected" for a in report["assumptions"])
    day = out[(out["sku_id"] == "K2") & (out["date"] == "2025-03-02")]
    assert float(day["net_revenue"].iloc[0]) == pytest.approx(40.5)  # not 4,050


def test_declared_format_is_strict_not_a_silent_comma_strip() -> None:
    raw = tx_lines(revenue=("10.00", "20,50", "10.00", "-10.00"))
    # declared US: "20,50" does not fit 1,234-style grouping, so those rows are dropped and counted
    out, report = apply_mapping(
        raw, {"columns": TX_MAP, "number_format": "us", "aggregate": "sum_by_day"}, tier=1
    )
    assert report["rows_dropped"]["unparseable_or_non_integer"] > 0
    assert float(out["net_revenue"].max()) < 1000  # never 2050


def test_ambiguous_numbers_are_refused_until_the_format_is_declared() -> None:
    raw = tx_lines(revenue=("10", "20", "10", "-10")).assign(Qty="1,234")  # only Qty is unclear
    spec = {"columns": TX_MAP}
    with pytest.raises(MappingError, match="number_format"):
        apply_mapping(raw, spec, tier=1)
    out, _ = apply_mapping(raw, {**spec, "number_format": "us", "aggregate": "sum_by_day"}, tier=1)
    assert out["units_sold"].iloc[0] % 1234 == 0  # declared US: 1,234 means 1234


def test_unknown_number_format_or_aggregate_is_rejected() -> None:
    with pytest.raises(MappingError, match="number_format"):
        apply_mapping(tx_lines(), {"columns": TX_MAP, "number_format": "fr"}, tier=1)
    with pytest.raises(MappingError, match="aggregate"):
        apply_mapping(tx_lines(), {"columns": TX_MAP, "aggregate": "mean"}, tier=1)


def test_transaction_lines_are_summed_into_days_and_returns_net_off() -> None:
    raw = tx_lines()
    out, report = apply_mapping(raw, {"columns": TX_MAP, "aggregate": "sum_by_day"}, tier=1)
    assert len(out) == 2 * 5
    assert report["aggregated_lines"] == len(raw)
    k1_day1 = out[(out["sku_id"] == "K1") & (out["date"] == "2025-03-01")].iloc[0]
    assert k1_day1["units_sold"] == 1 + 2 + 1 - 1  # return netted
    assert k1_day1["net_revenue"] == pytest.approx(10 + 20 + 10 - 10)
    note = next(a for a in report["assumptions"] if a["code"] == "transactions_aggregated")
    assert "1 lines with negative quantity" in note["message"]
    assert validate_observations(out, tier=1).ok


def test_repeated_keys_without_aggregate_are_flagged_with_a_hint_and_rejected() -> None:
    out, report = apply_mapping(tx_lines(), {"columns": TX_MAP}, tier=1)
    assert any("sum_by_day" in h for h in report["hints"])
    codes = {i.code for i in validate_observations(out, tier=1).errors}
    assert "duplicate_keys" in codes or any("duplicate" in c for c in codes)


def test_aggregation_is_only_for_tier1_and_only_for_summable_columns() -> None:
    spec = {"columns": TX_MAP, "aggregate": "sum_by_day"}
    with pytest.raises(MappingError, match="tier 1"):
        apply_mapping(tx_lines().assign(Stock="5"), {**spec, "columns": {**TX_MAP, "on_hand_end_of_day": "Stock"}}, tier=2)
    with pytest.raises(MappingError, match="cannot be summed"):
        apply_mapping(tx_lines().assign(Price="2"), {**spec, "columns": {**TX_MAP, "list_price": "Price"}}, tier=1)


def test_suggest_reports_the_number_format_or_why_it_cannot() -> None:
    eu = tx_lines(revenue=("10,00", "20,50", "10,00", "-10,00")).rename(columns={"Amount": "Net Sales"})
    out = suggest_mapping(list(eu.columns), tier=1, sample=eu)
    assert out["number_format"] == "eu"
    ambiguous = tx_lines(revenue=("10", "20", "10", "-10")).assign(Qty="1,234")
    ambiguous = ambiguous.rename(columns={"Amount": "Net Sales", "Qty": "Units"})
    out = suggest_mapping(list(ambiguous.columns), tier=1, sample=ambiguous)
    assert out["number_format"] is None and out["number_format_note"].startswith("ambiguous")


def test_cli_prints_the_aggregation_hint_and_writes_number_format() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = pathlib.Path(tmp)
        csv = folder / "tx.csv"
        raw = tx_lines(revenue=("10,00", "20,50", "10,00", "-10,00"))
        raw.rename(columns={"When": "Date", "Amount": "Net Sales"}).to_csv(csv, index=False)
        mapping = folder / "mapping.json"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["suggest", str(csv), "--tier", "1", "--write", str(mapping)])
        spec = json.loads(mapping.read_text(encoding="utf-8"))
        assert spec["number_format"] == "eu"
        assert spec["columns"]["net_revenue"] == "Net Sales"  # the human still confirms this file
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            main(["check", str(csv), "--mapping", str(mapping), "--tier", "1"])
        assert "hint:" in buf.getvalue() and "sum_by_day" in buf.getvalue()


@pytest.mark.parametrize(
    "header, expected",
    [
        ("Store,Item,Date,Qty", ","),
        ("Store;Item;Date;Qty", ";"),
        ("Store\tItem\tDate", "\t"),
        ("Store|Item|Date", "|"),
        ("Store;Item;Net Sales, USD;Qty", ";"),  # the delimiter with the most hits wins
        ("OnlyOneColumn", ","),
    ],
)
def test_delimiter_is_read_from_the_header(header: str, expected: str) -> None:
    assert sniff_delimiter(header) == expected


def test_a_tied_header_is_refused_not_guessed() -> None:
    with pytest.raises(MappingError, match="delimiter"):
        sniff_delimiter("Store;Item,Date")


def test_cli_reads_a_semicolon_export_with_a_byte_order_mark() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = pathlib.Path(tmp)
        csv = folder / "eu.csv"
        raw = tx_lines(revenue=("10,00", "20,50", "10,00", "-10,00")).rename(
            columns={"When": "Date", "Amount": "Net Sales"}
        )
        csv.write_text("\ufeff" + raw.to_csv(index=False, sep=";"), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["suggest", str(csv), "--tier", "1"])
        out = buf.getvalue()
        assert code == 0 and '"Store"' in out and "\ufeff" not in out
        assert '"number_format": "eu"' in out
        csv.write_text("Store;Item,Date\nS1;K1,2025-03-01\n", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["suggest", str(csv), "--tier", "1"])
        assert code == 2 and "delimiter" in buf.getvalue()
