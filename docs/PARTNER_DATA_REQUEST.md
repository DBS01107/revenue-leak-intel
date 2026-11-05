# Atlas: data request for a pilot retailer (draft v0.1, for the outreach team)

Purpose: we estimate sales lost because products were out of stock, with an honest range, so
operators can see which store-SKUs to fix first. This sheet lists what we need and what to ask.
Have a faculty mentor or the college check any data-sharing terms before files are sent.

## 1. What we need (one row per store, SKU and day)

| Field | Needed? | Notes |
|---|---|---|
| store id, SKU id, date | Required | IDs may be anonymised (hashed) if the retailer prefers |
| units sold, net revenue | Required | Net of discounts and returns; say which |
| end-of-day stock on hand | **Required for estimates** | Without it we cannot detect stockouts |
| list/regular price, promo flag, discount % | Strongly preferred | Else we derive price from sales and assume no promos |
| in-assortment flag | Preferred | Delisted or seasonal items must not count as "out of stock" |
| units received (deliveries) | Optional | Lets us separate supply failures from ordering issues later |
| unit cost | Optional | Needed only for lost margin (otherwise we report revenue only) |
| in-stock share of the day | Optional | Rare; improves timing of sell-outs |

## 2. How much

- Best: 12+ months of daily history (we need to see a full yearly cycle); minimum useful: about 6 months.
- 3 or more stores, and at least 50 SKUs per store, general retail (not perishables, for now).
- One flat CSV is fine; Excel exports work if saved as CSV (semicolon-separated files with decimal commas are fine; we detect the format and ask if it is unclear). We map column names, so the retailer need not rename anything. If only a transaction (sales line) export is easy, that works for tier 1: we sum the lines into days.

## 3. Questions to ask (the answers change how we read the data)

1. If a store-SKU-day has no row, does that mean no sales, or that data is missing?
2. When is "end-of-day stock" captured (closing time, midnight, next morning)?
3. Were there store closures, renovations or holidays? Please list the dates.
4. How are returns and negative quantities recorded?
5. Do SKUs get delisted or replaced? Can we get the dates a SKU entered and left the range?
6. Is stock ever negative, or adjusted manually (shrinkage, stock counts)?
7. What is the currency, and is revenue tax-inclusive?
8. What time zone are the dates in?
9. Which promotions ran, and did they include shelf-ready displays or leaflets?

## 4. What we do with it and give back

- Data is used only for the pilot analysis, stored locally, and deleted on request (`DELETE /v1/datasets/{id}`).
- In return: a ranked list of store-SKUs with estimated lost revenue and a range, and an
  honest note on which estimates are low-confidence. Estimates are not guaranteed figures.

## 5. Example rows (CSV)

    store_code,item,business_date,qty,net_sales,closing_stock
    S01,A1001,2025-01-01,4,38.00,12
    S01,A1001,2025-01-02,5,47.50,7
    S01,A1001,2025-01-03,7,66.50,0
