# Revenue Leakage Intelligence — Pilot 0.1

A small deterministic financial-investigation prototype. No LLM or trained model is used.

## What works
- Loads sales-line and promotion-policy CSV files.
- Validates required columns, dates, numeric ranges, and duplicate identifiers.
- Flags a recorded discount that exceeds an applicable promotion policy.
- Calculates expected versus recorded net revenue with Python `Decimal`.
- Links each finding to the source sales row and promotion-policy row.
- Shows findings in a browser UI and labels the amount as a potential difference requiring review.

A finding is **not** a declaration of confirmed loss or fraud. Missing or expired policy evidence is not automatically treated as a violation.

## Run
Python 3.11+ recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. API docs: http://127.0.0.1:8000/docs

## CSV format

`sales.csv`
```csv
line_id,order_id,product_id,quantity,unit_price,recorded_discount_pct,promotion_id,transaction_date,currency
L-1001,O-5001,P-10,100,500,20,PROMO-1,2026-10-10,INR
```

`promotions.csv`
```csv
promotion_id,max_discount_pct,valid_from,valid_to
PROMO-1,10,2026-10-01,2026-10-31
```

Dates are `YYYY-MM-DD`; percentages use human percentages (10 means 10%).

## Demo expected result
For L-1001, gross value is ₹50,000. The policy permits 10% off, so expected net revenue is ₹45,000. Recorded net revenue at 20% off is ₹40,000. The ₹5,000 difference is flagged for review.

## Current limitations
Single-currency line calculations; no tax, returns, stacked discounts, customer-specific exceptions, database persistence, authentication, or analyst review workflow yet. This is a pilot scaffold, not production software.

## Next milestones
1. Add tests and run them locally.
2. Add PostgreSQL persistence for ingestion batches, source records, rule versions, evaluations and analyst decisions.
3. Add order/invoice/payment reconciliation.
4. Add graph visualization and evidence navigation.
5. Evaluate precision, false-positive burden, traceability and investigation time saved.
