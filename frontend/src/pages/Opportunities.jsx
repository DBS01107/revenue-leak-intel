import { useEffect, useMemo, useRef, useState } from 'react'
import { Area, Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from 'recharts'
import { Search } from 'lucide-react'
import * as api from '../api.js'
import {
  Button,
  ConfidenceBadge,
  EmptyState,
  EstimateTag,
  EstimateText,
  PageHeader,
  Segmented,
  Skeleton,
  Tooltip,
  chartPalette,
  formatFull,
  formatMoney,
  useAsync,
} from '../ui.jsx'

const PAGE_SIZE = 20
const CONFIDENCE_FILTERS = [
  { value: 'all', label: 'All' },
  { value: 'high', label: 'High' },
  { value: 'medium', label: 'Medium' },
  { value: 'low', label: 'Low' },
]
const SORT_OPTIONS = [
  { value: 'lost_revenue', label: 'Highest loss' },
  { value: 'lost_revenue_lower', label: 'Most certain first (lower bound)' },
  { value: 'flagged_days', label: 'Most flagged days' },
]
const TH = 'sticky top-0 z-10 border-b border-border bg-subtle px-4 h-10 text-xs font-medium text-muted'
const TD = 'border-b border-border px-4 h-12 align-middle'

const isTyping = (el) => el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable

function RangeBar({ est, max }) {
  const left = (est.lower / max) * 100
  const width = ((est.upper - est.lower) / max) * 100
  const dot = (est.value / max) * 100
  return (
    <div className="relative mt-1.5 h-1 w-full min-w-40 rounded-full bg-border" aria-hidden="true">
      <div className="absolute inset-y-0 rounded-full bg-loss" style={{ left: `${left}%`, width: `${width}%` }} />
      <div className="absolute top-1/2 size-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-loss ring-2 ring-surface" style={{ left: `${dot}%` }} />
    </div>
  )
}

function Toolbar({ q, onQ, searchRef, confidence, onConfidence, sort, onSort, count }) {
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <label className="relative block w-full sm:w-72">
            <span className="sr-only">Search store or SKU</span>
            <Search size={16} strokeWidth={1.75} aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
            <input
              ref={searchRef}
              type="search"
              value={q}
              onChange={(e) => onQ(e.target.value)}
              placeholder="Search store or SKU"
              className="h-9 w-full rounded-lg border border-border bg-surface pr-9 pl-9 text-sm text-text transition-colors duration-150 placeholder:text-muted hover:border-border-strong"
            />
            <kbd className="pointer-events-none absolute top-1/2 right-2 -translate-y-1/2 rounded-md border border-border px-1.5 font-mono text-[11px] leading-5 text-muted">
              /
            </kbd>
          </label>
          <Segmented label="Filter by confidence" options={CONFIDENCE_FILTERS} value={confidence} onChange={onConfidence} />
        </div>
        <div className="flex items-center gap-2">
          <label htmlFor="sort-select" className="text-[13px] text-muted">
            Sort by
          </label>
          <div className="relative">
            <select
              id="sort-select"
              value={sort}
              onChange={(e) => onSort(e.target.value)}
              className="h-9 cursor-pointer appearance-none rounded-lg border border-border bg-surface pr-8 pl-3 text-[13px] font-medium text-text transition-colors duration-150 hover:bg-subtle"
            >
              {SORT_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
          {sort === 'lost_revenue_lower' && (
            <Tooltip content="Most certain first orders by the low end of the range. It is not a better ranking.">
              <span tabIndex={0} aria-label="About the most certain first sort" className="grid size-8 place-items-center rounded-md text-muted">
                <span className="text-xs font-medium">i</span>
              </span>
            </Tooltip>
          )}
        </div>
      </div>
      {count != null && <p className="text-[13px] text-muted tabular-nums">{count} store-SKUs</p>}
    </div>
  )
}

function OpportunityRows({ items, onOpen, selected }) {
  const max = Math.max(...items.map((i) => i.lost_revenue.upper))
  return items.map((item) => {
    const isSelected = selected?.store_id === item.store_id && selected?.sku_id === item.sku_id
    return (
      <tr
        key={`${item.store_id}/${item.sku_id}`}
        onClick={() => onOpen({ store_id: item.store_id, sku_id: item.sku_id })}
        className="cursor-pointer transition-colors duration-150 hover:bg-subtle"
      >
        <td className={`${TD} relative hidden w-16 text-muted tabular-nums sm:table-cell ${isSelected ? 'before:absolute before:inset-y-0 before:left-0 before:w-0.5 before:bg-accent' : ''}`}>
          {item.rank}
        </td>
        <td className={TD}>
          <button type="button" className="rounded-md font-mono text-[12.5px] text-text">
            {item.store_id}/{item.sku_id}
          </button>
        </td>
        <td className={`${TD} min-w-52 text-right`}>
          <div className="flex flex-col items-end">
            <EstimateText est={item.lost_revenue} className="justify-end text-[13px]" />
            <RangeBar est={item.lost_revenue} max={max} />
          </div>
        </td>
        <td className={`${TD} hidden text-right text-[13px] text-text tabular-nums md:table-cell`}>{formatFull(item.flagged_days)}</td>
        <td className={TD}>
          <ConfidenceBadge level={item.confidence} reasons={item.confidence_reasons} />
        </td>
      </tr>
    )
  })
}

function SkeletonRows() {
  return Array.from({ length: 6 }, (_, i) => (
    <tr key={i}>
      <td colSpan={5} className={TD}>
        <Skeleton className="h-5 w-full" />
      </td>
    </tr>
  ))
}

export default function Opportunities({ dataset, selected, onOpen }) {
  const id = dataset.dataset_id
  const [sort, setSort] = useState('lost_revenue')
  const [q, setQ] = useState('')
  const [confidence, setConfidence] = useState('all')
  const [limit, setLimit] = useState(PAGE_SIZE)
  const searchRef = useRef(null)
  const list = useAsync(() => api.opportunities(id, sort), [id, sort])

  const view = useMemo(() => {
    if (!list.data) return null
    const needle = q.trim().toLowerCase()
    const filtered = list.data.filter((item) => {
      if (confidence !== 'all' && item.confidence !== confidence) return false
      return !needle || `${item.store_id} ${item.sku_id} ${item.store_id}/${item.sku_id}`.toLowerCase().includes(needle)
    })
    return { total: filtered.length, items: filtered.slice(0, limit) }
  }, [list.data, q, confidence, limit])

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== '/' || isTyping(e.target)) return
      e.preventDefault()
      searchRef.current?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const resetFilters = () => {
    setQ('')
    setConfidence('all')
    setLimit(PAGE_SIZE)
  }

  const changeFilter = (setter) => (value) => {
    setter(value)
    setLimit(PAGE_SIZE)
  }

  let body
  if (list.error) {
    body = <EmptyState title="Couldn't load opportunities" action={<Button variant="secondary" onClick={list.reload}>Try again</Button>} />
  } else if (view && view.total === 0) {
    body = (
      <EmptyState title="No store-SKUs match" action={<Button variant="secondary" onClick={resetFilters}>Clear filters</Button>}>
        Try a different search or confidence level.
      </EmptyState>
    )
  } else {
    body = (
      <>
        <div className="max-h-[65vh] overflow-auto">
          <table className="w-full border-separate border-spacing-0 text-[13px] leading-5">
            <thead>
              <tr className="text-left">
                <th scope="col" className={`${TH} hidden w-16 sm:table-cell`}>Rank</th>
                <th scope="col" className={TH}>Store / SKU</th>
                <th scope="col" className={`${TH} text-right`}>Lost revenue</th>
                <th scope="col" className={`${TH} hidden text-right md:table-cell`}>Flagged days</th>
                <th scope="col" className={TH}>Confidence</th>
              </tr>
            </thead>
            <tbody>{view ? <OpportunityRows items={view.items} onOpen={onOpen} selected={selected} /> : <SkeletonRows />}</tbody>
          </table>
        </div>
        {view && (
          <div className="flex flex-col items-center gap-3 border-t border-border px-4 py-4">
            <p className="text-[13px] text-muted tabular-nums">
              Showing {formatFull(view.items.length)} of {formatFull(view.total)}
            </p>
            {view.items.length < view.total && (
              <Button variant="secondary" onClick={() => setLimit((n) => n + PAGE_SIZE)}>
                Load more
              </Button>
            )}
          </div>
        )}
      </>
    )
  }

  return (
    <>
      <PageHeader title="Opportunities" subtitle="Store-SKUs ranked by estimated lost revenue. Open a row for its daily detail." />
      <Toolbar
        q={q}
        onQ={changeFilter(setQ)}
        searchRef={searchRef}
        confidence={confidence}
        onConfidence={changeFilter(setConfidence)}
        sort={sort}
        onSort={changeFilter(setSort)}
        count={view ? view.total : null}
      />
      <div className="overflow-hidden rounded-xl border border-border bg-surface" aria-busy={!view && !list.error}>
        {body}
      </div>
    </>
  )
}

function Mini({ label, children, footer }) {
  return (
    <div className="flex min-w-0 flex-col gap-2 p-4">
      <p className="text-xs leading-4 font-medium text-muted">{label}</p>
      <div className="text-xl leading-7 font-semibold text-text tabular-nums">{children}</div>
      {footer}
    </div>
  )
}

function DayTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null
  const day = payload[0].payload
  return (
    <div className="rounded-lg border border-border-strong bg-surface px-3 py-2 text-xs leading-5 text-text shadow-pop">
      <p className="mb-1 font-medium">{label}</p>
      <p className="tabular-nums">Units sold {formatFull(day.units)}</p>
      <p className="tabular-nums">End-of-day stock {formatFull(day.stock)}</p>
      {day.flagged && <p className="tabular-nums text-loss">Stock ran out; lost units {formatFull(day.lost)} (estimate)</p>}
    </div>
  )
}

function shortDate(iso) {
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' })
}

function DailyChart({ days }) {
  const c = chartPalette()
  const rows = days.map((d) => ({
    label: shortDate(d.date),
    units: d.units_sold,
    stock: d.on_hand_end_of_day,
    lost: d.est_lost_units,
    flagged: d.flagged,
  }))
  const top = Math.max(1, ...rows.map((r) => Math.max(r.units, r.stock)))
  const bands = rows.map((r) => ({ ...r, band: r.flagged ? top : 0 }))
  const tick = { fill: c.muted, fontSize: 11 }
  return (
    <ResponsiveContainer width="100%" height="100%">
      <ComposedChart data={bands} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <CartesianGrid vertical={false} stroke={c.border} strokeDasharray="3 3" />
        <XAxis dataKey="label" tickLine={false} axisLine={false} minTickGap={28} tick={tick} />
        <YAxis tickLine={false} axisLine={false} width={40} allowDecimals={false} tick={tick} />
        <ChartTooltip cursor={{ fill: c.border, fillOpacity: 0.4 }} content={<DayTooltip />} />
        <Area type="step" dataKey="band" stroke="none" fill={c.lossSoft} fillOpacity={1} isAnimationActive={false} />
        <Bar dataKey="units" fill={c.borderStrong} radius={[2, 2, 0, 0]} maxBarSize={10} isAnimationActive={false} />
        <Line type="linear" dataKey="stock" stroke={c.accent} strokeWidth={1.5} dot={false} isAnimationActive={false} />
      </ComposedChart>
    </ResponsiveContainer>
  )
}

export function OpportunityDetail({ datasetId, store, sku }) {
  const detail = useAsync(() => api.opportunity(datasetId, store, sku), [datasetId, store, sku])

  if (detail.error) {
    return <EmptyState title="Couldn't load this store-SKU" action={<Button variant="secondary" onClick={detail.reload}>Try again</Button>} />
  }
  if (!detail.data) {
    return (
      <div className="flex flex-col gap-6" aria-busy="true">
        <Skeleton className="h-6 w-40" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    )
  }

  const d = detail.data
  const reasons = d.confidence_reasons.length ? d.confidence_reasons.map((r) => r.replace(/_/g, ' ')).join(', ') : 'No concerns flagged.'

  return (
    <div className="flex flex-col divide-y divide-border [&>*]:py-6 [&>:first-child]:pt-0 [&>:last-child]:pb-0">
      <div className="flex flex-col gap-2">
        <div>
          <ConfidenceBadge level={d.confidence} reasons={d.confidence_reasons} />
        </div>
        <p className="text-[13px] leading-5 text-muted">Confidence reasons: {reasons}</p>
      </div>

      <div className="grid divide-y divide-border rounded-xl border border-border sm:grid-cols-3 sm:divide-x sm:divide-y-0">
        <Mini
          label="Lost revenue"
          footer={
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted tabular-nums">
              {formatMoney(d.lost_revenue.lower)} to {formatMoney(d.lost_revenue.upper)} <EstimateTag />
            </p>
          }
        >
          {formatMoney(d.lost_revenue.value)}
        </Mini>
        <Mini
          label="Lost units"
          footer={
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted tabular-nums">
              {formatFull(d.lost_units.lower)} to {formatFull(d.lost_units.upper)} <EstimateTag />
            </p>
          }
        >
          {formatFull(d.lost_units.value)}
        </Mini>
        <Mini label="Flagged days" footer={<p className="text-xs text-muted">Days with zero end-of-day stock</p>}>
          {formatFull(d.flagged_days)}
        </Mini>
      </div>

      <section className="flex flex-col gap-4">
        <div>
          <h3 className="text-[15px] leading-[22px] font-semibold text-text">Daily stock and sales</h3>
          <p className="mt-1 text-[13px] leading-5 text-muted">
            Bars show units sold, the line shows end-of-day stock, and shaded days ran out of stock.
          </p>
        </div>
        <div className="h-64 w-full">
          <DailyChart days={d.days} />
        </div>
      </section>

      <p className="rounded-lg bg-subtle p-4 text-sm leading-[22px] text-text">
        Check whether zero end-of-day stock is planned sell-through before treating it as a leak.
      </p>
    </div>
  )
}
