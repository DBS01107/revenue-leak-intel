import pandas as pd
import pytest

from atlas.contract import required_columns, validate_observations


def _tier1_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "store_id": ["S001"] * 3,
            "sku_id": ["K0001"] * 3,
            "date": pd.date_range("2025-01-01", periods=3),
            "units_sold": [2, 0, 1],
            "net_revenue": [20.0, 0.0, 10.0],
            "list_price": [10.0, 10.0, 10.0],
            "promo_flag": [False, False, False],
            "discount_pct": [0.0, 0.0, 0.0],
            "in_assortment": [True, True, True],
        }
    )


def test_valid_tier1_frame_passes():
    report = validate_observations(_tier1_frame(), tier=1)
    assert report.ok, report.errors
    assert not report.warnings


def test_required_columns_grow_with_tier():
    assert set(required_columns(1)) < set(required_columns(2)) < set(required_columns(3))
    with pytest.raises(ValueError):
        required_columns(4)


def test_missing_column_is_error():
    df = _tier1_frame().drop(columns=["units_sold"])
    report = validate_observations(df, tier=1)
    assert "missing_column" in report.error_codes()


def test_tier2_requires_stock_column():
    report = validate_observations(_tier1_frame(), tier=2)
    assert "missing_column" in report.error_codes()


def test_duplicate_key_is_error():
    df = pd.concat([_tier1_frame(), _tier1_frame().iloc[[0]]], ignore_index=True)
    report = validate_observations(df, tier=1)
    assert "duplicate_key" in report.error_codes()


def test_negative_units_is_error():
    df = _tier1_frame()
    df.loc[0, "units_sold"] = -1
    assert "negative_units_sold" in validate_observations(df, tier=1).error_codes()


def test_revenue_without_units_is_error():
    df = _tier1_frame()
    df.loc[1, "net_revenue"] = 5.0  # units_sold is 0 on this row
    assert "revenue_without_units" in validate_observations(df, tier=1).error_codes()


def test_null_in_required_column_is_error():
    df = _tier1_frame()
    df.loc[0, "list_price"] = None
    assert "null_values" in validate_observations(df, tier=1).error_codes()


def test_gap_in_dates_is_warning_not_error():
    df = _tier1_frame().drop(index=1).reset_index(drop=True)  # remove the middle day
    report = validate_observations(df, tier=1)
    assert report.ok
    assert "missing_rows" in report.warning_codes()


def test_validation_does_not_mutate_input():
    df = _tier1_frame()
    before = df.copy(deep=True)
    validate_observations(df, tier=1)
    pd.testing.assert_frame_equal(df, before)


def test_stock_balance_mismatch_is_warning():
    df = _tier1_frame()
    df["on_hand_end_of_day"] = [10, 8, 7]
    df["units_received"] = [0, 0, 0]
    df["unit_cost"] = [5.0, 5.0, 5.0]
    # day 2: expected 10 + 0 - 0 = 10, but reported 8 -> mismatch
    report = validate_observations(df, tier=3)
    assert report.ok
    assert "stock_balance_mismatch" in report.warning_codes()
