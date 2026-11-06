"""RQ3 decision-level test: does uncertainty-aware prioritisation beat naive ranking?

    python -m atlas.evaluation.prioritise --config configs/baseline.yaml --worlds 20 \
        --out results/prioritise.csv

SIMULATION ONLY. Initial implementation. Only atlas.evaluation may read truth.

Setting. A manager can review the top N store-SKUs in each 28-day review period. Each ranking
is taken from the shipped API (GET /opportunities with from/to), so what is scored is what the
product serves. Truth then says how much revenue was actually lost in each store-SKU.

Rankings compared (candidates = store-SKUs with at least one flagged day in the period):
    flagged_days  count of stockout days (needs no model; what a manager can do unaided)
    lost_units    estimated lost units (ignores price)
    point         estimated lost revenue (API default sort)                    <- reference
    conservative  lower end of the 90% interval (API sort=lost_revenue_lower)  <- aware
    shrunk        empirical-Bayes posterior mean, see ``shrunk_scores``         <- aware
    oracle        true lost revenue (upper bound; uses truth, not a real ranking)

PRE-REGISTERED BEFORE ANY RUN (fixed in docs/DECISIONS.md D28; do not edit after seeing results)
    Unit of analysis: a simulated world. Per world, capture is averaged over its review periods.
    capture = true lost revenue in the chosen N / true lost revenue in the best possible N.
    Primary budget N = 20 (about 8% of the 250 store-SKUs in the baseline world).
    Scenarios: matched, slow_movers, level_drift, dispersion_low (20 worlds each).
    Paired difference d = capture(aware) - capture(point), per world; bootstrap CI over worlds,
    level 97.5% (Bonferroni for the two aware rankings).
    Per aware ranking:
        SUPPORTED   in at least 3 of 4 scenarios mean d >= +0.01 with CI lower bound > 0,
                    and in no scenario is the CI upper bound < 0
        HARMFUL     CI upper bound < 0 in at least 2 scenarios
        NOT SUPPORTED  otherwise
    RQ3 is SUPPORTED only if at least one aware ranking is SUPPORTED; HARMFUL rankings are
    reported as such. Other budgets (5, 10, 40) and the comparison against the naive rankings
    are reported but do not gate the verdict.
    Written expectation: conservative is no better than point (a lower bound penalises exactly
    the series whose estimates are large and uncertain); shrunk may gain a little by correcting
    the winner's curse. A "not supported" result is plausible and will be reported as such.
"""

from __future__ import annotations

import argparse
import dataclasses
from pathlib import Path

import numpy as np
import pandas as pd

from atlas.api import Dataset, DatasetStore, handle_request
from atlas.evaluation.calibrate import apply_overrides
from atlas.simulator import SimConfig, simulate

KEYS = ["store_id", "sku_id"]
PERIOD_DAYS = 28
BUDGETS: tuple[int, ...] = (5, 10, 20, 40)
PRIMARY_BUDGET = 20
SCENARIOS: dict[str, dict[str, float]] = {
    "matched": {},
    "slow_movers": {"demand.base_rate_median": 0.3},
    "level_drift": {"demand.level_drift_sigma": 0.15},
    "dispersion_low": {"demand.overdispersion_shape": 2.0},
}
AWARE = ("conservative", "shrunk")
NAIVE = ("flagged_days", "lost_units")
RANKINGS = (*NAIVE, "point", *AWARE)
CI_LEVEL = 0.975
MATERIAL_GAIN = 0.01
MIN_SCENARIOS = 3
BOOTSTRAP_DRAWS = 2000


# ---------------------------------------------------------------- rankings (observation side)
def shrunk_scores(values: np.ndarray, sds: np.ndarray) -> np.ndarray:
    """Empirical-Bayes posterior means: pull noisy estimates toward the candidate average.

    Normal-normal model on the revenue scale: estimate_i ~ N(theta_i, sd_i^2) and theta_i ~
    N(m, tau^2), with m the mean of the estimates and tau^2 = var(estimates) - mean(sd^2)
    (method of moments, floored at 0). Score = m + B_i (estimate_i - m), B_i = tau^2/(tau^2 + sd_i^2).
    With fewer than 3 candidates there is nothing to estimate the prior from: scores = values.
    """
    values = np.asarray(values, dtype=float)
    sds = np.asarray(sds, dtype=float)
    if len(values) < 3:
        return values.copy()
    m = float(values.mean())
    tau2 = max(float(values.var(ddof=1)) - float(np.mean(sds**2)), 0.0)
    denom = tau2 + sds**2
    weight = np.divide(tau2, denom, out=np.ones_like(denom), where=denom > 0)
    return m + weight * (values - m)


def candidate_table(items: list[dict]) -> pd.DataFrame:
    """API opportunity items -> one row per candidate with the fields the rankings need."""
    return pd.DataFrame(
        {
            "store_id": [r["store_id"] for r in items],
            "sku_id": [r["sku_id"] for r in items],
            "flagged_days": [r["flagged_days"] for r in items],
            "lost_units": [r["lost_units"]["value"] for r in items],
            "point": [r["lost_revenue"]["value"] for r in items],
            "conservative": [r["lost_revenue"]["lower"] for r in items],
            "sd": [r["lost_revenue"]["sd"] for r in items],
        }
    )


def rank_candidates(cand: pd.DataFrame, ranking: str) -> pd.DataFrame:
    """Order candidates best-first; ties broken by (store, sku) exactly as the API does."""
    if ranking == "shrunk":
        score = shrunk_scores(cand["point"].to_numpy(), cand["sd"].to_numpy())
    elif ranking in ("flagged_days", "lost_units", "point", "conservative"):
        score = cand[ranking].to_numpy(dtype=float)
    else:
        raise ValueError(f"unknown ranking {ranking!r}")
    order = cand.assign(_score=score).sort_values(
        ["_score", "store_id", "sku_id"], ascending=[False, True, True], kind="stable"
    )
    return order.drop(columns="_score").reset_index(drop=True)


# ---------------------------------------------------------------- scoring (truth side)
def capture_ratio(chosen_true: np.ndarray, all_true: np.ndarray, budget: int) -> float:
    """True revenue in the chosen N over true revenue in the best possible N (1 = oracle)."""
    best = float(np.sort(np.asarray(all_true, dtype=float))[::-1][:budget].sum())
    if best <= 0:
        return float("nan")
    return float(np.asarray(chosen_true, dtype=float)[:budget].sum()) / best


def periods(dates: pd.Series, days: int = PERIOD_DAYS) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Consecutive full review periods; a trailing partial period is dropped."""
    start, end = dates.min(), dates.max()
    n = (end - start).days + 1
    return [
        (start + pd.Timedelta(days=i * days), start + pd.Timedelta(days=i * days + days - 1))
        for i in range(n // days)
    ]


def period_truth(truth: pd.DataFrame, lo: pd.Timestamp, hi: pd.Timestamp) -> pd.Series:
    """True lost revenue per store-SKU over the inclusive date range [lo, hi]."""
    dates = pd.to_datetime(truth["date"])
    window = truth[(dates >= lo) & (dates <= hi)]
    return window.groupby(KEYS)["true_lost_revenue"].sum()


def choice_metrics(
    chosen_true: np.ndarray, chosen_ids: list, oracle_ids: list, all_true: np.ndarray, budget: int
) -> tuple[float, float, float]:
    """(capture, wasted share, overlap with the oracle's top N) for one review period."""
    top = np.asarray(chosen_true, dtype=float)[:budget]
    wasted = float((top <= 0).mean()) if len(top) else float("nan")
    overlap = len(set(chosen_ids[:budget]) & set(oracle_ids[:budget])) / budget
    return capture_ratio(chosen_true, all_true, budget), wasted, overlap


def score_world(obs: pd.DataFrame, truth: pd.DataFrame, tier: int, budgets: tuple[int, ...]) -> list[dict]:
    """One simulated world -> one row per (ranking, budget), averaged over review periods."""
    store = DatasetStore()
    store.add(Dataset(dataset_id="w", name="world", is_synthetic=True, tier=tier, obs=obs))
    rows: dict[tuple[str, int], list[tuple[float, float, float]]] = {}
    n_candidates: list[int] = []
    for lo, hi in periods(pd.to_datetime(obs["date"])):
        status, body = handle_request(
            store,
            "GET",
            "/v1/datasets/w/opportunities",
            {"from": [lo.date().isoformat()], "to": [hi.date().isoformat()], "limit": ["500"]},
        )
        if status != 200:
            raise RuntimeError(f"API call failed: {body}")
        if not body["items"]:
            continue
        cand = candidate_table(body["items"])
        n_candidates.append(len(cand))
        true_rev = period_truth(truth, lo, hi)
        all_true = true_rev.to_numpy()
        lookup = true_rev.to_dict()
        oracle_ids = list(true_rev.sort_values(ascending=False, kind="stable").index)
        for ranking in (*RANKINGS, "oracle"):
            if ranking == "oracle":
                chosen_ids = oracle_ids
            else:
                order = rank_candidates(cand, ranking)
                chosen_ids = list(zip(order["store_id"], order["sku_id"], strict=True))
            chosen = np.array([lookup.get(i, 0.0) for i in chosen_ids])
            for n in budgets:
                rows.setdefault((ranking, n), []).append(
                    choice_metrics(chosen, chosen_ids, oracle_ids, all_true, n)
                )
    out = []
    for (ranking, n), vals in rows.items():
        arr = np.array(vals, dtype=float)
        out.append(
            {
                "ranking": ranking,
                "budget": n,
                "capture": float(np.nanmean(arr[:, 0])),
                "wasted_share": float(np.nanmean(arr[:, 1])),
                "overlap_with_oracle": float(np.nanmean(arr[:, 2])),
                "periods": len(vals),
                "mean_candidates": float(np.mean(n_candidates)),
            }
        )
    return out


def run_experiment(
    cfg: SimConfig,
    worlds: int,
    seed_start: int = 0,
    scenarios: tuple[str, ...] = tuple(SCENARIOS),
    budgets: tuple[int, ...] = BUDGETS,
) -> pd.DataFrame:
    rows = []
    for name in scenarios:
        base = apply_overrides(cfg, SCENARIOS[name])
        for seed in range(seed_start, seed_start + worlds):
            world_cfg = dataclasses.replace(base, seed=seed)
            res = simulate(world_cfg)
            for r in score_world(res.observations, res.truth, world_cfg.tier, budgets):
                rows.append({"scenario": name, "seed": seed, **r})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- statistics and verdict
def paired_difference(
    results: pd.DataFrame, scenario: str, ranking: str, budget: int, reference: str = "point"
) -> np.ndarray:
    """Per-world capture(ranking) - capture(reference), aligned by seed."""
    sel = results[(results["scenario"] == scenario) & (results["budget"] == budget)]
    a = sel[sel["ranking"] == ranking].set_index("seed")["capture"]
    b = sel[sel["ranking"] == reference].set_index("seed")["capture"]
    return (a - b.reindex(a.index)).dropna().to_numpy()


def bootstrap_interval(
    diffs: np.ndarray, level: float = CI_LEVEL, draws: int = BOOTSTRAP_DRAWS, seed: int = 0
) -> tuple[float, float]:
    """Percentile bootstrap interval for the mean of per-world differences."""
    diffs = np.asarray(diffs, dtype=float)
    rng = np.random.default_rng(seed)
    means = rng.choice(diffs, size=(draws, len(diffs)), replace=True).mean(axis=1)
    tail = (1.0 - level) / 2.0
    return float(np.quantile(means, tail)), float(np.quantile(means, 1.0 - tail))


def verdict(per_scenario: dict[str, tuple[float, float, float]]) -> str:
    """Pre-registered rule. Input: scenario -> (mean difference, CI lower, CI upper)."""
    gains = sum(1 for m, lo, _ in per_scenario.values() if m >= MATERIAL_GAIN and lo > 0)
    losses = sum(1 for _, _, hi in per_scenario.values() if hi < 0)
    if losses >= 2:
        return "HARMFUL"
    if gains >= MIN_SCENARIOS and losses == 0:
        return "SUPPORTED"
    return "NOT SUPPORTED"


def evaluate_rq3(results: pd.DataFrame, budget: int = PRIMARY_BUDGET) -> dict[str, dict]:
    out = {}
    for ranking in AWARE:
        per = {}
        for scenario in results["scenario"].unique():
            d = paired_difference(results, scenario, ranking, budget)
            lo, hi = bootstrap_interval(d)
            per[scenario] = (float(d.mean()), lo, hi)
        out[ranking] = {"per_scenario": per, "verdict": verdict(per)}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RQ3: uncertainty-aware vs naive prioritisation.")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--worlds", type=int, default=20)
    parser.add_argument("--seed-start", type=int, default=0)
    parser.add_argument("--scenarios", type=str, default=",".join(SCENARIOS))
    parser.add_argument("--budgets", type=str, default=",".join(map(str, BUDGETS)))
    parser.add_argument("--out", type=Path, default=Path("results/prioritise.csv"))
    args = parser.parse_args(argv)

    cfg = SimConfig.from_yaml(args.config)
    budgets = tuple(int(x) for x in args.budgets.split(","))
    scenarios = tuple(args.scenarios.split(","))
    results = run_experiment(cfg, args.worlds, args.seed_start, scenarios, budgets)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.out, index=False)

    with pd.option_context("display.width", 200, "display.float_format", "{:.3f}".format):
        for name in scenarios:
            sel = results[results["scenario"] == name]
            table = sel.groupby(["ranking", "budget"], sort=False)[
                ["capture", "wasted_share", "overlap_with_oracle"]
            ].mean()
            cands = sel["mean_candidates"].mean()
            print(f"\n{name}: {args.worlds} worlds, mean candidates per period {cands:.0f}")
            print(table.unstack("budget")["capture"].reindex([*RANKINGS, "oracle"]))
    if PRIMARY_BUDGET in budgets:
        print(f"\nPre-registered test at N={PRIMARY_BUDGET} (paired vs point, CI level {CI_LEVEL}):")
        for ranking, info in evaluate_rq3(results).items():
            print(f"  {ranking}: {info['verdict']}")
            for sc, (m, lo, hi) in info["per_scenario"].items():
                print(f"    {sc:15s} d={m:+.4f}  CI [{lo:+.4f}, {hi:+.4f}]")
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
