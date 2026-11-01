"""Level-bias diagnosis (M5a): why does the demand baseline drift on stockout days?

Question: even when the baseline is fitted to TRUE complete demand (no censoring at all),
the window-based level runs a few percent high on flagged days. Hypothesis: stock runs out
*because* recent days sold a lot, so a window that includes the days just before a stockout
inherits that run-up, while days after the stockout carry no such selection.

Test: on true complete demand, compare level models that look at different sides of day t
(both sides, only before, only after, before/after with a gap) and measure how far the
implied expected demand is from the true latent rate on flagged vs unflagged days.

Reads sealed truth, so it lives in ``atlas.evaluation``. Sign convention: bias_pct > 0
means the baseline is above the true latent rate.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from atlas.estimators import detect_stockouts, to_panel
from atlas.estimators.baselines import window_rate
from atlas.estimators.covariates import fit_covariate_model
from atlas.estimators.regression import (
    fit_level_regression,
    fit_level_regression_crossfit,
    local_multiplier,
)
from atlas.simulator import SimConfig, simulate

HALF_WINDOW = 28
GAP = 7
REGRESSION_HARMONICS = (1, 2)
LOCAL_PRIOR_STRENGTHS = (10.0, 30.0)

# (name, lo_offset, hi_offset) in days relative to t; None = symmetric production window
LEVEL_MODELS: tuple[tuple[str, int, int] | tuple[str, None, None], ...] = (
    ("symmetric_28", None, None),
    ("pre_28", -HALF_WINDOW, -1),
    ("post_28", 1, HALF_WINDOW),
    ("pre_gap7_28", -(HALF_WINDOW + GAP), -(GAP + 1)),
    ("post_gap7_28", GAP + 1, HALF_WINDOW + GAP),
)


def offset_window_mean(values: np.ndarray, lo: int, hi: int) -> tuple[np.ndarray, np.ndarray]:
    """Mean of values[:, t+lo .. t+hi] (edge-truncated) and a mask of where >= 1 day exists."""
    n, t = values.shape
    cs = np.concatenate([np.zeros((n, 1)), np.cumsum(values, axis=1)], axis=1)
    idx = np.arange(t)
    start = np.clip(idx + lo, 0, t)
    stop = np.clip(idx + hi + 1, 0, t)
    count = (stop - start)[None, :]
    total = cs[:, stop] - cs[:, start]
    valid = np.broadcast_to(count > 0, values.shape)
    return total / np.maximum(count, 1), valid


def _groups(flagged: np.ndarray, frac: np.ndarray, cause: np.ndarray) -> dict[str, np.ndarray]:
    groups = {
        "flagged": flagged,
        "unflagged": ~flagged,
        "flag_allday_empty": flagged & (frac == 0),
        "flag_partial": flagged & (frac > 0),
    }
    for c in ("supply_failure", "promo_demand", "policy_undershoot", "none"):
        groups[f"flag_cause_{c}"] = flagged & (cause == c)
    return groups


def diagnose_world(cfg: SimConfig, half_window: int = HALF_WINDOW) -> pd.DataFrame:
    """Per-group level bias for one simulated world. One row per (level_model, group)."""
    res = simulate(cfg)
    panel = to_panel(res.observations, ["units_sold", "on_hand_end_of_day", "discount_pct"])
    n, t = panel.shape
    discount = panel.arrays["discount_pct"].astype(float)
    sold = panel.arrays["units_sold"].astype(float)
    flagged = detect_stockouts(panel.arrays["on_hand_end_of_day"])
    dow = panel.dates.dayofweek.to_numpy()

    tr = res.truth.sort_values(["store_id", "sku_id", "date"])
    rate = tr["true_latent_rate"].to_numpy().reshape(n, t)
    demand = tr["true_demand"].to_numpy().reshape(n, t).astype(float)
    frac = tr["true_in_stock_fraction"].to_numpy().reshape(n, t)
    cause = tr["stockout_cause"].astype(str).to_numpy().reshape(n, t)
    groups = _groups(flagged, frac, cause)

    none_flagged = np.zeros_like(flagged)
    fit = fit_covariate_model(demand, none_flagged, discount, dow, half_window)
    adj = fit.weekday_factor[dow][None, :] * (1.0 + fit.promo_lift * discount)
    y = demand / adj  # demand with weekday/promo removed

    mus: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for name, lo, hi in LEVEL_MODELS:
        if lo is None or hi is None:
            level = window_rate(y, np.ones_like(flagged), half_window)
            valid = np.ones_like(flagged)
        else:
            level, valid = offset_window_mean(y, lo, hi)
        mus[f"oracle_data:{name}"] = (level * adj, valid)
    doy = panel.dates.dayofyear.to_numpy()
    all_days = np.ones_like(flagged)
    for n_harm in REGRESSION_HARMONICS:
        reg = fit_level_regression(demand, adj, all_days, doy, n_harmonics=n_harm)
        mus[f"oracle_data:regression_h{n_harm}"] = (reg.mu(adj), all_days)
    cv_level = fit_level_regression_crossfit(demand, adj, all_days, doy, n_harmonics=1)
    mus["oracle_data:regression_h1_crossfit"] = (cv_level * adj, all_days)
    for k in LOCAL_PRIOR_STRENGTHS:
        mult = local_multiplier(demand, cv_level * adj, all_days, prior_strength=k)
        mus[f"oracle_data:crossfit_x_local_k{k:g}"] = (cv_level * adj * mult, all_days)
    prod = fit_covariate_model(sold, flagged, discount, dow, half_window).mu
    mus["observed_data:covariate_cond"] = (prod, np.ones_like(flagged))

    rows = []
    for model, (mu, valid) in mus.items():
        for g, mask in groups.items():
            m = mask & valid
            rows.append(
                {
                    "level_model": model,
                    "group": g,
                    "n_days": int(m.sum()),
                    "mu_sum": float(mu[m].sum()),
                    "rate_sum": float(rate[m].sum()),
                    "sq_err_sum": float(((mu[m] - rate[m]) ** 2).sum()),
                    "rate_sq_sum": float((rate[m] ** 2).sum()),
                }
            )
    return pd.DataFrame(rows)


def run_diagnosis(base: SimConfig, seeds: list[int]) -> pd.DataFrame:
    frames = []
    for seed in seeds:
        cfg = SimConfig.from_dict({**base.to_dict(), "seed": seed})
        frames.append(diagnose_world(cfg).assign(seed=seed))
    return pd.concat(frames, ignore_index=True)


def summarize_diagnosis(per_world: pd.DataFrame) -> pd.DataFrame:
    """Pooled bias over worlds (sum mu / sum rate - 1) and spread of per-world bias."""
    pooled = per_world.groupby(["level_model", "group"], sort=False).agg(
        n_days=("n_days", "sum"),
        mu_sum=("mu_sum", "sum"),
        rate_sum=("rate_sum", "sum"),
        sq_err_sum=("sq_err_sum", "sum"),
        rate_sq_sum=("rate_sq_sum", "sum"),
    )
    pooled["bias_pct"] = 100 * (pooled["mu_sum"] / pooled["rate_sum"] - 1)
    pooled["rel_rmse_pct"] = 100 * np.sqrt(pooled["sq_err_sum"] / pooled["rate_sq_sum"])
    w = per_world.assign(world_bias=100 * (per_world["mu_sum"] / per_world["rate_sum"] - 1))
    spread = w.groupby(["level_model", "group"], sort=False)["world_bias"].std(ddof=1)
    pooled["bias_sd_across_worlds"] = spread
    return pooled[["n_days", "bias_pct", "rel_rmse_pct", "bias_sd_across_worlds"]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Level-bias diagnosis on flagged days (M5a).")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--seed-start", type=int, default=0)
    parser.add_argument("--level-drift", type=float, default=None,
                        help="override demand.level_drift_sigma (stress scenario)")
    parser.add_argument("--out", type=Path, default=Path("results/level_bias.csv"))
    args = parser.parse_args(argv)

    base = SimConfig.from_yaml(args.config)
    if args.level_drift is not None:
        raw = base.to_dict()
        raw["demand"]["level_drift_sigma"] = args.level_drift
        base = SimConfig.from_dict(raw)
    seeds = list(range(args.seed_start, args.seed_start + args.seeds))
    per_world = run_diagnosis(base, seeds)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    per_world.to_csv(args.out, index=False)
    summary = summarize_diagnosis(per_world)

    headline = summary["bias_pct"].unstack("group")[["flagged", "unflagged"]]
    detail = summary["bias_pct"].unstack("group").drop(columns=["flagged", "unflagged"])
    with pd.option_context("display.width", 200, "display.max_columns", 30,
                           "display.float_format", "{:.2f}".format):
        print(f"\n{len(seeds)} worlds; level bias % vs TRUE latent rate")
        print("(positive = baseline above the true latent rate)")
        print("\nHeadline (flagged vs unflagged days):")
        print(headline.to_string())
        print("\nBy kind of flagged day:")
        print(detail.to_string())
        print("\nTracking error: relative RMSE % of the level vs true rate (flagged | unflagged):")
        print(summary["rel_rmse_pct"].unstack("group")[["flagged", "unflagged"]].to_string())
        print("\nSD of per-world bias on flagged days:")
        print(summary["bias_sd_across_worlds"].unstack("group")[["flagged"]].to_string())
    print(f"\nper-world results written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
