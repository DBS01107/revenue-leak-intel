"""Provisional uncertainty policy for API intervals (initial implementation).

Provenance (simulated worlds only, see the M4B calibration run):
  * posterior sd of store-SKU lost units was ~20-25% too small (z-sd ~1.24) -> inflate by 1.25
  * the dominant total-level error is a systematic bias of about -4% to -8% in the baseline
    scenarios and up to -14.5% for slow movers; it does not average out across series, so an
    independent-error sd badly understates it -> add a relative model-error term.
Both constants were chosen on the same simulator scenarios they are checked against, so
they are PROVISIONAL and must be re-fitted on partner data before any real-world claim.
"""

from __future__ import annotations

import math

Z90 = 1.6448536269514722
INTERVAL_LEVEL = 0.9
SD_INFLATION = 1.25
MODEL_ERROR_REL = 0.10
INTERVAL_BASIS = "normal_provisional"


def make_estimate(value: float, raw_sd: float, digits: int = 2) -> dict:
    """Estimate object: value, effective sd, and a 90% interval (lower clipped at 0)."""
    eff_sd = math.sqrt((SD_INFLATION * raw_sd) ** 2 + (MODEL_ERROR_REL * value) ** 2)
    half = Z90 * eff_sd
    return {
        "value": round(value, digits),
        "sd": round(eff_sd, digits),
        "lower": round(max(value - half, 0.0), digits),
        "upper": round(value + half, digits),
        "interval_level": INTERVAL_LEVEL,
        "interval_basis": INTERVAL_BASIS,
    }
