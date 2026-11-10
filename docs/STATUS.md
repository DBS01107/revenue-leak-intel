# Atlas status: what is validated and what is not

*Plain-language page for the report and outreach. Every statement points to the section of
[FINDINGS.md](FINDINGS.md) or the decision in [DECISIONS.md](DECISIONS.md) that backs it.
Last updated after M13. If this page and FINDINGS disagree, FINDINGS is right: fix this page.*

## In one paragraph

Atlas estimates how much revenue a retailer lost because products were out of stock, with an
honest range around each number, and ranks where to look first. **All accuracy results so far come
from simulated stores, where we know the true answer. We have not yet tested on a real retailer's
data.** So every number below is evidence that the method works in a controlled setting, not
evidence about any real business.

## Research questions

| # | Question | Status | Plain reading | Where |
|---|---|---|---|---|
| Primary | Can lost revenue be estimated accurately with honest ranges from daily data? | Partly shown, simulation only | Totals are close (typically 5% low); single product-store figures are noisier; slow sellers are worst | FINDINGS s1, s6; D16 |
| RQ1 | Does accounting for stockouts beat naive averaging? | **Supported in simulation** | Naive methods understate lost sales by about 35%; the chosen method by about 5% | FINDINGS s1 |
| RQ2 | Are the ranges honest? | Measured, then repaired provisionally | Raw ranges were too narrow (a 90% range covered about 82%); we widened them. The fix was tuned on the same simulator, so it must be re-fitted on real data | FINDINGS s6; D16 |
| RQ3 | Does uncertainty-aware ranking beat naive ranking? | **Tested, not supported** | Ranking by the plain estimate captured the most revenue. Ranking by "safest lower bound" or by shrunk estimates did worse in all four scenarios. Counting stockout days is far worse than estimating | FINDINGS s10; D28 |
| RQ4 | Does the ranking match what operators actually act on? | **Not tested** | Needs interviews or pilot data | none yet |

## What we can say today

- On simulated stores, the method finds most of the revenue lost to stockouts, typically
  understating it by about 5%, far better than naive methods (about 35% understated).
- Ranking store-product pairs by estimated lost revenue captures 88 to 95% of what a perfect
  ranking would, in simulation. Counting stockout days captures 41 to 50%.
- The system never invents numbers: missing data stays "unknown", causes we do not measure are
  shown as "not assessed" (never as zero), and uploads are labelled simulated or real.
- On one public retail dataset (FreshRetailNet-50K) the method runs and the ordering between
  methods matches simulation. That check is descriptive only: that dataset has no ground truth.

## What we must not say yet

- Any rupee or dollar figure as real-world loss. Simulated figures are demonstrations.
- "X% of the revenue drop is caused by Y" for any cause other than stockouts. Other causes
  (promotions, pricing, supply, demand shifts) are listed as **not assessed**.
- That the ranges are exactly 90%. The label is "provisional" until re-fitted on partner data.
- That "lower bound" ranking is safer or better. Simulation shows it is worse for capturing revenue.
- Any forecast confidence figure. We have no calibrated forecasting model.

## Not done, and why

| Item | Why it is not done |
|---|---|
| Real retailer data | No partner yet; outreach is owned by the business teammates (see [PARTNER_DATA_REQUEST.md](PARTNER_DATA_REQUEST.md)) |
| Other revenue-loss causes | Each one needs a method that passes simulation tests first (D24). Store-wide dips are detected about 69% of the time against a 70% bar we set in advance, so the gate stays closed (D26) |
| Customer behaviour (switching brands, churn) | Needs customer-level data; outside the current data contract (D2) |
| Recommendations and forecasts | Out of v1; Atlas supports decisions, it does not act (D3) |

## How the demo story maps to reality

The draft product story describes a chain-wide Monday dashboard. Honest mapping:

| In the story | Today |
|---|---|
| "Revenue lost to stockouts in a region, by product" | **Built**, on simulated or uploaded data |
| Percentage split of all loss drivers | **Not buildable yet**: only stockouts are quantified |
| Promotion cannibalisation, customer migration | **Future cause modules**; need new methods and, for migration, customer data |
| "What should I do tomorrow" actions | Suggested actions exist as text only; no quantified recommendation engine |
| Forecast with a confidence figure | **Not built** |
| Weekly "what changed" alerts | Experimental, not served (D26) |
| Gen AI and RAG | **Initial version built; the API serves a cited summary (`/explanation`) and the Overview shows it** (D29, D30, D31). Default wording is a fixed template; a language model can write it instead (opt-in, off by default). Every sentence is checked against the facts either way. A real model (gpt-oss-120b) was run 10 times on one demo dataset: 9 runs passed the checks, but reading them found one misreading the checks had allowed (store-SKU days written as days), so the pre-registered reliability bar (D33) was missed and the checks were tightened again. The model's text said nothing the template does not. The checks catch the misreadings we have seen, not every possible one, so model-written text carries its source label and the fixed template remains the default. The docs search returns passages, not generated answers |

## When this page changes

Update it whenever a result is added to FINDINGS, a decision changes status, or real data arrives.
