"""Atlas leakage model: expected revenue, the gap against actual revenue, and its causes.

Observed data only; nothing here may read ground truth (enforced by tests/test_leakage.py).
See docs/LEAKAGE_MODEL.md.
"""

from atlas.leakage.gap import MIN_EXPECTED_UNITS, aggregate_gap, build_gap

__all__ = ["MIN_EXPECTED_UNITS", "aggregate_gap", "build_gap"]
