"""Peer baseline and combined-z alerts (experimental, D24/D26)."""

import numpy as np
import pandas as pd
import pytest

from atlas.estimators.panel import to_panel
from atlas.evaluation.leakage import true_components, with_demand
from atlas.evaluation.leakage_scope import score_scope
from atlas.leakage import build_gap, flag_alerts, robust_sd, unit_scores
from atlas.leakage.peer import peer_expected_units
from atlas.simulator import SimConfig, simulate


def store_dip_world(seed: int, mult: float = 0.3):
    cfg = SimConfig.from_dict({"seed": seed, "n_stores": 12, "n_skus": 20, "n_days": 150})
    return simulate(
        with_demand(cfg, shock_prob=0.35, shock_length_days=14, shock_multiplier=mult, shock_scope="store")
    )


def test_unknown_baseline_is_rejected() -> None:
    res = simulate(SimConfig.from_dict({"seed": 1, "n_stores": 3, "n_skus": 6, "n_days": 60}))
    with pytest.raises(ValueError, match="baseline"):
        build_gap(res.observations, baseline="magic")


def test_peer_baseline_is_less_contaminated_by_a_store_dip_than_the_local_window() -> None:
    res = store_dip_world(1)
    ratio = {}
    for baseline in ("local", "peer"):
        g = true_components(build_gap(res.observations, baseline=baseline), res.truth)
        on = g["true_shock_active"]
        shocked = g.loc[on, "expected_units"].sum() / g.loc[on, "true_normal_rate"].sum()
        normal = g.loc[~on, "expected_units"].sum() / g.loc[~on, "true_normal_rate"].sum()
        ratio[baseline] = shocked / normal  # 1.0 means the dip did not leak into the baseline
    assert ratio["peer"] > 0.9
    assert ratio["peer"] > ratio["local"] + 0.05


def _panel_inputs(seed: int = 3):
    res = store_dip_world(seed, mult=1.0)
    panel = to_panel(res.observations, ["units_sold", "on_hand_end_of_day", "discount_pct"])
    return (
        panel.arrays["units_sold"].astype(float),
        panel.arrays["on_hand_end_of_day"] == 0,
        panel.arrays["discount_pct"].astype(float),
        panel.keys["sku_id"].to_numpy(),
    )


def test_a_series_does_not_inform_its_own_peer_calendar() -> None:
    sold, flagged, disc, sku = _panel_inputs()
    disc = disc.copy()
    disc[0, 10] = 0.3  # a promo on the day we perturb, so day 10 and day 11 differ in promo
    before = peer_expected_units(sold, flagged, disc, sku)
    sibling = next(j for j in range(1, len(sku)) if sku[j] == sku[0])
    spiked = sold.copy()
    spiked[0, 10] += 50  # series 0 has a huge day
    after = peer_expected_units(spiked, flagged, disc, sku)

    def day_shape_change(i: int) -> float:  # how much day 10 moves relative to day 11
        return (after[i, 10] / after[i, 11]) / (before[i, 10] / before[i, 11])

    assert abs(day_shape_change(0) - 1) < 0.01  # its own calendar is blind to its own data
    assert day_shape_change(sibling) > 1.2  # but its peers' calendar sees the spike


def test_peer_expectation_reproduces_uncensored_sales_on_average() -> None:
    """Calibration: leaving a series out of its own calendar must not shift its level."""
    sold, flagged, disc, sku = _panel_inputs()
    expected = peer_expected_units(sold, flagged, disc, sku)
    uncensored = ~flagged
    ratio = float((expected * uncensored).sum() / (sold * uncensored).sum())
    assert abs(ratio - 1) < 0.02


def test_stockout_days_carry_no_weight_in_the_peer_fit() -> None:
    sold, flagged, disc, sku = _panel_inputs()
    before = peer_expected_units(sold, flagged, disc, sku)
    i, t = np.argwhere(flagged)[0]
    changed = sold.copy()
    changed[i, t] += 1000  # a censored (stockout) day's sales are not demand
    assert np.allclose(before, peer_expected_units(changed, flagged, disc, sku))


@pytest.mark.parametrize("seed", [1, 2])
def test_a_large_store_dip_is_alerted_with_the_peer_baseline(seed: int) -> None:
    res = store_dip_world(seed)
    out = score_scope(res.observations, res.truth, "store", half_window=28, baseline="peer")
    assert out["z_periods_positive"] > 0
    assert out["tpr_z"] >= 0.75
    assert out["fpr_z"] <= 0.1


def synthetic_gap(extra_for_store0_period2: float = 0.0) -> pd.DataFrame:
    """6 stores x 6 SKUs x 56 days with unit-variance noise, so every period z is about N(0, 1)."""
    rng = np.random.default_rng(0)
    rows = []
    dates = pd.date_range("2025-01-01", periods=56)
    for store in range(6):
        for sku in range(6):
            noise = rng.standard_normal(56)
            extra = np.zeros(56)
            if store == 0:
                extra[28:] = extra_for_store0_period2
            for day, (n, e) in zip(dates, zip(noise, extra, strict=True), strict=True):
                rows.append((f"S{store}", f"K{sku}", day, n + e))
    df = pd.DataFrame(rows, columns=["store_id", "sku_id", "date", "unexplained_revenue"])
    return df.assign(
        flagged=False,
        expected_units=1.0,
        actual_units=1.0,
        expected_revenue=1.0,
        actual_revenue=1.0,
        gap_revenue=df["unexplained_revenue"],
        stockout_revenue=0.0,
        noise_var_revenue=1.0,
    )


def test_combined_z_alerts_only_the_shifted_store_period() -> None:
    gap = synthetic_gap(extra_for_store0_period2=0.5)
    scores = flag_alerts(unit_scores(gap, unit="store_id", freq="28D", min_series=5, min_units=5))
    hit = scores[scores["alert"]]
    assert list(zip(hit["store_id"], hit["date"].dt.strftime("%Y-%m-%d"), strict=True)) == [("S0", "2025-01-29")]
    assert scores.loc[scores["store_id"] == "S0", "z_relative"].max() > 4


def test_scores_are_centred_on_the_peers_in_each_period() -> None:
    gap = synthetic_gap()
    gap["unexplained_revenue"] -= 0.4  # a bias every store shares, like the baseline's
    scores = unit_scores(gap, unit="store_id", freq="28D")
    assert (scores["z_combined"] < -3).all()  # the shared bias is large ...
    assert np.allclose(scores.groupby("date")["z_relative"].median(), 0.0)  # ... and cancels
    assert not flag_alerts(scores)["alert"].any()


def test_quiet_data_raises_no_alert() -> None:
    scores = flag_alerts(unit_scores(synthetic_gap(), unit="store_id", freq="28D"))
    assert not scores["alert"].any()


def test_units_and_periods_that_cannot_be_judged_get_nan_not_a_score() -> None:
    gap = synthetic_gap()
    few_units = unit_scores(gap, unit="store_id", freq="28D", min_units=7)  # only 6 stores
    assert few_units["z_relative"].isna().all() and few_units["z_combined"].notna().all()
    few_series = unit_scores(gap, unit="store_id", freq="28D", min_series=7)  # only 6 SKUs
    assert few_series["z_combined"].isna().all()
    assert not flag_alerts(few_series)["alert"].any()


def test_robust_sd_ignores_outliers_and_nan() -> None:
    values = pd.Series([0.0, 1.0, -1.0, 0.5, -0.5, 100.0, np.nan])
    assert 0.5 < robust_sd(values) < 2.0
    assert np.isnan(robust_sd(pd.Series([np.nan])))
