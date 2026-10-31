"""CLI: python -m atlas.api --config configs/baseline.yaml [--port 8000] [--export-fixtures DIR]"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from atlas.api.demo import demo_store
from atlas.api.server import serve
from atlas.api.service import handle_request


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
        "timeseries_week": f"{base}/timeseries",
        "opportunities_top20": f"{base}/opportunities",
        "opportunity_detail": f"{base}/opportunities/{first['store_id']}/{first['sku_id']}",
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, path in requests.items():
        query = {"limit": ["20"]} if name == "opportunities_top20" else {}
        status, body = handle_request(store, "GET", path, query)
        if status != 200:
            raise RuntimeError(f"fixture {name} failed: {body}")
        target = out_dir / f"{name}.json"
        target.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
        written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the Atlas API on a simulated demo dataset.")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--export-fixtures", type=Path, default=None, metavar="DIR")
    args = parser.parse_args(argv)

    store = demo_store(args.config, args.seed)
    if args.export_fixtures is not None:
        for path in export_fixtures(store, args.export_fixtures):
            print(f"wrote {path}")
        return 0
    serve(store, args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
