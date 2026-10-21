"""Writing a simulation run to disk: observations and truth are stored separately."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

import atlas
from atlas.simulator.engine import SimulationResult


def write_run(result: SimulationResult, out_dir: str | Path) -> Path:
    """Write a run to ``out_dir`` and return the directory.

    Layout:
        out_dir/observations.parquet   <- the only thing Atlas pipelines may read
        out_dir/truth/truth.parquet    <- evaluation harness only
        out_dir/config.yaml
        out_dir/manifest.json
    """
    out = Path(out_dir)
    (out / "truth").mkdir(parents=True, exist_ok=True)

    result.observations.to_parquet(out / "observations.parquet", index=False)
    result.truth.to_parquet(out / "truth" / "truth.parquet", index=False)
    with open(out / "config.yaml", "w", encoding="utf-8") as fh:
        yaml.safe_dump(result.config.to_dict(), fh, sort_keys=False)

    t = result.truth
    manifest = {
        "atlas_version": atlas.__version__,
        "numpy_version": np.__version__,
        "pandas_version": pd.__version__,
        "config_sha256": result.config.sha256(),
        "seed": result.config.seed,
        "rows": int(len(result.observations)),
        "stockout_day_rate": float((t["true_lost_units"] > 0).mean()),
        "total_true_lost_units": int(t["true_lost_units"].sum()),
        "total_true_lost_revenue": float(t["true_lost_revenue"].sum()),
        "total_observed_revenue": float(result.observations["net_revenue"].sum()),
    }
    with open(out / "manifest.json", "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    return out
