"""Collect the facts an explanation may use, from the served API only (aggregates, no raw rows)."""

from __future__ import annotations

from dataclasses import dataclass

from atlas.api import DatasetStore, handle_request

NUMERIC_KINDS = ("money", "units", "count", "share")


class ExplainError(Exception):
    """The dataset cannot be explained (for example tier 1 data, which has no estimates)."""


@dataclass(frozen=True)
class Fact:
    id: str
    kind: str  # money | units | count | share | label | flag
    value: float | str | bool
    note: str  # what this is, shown to a language model
    source: str  # API endpoint it came from, or "derived"
    estimate: bool = False  # True when the value is an estimate (wording must say so)


class _Builder:
    def __init__(self) -> None:
        self.facts: list[Fact] = []
        self.by_key: dict[str, str] = {}

    def add(
        self, key: str, kind: str, value: float | str | bool, note: str, source: str,
        estimate: bool = False,
    ) -> str:
        fact_id = f"F{len(self.facts) + 1}"
        self.facts.append(Fact(fact_id, kind, value, note, source, estimate))
        self.by_key[key] = fact_id
        return fact_id


def _get(store: DatasetStore, path: str, query: dict | None = None) -> dict:
    status, body = handle_request(store, "GET", path, query or {})
    if status != 200:
        message = body.get("error", {}).get("message", str(body))
        raise ExplainError(message)
    return body


def collect_facts(store: DatasetStore, dataset_id: str, top: int = 3) -> tuple[list[Fact], dict[str, str]]:
    """Facts plus a key -> fact id map. Derived numbers are computed here, once, deterministically."""
    base = f"/v1/datasets/{dataset_id}"
    summary = _get(store, f"{base}/summary")
    leakage = _get(store, f"{base}/leakage")
    opps = _get(store, f"{base}/opportunities", {"limit": [str(top)]})
    b = _Builder()
    src = f"{base}/summary"
    lost = summary["lost_revenue"]

    b.add("synthetic", "flag", bool(summary["is_synthetic"]), "dataset is simulated", src)
    b.add("period_start", "label", summary["period"]["start"], "first day covered", src)
    b.add("period_end", "label", summary["period"]["end"], "last day covered", src)
    b.add("observed", "money", summary["observed_revenue"], "revenue actually observed", src)
    b.add("lost", "money", lost["value"], "estimated revenue lost to stockouts", src, True)
    b.add("lost_lo", "money", lost["lower"], "lower end of the range for lost revenue", src, True)
    b.add("lost_hi", "money", lost["upper"], "upper end of the range for lost revenue", src, True)
    b.add("level", "share", lost["interval_level"], "probability level of the range", src)
    b.add("units", "units", summary["lost_units"]["value"], "estimated units not sold", src, True)
    b.add("flagged", "count", summary["flagged_days"], "store-SKU days flagged as out of stock", src)
    b.add("n_stock", "count", summary["series_with_stockouts"], "store-SKUs with a stockout", src)
    b.add("n_series", "count", summary["series_count"], "store-SKUs in the data", src)
    potential = summary["observed_revenue"] + lost["value"]
    share = lost["value"] / potential if potential > 0 else 0.0
    b.add("loss_share", "share", share, "estimated loss as a share of revenue without stockouts",
          "derived", True)
    b.add("low_conf", "share", summary["low_confidence_revenue_share"],
          "share of estimated lost revenue in low-confidence items", src, True)

    items = opps["items"]
    b.add("top_k", "count", len(items), "number of top-ranked store-SKUs described", "derived")
    top_sum = sum(r["lost_revenue"]["value"] for r in items)
    top_share = top_sum / lost["value"] if lost["value"] > 0 else 0.0
    b.add("top_share", "share", top_share, "share of estimated loss in the top-ranked store-SKUs",
          "derived", True)
    for i, r in enumerate(items):
        osrc = f"{base}/opportunities"
        b.add(f"item{i}_name", "label", f"{r['store_id']}/{r['sku_id']}", "store/SKU", osrc)
        b.add(f"item{i}_lost", "money", r["lost_revenue"]["value"], "estimated lost revenue", osrc, True)
        b.add(f"item{i}_lo", "money", r["lost_revenue"]["lower"], "range lower end", osrc, True)
        b.add(f"item{i}_hi", "money", r["lost_revenue"]["upper"], "range upper end", osrc, True)
        b.add(f"item{i}_days", "count", r["flagged_days"], "flagged stockout days", osrc)
        b.add(f"item{i}_conf", "label", r["confidence"], "confidence grade", osrc)
        reasons = ", ".join(r["confidence_reasons"]) or "no concerns"
        b.add(f"item{i}_reasons", "label", reasons, "reasons behind the grade", osrc)

    lsrc = f"{base}/leakage"
    missing = [m for m in leakage["mechanisms"] if m["status"] == "not_assessed"]
    b.add("n_missing", "count", len(missing), "causes not assessed", lsrc)
    for i, m in enumerate(missing):
        b.add(f"missing{i}", "label", m["name"], "cause that is not assessed", lsrc)
    quantified = [m for m in leakage["mechanisms"] if m["status"] == "quantified"]
    actions = quantified[0]["suggested_actions"] if quantified else []
    for i, text in enumerate(actions):
        b.add(f"action{i}", "label", text, "suggested action", lsrc)
    return b.facts, b.by_key
