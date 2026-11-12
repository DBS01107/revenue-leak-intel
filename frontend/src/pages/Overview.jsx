import { useState } from 'react'
import { Area, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from 'recharts'
import { ChevronDown } from 'lucide-react'
import * as api from '../api.js'
import {
  Badge,
  Button,
  Card,
  ConfidenceBadge,
  EmptyState,
  EstimateTag,
  EstimateText,
  PageHeader,
  SectionTitle,
  Segmented,
  Skeleton,
  Stat,
  Tooltip,
  chartPalette,
  formatCompact,
  formatFull,
  formatFullMoney,
  formatMoney,
  formatShare,
  useAsync,
} from '../ui.jsx'

const GRANULARITY = [
  { value: 'week', label: 'Week' },
  { value: 'month', label: 'Month' },
]

const footerText = (source) =>
  source === 'llm'
    ? 'Written with a language model; every sentence was checked against the figures below.'
    : 'Written by Atlas from the figures below, not by a language model.'

const captionText = (source) => (source === 'llm' ? 'Written with a language model' : 'Written by Atlas from the figures below')

const KPI_CELL = [
  'border-border',
  'border-border border-t sm:border-t-0 sm:border-l lg:border-t-0 lg:border-l',
  'border-border border-t sm:border-l-0 sm:border-t lg:border-t-0 lg:border-l',
  'border-border border-t sm:border-l sm:border-t lg:border-t-0 lg:border-l',
]

function formatFact(fact) {
  if (fact.kind === 'bool') return fact.value ? 'Yes' : 'No'
  if (fact.kind === 'share') return formatShare(fact.value)
  if (fact.kind === 'money') return formatMoney(fact.value)
  if (fact.kind === 'count') return formatCompact(fact.value)
  return String(fact.value)
}

function formatPeriod(iso, granularity) {
  const options = granularity === 'month' ? { month: 'short', year: '2-digit' } : { month: 'short', day: 'numeric' }
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString('en-US', { ...options, timeZone: 'UTC' })
}

function ErrorState({ title, onRetry }) {
  return (
    <Card>
      <EmptyState title={title} action={<Button variant="secondary" onClick={onRetry}>Try again</Button>} />
    </Card>
  )
}

function CiteMarker({ cites, factsById }) {
  const facts = cites.map((id) => factsById.get(id)).filter(Boolean)
  if (facts.length === 0) return null
  return (
    <Tooltip
      content={
        <span className="flex flex-col gap-1">
          {facts.map((f) => (
            <span key={f.id} className="block">
              <span className="font-medium">{f.note}</span>
              {f.estimate && <span className="text-muted"> (estimate)</span>}: {formatFact(f)}
            </span>
          ))}
        </span>
      }
    >
      <span
        tabIndex={0}
        className="ml-0.5 align-super font-mono text-[11px] leading-none text-muted transition-colors duration-150 hover:text-accent"
      >
        [{cites.map((id) => id.replace(/^F/, '')).join(', ')}]
      </span>
    </Tooltip>
  )
}

function FactsTable({ facts }) {
  return (
    <div className="mt-3 overflow-x-auto rounded-lg border border-border">
      <table className="w-full text-left text-[13px] leading-5">
        <thead className="bg-subtle">
          <tr>
            <th scope="col" className="px-3 py-2 text-xs font-medium text-muted">ID</th>
            <th scope="col" className="px-3 py-2 text-xs font-medium text-muted">Fact</th>
            <th scope="col" className="px-3 py-2 text-right text-xs font-medium text-muted">Value</th>
          </tr>
        </thead>
        <tbody>
          {facts.map((f) => (
            <tr key={f.id} className="border-t border-border">
              <td className="px-3 py-2 font-mono text-[12px] text-muted">{f.id}</td>
              <td className="px-3 py-2 text-text">
                {f.note}
                {f.estimate && <span className="text-muted"> (estimate)</span>}
              </td>
              <td className="px-3 py-2 text-right text-text tabular-nums">{formatFact(f)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function SummaryCard({ state }) {
  const { data, loading, error } = state
  const [open, setOpen] = useState(false)
  if (error) return null
  if (loading || !data) {
    return (
      <Card aria-busy="true">
        <Skeleton className="mb-4 h-5 w-24" />
        <div className="flex flex-col gap-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-4 w-full" />
          ))}
        </div>
      </Card>
    )
  }
  const factsById = new Map(data.facts.map((f) => [f.id, f]))
  return (
    <Card>
      <SectionTitle
        title="Summary"
        caption={
          <Tooltip content={footerText(data.source)}>
            <span tabIndex={0}>{captionText(data.source)}</span>
          </Tooltip>
        }
      />
      <div className="flex flex-col gap-3">
        {data.sentences.map((s) => (
          <p key={s.text} className="max-w-[68ch] text-[15px] leading-[26px] text-text">
            {s.text} <CiteMarker cites={s.cites} factsById={factsById} />
          </p>
        ))}
      </div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="mt-5 inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md px-2 text-[13px] font-medium text-muted transition-colors duration-150 hover:bg-subtle hover:text-text"
      >
        {open ? 'Hide facts' : 'Show facts'}
        <ChevronDown size={16} strokeWidth={1.75} aria-hidden="true" className={`transition-transform duration-150 ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && <FactsTable facts={data.facts} />}
    </Card>
  )
}

function KpiStrip({ state }) {
  const { data: s, error, reload } = state
  if (error) return <ErrorState title="Couldn't load the summary" onRetry={reload} />
  const lostShare = s ? s.lost_revenue.value / (s.observed_revenue + s.lost_revenue.value) : null
  const affectedShare = s ? s.series_with_stockouts / s.series_count : 0
  const cells = [
    {
      label: 'Estimated lost revenue',
      value: s ? (
        <span title={formatFullMoney(s.lost_revenue.value)}>{formatMoney(s.lost_revenue.value)}</span>
      ) : (
        <Skeleton className="h-8 w-24" />
      ),
      footer: s && (
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-muted tabular-nums">
          Range {formatMoney(s.lost_revenue.lower)} to {formatMoney(s.lost_revenue.upper)}
          <EstimateTag />
        </span>
      ),
    },
    {
      label: 'Observed revenue',
      value: s ? (
        <span title={formatFullMoney(s.observed_revenue)}>{formatMoney(s.observed_revenue)}</span>
      ) : (
        <Skeleton className="h-8 w-24" />
      ),
      footer: 'Revenue actually recorded',
    },
    {
      label: 'Lost vs potential',
      value: s ? formatShare(lostShare) : <Skeleton className="h-8 w-20" />,
      footer: (
        <span className="flex items-center gap-2">
          of potential revenue <EstimateTag />
        </span>
      ),
    },
    {
      label: 'Store-SKUs affected',
      value: s ? (
        <span>
          {formatFull(s.series_with_stockouts)}
          <span className="text-[15px] font-normal text-muted"> of {formatFull(s.series_count)}</span>
        </span>
      ) : (
        <Skeleton className="h-8 w-24" />
      ),
      footer: (
        <span className="flex flex-col gap-2">
          <span className="h-1 w-full overflow-hidden rounded-full bg-subtle">
            <span className="block h-full rounded-full bg-loss transition-[width] duration-300" style={{ width: `${affectedShare * 100}%` }} />
          </span>
          With at least one stockout
        </span>
      ),
    },
  ]

  return (
    <Card padded={false} className="grid overflow-hidden sm:grid-cols-2 lg:grid-cols-4">
      {cells.map((cell, i) => (
        <div key={cell.label} className={`min-w-0 p-5 ${KPI_CELL[i]}`}>
          <Stat label={cell.label} value={cell.value} footer={cell.footer} />
        </div>
      ))}
    </Card>
  )
}

function RevenueTooltip({ active, payload }) {
  if (!active || !payload?.length) return null
  const row = payload[0].payload
  return (
    <div className="rounded-lg border border-border-strong bg-surface px-3 py-2 text-xs leading-5 text-text shadow-pop">
      <p className="mb-1 font-medium">{row.label}</p>
      <p className="tabular-nums">Observed {formatMoney(row.observed)}</p>
      <p className="tabular-nums">Lost (estimate) {formatMoney(row.lost)}</p>
      <p className="text-muted tabular-nums">
        90% range {formatMoney(row.lower)} to {formatMoney(row.upper)}
      </p>
    </div>
  )
}

function RevenueChart({ points, granularity }) {
  const c = chartPalette()
  const rows = points.map((p) => ({
    label: formatPeriod(p.period_start, granularity),
    observed: p.observed_revenue,
    lost: p.lost_revenue.value,
    lower: p.lost_revenue.lower,
    upper: p.lost_revenue.upper,
    band: [p.lost_revenue.lower, p.lost_revenue.upper],
  }))
  const tick = { fill: c.muted, fontSize: 11 }
  return (
    <ResponsiveContainer width="100%" height="100%">
      <ComposedChart data={rows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
        <CartesianGrid vertical={false} stroke={c.border} strokeDasharray="3 3" />
        <XAxis dataKey="label" tickLine={false} axisLine={false} minTickGap={24} tick={tick} />
        <YAxis tickFormatter={formatMoney} tickLine={false} axisLine={false} width={56} tick={tick} />
        <ChartTooltip cursor={{ stroke: c.borderStrong }} content={<RevenueTooltip />} />
        <Area type="linear" dataKey="band" stroke="none" fill={c.loss} fillOpacity={0.12} isAnimationActive={false} />
        <Area type="linear" dataKey="observed" stroke={c.accent} strokeWidth={1.5} fill={c.accent} fillOpacity={0.06} isAnimationActive={false} />
        <Line type="linear" dataKey="lost" stroke={c.loss} strokeWidth={1.5} dot={false} isAnimationActive={false} />
      </ComposedChart>
    </ResponsiveContainer>
  )
}

function RevenueCard({ state, granularity, onGranularity }) {
  const { data, loading, error, reload } = state
  return (
    <Card>
      <SectionTitle
        title="Revenue over time"
        action={<Segmented label="Granularity" options={GRANULARITY} value={granularity} onChange={onGranularity} />}
      />
      <div className="mb-4 flex flex-wrap gap-x-5 gap-y-2 text-xs text-muted">
        <span className="flex items-center gap-2">
          <span className="h-0.5 w-3 rounded-full bg-accent" aria-hidden="true" />
          Observed revenue
        </span>
        <span className="flex items-center gap-2">
          <span className="h-0.5 w-3 rounded-full bg-loss" aria-hidden="true" />
          Estimated lost revenue
        </span>
        <span className="flex items-center gap-2">
          <span className="h-2.5 w-3 rounded-sm bg-loss opacity-20" aria-hidden="true" />
          90% range
        </span>
      </div>
      <div className="h-[280px] w-full">
        {error ? (
          <EmptyState title="Couldn't load the chart" action={<Button variant="secondary" onClick={reload}>Try again</Button>} />
        ) : loading || !data ? (
          <Skeleton className="h-full w-full" />
        ) : (
          <RevenueChart points={data.points} granularity={granularity} />
        )}
      </div>
    </Card>
  )
}

function WhereLost({ state }) {
  const { data, loading, error, reload } = state
  if (error) return <ErrorState title="Couldn't load the causes" onRetry={reload} />
  if (loading || !data) {
    return (
      <Card aria-busy="true">
        <Skeleton className="h-64 w-full" />
      </Card>
    )
  }
  const stockout = data.mechanisms.find((m) => m.status === 'quantified')
  const others = data.mechanisms.filter((m) => m.status !== 'quantified')
  return (
    <Card padded={false} className="overflow-hidden">
      {stockout && (
        <div className="flex flex-col gap-5 p-5">
          <SectionTitle title="Where revenue is lost" />
          <p className="-mt-3 text-xs text-muted">Only stockouts are quantified today. Other causes are listed so nothing is hidden.</p>
          <div>
            <h3 className="text-[15px] leading-[22px] font-semibold text-text">{stockout.name}</h3>
            <p className="text-sm leading-[22px] text-muted">{stockout.description}</p>
          </div>
          <div className="flex flex-wrap items-end gap-x-10 gap-y-4">
            <div className="flex flex-col gap-2">
              <p className="text-xs leading-4 font-medium text-muted">Estimated lost revenue</p>
              <EstimateText est={stockout.lost_revenue} valueClass="text-[28px] leading-8 tracking-[-0.01em]" />
            </div>
            <div className="flex flex-col gap-2">
              <p className="text-xs leading-4 font-medium text-muted">Estimated lost units</p>
              <EstimateText est={stockout.lost_units} format={formatFull} valueClass="text-[15px] leading-6" />
            </div>
            <div className="flex flex-col gap-2">
              <p className="text-xs leading-4 font-medium text-muted">Flagged store-SKU days</p>
              <p className="text-[15px] leading-6 font-semibold text-text tabular-nums">{formatFull(stockout.flagged_days)}</p>
            </div>
          </div>
          <div>
            <p className="mb-2 text-sm font-medium text-text">Suggested actions</p>
            <ol className="flex list-decimal flex-col gap-2 pl-5 text-sm leading-[22px] text-text marker:text-muted">
              {stockout.suggested_actions.map((action) => (
                <li key={action}>{action}</li>
              ))}
            </ol>
          </div>
        </div>
      )}
      <div className="border-t border-border p-5">
        <div className="rounded-lg border border-dashed border-border-strong p-4">
          <p className="mb-3 text-sm font-medium text-muted">Not assessed</p>
          <ul className="flex flex-col divide-y divide-border">
            {others.map((m) => (
              <li key={m.mechanism_id} className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
                <div className="min-w-0">
                  <p className="text-sm text-text">{m.name}</p>
                  <p className="text-xs leading-4 text-muted">{m.reason}</p>
                </div>
                <span className="shrink-0 rounded-md border border-border px-2 py-0.5 text-xs leading-4 text-muted">No validated method</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Card>
  )
}

function TopOpportunities({ state, onOpen }) {
  const { data, loading, error, reload } = state
  if (error) return <ErrorState title="Couldn't load the opportunities" onRetry={reload} />
  return (
    <Card padded={false} className="overflow-hidden">
      <div className="p-5 pb-0">
        <SectionTitle
          title="Top opportunities"
          action={
            <a href="#/opportunities" className="rounded-md px-2 py-1 text-sm font-medium text-accent transition-colors duration-150 hover:bg-accent-soft">
              View all
            </a>
          }
        />
      </div>
      {loading || !data ? (
        <div className="flex flex-col gap-3 p-5">
          {[0, 1, 2, 3, 4].map((i) => (
            <Skeleton key={i} className="h-8 w-full" />
          ))}
        </div>
      ) : (
        <table className="w-full border-separate border-spacing-0 text-[13px] leading-5">
          <thead className="bg-subtle">
            <tr className="text-left">
              <th scope="col" className="border-y border-border px-5 py-2 text-xs font-medium text-muted">Store / SKU</th>
              <th scope="col" className="border-y border-border px-5 py-2 text-right text-xs font-medium text-muted">Lost revenue</th>
              <th scope="col" className="border-y border-border px-5 py-2 text-left text-xs font-medium text-muted">Confidence</th>
            </tr>
          </thead>
          <tbody>
            {data.slice(0, 5).map((item) => (
              <tr
                key={`${item.store_id}/${item.sku_id}`}
                onClick={() => onOpen({ store_id: item.store_id, sku_id: item.sku_id })}
                className="cursor-pointer transition-colors duration-150 hover:bg-subtle"
              >
                <td className="h-12 border-b border-border px-5">
                  <button type="button" className="font-mono text-[12.5px] text-text">
                    {item.store_id}/{item.sku_id}
                  </button>
                </td>
                <td className="h-12 border-b border-border px-5 text-right">
                  <EstimateText est={item.lost_revenue} className="justify-end text-[13px]" />
                </td>
                <td className="h-12 border-b border-border px-5">
                  <ConfidenceBadge level={item.confidence} reasons={item.confidence_reasons} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  )
}

export default function Overview({ dataset, onOpen }) {
  const id = dataset.dataset_id
  const [granularity, setGranularity] = useState('week')
  const summary = useAsync(() => api.summary(id), [id])
  const explanation = useAsync(() => api.explanation(id), [id])
  const leakage = useAsync(() => api.leakage(id), [id])
  const series = useAsync(() => api.timeseries(id, granularity), [id, granularity])
  const top = useAsync(() => api.opportunities(id, 'lost_revenue'), [id])

  return (
    <>
      <PageHeader
        title="Overview"
        subtitle={dataset.start_date ? `Where demand went unserved, ${dataset.start_date} to ${dataset.end_date}.` : 'Upload preview: no period is available for this file.'}
        action={
          <Tooltip content="Estimation method used for this summary.">
            <span tabIndex={0}>
              <Badge>covariate_cond</Badge>
            </span>
          </Tooltip>
        }
      />
      <SummaryCard state={explanation} />
      <KpiStrip state={summary} />
      <RevenueCard state={series} granularity={granularity} onGranularity={setGranularity} />
      <WhereLost state={leakage} />
      <TopOpportunities state={top} onOpen={onOpen} />
    </>
  )
}
