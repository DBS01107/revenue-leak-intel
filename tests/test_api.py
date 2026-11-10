import json
import pathlib
import subprocess
import sys
import tempfile

import numpy as np
import pytest

from atlas.api import API_VERSION, Dataset, DatasetStore, handle_request
from atlas.api.contract_check import check, load_spec, response_schema
from atlas.api.uncertainty import MODEL_ERROR_REL, SD_INFLATION, Z90, make_estimate
from atlas.explain import Fact, Sentence, verify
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
        (f"{BASE}/leakage", "/v1/datasets/{dataset_id}/leakage"),
        (f"{BASE}/explanation", "/v1/datasets/{dataset_id}/explanation"),
        (f"{BASE}/timeseries", "/v1/datasets/{dataset_id}/timeseries"),
        (f"{BASE}/opportunities", "/v1/datasets/{dataset_id}/opportunities"),
        (f"{BASE}/breakdown", "/v1/datasets/{dataset_id}/breakdown"),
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


# ---------------------------------------------------------------- upload / persistence
UP_CFG = SimConfig(seed=5, n_stores=2, n_skus=6, n_days=60)


def _csv(cfg: SimConfig = UP_CFG, drop: list[str] | None = None) -> bytes:
    obs = simulate(cfg).observations
    if drop:
        obs = obs.drop(columns=drop)
    return obs.to_csv(index=False).encode("utf-8")


def _post(store: DatasetStore, body: bytes, **q: str) -> tuple[int, dict]:
    return handle_request(store, "POST", "/v1/datasets", {k: [v] for k, v in q.items()}, body)


def test_upload_roundtrip_and_estimates_work() -> None:
    store = DatasetStore()
    status, out = _post(store, _csv(), name="Pilot Store A", tier="3")
    assert status == 201
    assert check(out, response_schema(SPEC, "/v1/datasets", "201", "post"), SPEC) == []
    info = out["dataset"]
    assert info["is_synthetic"] is False
    assert info["dataset_id"].startswith("pilot-store-a-")
    assert info["n_rows"] == 2 * 6 * 60
    got, summary = handle_request(store, "GET", f"/v1/datasets/{info['dataset_id']}/summary", {})
    assert got == 200
    assert summary["is_synthetic"] is False
    assert not any("Synthetic" in c for c in summary["caveats"])


def test_upload_matches_in_memory_estimates() -> None:
    mem = DatasetStore()
    mem.add(Dataset("a", "a", False, 3, simulate(UP_CFG).observations))
    up = DatasetStore()
    _, out = _post(up, _csv(), name="x", tier="3")
    _, s_mem = handle_request(mem, "GET", "/v1/datasets/a/summary", {})
    _, s_up = handle_request(up, "GET", f"/v1/datasets/{out['dataset']['dataset_id']}/summary", {})
    assert s_mem["lost_revenue"] == s_up["lost_revenue"]


def test_upload_rejections() -> None:
    store = DatasetStore()
    assert _post(store, _csv(), tier="3")[0] == 400  # name missing
    assert _post(store, _csv(), name="x")[0] == 400  # tier missing
    assert _post(store, b"", name="x", tier="2")[0] == 400  # empty body
    assert _post(store, b"not,a,real\n1,2,3\n", name="x", tier="2")[0] in (400, 422)
    status, body = _post(store, _csv(drop=["on_hand_end_of_day"]), name="x", tier="2")
    assert status == 422
    assert body["error"]["code"] == "contract_violation"
    assert not body["quality"]["ok"]
    assert check(body, response_schema(SPEC, "/v1/datasets", "422", "post"), SPEC) == []
    assert store.all() == []  # nothing stored on failure
    good = _csv()
    assert _post(store, good, name="dup", tier="3")[0] == 201
    assert _post(store, good, name="dup", tier="3")[0] == 409


def test_upload_with_date_gaps_is_rejected_not_guessed() -> None:
    obs = simulate(UP_CFG).observations
    gappy = obs[obs["date"] != obs["date"].iloc[10]].to_csv(index=False).encode("utf-8")
    status, body = _post(DatasetStore(), gappy, name="gappy", tier="3")
    assert status == 422
    assert body["error"]["code"] in ("unsupported_shape", "contract_violation")


def test_tier1_upload_is_stored_but_cannot_be_estimated() -> None:
    store = DatasetStore()
    tier1 = simulate(UP_CFG).observations.drop(
        columns=["on_hand_end_of_day", "in_stock_fraction", "units_received", "unit_cost"]
    )
    status, out = _post(store, tier1.to_csv(index=False).encode("utf-8"), name="t1", tier="1")
    assert status == 201
    ds_id = out["dataset"]["dataset_id"]
    got, body = handle_request(store, "GET", f"/v1/datasets/{ds_id}/summary", {})
    assert got == 422
    assert body["error"]["code"] == "tier_insufficient"


def test_delete_and_protection() -> None:
    store = DatasetStore()
    store.add(Dataset("demo", "demo", True, 3, simulate(UP_CFG).observations))
    _, out = _post(store, _csv(), name="mine", tier="3")
    ds_id = out["dataset"]["dataset_id"]
    assert handle_request(store, "DELETE", "/v1/datasets/demo", {})[0] == 403
    status, body = handle_request(store, "DELETE", f"/v1/datasets/{ds_id}", {})
    assert status == 200
    schema = response_schema(SPEC, "/v1/datasets/{dataset_id}", "200", "delete")
    assert check(body, schema, SPEC) == []
    assert handle_request(store, "GET", f"/v1/datasets/{ds_id}", {})[0] == 404
    assert handle_request(store, "DELETE", f"/v1/datasets/{ds_id}", {})[0] == 404


def test_method_not_allowed_is_per_route() -> None:
    store = _store()
    assert handle_request(store, "POST", "/v1/health", {})[0] == 405
    assert handle_request(store, "DELETE", "/v1/datasets", {})[0] == 405
    assert handle_request(store, "GET", "/v1/nope", {})[0] == 404


def test_persistence_survives_restart_and_delete_removes_files() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        first = DatasetStore(pathlib.Path(tmp))
        _, out = _post(first, _csv(), name="kept", tier="3")
        ds_id = out["dataset"]["dataset_id"]
        _, before = handle_request(first, "GET", f"/v1/datasets/{ds_id}/summary", {})

        second = DatasetStore(pathlib.Path(tmp))
        assert second.load_persisted() == 1
        _, after = handle_request(second, "GET", f"/v1/datasets/{ds_id}/summary", {})
        assert before["lost_revenue"] == after["lost_revenue"]
        assert after["is_synthetic"] is False

        handle_request(second, "DELETE", f"/v1/datasets/{ds_id}", {})
        assert not (pathlib.Path(tmp) / ds_id).exists()
        assert DatasetStore(pathlib.Path(tmp)).load_persisted() == 0


# ---------------------------------------------------------------- mapped imports
PARTNER_MAP = {
    "store_id": "Store Code", "sku_id": "Item", "date": "Business Date", "units_sold": "Qty",
    "net_revenue": "Net Sales", "list_price": "MRP", "promo_flag": "Promo",
    "discount_pct": "Disc", "in_assortment": "Active", "on_hand_end_of_day": "Closing Stock",
    "units_received": "GRN", "unit_cost": "Cost",
}  # fmt: skip


def _partner_csv(drop_rows: list[int] | None = None) -> bytes:
    obs = simulate(UP_CFG).observations
    raw = obs.rename(columns=PARTNER_MAP)
    raw["Business Date"] = obs["date"].dt.strftime("%d/%m/%Y")
    if drop_rows:
        raw = raw.drop(index=raw.index[drop_rows])
    return raw.to_csv(index=False).encode("utf-8")


def _mapped(store: DatasetStore, body: bytes, **extra: str) -> tuple[int, dict]:
    spec = {"columns": PARTNER_MAP, "date_format": "%d/%m/%Y"}
    spec.update({k: v for k, v in extra.items() if k == "fill_missing_days"})
    query = {"name": ["Partner"], "tier": ["3"], "mapping": [json.dumps(spec)]}
    if "dry_run" in extra:
        query["dry_run"] = [extra["dry_run"]]
    return handle_request(store, "POST", "/v1/datasets", query, body)


def test_mapped_upload_matches_a_contract_upload() -> None:
    plain, mapped = DatasetStore(), DatasetStore()
    _, a = _post(plain, _csv(), name="x", tier="3")
    status, b = _mapped(mapped, _partner_csv())
    assert status == 201
    assert check(b, response_schema(SPEC, "/v1/datasets", "201", "post"), SPEC) == []
    assert b["mapping_report"]["assumptions"] == []
    plain_id, mapped_id = a["dataset"]["dataset_id"], b["dataset"]["dataset_id"]
    _, s_plain = handle_request(plain, "GET", f"/v1/datasets/{plain_id}/summary", {})
    _, s_map = handle_request(mapped, "GET", f"/v1/datasets/{mapped_id}/summary", {})
    assert abs(s_plain["lost_revenue"]["value"] - s_map["lost_revenue"]["value"]) < 0.05 * 60


def test_dry_run_reports_without_storing() -> None:
    store = DatasetStore()
    status, out = _mapped(store, _partner_csv(), dry_run="true")
    assert status == 200
    assert out["dry_run"] is True
    assert out["can_import"] is True
    assert check(out, response_schema(SPEC, "/v1/datasets", "200", "post"), SPEC) == []
    assert store.all() == []


def test_dry_run_flags_gaps_and_fill_option_resolves_them() -> None:
    store = DatasetStore()
    body = _partner_csv(drop_rows=[10, 11])
    _, plain = _mapped(store, body, dry_run="true")
    assert plain["can_import"] is False
    assert plain["shape_error"]
    _, filled = _mapped(store, body, dry_run="true", fill_missing_days="zero_sales")
    assert filled["can_import"] is True
    assert filled["mapping_report"]["filled_days"] == 2
    assert _mapped(store, body)[0] == 422  # real upload without the option is refused
    assert _mapped(store, body, fill_missing_days="zero_sales")[0] == 201


def test_bad_mapping_input_is_a_400() -> None:
    store = DatasetStore()
    q = {"name": ["x"], "tier": ["3"], "mapping": ["{not json"]}
    status, body = handle_request(store, "POST", "/v1/datasets", q, _partner_csv())
    assert (status, body["error"]["code"]) == (400, "bad_mapping")
    spec = {"columns": {**PARTNER_MAP, "unit_cost": "Missing Col"}}
    q["mapping"] = [json.dumps(spec)]
    status, body = handle_request(store, "POST", "/v1/datasets", q, _partner_csv())
    assert (status, body["error"]["code"]) == (400, "bad_mapping")
    assert "Missing Col" in body["error"]["message"]


def test_suggest_endpoint() -> None:
    header = b"Store Code,Item,Business Date,Qty,Net Sales,Closing Stock,Remarks\n"
    header += b"S1,K1,1/1/2025,1,2,3,x\n"
    status, out = handle_request(
        DatasetStore(), "POST", "/v1/imports/suggest", {"tier": ["2"]}, header
    )
    assert status == 200
    assert check(out, response_schema(SPEC, "/v1/imports/suggest", "200", "post"), SPEC) == []
    assert out["suggested_mapping"]["units_sold"] == "Qty"
    assert out["missing_required"] == []
    assert out["unmatched_columns"] == ["Remarks"]


# ------------------------------------------------------------------ leakage by mechanism (0.2)
def test_api_version_matches_the_spec() -> None:
    assert SPEC["info"]["version"] == API_VERSION


def test_every_example_response_conforms_to_the_spec() -> None:
    fixtures = pathlib.Path(__file__).resolve().parents[1] / "api" / "fixtures"
    paths = {
        "health": "/v1/health",
        "methods": "/v1/methods",
        "datasets": "/v1/datasets",
        "quality": "/v1/datasets/{dataset_id}/quality",
        "summary": "/v1/datasets/{dataset_id}/summary",
        "leakage": "/v1/datasets/{dataset_id}/leakage",
        "explanation": "/v1/datasets/{dataset_id}/explanation",
        "timeseries_week": "/v1/datasets/{dataset_id}/timeseries",
        "opportunities_top20": "/v1/datasets/{dataset_id}/opportunities",
        "breakdown_store": "/v1/datasets/{dataset_id}/breakdown",
        "breakdown_sku": "/v1/datasets/{dataset_id}/breakdown",
        "opportunity_detail": "/v1/datasets/{dataset_id}/opportunities/{store_id}/{sku_id}",
    }
    for name, spec_path in paths.items():
        body = json.loads((fixtures / f"{name}.json").read_text(encoding="utf-8"))
        assert _valid(spec_path, body) == [], name


def test_stockout_responses_name_their_mechanism() -> None:
    store_id, sku_id = _first_series()
    for path in ("summary", "timeseries", "opportunities", f"opportunities/{store_id}/{sku_id}"):
        status, body = _get(f"{BASE}/{path}")
        assert status == 200 and body["mechanism"] == "stockout", path


def test_leakage_lists_stockout_as_quantified_and_the_rest_as_not_assessed() -> None:
    status, body = _get(f"{BASE}/leakage")
    assert status == 200
    by_id = {m["mechanism_id"]: m for m in body["mechanisms"]}
    assert next(iter(by_id)) == "stockout"
    stock = by_id["stockout"]
    assert stock["status"] == "quantified" and stock["accounting_layer"] == "estimated_shortfall"
    assert stock["reason_code"] is None and stock["suggested_actions"]
    for mech_id, m in by_id.items():
        if mech_id == "stockout":
            continue
        assert m["status"] == "not_assessed", mech_id
        assert m["reason_code"] in ("data_tier_insufficient", "no_validated_method")
        assert m["reason"] and m["suggested_actions"] == []
        # not measured is null, never zero
        for field in ("lost_units", "lost_revenue", "lost_margin", "flagged_days", "method"):
            assert m[field] is None, (mech_id, field)
    assert any("does not mean" in c for c in body["caveats"])


def test_leakage_stockout_figures_equal_the_summary() -> None:
    _, leak = _get(f"{BASE}/leakage")
    _, summ = _get(f"{BASE}/summary")
    stock = leak["mechanisms"][0]
    for field in ("lost_units", "lost_revenue", "lost_margin", "flagged_days",
                  "series_with_stockouts", "low_confidence_revenue_share"):
        assert stock[field] == summ[field], field
    assert leak["observed_revenue"] == summ["observed_revenue"]
    assert leak["period"] == summ["period"]


def test_leakage_marks_supply_as_tier_limited_when_data_is_tier2() -> None:
    cfg = SimConfig(seed=12, n_stores=2, n_skus=6, n_days=60)
    obs = simulate(cfg).observations.drop(columns=["units_received", "unit_cost"])
    store = DatasetStore()
    store.add(Dataset("t2", "t2", True, 2, obs))
    _, body = handle_request(store, "GET", "/v1/datasets/t2/leakage", {})
    by_id = {m["mechanism_id"]: m for m in body["mechanisms"]}
    assert by_id["supply"]["reason_code"] == "data_tier_insufficient"
    assert "tier 3" in by_id["supply"]["reason"]
    assert by_id["stockout"]["status"] == "quantified"
    assert by_id["stockout"]["lost_margin"] is None  # no unit_cost


def test_leakage_works_for_tier1_where_summary_cannot() -> None:
    store = DatasetStore()
    tier1 = simulate(UP_CFG).observations.drop(
        columns=["on_hand_end_of_day", "in_stock_fraction", "units_received", "unit_cost"]
    )
    store.add(Dataset("t1", "t1", False, 1, tier1))
    status, body = handle_request(store, "GET", "/v1/datasets/t1/leakage", {})
    assert status == 200 and _valid("/v1/datasets/{dataset_id}/leakage", body) == []
    stock = body["mechanisms"][0]
    assert stock["status"] == "not_assessed" and stock["reason_code"] == "data_tier_insufficient"
    assert stock["lost_revenue"] is None
    assert all(m["status"] == "not_assessed" for m in body["mechanisms"])
    by_id = {m["mechanism_id"]: m for m in body["mechanisms"]}
    assert by_id["promo_price"]["reason_code"] == "no_validated_method"  # tier 1 has the data
    assert by_id["supply"]["reason_code"] == "data_tier_insufficient"
    assert not any("Synthetic" in c for c in body["caveats"])  # real (uploaded-style) dataset
    bad, err = handle_request(store, "GET", "/v1/datasets/t1/leakage", {"method": ["magic"]})
    assert bad == 400 and err["error"]["code"] == "unknown_method"  # validated even without estimates


def test_leakage_rejects_an_unknown_method() -> None:
    status, body = _get(f"{BASE}/leakage", method="magic")
    assert status == 400 and body["error"]["code"] == "unknown_method"


# ------------------------------------------------- synthetic flag, number formats, transactions
def test_upload_can_be_labelled_synthetic_and_the_label_survives_a_restart() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        first = DatasetStore(pathlib.Path(tmp))
        status, out = _post(first, _csv(), name="sim file", tier="3", synthetic="true")
        assert status == 201 and out["dataset"]["is_synthetic"] is True
        ds_id = out["dataset"]["dataset_id"]
        _, summ = handle_request(first, "GET", f"/v1/datasets/{ds_id}/summary", {})
        assert summ["is_synthetic"] is True and any("Synthetic" in c for c in summ["caveats"])
        _, leak = handle_request(first, "GET", f"/v1/datasets/{ds_id}/leakage", {})
        assert leak["is_synthetic"] is True and any("Synthetic" in c for c in leak["caveats"])

        second = DatasetStore(pathlib.Path(tmp))
        assert second.load_persisted() == 1
        _, after = handle_request(second, "GET", f"/v1/datasets/{ds_id}/summary", {})
        assert after["is_synthetic"] is True


def test_upload_is_real_by_default_and_a_bad_synthetic_value_is_a_400() -> None:
    status, out = _post(DatasetStore(), _csv(), name="real", tier="3")
    assert status == 201 and out["dataset"]["is_synthetic"] is False
    status, body = _post(DatasetStore(), _csv(), name="x", tier="3", synthetic="maybe")
    assert status == 400 and body["error"]["code"] == "bad_parameter"


def _transaction_csv(
    revenue: tuple[str, str, str] = ("10.00", "20.00", "10.00"), sep: str = ",", bom: bool = False
) -> bytes:
    rows = [sep.join(["Store", "Item", "When", "Qty", "Amount"])]
    for sku in ("K1", "K2"):
        for day in range(1, 6):
            for hour, qty, amount in zip(("09", "12", "18"), (1, 2, 1), revenue, strict=True):
                rows.append(sep.join(["S1", sku, f"2025-03-{day:02d} {hour}:15:00", str(qty), amount]))
    text = "\n".join(rows) + "\n"
    return (("\ufeff" if bom else "") + text).encode("utf-8")


TX_COLUMNS = {
    "store_id": "Store", "sku_id": "Item", "date": "When", "units_sold": "Qty", "net_revenue": "Amount",
}  # fmt: skip


def _tx_post(spec: dict, body: bytes, **q: str) -> tuple[int, dict]:
    query = {"name": ["Tx"], "tier": ["1"], "mapping": [json.dumps(spec)], **{k: [v] for k, v in q.items()}}
    return handle_request(DatasetStore(), "POST", "/v1/datasets", query, body)


def test_transaction_export_needs_aggregate_and_then_imports() -> None:
    spec = {"columns": TX_COLUMNS}
    status, plain = _tx_post(spec, _transaction_csv(), dry_run="true")
    assert status == 200 and plain["can_import"] is False
    assert any("sum_by_day" in h for h in plain["mapping_report"]["hints"])
    assert check(plain, response_schema(SPEC, "/v1/datasets", "200", "post"), SPEC) == []

    status, agg = _tx_post({**spec, "aggregate": "sum_by_day"}, _transaction_csv(), dry_run="true")
    assert status == 200 and agg["can_import"] is True
    assert agg["mapping_report"]["aggregated_lines"] == 30
    assert any(a["code"] == "transactions_aggregated" for a in agg["mapping_report"]["assumptions"])
    assert check(agg, response_schema(SPEC, "/v1/datasets", "200", "post"), SPEC) == []
    assert _tx_post({**spec, "aggregate": "sum_by_day"}, _transaction_csv())[0] == 201


def test_decimal_comma_upload_is_read_correctly_and_reported() -> None:
    spec = {"columns": TX_COLUMNS, "aggregate": "sum_by_day"}
    csv = _transaction_csv(("10,00", "20,50", "10,00"), sep=";", bom=True)  # a typical Excel export
    status, out = _tx_post(spec, csv)
    assert status == 201
    report = out["mapping_report"]
    assert report["number_format"] == "eu"
    assert any(a["code"] == "decimal_comma_detected" for a in report["assumptions"])
    assert check(out, response_schema(SPEC, "/v1/datasets", "201", "post"), SPEC) == []
    assert out["dataset"]["n_rows"] == 2 * 5  # a BOM must not break the first header name


def test_unreadable_numbers_are_a_400_not_a_silent_guess() -> None:
    spec = {"columns": TX_COLUMNS, "aggregate": "sum_by_day"}
    ambiguous = _transaction_csv(("1,234", "2,500", "1,100"), sep=";")  # thousands or decimals?
    status, body = _tx_post(spec, ambiguous)
    assert status == 400 and body["error"]["code"] == "bad_mapping"
    assert "number_format" in body["error"]["message"]
    declared = {**spec, "number_format": "us"}
    assert _tx_post(declared, ambiguous)[0] == 201  # declared by a human: read as thousands
    assert _tx_post({**spec, "number_format": "eu"}, ambiguous)[0] == 201  # or as decimals


def test_a_tied_delimiter_is_refused_and_suggest_handles_semicolons() -> None:
    tied = b"Store;Item,When\nS1;K1,2025-03-01\n"
    status, body = handle_request(DatasetStore(), "POST", "/v1/imports/suggest", {"tier": ["1"]}, tied)
    assert status == 400 and body["error"]["code"] == "unreadable_csv"
    semicolon = _transaction_csv(("10,00", "20,50", "10,00"), sep=";", bom=True)
    status, out = handle_request(DatasetStore(), "POST", "/v1/imports/suggest", {"tier": ["1"]}, semicolon)
    assert status == 200 and out["columns"] == ["Store", "Item", "When", "Qty", "Amount"]
    assert out["number_format"] is None  # "Amount" is not a known header: nothing mapped to inspect
    assert check(out, response_schema(SPEC, "/v1/imports/suggest", "200", "post"), SPEC) == []


# ------------------------------------------------------------------ explanation (0.4)
def _verified(body: dict) -> list[str]:
    facts = [Fact(f["id"], f["kind"], f["value"], f["note"], f["source"], f["estimate"])
             for f in body["facts"]]
    sentences = [Sentence(x["text"], tuple(x["cites"])) for x in body["sentences"]]
    return verify(sentences, facts)


def test_served_explanation_passes_the_verifier_and_cites_known_facts() -> None:
    status, body = _get(f"{BASE}/explanation")
    assert status == 200 and body["source"] == "template" and body["fallback_reason"] is None
    assert _verified(body) == []
    ids = {f["id"] for f in body["facts"]}
    for sentence in body["sentences"]:
        assert sentence["cites"] and set(sentence["cites"]) <= ids
        assert sentence["cites"] == sorted(sentence["cites"], key=lambda c: int(c[1:]))
    assert "simulated" in body["sentences"][0]["text"]
    top_k = next(f for f in body["facts"] if f["note"].startswith("number of top-ranked"))
    assert top_k["value"] == 3  # the default


def test_explanation_numbers_match_the_summary_endpoint() -> None:
    _, summary = _get(f"{BASE}/summary")
    _, body = _get(f"{BASE}/explanation")
    lost = next(f for f in body["facts"] if f["note"] == "estimated revenue lost to stockouts")
    assert lost["value"] == summary["lost_revenue"]["value"] and lost["estimate"] is True
    text = " ".join(x["text"] for x in body["sentences"])
    assert f"{summary['lost_revenue']['value']:,.0f}" in text


def test_explanation_top_parameter() -> None:
    _, one = _get(f"{BASE}/explanation", top="1")
    _, five = _get(f"{BASE}/explanation", top="5")
    assert len(five["sentences"]) - len(one["sentences"]) == 4
    assert _verified(one) == [] and _verified(five) == []
    for bad in ("0", "11", "x"):
        status, err = _get(f"{BASE}/explanation", top=bad)
        assert status == 400 and err["error"]["code"] == "bad_parameter", bad
        assert "top" in err["error"]["message"], bad  # refused on its own parameter, not downstream


def test_spec_requires_what_clients_depend_on() -> None:
    schemas = SPEC["components"]["schemas"]
    assert {"dataset_id", "source", "fallback_reason", "sentences", "facts"} <= set(
        schemas["Explanation"]["required"]
    )
    assert set(schemas["ExplanationSentence"]["required"]) == {"text", "cites"}
    assert {"id", "kind", "value", "estimate"} <= set(schemas["ExplanationFact"]["required"])


def test_explanation_errors() -> None:
    status, err = handle_request(STORE, "GET", "/v1/datasets/nope/explanation", {})
    assert status == 404
    status, err = handle_request(STORE, "POST", f"{BASE}/explanation", {})
    assert status == 405
    cfg = SimConfig(seed=2, n_stores=2, n_skus=5, n_days=60, tier=1)
    store = DatasetStore()
    store.add(Dataset("t1", "t1", True, 1, simulate(cfg).observations))
    status, err = handle_request(store, "GET", "/v1/datasets/t1/explanation", {})
    assert status == 422 and err["error"]["code"] == "tier_insufficient"


def test_explanation_fixture_is_valid() -> None:
    fixtures = pathlib.Path(__file__).resolve().parents[1] / "api" / "fixtures"
    stored = json.loads((fixtures / "explanation.json").read_text(encoding="utf-8"))
    assert stored["source"] == "template" and _verified(stored) == []


def test_api_and_explain_import_in_either_order() -> None:
    root = pathlib.Path(__file__).resolve().parents[1] / "src"
    for first, second in (("atlas.api", "atlas.explain"), ("atlas.explain", "atlas.api")):
        code = f"import {first}, {second}"
        done = subprocess.run(
            [sys.executable, "-c", code],
            check=False,
            capture_output=True,
            text=True,
            env={"PYTHONPATH": str(root), "PATH": "/usr/bin:/bin"},
        )
        assert done.returncode == 0, done.stderr


def _model_text(user: str, bad: bool = False) -> str:
    """A stand-in language model: free wording written from the facts in the prompt."""
    rows = json.loads(user.split("Facts:\n", 1)[1].split("\n\nWrite", 1)[0])
    note = {}
    for r in rows:
        note.setdefault(r["meaning"], []).append(r)
    lost = note["estimated revenue lost to stockouts"][0]
    lo = note["lower end of the range for lost revenue"][0]
    hi = note["upper end of the range for lost revenue"][0]
    missing = note["cause that is not assessed"]
    figure = f"9{lost['value']:,.0f}" if bad else f"{lost['value']:,.0f}"
    level = note["probability level of the range"][0]
    return "\n".join([
        f"This is simulated data, not real revenue. [{note['dataset is simulated'][0]['id']}]",
        (
            f"Stockouts cost an estimated {figure} ({level['value']} range "
            f"{lo['value']:,.0f} to {hi['value']:,.0f}). "
            f"[{lost['id']}, {lo['id']}, {hi['id']}, {level['id']}]"
        ),
        (
            f"Not assessed, and not counted as zero: {', '.join(r['value'] for r in missing)}. "
            f"[{', '.join(r['id'] for r in missing)}]"
        ),
    ])


def _model_store(complete) -> DatasetStore:
    store = DatasetStore()
    cfg = SimConfig(seed=4, n_stores=2, n_skus=12, n_days=90, tier=2)
    store.add(Dataset("m", "m", True, 2, simulate(cfg).observations))
    store.explain_complete = complete
    return store


def test_explanation_uses_the_model_when_configured_and_caches_it() -> None:
    calls: list[str] = []

    def model(_system: str, user: str) -> str:
        calls.append(user)
        return _model_text(user)

    store = _model_store(model)
    path = "/v1/datasets/m/explanation"
    status, first = handle_request(store, "GET", path, {})
    assert status == 200 and first["source"] == "llm" and first["fallback_reason"] is None
    assert _verified(first) == []
    assert first["sentences"][0]["text"].startswith("This is simulated data")
    _, second = handle_request(store, "GET", path, {})
    assert second == first and len(calls) == 1  # served from the cache, no second model call
    handle_request(store, "GET", path, {"top": ["2"]})
    assert len(calls) == 2  # a different request is a different model call


def test_a_failing_or_lying_model_never_reaches_the_client() -> None:
    def broken(_system: str, _user: str) -> str:
        raise OSError("network down")

    status, body = handle_request(_model_store(broken), "GET", "/v1/datasets/m/explanation", {})
    assert status == 200 and body["source"] == "template" and "failed" in body["fallback_reason"]

    store = _model_store(lambda _s, u: _model_text(u, bad=True))
    _, body = handle_request(store, "GET", "/v1/datasets/m/explanation", {})
    assert body["source"] == "template" and "rejected" in body["fallback_reason"]
    _, summary = handle_request(store, "GET", "/v1/datasets/m/summary", {})
    true_figure = f"{summary['lost_revenue']['value']:,.0f}"
    text = " ".join(x["text"] for x in body["sentences"])
    assert true_figure in text and f"9{true_figure}" not in text  # the invented figure is gone


def test_fallbacks_are_not_cached() -> None:
    attempts = {"n": 0}

    def flaky(_system: str, user: str) -> str:
        attempts["n"] += 1
        if attempts["n"] <= 2:  # the first request fails on both tries
            return _model_text(user, bad=True)
        return _model_text(user)

    store = _model_store(flaky)
    _, first = handle_request(store, "GET", "/v1/datasets/m/explanation", {})
    _, second = handle_request(store, "GET", "/v1/datasets/m/explanation", {})
    assert first["source"] == "template" and second["source"] == "llm"


def test_cached_explanation_is_not_reused_when_the_data_changes() -> None:
    calls: list[str] = []

    def model(_system: str, user: str) -> str:
        calls.append(user)
        return _model_text(user)

    store = _model_store(model)
    path = "/v1/datasets/m/explanation"
    _, before = handle_request(store, "GET", path, {})
    cfg = SimConfig(seed=9, n_stores=2, n_skus=12, n_days=90, tier=2)  # same id, different data
    store.add(Dataset("m", "m", True, 2, simulate(cfg).observations))
    _, after = handle_request(store, "GET", path, {})
    assert len(calls) == 2 and after["sentences"] != before["sentences"]


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_failed_model_call_pauses_the_model_for_a_minute() -> None:
    calls: list[str] = []
    state = {"fail": True}

    def model(_system: str, user: str) -> str:
        calls.append(user)
        if state["fail"]:
            raise OSError("HTTP 429 from the model provider: slow down")
        return _model_text(user)

    clock = FakeClock()
    store = _model_store(model)
    store.clock = clock
    path = "/v1/datasets/m/explanation"
    _, first = handle_request(store, "GET", path, {})
    assert first["source"] == "template" and "HTTP 429" in first["fallback_reason"] and len(calls) == 1
    clock.now += 10
    _, paused = handle_request(store, "GET", path, {})
    assert len(calls) == 1  # not retried while paused
    assert paused["source"] == "template" and "paused for 50s" in paused["fallback_reason"]
    state["fail"] = False
    clock.now += 51  # the minute is over
    _, again = handle_request(store, "GET", path, {})
    assert len(calls) == 2 and again["source"] == "llm" and again["fallback_reason"] is None


def test_a_cached_model_explanation_is_still_served_during_a_pause() -> None:
    store = _model_store(lambda _s, u: _model_text(u))
    path = "/v1/datasets/m/explanation"
    _, good = handle_request(store, "GET", path, {})
    store.explain_paused_until = store.clock() + 100
    _, during = handle_request(store, "GET", path, {})
    assert during == good and during["source"] == "llm"


def test_a_rejected_model_answer_does_not_pause_the_model() -> None:
    calls: list[int] = []

    def liar(_system: str, user: str) -> str:
        calls.append(1)
        return _model_text(user, bad=True)

    store = _model_store(liar)
    path = "/v1/datasets/m/explanation"
    handle_request(store, "GET", path, {})
    first_calls = len(calls)
    handle_request(store, "GET", path, {})
    assert len(calls) == 2 * first_calls  # called again: only a failed call (error) pauses


# ------------------------------------------------------------------ breakdown by store / SKU (0.5)
def test_breakdown_groups_add_up_to_the_headline_and_shares_to_one() -> None:
    _, head = _get(f"{BASE}/summary")
    for by in ("store", "sku"):
        status, body = _get(f"{BASE}/breakdown", by=by, limit="500")
        assert status == 200 and body["by"] == by and body["mechanism"] == "stockout"
        values = [i["lost_revenue"]["value"] for i in body["items"]]
        assert sum(values) == pytest.approx(head["lost_revenue"]["value"], abs=0.05 * len(values))
        assert sum(i["share_of_lost_revenue"] for i in body["items"]) == pytest.approx(1.0, abs=1e-3)
        assert sum(i["flagged_days"] for i in body["items"]) == head["flagged_days"]
        assert body["total"] == len(body["items"])
        assert sum(i["series_with_stockouts"] for i in body["items"]) == head["series_with_stockouts"]
        assert sum(i["series_count"] for i in body["items"]) == head["series_count"]
        _, info = _get(BASE)
        assert body["total"] == info["n_stores" if by == "store" else "n_skus"]
        assert head["lost_margin"] is not None  # the demo is tier 3, so margin must be served per group too
        margins = [i["lost_margin"]["value"] for i in body["items"]]
        assert sum(margins) == pytest.approx(head["lost_margin"]["value"], abs=0.05 * len(margins))


def test_breakdown_is_ranked_paginated_and_filterable() -> None:
    _, full = _get(f"{BASE}/breakdown", by="sku", limit="500")
    values = [i["lost_revenue"]["value"] for i in full["items"]]
    assert values == sorted(values, reverse=True)
    assert [i["rank"] for i in full["items"]] == list(range(1, len(values) + 1))
    _, page = _get(f"{BASE}/breakdown", by="sku", limit="2", offset="1")
    assert [i["id"] for i in page["items"]] == [i["id"] for i in full["items"][1:3]]
    assert page["items"][0]["rank"] == 2 and page["total"] == full["total"]
    store_id, _ = _first_series()
    _, one = _get(f"{BASE}/breakdown", by="store", store_id=store_id)
    assert [i["id"] for i in one["items"]] == [store_id]
    _, days = _get(f"{BASE}/breakdown", by="store", sort="flagged_days")
    counts = [i["flagged_days"] for i in days["items"]]
    assert counts == sorted(counts, reverse=True)


def test_breakdown_series_counts_and_errors() -> None:
    _, body = _get(f"{BASE}/breakdown", by="store")
    top = body["items"][0]
    assert 0 < top["series_with_stockouts"] <= top["series_count"]
    assert _get(f"{BASE}/breakdown")[1]["by"] == "store"  # the documented default
    assert _get(f"{BASE}/breakdown", by="region")[0] == 400
    assert _get(f"{BASE}/breakdown", sort="lost_units")[0] == 400
    assert _get("/v1/datasets/nope/breakdown")[0] == 404
    store = DatasetStore()
    obs = simulate(UP_CFG).observations.drop(columns=["on_hand_end_of_day"])
    store.add(Dataset("t1", "tier one", True, 1, obs))
    status, err = handle_request(store, "GET", "/v1/datasets/t1/breakdown", {})
    assert status == 422 and err["error"]["code"] == "tier_insufficient"
