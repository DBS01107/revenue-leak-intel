"""CLI: python -m atlas.simulator --config configs/baseline.yaml --out data/baseline"""

from __future__ import annotations

import argparse
import dataclasses
import logging
from pathlib import Path

from atlas.contract import validate_observations
from atlas.simulator.config import SimConfig
from atlas.simulator.engine import simulate
from atlas.simulator.io import write_run

log = logging.getLogger("atlas.simulator")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a synthetic Atlas dataset.")
    parser.add_argument("--config", required=True, type=Path, help="YAML scenario config")
    parser.add_argument("--out", required=True, type=Path, help="output directory")
    parser.add_argument("--seed", type=int, default=None, help="override the config seed")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = SimConfig.from_yaml(args.config)
    if args.seed is not None:
        cfg = dataclasses.replace(cfg, seed=args.seed)

    log.info("simulating: %d stores x %d SKUs x %d days (seed=%d, tier=%d)",
             cfg.n_stores, cfg.n_skus, cfg.n_days, cfg.seed, cfg.tier)
    result = simulate(cfg)

    report = validate_observations(result.observations, tier=cfg.tier)
    report.raise_if_errors()  # the simulator must always emit contract-valid data
    for w in report.warnings:
        log.warning("%s: %s (count=%d)", w.code, w.message, w.count)

    out = write_run(result, args.out)
    log.info("wrote run to %s", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
