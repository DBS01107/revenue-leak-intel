"""CLI: python -m atlas.explain --config configs/baseline.yaml [--ask "what does not assessed mean"]"""

from __future__ import annotations

import argparse
from pathlib import Path

from atlas.api import DatasetStore, handle_request
from atlas.api.demo import demo_dataset
from atlas.explain.facts import ExplainError, Getter
from atlas.explain.llm import completer_from_env, explain
from atlas.explain.narrate import render
from atlas.explain.retrieval import DocIndex, excerpt


def store_getter(store: DatasetStore) -> Getter:
    """Adapt an in-process dataset store to the getter the explain package expects."""

    def get(path: str, query: dict) -> dict:
        status, body = handle_request(store, "GET", path, query)
        if status != 200:
            raise ExplainError(body.get("error", {}).get("message", str(body)))
        return body

    return get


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
        try:
            complete = completer_from_env(args.llm_model)
        except ValueError as err:
            parser.error(str(err))
    print(render(explain(store_getter(store), ds.dataset_id, args.top, complete)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
