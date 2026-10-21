import numpy as np
import pandas as pd
import pytest

from atlas.evaluation import ORACLE, evaluate, run_experiment, run_one, summarize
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
    assert set(out["estimator"]) == {"naive_all", "drop_censored", ORACLE}
    assert (out["seed"] == 1).all()


def test_naive_underestimates_more_than_drop_censored_in_this_simulator():
    """Regression check on simulator behaviour (not a general law): ignoring censoring
    biases the loss estimate downward, and excluding censored days reduces that bias."""
    cfg = SimConfig(seed=0, n_stores=5, n_skus=50, n_days=365)
    res = run_experiment(cfg, seeds=[0, 1, 2])
    s = summarize(res)
    naive = s.loc["naive_all", "units_bias_pct_mean"]
    drop = s.loc["drop_censored", "units_bias_pct_mean"]
    assert naive < 0 and drop < 0
    assert abs(drop) < abs(naive)
