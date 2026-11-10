"""CLI: python -m atlas.api --config configs/baseline.yaml [--port 8000] [--data-dir DIR]

Also: --export-fixtures DIR writes example responses; --no-demo serves uploads only."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from atlas.api.demo import demo_store
from atlas.api.server import serve
from atlas.api.service import handle_request
from atlas.api.static import WEB_DIR_DEFAULT
from atlas.explain.llm import completer_from_env


def export_fixtures(store, out_dir: Path) -> list[Path]:
    """Write example responses for the frontend (same JSON the server returns)."""
    ds_id = store.all()[0].dataset_id
    base = f"/v1/datasets/{ds_id}"
    status, top = handle_request(store, "GET", f"{base}/opportunities", {"limit": ["20"]})
    first = top["items"][0]
    requests = {
        "health": "/v1/health",
        "methods": "/v1/methods",
        "datasets": "/v1/datasets",
        "quality": f"{base}/quality",
        "summary": f"{base}/summary",
        "leakage": f"{base}/leakage",
        "explanation": f"{base}/explanation",
        "timeseries_week": f"{base}/timeseries",
        "breakdown_store": f"{base}/breakdown",
        "breakdown_sku": f"{base}/breakdown",
        "opportunities_top20": f"{base}/opportunities",
        "opportunity_detail": f"{base}/opportunities/{first['store_id']}/{first['sku_id']}",
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, path in requests.items():
        query = {"limit": ["20"]} if name == "opportunities_top20" else {}
        if name == "breakdown_sku":
            query = {"by": ["sku"], "limit": ["20"]}
        elif name == "breakdown_store":
            query = {"by": ["store"], "limit": ["20"]}
        status, body = handle_request(store, "GET", path, query)
        if status != 200:
            raise RuntimeError(f"fixture {name} failed: {body}")
        target = out_dir / f"{name}.json"
        target.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
        written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the Atlas API on a simulated demo dataset.")
    parser.add_argument("--config", type=Path, default=None,
                        help="simulator config for the demo dataset (omit with --no-demo)")
    parser.add_argument("--no-demo", action="store_true", help="serve only uploaded datasets")
    parser.add_argument("--no-web", action="store_true", help="serve the API only (no web UI)")
    parser.add_argument("--data-dir", type=Path, default=None,
                        help="persist and reload uploaded datasets here (e.g. data/store)")
    parser.add_argument("--explain-model", default=None, metavar="MODEL",
                        help="let a language model write /explanation (provider and key from the "
                             "environment: ANTHROPIC_API_KEY, or ATLAS_LLM_BASE_URL + ATLAS_LLM_API_KEY); "
                             "off by default. Sends aggregates and top store/SKU ids to the provider")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--export-fixtures", type=Path, default=None, metavar="DIR")
    args = parser.parse_args(argv)

    if not args.no_demo and args.config is None:
        parser.error("--config is required unless --no-demo is given")
    store = demo_store(None if args.no_demo else args.config, args.seed, args.data_dir)
    if args.explain_model:
        try:
            store.explain_complete = completer_from_env(args.explain_model)
        except ValueError as err:
            parser.error(str(err))
        print(f"explanations: written by {args.explain_model}, checked sentence by sentence; "
              "aggregates and top store/SKU ids are sent to the provider")
    if args.export_fixtures is not None and not store.all():
        parser.error("nothing to export: no datasets loaded")
    if args.export_fixtures is not None:
        for path in export_fixtures(store, args.export_fixtures):
            print(f"wrote {path}")
        return 0
    serve(store, args.host, args.port, None if args.no_web else WEB_DIR_DEFAULT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
