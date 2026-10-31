import json
import pathlib

import numpy as np
import pytest

from atlas.api import Dataset, DatasetStore, handle_request
from atlas.api.contract_check import check, load_spec, response_schema
from atlas.api.uncertainty import MODEL_ERROR_REL, SD_INFLATION, Z90, make_estimate
from atlas.simulator import SimConfig, simulate

SPEC = load_spec()
CFG = SimConfig(seed=11, n_stores=3, n_skus=12, n_days=120)
DS = "demo"


def _store(cfg: SimConfig = CFG) -> DatasetStore:
    store = DatasetStore()
    store.add(Dataset(DS, "demo", True, cfg.tier, simulate(cfg).observations))
    return store


STORE = _store()
BASE = f"/v1/datasets/{DS}"


def _get(path: str, **query: str) -> tuple[int, dict]:
    return handle_request(STORE, "GET", path, {k: [v] for k, v in query.items()})


def _first_series() -> tuple[str, str]:
    _, body = _get(f"{BASE}/opportunities", limit="1")
    item = body["items"][0]
    return item["store_id"], item["sku_id"]


def _valid(path_in_spec: str, body: dict) -> list[str]:
    return check(body, response_schema(SPEC, path_in_spec), SPEC)


@pytest.mark.parametrize(
    "path,spec_path",
    [
        ("/v1/health", "/v1/health"),
        ("/v1/methods", "/v1/methods"),
        ("/v1/datasets", "/v1/datasets"),
        (f"{BASE}/quality", "/v1/datasets/{dataset_id}/quality"),
        (f"{BASE}/summary", "/v1/datasets/{dataset_id}/summary"),
        (f"{BASE}/timeseries", "/v1/datasets/{dataset_id}/timeseries"),
        (f"{BASE}/opportunities", "/v1/datasets/{dataset_id}/opportunities"),
    ],
)
def test_responses_match_the_openapi_contract(path: str, spec_path: str) -> None:
    status, body = _get(path)
    assert status == 200
    assert _valid(spec_path, body) == []


def test_detail_response_matches_contract() -> None:
    store_id, sku_id = _first_series()
    status, body = _get(f"{BASE}/opportunities/{store_id}/{sku_id}")
    assert status == 200
    assert _valid("/v1/datasets/{dataset_id}/opportunities/{store_id}/{sku_id}", body) == []
    assert len(body["days"]) == CFG.n_days


def test_contract_checker_catches_violations() -> None:
    _, body = _get(f"{BASE}/summary")
    broken = json.loads(json.dumps(body))
    del broken["lost_revenue"]["lower"]
    broken["is_synthetic"] = "yes"
    errors = check(broken, response_schema(SPEC, "/v1/datasets/{dataset_id}/summary"), SPEC)
    assert any("lower" in e for e in errors)
    assert any("is_synthetic" in e for e in errors)


def test_errors_use_the_error_body() -> None:
    for path, query, status in [
        ("/v1/datasets/nope/summary", {}, 404),
        (f"{BASE}/opportunities/S999/K9999", {}, 404),
        (f"{BASE}/opportunities", {"sort": "bogus"}, 400),
        (f"{BASE}/opportunities", {"limit": "0"}, 400),
        (f"{BASE}/summary", {"method": "magic"}, 400),
        ("/v1/unknown", {}, 404),
    ]:
        got, body = handle_request(STORE, "GET", path, {k: [v] for k, v in query.items()})
        assert got == status, path
        assert set(body) == {"error"}
        assert {"code", "message"} <= set(body["error"])
    got, body = handle_request(STORE, "POST", "/v1/health", {})
    assert got == 405


def test_opportunities_are_ranked_and_paginated() -> None:
    _, body = _get(f"{BASE}/opportunities", limit="5")
    values = [i["lost_revenue"]["value"] for i in body["items"]]
    assert values == sorted(values, reverse=True)
    assert [i["rank"] for i in body["items"]] == [1, 2, 3, 4, 5]
    _, page2 = _get(f"{BASE}/opportunities", limit="5", offset="5")
    assert page2["items"][0]["rank"] == 6
    assert page2["total"] == body["total"]
    _, conservative = _get(f"{BASE}/opportunities", sort="lost_revenue_lower", limit="5")
    lowers = [i["lost_revenue"]["lower"] for i in conservative["items"]]
    assert lowers == sorted(lowers, reverse=True)


def test_summary_total_matches_sum_of_series() -> None:
    _, s = _get(f"{BASE}/summary")
    _, o = _get(f"{BASE}/opportunities", limit="500")
    total = sum(i["lost_revenue"]["value"] for i in o["items"])
    assert abs(total - s["lost_revenue"]["value"]) < 0.05 * len(o["items"])
    assert s["series_with_stockouts"] == o["total"]
    assert 0.0 <= s["low_confidence_revenue_share"] <= 1.0


def test_synthetic_flag_and_caveat_are_served() -> None:
    _, s = _get(f"{BASE}/summary")
    assert s["is_synthetic"] is True
    assert any("Synthetic" in c for c in s["caveats"])


def test_timeseries_covers_the_period() -> None:
    _, w = _get(f"{BASE}/timeseries", granularity="week")
    _, m = _get(f"{BASE}/timeseries", granularity="month")
    assert len(w["points"]) > len(m["points"]) >= 4
    _, s = _get(f"{BASE}/summary")
    assert abs(sum(p["observed_revenue"] for p in w["points"]) - s["observed_revenue"]) < 1.0


def test_filters_narrow_results() -> None:
    store_id, _ = _first_series()
    _, o = _get(f"{BASE}/opportunities", store_id=store_id, limit="500")
    assert o["total"] > 0
    assert {i["store_id"] for i in o["items"]} == {store_id}


def test_estimate_interval_policy() -> None:
    e = make_estimate(100.0, 0.0)
    assert e["value"] == 100.0
    assert abs(e["sd"] - MODEL_ERROR_REL * 100.0) < 0.01
    assert abs((e["upper"] - e["value"]) - Z90 * e["sd"]) < 0.01
    wide = make_estimate(1.0, 50.0)
    assert wide["lower"] == 0.0  # clipped, never negative
    assert wide["sd"] >= SD_INFLATION * 50.0 * 0.99
    assert make_estimate(0.0, 0.0)["upper"] == 0.0


def test_api_never_reads_ground_truth() -> None:
    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "atlas" / "api"
    for path in root.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "true_" not in text, path.name
        assert ".truth" not in text, path.name
        assert "atlas.evaluation" not in text, path.name


def test_lost_margin_is_null_without_unit_cost() -> None:
    cfg = SimConfig(seed=11, n_stores=2, n_skus=6, n_days=60, tier=2)
    store = _store(cfg)
    _, s = handle_request(store, "GET", f"/v1/datasets/{DS}/summary", {})
    assert s["lost_margin"] is None
    assert check(s, response_schema(SPEC, "/v1/datasets/{dataset_id}/summary"), SPEC) == []


def test_server_output_is_strict_json() -> None:
    _, body = _get(f"{BASE}/opportunities", limit="50")
    json.dumps(body, allow_nan=False)  # no NaN / inf leaks
    assert np.isfinite([i["lost_revenue"]["value"] for i in body["items"]]).all()
