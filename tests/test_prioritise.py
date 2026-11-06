"""RQ3 prioritisation evaluation: scoring maths, ranking contract with the API, verdict rule."""

import numpy as np
import pandas as pd
import pytest

from atlas.api import Dataset, DatasetStore, handle_request
from atlas.evaluation import prioritise as pr
from atlas.evaluation.calibrate import apply_overrides
from atlas.simulator import SimConfig, simulate


def small(seed: int = 3) -> SimConfig:
    return SimConfig.from_dict(
        {"seed": seed, "n_stores": 3, "n_skus": 30, "n_days": 112, "tier": 2}
    )


# ---------------------------------------------------------------- scoring maths
def test_capture_ratio_known_values() -> None:
    all_true = np.array([10.0, 5.0, 3.0, 1.0])
    assert pr.capture_ratio(np.array([5.0, 3.0]), all_true, 2) == pytest.approx(8.0 / 15.0)
    assert pr.capture_ratio(np.array([10.0, 5.0]), all_true, 2) == pytest.approx(1.0)


def test_capture_ratio_respects_budget_and_handles_no_loss() -> None:
    all_true = np.array([10.0, 5.0, 3.0])
    assert pr.capture_ratio(np.array([3.0, 10.0, 5.0]), all_true, 1) == pytest.approx(0.3)
    assert np.isnan(pr.capture_ratio(np.array([0.0]), np.zeros(4), 2))


def test_period_truth_window_is_inclusive_and_per_series() -> None:
    dates = pd.to_datetime(["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04"] * 2)
    truth = pd.DataFrame(
        {
            "store_id": ["s"] * 8,
            "sku_id": ["a"] * 4 + ["b"] * 4,
            "date": dates,
            "true_lost_revenue": [1.0, 2.0, 4.0, 8.0, 10.0, 20.0, 40.0, 80.0],
        }
    )
    out = pr.period_truth(truth, pd.Timestamp("2025-01-02"), pd.Timestamp("2025-01-03"))
    assert out.to_dict() == {("s", "a"): 6.0, ("s", "b"): 60.0}


def test_choice_metrics_known_values() -> None:
    all_true = np.array([10.0, 5.0, 0.0, 0.0])
    oracle_ids = ["a", "b", "c", "d"]
    cap, wasted, overlap = pr.choice_metrics(
        np.array([5.0, 0.0, 10.0]), ["b", "c", "a"], oracle_ids, all_true, 2
    )
    assert cap == pytest.approx(5.0 / 15.0)
    assert wasted == pytest.approx(0.5)  # one of the two chosen lost nothing
    assert overlap == pytest.approx(0.5)  # only "b" is in the oracle's top 2
    _, wasted3, _ = pr.choice_metrics(
        np.array([5.0, 0.0, 0.0]), ["b", "c", "d"], oracle_ids, all_true, 3
    )
    assert wasted3 == pytest.approx(2.0 / 3.0)  # not symmetric: two of three lost nothing


def test_periods_are_full_and_contiguous() -> None:
    dates = pd.Series(pd.date_range("2025-01-01", periods=115))
    ps = pr.periods(dates)
    assert len(ps) == 4
    assert ps[0][0] == pd.Timestamp("2025-01-01")
    assert ps[0][1] == pd.Timestamp("2025-01-28")
    assert ps[1][0] == pd.Timestamp("2025-01-29")


# ---------------------------------------------------------------- shrinkage
def test_shrunk_scores_keep_order_when_sds_are_equal() -> None:
    values = np.array([100.0, 90.0, 10.0, 20.0, 30.0])
    out = pr.shrunk_scores(values, np.full(5, 5.0))
    assert list(np.argsort(-out)) == list(np.argsort(-values))


def test_shrunk_scores_demote_a_large_but_uncertain_estimate() -> None:
    values = np.array([100.0, 90.0, 10.0, 20.0, 30.0])
    sds = np.array([60.0, 1.0, 1.0, 1.0, 1.0])
    out = pr.shrunk_scores(values, sds)
    assert out[1] > out[0]
    assert 50.0 < out[0] < 100.0  # pulled toward the mean of 50, not past it


def test_shrunk_scores_exact_value() -> None:
    # tau^2 = var(ddof=1) - mean(sd^2) = 1750 - 720.8; B_0 = tau^2 / (tau^2 + 60^2)
    values = np.array([100.0, 90.0, 10.0, 20.0, 30.0])
    sds = np.array([60.0, 1.0, 1.0, 1.0, 1.0])
    tau2 = 1750.0 - (3600.0 + 4.0) / 5.0
    expected = 50.0 + tau2 / (tau2 + 3600.0) * 50.0
    assert pr.shrunk_scores(values, sds)[0] == pytest.approx(expected, rel=1e-9)


def test_shrunk_scores_edge_cases() -> None:
    assert list(pr.shrunk_scores(np.array([4.0, 9.0]), np.array([1.0, 1.0]))) == [4.0, 9.0]
    flat = pr.shrunk_scores(np.array([1.0, 2.0, 3.0]), np.array([50.0, 50.0, 50.0]))
    assert np.allclose(flat, 2.0)  # noise swamps the spread: everything shrinks to the mean
    exact = pr.shrunk_scores(np.array([1.0, 2.0, 3.0]), np.zeros(3))
    assert np.allclose(exact, [1.0, 2.0, 3.0])  # no noise: nothing to shrink


def test_rank_candidates_ties_break_by_store_then_sku_and_reject_unknown() -> None:
    cand = pd.DataFrame(
        {
            "store_id": ["s2", "s1", "s1"],
            "sku_id": ["a", "b", "a"],
            "flagged_days": [3, 3, 3],
            "lost_units": [1.0, 1.0, 1.0],
            "point": [5.0, 5.0, 5.0],
            "conservative": [1.0, 1.0, 1.0],
            "sd": [1.0, 1.0, 1.0],
        }
    )
    order = pr.rank_candidates(cand, "point")
    assert list(zip(order["store_id"], order["sku_id"], strict=True)) == [
        ("s1", "a"),
        ("s1", "b"),
        ("s2", "a"),
    ]
    with pytest.raises(ValueError):
        pr.rank_candidates(cand, "bogus")


# ---------------------------------------------------------------- contract with the API
@pytest.mark.parametrize(
    "ranking, api_sort",
    [
        ("point", "lost_revenue"),
        ("conservative", "lost_revenue_lower"),
        ("flagged_days", "flagged_days"),
        ("lost_units", "lost_units"),
    ],
)
def test_local_rankings_match_the_api_order(ranking: str, api_sort: str) -> None:
    obs = simulate(small()).observations
    store = DatasetStore()
    store.add(Dataset(dataset_id="w", name="w", is_synthetic=True, tier=2, obs=obs))
    base = {"from": ["2025-01-01"], "to": ["2025-01-28"], "limit": ["500"]}
    _, body = handle_request(store, "GET", "/v1/datasets/w/opportunities", base)
    _, served = handle_request(
        store, "GET", "/v1/datasets/w/opportunities", {**base, "sort": [api_sort]}
    )
    local = pr.rank_candidates(pr.candidate_table(body["items"]), ranking)
    assert len(local) > 5
    assert list(zip(local["store_id"], local["sku_id"], strict=True)) == [
        (r["store_id"], r["sku_id"]) for r in served["items"]
    ]


# ---------------------------------------------------------------- one world
def test_score_world_oracle_is_perfect_and_nothing_beats_it() -> None:
    res = simulate(small())
    rows = pd.DataFrame(pr.score_world(res.observations, res.truth, 2, (5, 10)))
    oracle = rows[rows["ranking"] == "oracle"]
    assert np.allclose(oracle["capture"], 1.0)
    assert np.allclose(oracle["overlap_with_oracle"], 1.0)
    assert (rows["capture"] <= 1.0 + 1e-9).all()
    assert (rows["capture"] >= 0.0).all()
    assert set(rows["ranking"]) == {*pr.RANKINGS, "oracle"}
    point = rows[(rows["ranking"] == "point") & (rows["budget"] == 10)]["capture"].iloc[0]
    flagged = rows[(rows["ranking"] == "flagged_days") & (rows["budget"] == 10)]["capture"].iloc[0]
    assert point > flagged  # estimating beats counting stockout days in this world


def test_score_world_is_deterministic() -> None:
    res = simulate(small())
    a = pd.DataFrame(pr.score_world(res.observations, res.truth, 2, (5,)))
    b = pd.DataFrame(pr.score_world(res.observations, res.truth, 2, (5,)))
    pd.testing.assert_frame_equal(a, b)


def test_scenario_overrides_are_valid_config_keys() -> None:
    for overrides in pr.SCENARIOS.values():
        apply_overrides(small(), overrides)


# ---------------------------------------------------------------- statistics and verdict
def test_bootstrap_interval_constant_and_reproducible() -> None:
    lo, hi = pr.bootstrap_interval(np.full(10, 0.02))
    assert lo == pytest.approx(0.02)
    assert hi == pytest.approx(0.02)
    d = np.array([0.01, -0.02, 0.03, 0.0, 0.02, 0.01])
    assert pr.bootstrap_interval(d) == pr.bootstrap_interval(d)
    lo, hi = pr.bootstrap_interval(d)
    assert lo < d.mean() < hi
    spread = np.random.default_rng(1).normal(0.0, 0.02, size=60)
    lo95, hi95 = pr.bootstrap_interval(spread, level=0.95)
    normal_half = 1.96 * float(spread.std()) / np.sqrt(len(spread))
    assert (hi95 - lo95) / 2.0 == pytest.approx(normal_half, rel=0.07)
    narrow = pr.bootstrap_interval(spread, level=0.5)
    default = pr.bootstrap_interval(spread)
    wide = pr.bootstrap_interval(spread, level=0.999)
    assert wide[0] < default[0] < narrow[0] and wide[1] > default[1] > narrow[1]


def test_paired_difference_aligns_by_seed() -> None:
    results = pd.DataFrame(
        {
            "scenario": ["a"] * 4,
            "budget": [20] * 4,
            "seed": [2, 1, 1, 2],
            "ranking": ["shrunk", "shrunk", "point", "point"],
            "capture": [0.9, 0.8, 0.7, 0.5],
        }
    )
    d = pr.paired_difference(results, "a", "shrunk", 20)
    assert sorted(d) == pytest.approx([0.1, 0.4])


@pytest.mark.parametrize(
    "stats, expected",
    [
        ({"a": (0.02, 0.01, 0.03), "b": (0.02, 0.005, 0.04), "c": (0.03, 0.01, 0.05), "d": (0.0, -0.01, 0.01)}, "SUPPORTED"),
        ({"a": (0.02, 0.01, 0.03), "b": (0.02, 0.005, 0.04), "c": (0.0, -0.01, 0.01), "d": (0.0, -0.01, 0.01)}, "NOT SUPPORTED"),
        ({"a": (0.02, 0.01, 0.03), "b": (0.02, 0.005, 0.04), "c": (0.03, 0.01, 0.05), "d": (-0.02, -0.03, -0.01)}, "NOT SUPPORTED"),
        ({"a": (0.004, 0.001, 0.007), "b": (0.004, 0.001, 0.007), "c": (0.004, 0.001, 0.007), "d": (0.004, 0.001, 0.007)}, "NOT SUPPORTED"),
        ({"a": (0.03, -0.001, 0.05), "b": (0.03, -0.001, 0.05), "c": (0.03, -0.001, 0.05), "d": (0.03, -0.001, 0.05)}, "NOT SUPPORTED"),
        ({"a": (-0.02, -0.03, -0.01), "b": (-0.02, -0.03, -0.01), "c": (0.0, -0.01, 0.01), "d": (0.0, -0.01, 0.01)}, "HARMFUL"),
    ],
)
def test_verdict_rule(stats: dict, expected: str) -> None:
    assert pr.verdict(stats) == expected


def test_small_experiment_end_to_end() -> None:
    results = pr.run_experiment(small(), 2, scenarios=("matched", "slow_movers"), budgets=(5, 20))
    assert {"scenario", "seed", "ranking", "budget", "capture"} <= set(results.columns)
    assert set(results["scenario"]) == {"matched", "slow_movers"}
    verdicts = pr.evaluate_rq3(results)
    assert set(verdicts) == set(pr.AWARE)
    assert all(v["verdict"] in {"SUPPORTED", "NOT SUPPORTED", "HARMFUL"} for v in verdicts.values())
