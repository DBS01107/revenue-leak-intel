"""FRN adapter tests on a SYNTHETIC frame that mimics the published schema (not real data)."""

import numpy as np
import pandas as pd
import pytest

from atlas.contract.schema import validate_observations
from atlas.estimators.baselines import estimate_lost_sales
from atlas.ingest.frn import (
    FrnError,
    infer_stock_convention,
    profile,
    run_methods,
    to_observations,
)

N_DAYS = 40


def make_frn(seed: int = 0, oos_value: int = 1, stockouts: bool = True) -> pd.DataFrame:
    """3 stores x 4 products x 40 days. A stockout runs from hour h to the end of the day."""
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2024-03-01", periods=N_DAYS).strftime("%Y-%m-%d")
    rows = []
    for store in (10, 11, 12):
        for product in (1, 2, 3, 4):
            for dt in dates:
                hourly = rng.poisson(1.5, HOURS_N).astype(float)
                hourly[:6] = 0.0
                status = np.zeros(HOURS_N, dtype=int)
                if stockouts and rng.random() < 0.2:
                    h = int(rng.integers(8, 20))
                    status[h:] = 1  # includes hours 22 and 23, so the window end is identifiable
                    hourly[h:] = 0.0
                shown = status if oos_value == 1 else 1 - status
                rows.append(
                    {
                        "store_id": store,
                        "product_id": product,
                        "dt": dt,
                        "sale_amount": float(hourly.sum()),
                        "hours_sale": hourly,
                        "hours_stock_status": shown,
                        "stock_hour6_22_cnt": int(status[6:22].sum()),
                        "discount": 1.0,
                    }
                )
    return pd.DataFrame(rows)


HOURS_N = 24


def test_convention_is_inferred_from_the_count_column() -> None:
    conv = infer_stock_convention(make_frn())
    assert (conv.oos_value, conv.start, conv.end) == (1, 6, 22)
    assert conv.match_rate == 1.0


def test_flipped_encoding_is_detected_not_assumed() -> None:
    conv = infer_stock_convention(make_frn(oos_value=0))
    assert conv.oos_value == 0


def test_refuses_when_nothing_matches() -> None:
    df = make_frn()
    df["stock_hour6_22_cnt"] = df["stock_hour6_22_cnt"] + 1
    with pytest.raises(FrnError, match="refusing to guess"):
        infer_stock_convention(df)


def test_refuses_when_ambiguous() -> None:
    # no stockouts at all: window end 22 vs 23 cannot be told apart
    with pytest.raises(FrnError, match="ambiguous"):
        infer_stock_convention(make_frn(stockouts=False))


def test_observations_satisfy_the_tier2_contract() -> None:
    obs, report = to_observations(make_frn())
    assert validate_observations(obs, tier=2).ok
    assert report["series"] == 12 and report["rows"] == 12 * N_DAYS
    assert any("0/1 proxy" in a for a in report["assumptions"])


def test_closing_rule_and_fraction_semantics() -> None:
    df = make_frn(seed=3)
    obs, _ = to_observations(df, detect="closing_oos")
    status = np.stack(df["hours_stock_status"].to_numpy())
    closing = status[:, 21] == 1
    assert (obs["on_hand_end_of_day"].to_numpy() == 0).tolist() == closing.tolist()
    first = np.where(status[:, 6:22].any(axis=1), status[:, 6:22].argmax(axis=1), 16)
    assert np.allclose(obs["in_stock_fraction"].to_numpy(), first / 16)


def test_any_rule_flags_at_least_as_many_days() -> None:
    df = make_frn(seed=4)
    closing, _ = to_observations(df, detect="closing_oos")
    anyrule, _ = to_observations(df, detect="any_oos")
    assert (anyrule["on_hand_end_of_day"] == 0).sum() >= (closing["on_hand_end_of_day"] == 0).sum()


def test_nulls_and_non_iso_dates_are_refused() -> None:
    df = make_frn()
    bad = df.copy()
    bad.loc[0, "sale_amount"] = np.nan
    with pytest.raises(FrnError, match="nulls"):
        to_observations(bad)
    slash = df.copy()
    slash["dt"] = pd.to_datetime(slash["dt"]).dt.strftime("%d/%m/%Y")
    with pytest.raises(FrnError, match="ISO"):
        to_observations(slash)


def test_estimators_run_end_to_end_and_only_lose_on_flagged_days() -> None:
    obs, _ = to_observations(make_frn(seed=5))
    est = estimate_lost_sales(obs, "covariate_cond")
    assert (est.loc[~est["flagged"], "est_lost_units"] == 0).all()
    assert est["est_lost_units"].sum() > 0
    table = run_methods(obs)
    assert table["method"].iloc[0] == "naive_all" and len(table) == 5


def test_profile_reports_intraday_shape_against_uniform() -> None:
    p = profile(make_frn(seed=6))
    assert p["convention"]["oos_value"] == 1
    assert p["daily_vs_hourly_sum_max_abs_diff"] < 1e-9
    assert p["oos_hours_with_sales_share"] == 0.0
    assert p["discount_zero_share"] == 0.0 and len(p["discount_quantiles_0_1_10_50_90"]) == 5
    # synthetic hours 6..21 are uniform by construction, so the gap to uniform is small
    assert p["intraday_max_gap_vs_uniform"] < 0.1


def test_discount_is_converted_from_a_price_multiplier() -> None:
    df = make_frn(seed=7)
    df.loc[df.index[:5], "discount"] = 0.8  # 20% off
    df.loc[df.index[5], "discount"] = 1.3  # out of range: clipped and counted, not hidden
    df.loc[df.index[6], "discount"] = 0.0  # would mean 100% off: counted so it can be inspected
    obs, report = to_observations(df)
    assert report["discount_zero_rows"] == 1
    assert np.allclose(obs["discount_pct"].to_numpy()[:5], 0.2)
    assert obs["promo_flag"].to_numpy()[:5].all() and not obs["promo_flag"].to_numpy()[5]
    assert np.allclose(obs["net_revenue"].to_numpy()[:5], obs["units_sold"].to_numpy()[:5] * 0.8)
    assert report["discount_out_of_range_rows"] == 1
