"""CLI: python -m atlas.explain --config configs/baseline.yaml [--ask "what does not assessed mean"]"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from atlas.api import DatasetStore
from atlas.api.demo import demo_dataset
from atlas.explain.llm import anthropic_completer, explain
from atlas.explain.narrate import render
from atlas.explain.retrieval import DocIndex, excerpt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Explain a dataset's findings, with citations.")
    parser.add_argument("--config", type=Path, help="simulator config for the demo dataset")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--top", type=int, default=3, help="store-SKUs to describe")
    parser.add_argument("--ask", type=str, default=None, help="search the project docs instead")
    parser.add_argument("--docs-root", type=Path, default=Path("."), help="repo root holding docs/")
    parser.add_argument("--llm-model", type=str, default=None,
                        help="use a language model (needs ANTHROPIC_API_KEY); off by default")
    args = parser.parse_args(argv)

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
        complete = anthropic_completer(args.llm_model, os.environ.get("ANTHROPIC_API_KEY"))
    print(render(explain(store, ds.dataset_id, args.top, complete)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
