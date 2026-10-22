import numpy as np
import pandas as pd
import pytest

from atlas.estimators import METHODS
from atlas.evaluation import ORACLE, ORACLE_COND, evaluate, run_experiment, run_one, summarize
from atlas.simulator import SimConfig

KEYS = ["store_id", "sku_id", "date"]


def _truth_and_perfect_estimate():
    keys = pd.DataFrame(
        {
            "store_id": ["A"] * 4 + ["B"] * 4,
            "sku_id": ["x"] * 8,
            "date": list(pd.date_range("2025-01-01", periods=4)) * 2,
        }
    )
    truth = keys.copy()
    truth["true_lost_units"] = [0, 2, 0, 3, 1, 0, 0, 0]
    truth["true_lost_revenue"] = truth["true_lost_units"] * 10.0
    est = keys.copy()
    est["est_lost_units"] = truth["true_lost_units"].astype(float)
    est["est_lost_revenue"] = truth["true_lost_revenue"]
    est["flagged"] = truth["true_lost_units"] > 0
    return est, truth


def test_perfect_estimate_scores_perfectly():
    est, truth = _truth_and_perfect_estimate()
    m = evaluate(est, truth)
    assert m["units_bias_pct"] == 0 and m["revenue_bias_pct"] == 0
    assert m["row_wape"] == 0 and m["sku_wape"] == 0
    assert m["precision"] == 1 and m["recall"] == 1
    assert np.isclose(m["sku_rank_corr"], 1.0)


def test_underestimate_gives_negative_bias():
    est, truth = _truth_and_perfect_estimate()
    est["est_lost_units"] *= 0.5
    est["est_lost_revenue"] *= 0.5
    m = evaluate(est, truth)
    assert np.isclose(m["units_bias_pct"], -50.0)
    assert np.isclose(m["revenue_bias_pct"], -50.0)


def test_detection_precision_and_recall():
    est, truth = _truth_and_perfect_estimate()
    est["flagged"] = [True, True, True, False, True, False, False, False]
    # actual losses at rows 1, 3, 4 -> flagged hits: rows 1, 4 (tp=2); flagged total 4
    m = evaluate(est, truth)
    assert np.isclose(m["precision"], 2 / 4)
    assert np.isclose(m["recall"], 2 / 3)


def test_mismatched_coverage_is_rejected():
    est, truth = _truth_and_perfect_estimate()
    with pytest.raises(ValueError):
        evaluate(est.iloc[:-1], truth)


def test_run_one_reports_all_estimators():
    cfg = SimConfig(seed=1, n_stores=3, n_skus=25, n_days=150)
    out = run_one(cfg)
    assert set(out["estimator"]) == set(METHODS) | {ORACLE, ORACLE_COND}
    assert (out["seed"] == 1).all()


def test_bias_shrinks_along_the_ablation_ladder_in_this_simulator():
    """Regression check on simulator behaviour (not a general law): each added idea should
    reduce the (negative) bias in total lost units, and the conditional oracle, which has the
    right model class, should be close to unbiased."""
    cfg = SimConfig(seed=0, n_stores=5, n_skus=50, n_days=365)
    ladder = ("naive_all", "drop_censored", "censored_cond", "covariate_cond")
    s = summarize(run_experiment(cfg, seeds=[0, 1, 2], methods=ladder))
    b = s["units_bias_pct_mean"]
    assert b["naive_all"] < b["drop_censored"] < b["censored_cond"] < b["covariate_cond"] < 0
    assert abs(b[ORACLE_COND]) < 3.0
    assert b[ORACLE] < -5.0  # unconditional expectation stays biased: the selection effect


def test_sell_out_timing_does_not_hurt_row_level_accuracy():
    cfg = SimConfig(seed=0, n_stores=5, n_skus=50, n_days=365)
    s = summarize(run_experiment(cfg, seeds=[0, 1, 2], methods=("covariate_cond", "fraction_aware")))
    assert s.loc["fraction_aware", "row_wape_mean"] <= s.loc["covariate_cond", "row_wape_mean"] + 0.01


def test_em_changes_the_sign_of_the_bias_in_this_simulator():
    """Documents a finding (not a desired property): the EM variants overshoot instead of
    converging to zero bias, so they are not a clear improvement over covariate_cond."""
    cfg = SimConfig(seed=0, n_stores=5, n_skus=50, n_days=365)
    both = ("covariate_cond", "covariate_em")
    b = summarize(run_experiment(cfg, seeds=[0, 1, 2], methods=both))["units_bias_pct_mean"]
    assert b["covariate_cond"] < 0 < b["covariate_em"]
