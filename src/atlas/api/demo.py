"""Demo dataset for the API: a simulated world, exposed through OBSERVED columns only."""

from __future__ import annotations

from pathlib import Path

from atlas.api.service import Dataset, DatasetStore
from atlas.simulator import SimConfig, simulate


def demo_dataset(config_path: Path, seed: int | None = None) -> Dataset:
    cfg = SimConfig.from_yaml(config_path)
    if seed is not None:
        cfg = SimConfig.from_dict({**cfg.to_dict(), "seed": seed})
    observations = simulate(cfg).observations  # ground truth is dropped here, never served
    return Dataset(
        dataset_id="demo-baseline",
        name=f"Simulated retail demo (seed {cfg.seed})",
        is_synthetic=True,
        tier=cfg.tier,
        obs=observations,
    )


def demo_store(
    config_path: Path | None, seed: int | None = None, data_dir: Path | None = None
) -> DatasetStore:
    """Store with the simulated demo dataset (skipped if config_path is None) plus any
    datasets persisted under data_dir by earlier uploads."""
    store = DatasetStore(data_dir)
    if config_path is not None:
        store.add(demo_dataset(config_path, seed))
    store.load_persisted()
    return store
