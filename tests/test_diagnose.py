import numpy as np

from atlas.evaluation.diagnose import (
    diagnose_world,
    offset_window_mean,
    run_diagnosis,
    summarize_diagnosis,
)
from atlas.simulator import SimConfig


def test_offset_window_mean_matches_brute_force() -> None:
    rng = np.random.default_rng(0)
    values = rng.random((3, 20))
    for lo, hi in [(-5, -1), (1, 5), (-12, -6), (-3, 3)]:
        mean, valid = offset_window_mean(values, lo, hi)
        for t in range(values.shape[1]):
            a, b = max(t + lo, 0), min(t + hi + 1, values.shape[1])
            if b <= a:
                assert not valid[:, t].any()
            else:
                assert valid[:, t].all()
                np.testing.assert_allclose(mean[:, t], values[:, a:b].mean(axis=1))


def test_offset_window_edges_are_marked_invalid() -> None:
    values = np.ones((2, 10))
    _, valid = offset_window_mean(values, -5, -1)
    assert not valid[:, 0].any()  # nothing before day 0
    _, valid = offset_window_mean(values, 1, 5)
    assert not valid[:, -1].any()  # nothing after the last day


def _small_config(seed: int = 0) -> SimConfig:
    return SimConfig(seed=seed, n_stores=3, n_skus=30, n_days=365)


def test_diagnose_world_shape_and_groups() -> None:
    out = diagnose_world(_small_config())
    assert {"level_model", "group", "n_days", "mu_sum", "rate_sum"} <= set(out.columns)
    assert {"flagged", "unflagged", "flag_allday_empty", "flag_partial"} <= set(out["group"])
    assert "observed_data:covariate_cond" in set(out["level_model"])
    # flagged and unflagged days partition the panel for the symmetric window
    sym = out[out["level_model"] == "oracle_data:symmetric_28"].set_index("group")
    assert sym.loc["flagged", "n_days"] + sym.loc["unflagged", "n_days"] == 3 * 30 * 365


def test_pre_stockout_run_up_biases_the_lookback_window() -> None:
    """Finding of M5a: windows that include the days before a stockout run high there."""
    per_world = run_diagnosis(_small_config(), seeds=[0, 1, 2])
    bias = summarize_diagnosis(per_world)["bias_pct"].unstack("group")["flagged"]
    assert bias["oracle_data:pre_28"] > bias["oracle_data:post_28"] + 3.0
    assert bias["oracle_data:pre_28"] > 2.0
    assert abs(bias["oracle_data:post_28"]) < 4.0
