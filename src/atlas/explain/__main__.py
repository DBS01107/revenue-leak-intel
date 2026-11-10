"""CLI: python -m atlas.explain --config configs/baseline.yaml [--ask "what does not assessed mean"]"""

from __future__ import annotations

import argparse
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from atlas.api import DatasetStore, handle_request
from atlas.api.demo import demo_dataset
from atlas.explain.facts import ExplainError, Getter
from atlas.explain.llm import completer_from_env, explain
from atlas.explain.narrate import Explanation, render
from atlas.explain.retrieval import DocIndex, excerpt


def store_getter(store: DatasetStore) -> Getter:
    """Adapt an in-process dataset store to the getter the explain package expects."""

    def get(path: str, query: dict) -> dict:
        status, body = handle_request(store, "GET", path, query)
        if status != 200:
            raise ExplainError(body.get("error", {}).get("message", str(body)))
        return body

    return get


def summarise_runs(results: list[Explanation]) -> str:
    """Pass rate over repeated model runs, by attempt, plus every distinct rejection reason.

    A run passes when the model's own text was served (source "llm"); anything else fell back to
    the template. Rejections from attempts that a retry later repaired are counted too, so the
    summary shows what the model gets wrong first, not only what finally failed.
    """
    n = len(results)
    passed = [r for r in results if r.source == "llm"]
    by_attempt = Counter(r.attempts for r in passed)
    lines = [f"Summary: {len(passed)} of {n} runs served model text (source: llm)."]
    if passed:
        lines.append("  passed on attempt: " + ", ".join(f"{k}: {v}" for k, v in sorted(by_attempt.items())))
    errors = [r.fallback_reason for r in results if r.source != "llm" and r.fallback_reason]
    if errors:
        lines.append(f"  {len(errors)} run(s) fell back; last reason: {errors[-1]}")
    seen = Counter(p for r in results for found in r.attempt_problems for p in found)
    if seen:
        lines.append("  rejections seen (count x problem):")
        lines.extend(f"    {c} x {p}" for p, c in seen.most_common())
    return "\n".join(lines)


def run_many(
    run_once: Callable[[], Explanation],
    repeat: int,
    pause: float,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Explanation]:
    """Call run_once `repeat` times, waiting `pause` seconds between calls (rate limits)."""
    results = []
    for i in range(repeat):
        if i:
            sleep(pause)
        results.append(run_once())
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Explain a dataset's findings, with citations.")
    parser.add_argument("--config", type=Path, help="simulator config for the demo dataset")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--top", type=int, default=3, help="store-SKUs to describe")
    parser.add_argument("--ask", type=str, default=None, help="search the project docs instead")
    parser.add_argument("--docs-root", type=Path, default=Path("."), help="repo root holding docs/")
    parser.add_argument("--llm-model", type=str, default=None,
                        help="use a language model; off by default. Provider and key come from the "
                             "environment (see docs/API_QUICKSTART.md)")
    parser.add_argument("--repeat", type=int, default=1,
                        help="run the model N times and print a pass-rate summary (needs --llm-model)")
    parser.add_argument("--pause", type=float, default=60.0,
                        help="seconds to wait between repeated runs (rate limits); default 60")
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    if args.repeat > 1 and not args.llm_model:
        parser.error("--repeat only makes sense with --llm-model")

    if args.ask:
        hits = DocIndex.build(args.docs_root).search(args.ask, k=3)
        if not hits:
            print("No matching passage in the project docs.")
            return 0
        for h in hits:
            print(f"[{h.source} :: {h.heading}]  (score {h.score:.2f})\n{excerpt(h.text)}\n")
        return 0
    if args.config is None:
        parser.error("--config is required unless --ask is used")

    ds = demo_dataset(args.config, args.seed)
    store = DatasetStore()
    store.add(ds)
    complete = None
    if args.llm_model:
        try:
            complete = completer_from_env(args.llm_model)
        except ValueError as err:
            parser.error(str(err))
    get = store_getter(store)
    if args.repeat == 1:
        print(render(explain(get, ds.dataset_id, args.top, complete)))
        return 0
    results = run_many(lambda: explain(get, ds.dataset_id, args.top, complete), args.repeat, args.pause)
    for i, r in enumerate(results, start=1):
        print(f"=== run {i} of {args.repeat} ===")
        print(render(r).split("\nFacts:")[0])  # the facts are identical every run; print them once
        print()
    print(summarise_runs(results))
    print("\nFacts (same for every run):")
    print(render(results[0]).split("\nFacts:\n", 1)[1])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
