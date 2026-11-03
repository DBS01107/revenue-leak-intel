# Dataset assessment (D4 benchmark track)

Purpose: find public data that can test **method validity** on non-simulated data (D4). Partner
data tests product validity and is separate. Status: assessed 2026-11-01. Only facts marked
*verified* were read from the source cited; everything else is marked *not verified*.

## Result in one paragraph

The only public dataset we found that carries **verified stockout labels** is
FreshRetailNet-50K (FRN). It is perishables, hourly, 90-day series, with normalised sales and
no prices or on-hand quantities. It can test whether our daily method behaves sensibly on
real demand and real stockouts, and it can test two of our assumptions directly (stockout
timing and intraday arrivals). It cannot give a true "lost revenue" number, because nobody
observed the demand that was lost. We found no public non-perishable dataset with stockout
labels; that is a search result, not proof that none exists.

## FreshRetailNet-50K

| Item | Finding | Source |
|---|---|---|
| What | Stockout-annotated censored demand dataset for fresh retail (Dingdong Ltd.), paper arXiv:2505.16319 | verified (arXiv abstract page) |
| Size | 50,000 store-product 90-day series; 898 stores, 18 cities; 4,500,000 train rows + 350,000 eval rows | verified (dataset card; the card says 865 SKUs, the paper says 863: the two disagree) |
| Stockout truth | Hourly out-of-stock status, "verified stockout labels at hourly resolution"; about 20% organically occurring stockout data | verified (dataset card and paper) |
| Licence | CC BY 4.0, "ready for commercial/non-commercial use"; the card tells users to check fitness for their purpose | verified on a Hugging Face duplicate (`sky5268/FreshRetailNet-50K`) of the official `Dingdong-Inc/FreshRetailNet-50K` card; re-check on the official page before citing |
| Fields | city_id, store_id, management_group_id, three category ids, product_id, dt, sale_amount, hours_sale (24 values), stock_hour6_22_cnt, hours_stock_status (24 values), discount, holiday_flag, activity_flag, precpt, avg_temperature, avg_humidity, avg_wind_level | verified (dataset card) |
| Normalisation | sale_amount and hours_sale are "after global normalization (multiplied by a specific coefficient)": the coefficient is not given | verified |
| Not provided | No price, no revenue, no on-hand quantity, no unit cost | verified by absence from the field list |
| Encoding of hours_stock_status | The card says "hourly out-of-stock status" and does not say which value means out of stock, nor whether the 6:00-22:00 window includes hour 22 | **not verified**: the adapter infers both from `stock_hour6_22_cnt` and refuses if it cannot |

### Fit with the Atlas contract

| Contract field | FRN | Treatment (reported as assumptions by the adapter) |
|---|---|---|
| store_id, sku_id, date | store_id, product_id, dt | direct |
| units_sold | sale_amount (normalised, maybe non-integer) | direct; dispersion estimates are on a different scale than count data |
| net_revenue, list_price | none | list_price = 1.0, revenue in normalised units |
| discount_pct, promo_flag | discount (1.0 = no discount) | discount_pct = 1 - discount, clipped |
| on_hand_end_of_day | none | 0/1 proxy from hourly status (0 = out of stock at close) |
| in_stock_fraction | derived from hourly status | hours before the first out-of-stock hour / window hours |

### What it can and cannot show

Can: whether the estimator ladder orders sensibly on real demand; how big the flagged share and
the estimated loss are; whether uniform intra-day arrivals (the `fraction_aware` assumption) hold
on real data (the profile compares the real cumulative intraday share with the uniform line); how
sensitive results are to the detection rule (`closing_oos` vs `any_oos`).

Cannot: measure bias or interval coverage (no ground truth for lost demand); say anything about
durables; support revenue statements. A masking experiment (take fully-in-stock days, impose a
synthetic stockout on real demand, score against the real value) would give a truth-based test
on real demand; its synthetic censoring is a design choice and would be reported as such.

## Other candidates (not assessed in depth)

| Dataset | What we verified | What we did not verify |
|---|---|---|
| M5 (Walmart) | The FRN paper states M5 lacks censoring indicators and treats zero sales as no demand; an M5 uncertainty paper (arXiv:2107.06675) notes that some zero-sales days are probably stock-outs or displacement | licence terms, field list, any stock data |
| Corporacion Favorita | The FRN paper states it lacks censoring indicators | licence terms, field list |
| Dunnhumby | nothing | everything |
| UCI Online Retail | nothing | everything |

Without stockout labels these can only be used by inferring stockouts from zero-sales runs,
which is the weakest form of evidence and would mostly test the detection rule, not the
estimator. We have not done that, and recommend not doing it before the FRN profile is in.

## Reproduce

```
python -m atlas.ingest.frn profile data/frn/train.parquet --n-stores 20
python -m atlas.ingest.frn run data/frn/train.parquet --n-stores 20 --detect closing_oos
```

The adapter has been tested only on a synthetic frame with the published schema
(`tests/test_frn.py`). It has not been run on the real file.
