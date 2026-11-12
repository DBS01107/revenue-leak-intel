const DAY = 86400000
const MARGIN_RATE = 0.2824

const delay = () => new Promise((resolve) => setTimeout(resolve, 400 + Math.random() * 300))

function rng(seed) {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

const est = (value, lower, upper) => ({
  value: Math.round(value),
  sd: (upper - lower) / 3.29,
  lower: Math.round(lower),
  upper: Math.round(upper),
  interval_level: 0.9,
  interval_basis: 'normal_provisional',
})

const DATASET = {
  dataset_id: 'demo-baseline',
  name: 'Simulated retail demo',
  is_synthetic: true,
  tier: 3,
  n_stores: 5,
  n_skus: 50,
  start_date: '2025-01-01',
  end_date: '2025-12-31',
  n_rows: 91250,
}

const SUMMARY = {
  period: { start: '2025-01-01', end: '2025-12-31' },
  observed_revenue: 1730246,
  lost_units: est(6649, 5536, 7762),
  lost_revenue: est(116027, 96459, 135594),
  lost_margin: est(32769, 27236, 38303),
  flagged_days: 7582,
  series_count: 250,
  series_with_stockouts: 233,
  low_confidence_revenue_share: 0.0641,
  caveats: [
    'Synthetic data: figures are not real-world revenue impact.',
    'Lost revenue is an estimate of demand that went unserved because stock ran out; it is not a measured quantity.',
  ],
}

function weeklySeries() {
  const rand = rng(7)
  const start = Date.UTC(2025, 0, 1)
  return Array.from({ length: 52 }, (_, i) => {
    const season = Math.sin((2 * Math.PI * i) / 52 - 1.2)
    const observed = 33000 + 4500 * season + (rand() - 0.5) * 3000
    const lost = 2230 + (rand() - 0.5) * 900
    return {
      period_start: new Date(start + i * 7 * DAY).toISOString().slice(0, 10),
      observed_revenue: Math.round(observed),
      lost_revenue: est(lost, lost * 0.83, lost * 1.17),
      flagged_days: Math.round(lost / 15.3),
    }
  })
}

function buildTimeseries(granularity) {
  const weeks = weeklySeries()
  if (granularity !== 'month') return { points: weeks }
  const byMonth = new Map()
  for (const week of weeks) {
    const key = `${week.period_start.slice(0, 7)}-01`
    const month = byMonth.get(key) || { period_start: key, observed_revenue: 0, lost: 0, lower: 0, upper: 0, flagged_days: 0 }
    month.observed_revenue += week.observed_revenue
    month.lost += week.lost_revenue.value
    month.lower += week.lost_revenue.lower
    month.upper += week.lost_revenue.upper
    month.flagged_days += week.flagged_days
    byMonth.set(key, month)
  }
  return {
    points: [...byMonth.values()].map((m) => ({
      period_start: m.period_start,
      observed_revenue: m.observed_revenue,
      lost_revenue: est(m.lost, m.lower, m.upper),
      flagged_days: m.flagged_days,
    })),
  }
}

const LEAKAGE = {
  mechanisms: [
    {
      mechanism_id: 'stockout',
      name: 'Stockouts',
      description: 'Sales lost because stock ran out before demand was served.',
      status: 'quantified',
      lost_revenue: SUMMARY.lost_revenue,
      lost_units: SUMMARY.lost_units,
      flagged_days: SUMMARY.flagged_days,
      series_with_stockouts: SUMMARY.series_with_stockouts,
      suggested_actions: [
        'Review the highest-ranked store-SKUs under Opportunities first: check replenishment timing, safety stock and supplier reliability.',
        'Treat low-confidence items as leads to verify, not as amounts to book.',
        'Check whether zero end-of-day stock is planned sell-through (for example short shelf-life items) before treating it as a leak.',
      ],
    },
    ...[
      ['promo_price', 'Promotion and price effects'],
      ['assortment', 'Assortment changes'],
      ['supply', 'Receiving and supply failures'],
      ['demand_shift', 'General demand shift'],
    ].map(([mechanism_id, name]) => ({
      mechanism_id,
      name,
      status: 'not_assessed',
      reason: 'Atlas has no method that passed testing for this cause yet.',
    })),
  ],
}

const FACTS = [
  { id: 'F1', kind: 'bool', value: true, note: 'dataset is simulated', estimate: false },
  { id: 'F2', kind: 'date', value: '2025-01-01', note: 'first day', estimate: false },
  { id: 'F3', kind: 'date', value: '2025-12-31', note: 'last day', estimate: false },
  { id: 'F4', kind: 'money', value: 1730246.29, note: 'revenue actually observed', estimate: false },
  { id: 'F5', kind: 'money', value: 116026.98, note: 'estimated revenue lost to stockouts', estimate: true },
  { id: 'F6', kind: 'money', value: 96459.49, note: 'lower end of the 90% range', estimate: true },
  { id: 'F7', kind: 'money', value: 135594.48, note: 'upper end of the 90% range', estimate: true },
  { id: 'F8', kind: 'share', value: 0.9, note: 'probability level of the range', estimate: false },
  { id: 'F9', kind: 'count', value: 250, note: 'store-SKUs in the dataset', estimate: false },
  { id: 'F10', kind: 'count', value: 3, note: 'store-SKUs in the top group', estimate: false },
  { id: 'F11', kind: 'money', value: 22093.18, note: 'estimated loss held by the top 3 store-SKUs', estimate: true },
  { id: 'F12', kind: 'count', value: 7582, note: 'store-SKU days flagged for stockouts', estimate: false },
  { id: 'F13', kind: 'share', value: 0.0628, note: 'estimated loss as a share of revenue without stockouts', estimate: true },
  { id: 'F14', kind: 'share', value: 0.0641, note: 'share of lost revenue in low-confidence items', estimate: true },
  { id: 'F15', kind: 'count', value: 233, note: 'store-SKUs with at least one stockout', estimate: false },
  { id: 'F16', kind: 'share', value: 0.1904, note: 'combined share held by the top 3 store-SKUs', estimate: true },
  { id: 'F17', kind: 'label', value: 'S004/K0031', note: 'top-ranked store-SKU', estimate: false },
  { id: 'F18', kind: 'money', value: 7903.18, note: 'estimated lost revenue', estimate: true },
  { id: 'F19', kind: 'money', value: 6026.11, note: 'lower end of its 90% range', estimate: true },
  { id: 'F20', kind: 'money', value: 9780.25, note: 'upper end of its 90% range', estimate: true },
  { id: 'F21', kind: 'count', value: 67, note: 'flagged days', estimate: false },
  { id: 'F22', kind: 'label', value: 'high', note: 'confidence', estimate: false },
  { id: 'F23', kind: 'label', value: 'no concerns', note: 'confidence reasons', estimate: false },
  { id: 'F39', kind: 'label', value: 'Promotion and price effects', note: 'cause, not assessed', estimate: false },
  { id: 'F40', kind: 'label', value: 'Assortment changes', note: 'cause, not assessed', estimate: false },
  { id: 'F41', kind: 'label', value: 'Receiving and supply failures', note: 'cause, not assessed', estimate: false },
  { id: 'F42', kind: 'label', value: 'General demand shift', note: 'cause, not assessed', estimate: false },
]

const EXPLANATION = {
  source: 'template',
  fallback_reason: null,
  sentences: [
    { text: 'This is simulated data: the figures are demonstrations, not real-world revenue impact.', cites: ['F1'] },
    {
      text: 'Between 2025-01-01 and 2025-12-31, estimated revenue lost to stockouts was 116,027 (a 90% range of 96,459 to 135,594), in the dataset\u2019s currency.',
      cites: ['F2', 'F3', 'F5', 'F6', 'F7', 'F8'],
    },
    {
      text: 'This is an estimate, not a measured amount: about 6.3% of what revenue would have been without stockouts, against 1,730,246 observed.',
      cites: ['F4', 'F13'],
    },
    {
      text: 'The top 3 store-SKUs hold an estimated 19.0% of that loss; stockouts were flagged on 7,582 store-SKU days across 233 of 250 store-SKUs.',
      cites: ['F9', 'F10', 'F11', 'F12', 'F15', 'F16'],
    },
    {
      text: 'S004/K0031: estimated 7,903 lost (range 6,026 to 9,780), 67 flagged days, confidence high (no concerns).',
      cites: ['F17', 'F18', 'F19', 'F20', 'F21', 'F22', 'F23'],
    },
    {
      text: 'Low-confidence items make up an estimated 6.4% of the lost revenue; treat them as leads to verify, not amounts to book.',
      cites: ['F14'],
    },
    {
      text: 'These causes are not assessed, and are not counted as zero: Promotion and price effects, Assortment changes, Receiving and supply failures, General demand shift.',
      cites: ['F39', 'F40', 'F41', 'F42'],
    },
  ],
  facts: FACTS,
}

const STORES = ['S001', 'S002', 'S003', 'S004', 'S005']
const SKUS = Array.from({ length: 50 }, (_, i) => `K${String(i + 1).padStart(4, '0')}`)

const FIXED_TOP = [
  { store_id: 'S004', sku_id: 'K0031', value: 7903, lower: 6026, upper: 9780, flagged: 67, confidence: 'high', reasons: [] },
  { store_id: 'S003', sku_id: 'K0047', value: 7123, lower: 5388, upper: 8858, flagged: 139, confidence: 'high', reasons: [] },
  { store_id: 'S002', sku_id: 'K0003', value: 7067, lower: 5212, upper: 8921, flagged: 86, confidence: 'high', reasons: [] },
]

const unitPrice = (skuId) => 8 + ((Number(skuId.slice(1)) * 7) % 40)

function makeItem({ store_id, sku_id, value, lower, upper, flagged, confidence, reasons }) {
  const price = unitPrice(sku_id)
  return {
    store_id,
    sku_id,
    flagged_days: flagged,
    lost_units: est(value / price, lower / price, upper / price),
    lost_revenue: est(value, lower, upper),
    lost_margin: est(value * MARGIN_RATE, lower * MARGIN_RATE, upper * MARGIN_RATE),
    confidence,
    confidence_reasons: reasons,
  }
}

function buildItems() {
  const rand = rng(42)
  const pairs = []
  for (const s of STORES) for (const k of SKUS) pairs.push([s, k])
  for (let i = pairs.length - 1; i > 0; i--) {
    const j = Math.floor(rand() * (i + 1))
    ;[pairs[i], pairs[j]] = [pairs[j], pairs[i]]
  }
  const taken = new Set(FIXED_TOP.map((f) => `${f.store_id}/${f.sku_id}`))
  const generated = pairs
    .filter(([s, k]) => !taken.has(`${s}/${k}`))
    .slice(0, 230)
    .map(([store_id, sku_id]) => {
      const r = rand()
      const confidence = r < 0.8 ? 'high' : r < 0.93 ? 'medium' : 'low'
      const value = 10 + 6800 * Math.pow(rand(), 15)
      const width = confidence === 'high' ? 0.15 + rand() * 0.1 : confidence === 'medium' ? 0.28 + rand() * 0.08 : 0.4 + rand() * 0.1
      const flagged = Math.max(2, Math.round(value / 55 + rand() * 12))
      const reasons =
        confidence === 'medium'
          ? [flagged < 25 ? 'few_flagged_days' : 'wide_interval']
          : confidence === 'low'
            ? ['slow_mover', 'wide_interval']
            : []
      return makeItem({ store_id, sku_id, value, lower: value * (1 - width), upper: value * (1 + width), flagged, confidence, reasons })
    })
  const fixed = FIXED_TOP.map(makeItem)
  return [...fixed, ...generated.sort((a, b) => b.lost_revenue.value - a.lost_revenue.value)].map((item, i) => ({ rank: i + 1, ...item }))
}

const ITEMS = buildItems()

const SORTERS = {
  lost_revenue: (i) => i.lost_revenue.value,
  lost_revenue_lower: (i) => i.lost_revenue.lower,
  flagged_days: (i) => i.flagged_days,
}

function dailyDetail(item) {
  const rand = rng(Number(item.sku_id.slice(1)) * 31 + Number(item.store_id.slice(1)) * 997 + 1)
  const base = 4 + rand() * 10
  const start = Date.UTC(2025, 9, 3)
  let onHand = Math.round(20 + rand() * 40)
  return Array.from({ length: 90 }, (_, i) => {
    if (i % 10 === 0) onHand += Math.round(base * 10 * (0.85 + rand() * 0.3))
    const demand = Math.max(0, Math.round(base + (rand() - 0.5) * base * 1.2))
    const sold = Math.min(demand, onHand)
    onHand -= sold
    return {
      date: new Date(start + i * DAY).toISOString().slice(0, 10),
      units_sold: sold,
      on_hand_end_of_day: onHand,
      flagged: onHand === 0,
      est_lost_units: onHand === 0 ? demand - sold : 0,
    }
  })
}

export async function datasets() {
  await delay()
  return [DATASET]
}

export async function summary() {
  await delay()
  return SUMMARY
}

export async function timeseries(granularity) {
  await delay()
  return buildTimeseries(granularity)
}

export async function leakage() {
  await delay()
  return LEAKAGE
}

export async function explanation() {
  await delay()
  return EXPLANATION
}

export async function opportunities(sort) {
  await delay()
  const key = SORTERS[sort] || SORTERS.lost_revenue
  const items = [...ITEMS].sort((a, b) => key(b) - key(a))
  return { total: items.length, items }
}

export async function opportunity(store, sku) {
  await delay()
  const item = ITEMS.find((i) => i.store_id === store && i.sku_id === sku)
  if (!item) throw new Error('Opportunity not found.')
  return { ...item, days: dailyDetail(item) }
}

export async function quality(datasetId) {
  await delay()
  if (datasetId === DATASET.dataset_id) return { tier: 3, ok: true, errors: [], warnings: [] }
  return { tier: 1, ok: true, errors: [], warnings: ['Checks were not run: this upload is a preview.'] }
}
