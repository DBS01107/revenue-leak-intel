"""Catalogue of revenue-leakage mechanisms and what Atlas can say about each (API 0.2).

Only stockouts are quantified. The rest are listed so a client can show them honestly as "not
assessed": that is NOT the same as zero. See docs/LEAKAGE_MODEL.md and decisions D22-D25.
"""

from __future__ import annotations

NO_VALIDATED_METHOD = (
    "No validated method yet: in simulation the current baseline cannot reliably separate this "
    "cause from demand noise and from stockouts."
)

# (mechanism_id, name, description, minimum data tier, columns it needs)
MECHANISMS: tuple[dict, ...] = (
    {
        "mechanism_id": "stockout",
        "name": "Stockouts",
        "description": "Sales lost because stock ran out before demand was served.",
        "min_tier": 2,
        "requires": ["on_hand_end_of_day"],
    },
    {
        "mechanism_id": "promo_price",
        "name": "Promotion and price effects",
        "description": "Revenue gained or lost through promotions and price changes.",
        "min_tier": 1,
        "requires": ["promo_flag", "discount_pct"],
    },
    {
        "mechanism_id": "assortment",
        "name": "Assortment changes",
        "description": "Revenue lost through delisting, late listing or range gaps.",
        "min_tier": 1,
        "requires": ["in_assortment"],
    },
    {
        "mechanism_id": "supply",
        "name": "Receiving and supply failures",
        "description": "Revenue lost through late, short or missed deliveries.",
        "min_tier": 3,
        "requires": ["units_received"],
    },
    {
        "mechanism_id": "demand_shift",
        "name": "General demand shift",
        "description": "Underlying change in demand (trend, local events, competitors).",
        "min_tier": 1,
        "requires": ["units_sold"],
    },
)

STOCKOUT_ACTIONS: tuple[str, ...] = (
    (
        "Review the highest-ranked store-SKUs under Opportunities first: check replenishment "
        "timing, safety stock and supplier reliability."
    ),
    "Treat low-confidence items as leads to verify, not as amounts to book.",
    (
        "Check whether zero end-of-day stock is planned sell-through (for example short "
        "shelf-life items) before treating it as a leak."
    ),
)

EXTRA_CAVEATS: tuple[str, ...] = (
    "Mechanisms marked not_assessed were not measured; that does not mean they cost nothing.",
    (
        "Lost revenue is not the same as recoverable revenue: some customers buy later or "
        "elsewhere, and Atlas does not estimate recoverability yet."
    ),
)


def unavailable_reason(spec: dict, dataset_tier: int) -> tuple[str, str]:
    """(reason_code, reason) for a mechanism Atlas does not quantify on this dataset."""
    if dataset_tier < spec["min_tier"]:
        cols = ", ".join(spec["requires"])
        return (
            "data_tier_insufficient",
            f"Needs tier {spec['min_tier']} data ({cols}); this dataset is tier {dataset_tier}.",
        )
    return "no_validated_method", NO_VALIDATED_METHOD
