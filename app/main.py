from __future__ import annotations
import csv, io
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse

app = FastAPI(title="Revenue Leakage Intelligence — Pilot", version="0.1.0")
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CENT = Decimal("0.01")
SALES_FIELDS = {"line_id","order_id","product_id","quantity","unit_price","recorded_discount_pct","promotion_id","transaction_date","currency"}
PROMO_FIELDS = {"promotion_id","max_discount_pct","valid_from","valid_to"}

def money(x: Decimal) -> str:
    return str(x.quantize(CENT, rounding=ROUND_HALF_UP))

def parse_csv(content: bytes, required: set[str], label: str) -> list[dict[str,str]]:
    try:
        reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
    except UnicodeDecodeError as e:
        raise ValueError(f"{label} must be UTF-8 CSV.") from e
    missing = sorted(required - set(reader.fieldnames or []))
    if missing:
        raise ValueError(f"{label} is missing columns: {', '.join(missing)}")
    rows = []
    for n, row in enumerate(reader, start=2):
        item = {str(k).strip(): (v or "").strip() for k,v in row.items() if k}
        if any(item.values()):
            item["_source_row"] = str(n)
            rows.append(item)
    return rows

def number(value: str, field: str, row: int) -> Decimal:
    try:
        x = Decimal(value)
        if not x.is_finite(): raise InvalidOperation
        return x
    except (InvalidOperation, TypeError):
        raise ValueError(f"Invalid {field} on CSV row {row}: {value!r}")

def day(value: str, field: str, row: int) -> date:
    try: return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"Invalid {field} on CSV row {row}; use YYYY-MM-DD.")

def investigate(sales_rows: list[dict[str,str]], promo_rows: list[dict[str,str]]) -> dict[str,Any]:
    policies = {}
    for r in promo_rows:
        n, pid = int(r["_source_row"]), r["promotion_id"]
        if not pid: raise ValueError(f"Empty promotion_id on policy row {n}.")
        if pid in policies: raise ValueError(f"Duplicate promotion_id {pid!r}.")
        limit = number(r["max_discount_pct"], "max_discount_pct", n)
        start, end = day(r["valid_from"],"valid_from",n), day(r["valid_to"],"valid_to",n)
        if not 0 <= limit <= 100: raise ValueError(f"Policy discount must be 0–100 on row {n}.")
        if end < start: raise ValueError(f"Policy end date precedes start date for {pid}.")
        policies[pid] = {"promotion_id":pid,"max_discount_pct":limit,"valid_from":start,"valid_to":end,"source_row":n}

    lines, findings, seen = [], [], set()
    for r in sales_rows:
        n, lid = int(r["_source_row"]), r["line_id"]
        if not lid: raise ValueError(f"Empty line_id on sales row {n}.")
        if lid in seen: raise ValueError(f"Duplicate line_id {lid!r}.")
        seen.add(lid)
        qty = number(r["quantity"],"quantity",n)
        price = number(r["unit_price"],"unit_price",n)
        discount = number(r["recorded_discount_pct"],"recorded_discount_pct",n)
        tx_date = day(r["transaction_date"],"transaction_date",n)
        if qty <= 0: raise ValueError(f"quantity must be positive on row {n}.")
        if price < 0: raise ValueError(f"unit_price cannot be negative on row {n}.")
        if not 0 <= discount <= 100: raise ValueError(f"Discount must be 0–100 on row {n}.")
        gross = qty * price
        recorded = gross * (Decimal("1") - discount / Decimal("100"))
        currency = r["currency"].upper()
        line = {"line_id":lid,"order_id":r["order_id"],"product_id":r["product_id"],
                "quantity":str(qty),"unit_price":money(price),"recorded_discount_pct":str(discount),
                "promotion_id":r["promotion_id"],"transaction_date":tx_date.isoformat(),
                "currency":currency,"source":{"file":"sales.csv","row":n},
                "gross_amount":money(gross),"recorded_net_revenue":money(recorded)}
        lines.append(line)
        p = policies.get(r["promotion_id"])
        # Missing or out-of-date policy is insufficient evidence, not a violation.
        if not p or not (p["valid_from"] <= tx_date <= p["valid_to"]) or discount <= p["max_discount_pct"]:
            continue
        expected = gross * (Decimal("1") - p["max_discount_pct"] / Decimal("100"))
        findings.append({
            "finding_id":f"DISC-{lid}","rule_id":"DISCOUNT-001","rule_version":"1.0.0",
            "status":"requires_review","classification":"deterministic_policy_discrepancy",
            "title":"Recorded discount exceeds applicable promotion limit",
            "summary":f"Line {lid} records {discount}% discount; policy {p['promotion_id']} allows up to {p['max_discount_pct']}%.",
            "currency":currency,"potential_difference":money(expected-recorded),
            "expected_net_revenue":money(expected),"recorded_net_revenue":money(recorded),
            "calculation":{"gross_amount":money(gross),"expected_formula":"quantity × unit_price × (1 − max_discount_pct / 100)",
                           "recorded_formula":"quantity × unit_price × (1 − recorded_discount_pct / 100)",
                           "max_discount_pct":str(p["max_discount_pct"]),"recorded_discount_pct":str(discount)},
            "evidence":[{"type":"sales_line","id":lid,"file":"sales.csv","row":n},
                        {"type":"promotion_policy","id":p["promotion_id"],"file":"promotions.csv","row":p["source_row"]}],
            "caveat":"Potential difference only. Validate exceptions, authorization, taxes, returns and policy completeness before treating as loss."
        })
    totals = {}
    for f in findings:
        c=f["currency"]; totals[c]=totals.get(c,Decimal("0"))+Decimal(f["potential_difference"])
    return {"summary":{"sales_lines_processed":len(lines),"promotion_policies_loaded":len(policies),
                       "findings_count":len(findings),"potential_difference_by_currency":{k:money(v) for k,v in totals.items()},
                       "note":"Findings are review candidates, not confirmed losses or fraud."},
            "findings":findings,"sales_lines":lines,
            "promotion_policies":[{"promotion_id":p["promotion_id"],"max_discount_pct":str(p["max_discount_pct"]),
                                   "valid_from":p["valid_from"].isoformat(),"valid_to":p["valid_to"].isoformat(),
                                   "source":{"file":"promotions.csv","row":p["source_row"]}} for p in policies.values()]}

def demo_result():
    return investigate(parse_csv((DATA/"sales.csv").read_bytes(),SALES_FIELDS,"sales.csv"),
                       parse_csv((DATA/"promotions.csv").read_bytes(),PROMO_FIELDS,"promotions.csv"))

@app.get("/api/health")
def health(): return {"status":"ok","version":app.version}

@app.get("/api/demo")
def demo():
    try: return demo_result()
    except ValueError as e: raise HTTPException(status_code=422,detail=str(e)) from e

@app.post("/api/investigate")
async def investigate_upload(sales_file: UploadFile=File(...), promotions_file: UploadFile=File(...)):
    if not (sales_file.filename or "").lower().endswith(".csv") or not (promotions_file.filename or "").lower().endswith(".csv"):
        raise HTTPException(status_code=400,detail="Upload both files as .csv.")
    try:
        sales=parse_csv(await sales_file.read(),SALES_FIELDS,sales_file.filename)
        promos=parse_csv(await promotions_file.read(),PROMO_FIELDS,promotions_file.filename)
        return investigate(sales,promos)
    except ValueError as e: raise HTTPException(status_code=422,detail=str(e)) from e

@app.get("/",response_class=HTMLResponse)
def home(): return (ROOT/"app"/"static"/"index.html").read_text(encoding="utf-8")
