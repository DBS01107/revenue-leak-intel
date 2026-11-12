import { useEffect, useRef, useState } from 'react'
import * as api from '../api.js'
import { Badge, Button, Card, EmptyState, PageHeader, SectionTitle, Skeleton, formatFull, useAsync } from '../ui.jsx'

const TIERS = [
  { value: 1, label: 'Tier 1: sales, price, promo' },
  { value: 2, label: 'Tier 2: plus end-of-day stock' },
  { value: 3, label: 'Tier 3: plus receipts and cost' },
]

const TIER_NOTES = [
  { tier: 1, body: 'Sales, price and promotions.' },
  { tier: 2, body: 'Adds end-of-day stock, which is needed to detect stockouts.' },
  { tier: 3, body: 'Adds receipts and cost, which allow margin estimates.' },
]

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function QualityStatus({ state }) {
  const { data, loading, error } = state
  if (loading) return <Skeleton className="h-4 w-28" />
  if (error || !data) {
    return <span className="inline-flex items-center gap-2 text-[13px] text-muted">Quality checks unavailable</span>
  }
  const issues = [...data.errors, ...data.warnings]
  if (issues.length === 0) {
    return (
      <span className="inline-flex items-center gap-2 text-[13px] font-medium text-good">
        <span className="size-1.5 rounded-full bg-good" aria-hidden="true" />
        Passed checks
      </span>
    )
  }
  return (
    <ul className="flex flex-col gap-1 text-[13px] leading-5 text-warn">
      {issues.map((issue) => (
        <li key={issue} className="flex items-start gap-2">
          <span className="mt-2 size-1.5 shrink-0 rounded-full bg-warn" aria-hidden="true" />
          {issue}
        </li>
      ))}
    </ul>
  )
}

function DeleteDialog({ name, onCancel, onConfirm }) {
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onCancel()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onCancel])

  return (
    <div className="fixed inset-0 z-[60] flex items-end justify-center p-4 sm:items-center">
      <div aria-hidden="true" onClick={onCancel} className="absolute inset-0 bg-black/25" />
      <div role="alertdialog" aria-modal="true" aria-labelledby="delete-title" className="animate-fade-up relative w-full max-w-sm rounded-xl border border-border bg-surface p-6 shadow-pop">
        <h2 id="delete-title" className="text-[15px] leading-[22px] font-semibold text-text">
          Delete "{name}"?
        </h2>
        <p className="mt-2 text-sm leading-[22px] text-muted">It will be removed from your dataset list.</p>
        <div className="mt-6 flex justify-end gap-2">
          <Button variant="secondary" onClick={onCancel} autoFocus>
            Cancel
          </Button>
          <Button variant="danger" onClick={onConfirm}>
            Delete
          </Button>
        </div>
      </div>
    </div>
  )
}

function DatasetRow({ dataset, onDelete }) {
  const quality = useAsync(() => api.quality(dataset.dataset_id), [dataset.dataset_id])
  const [confirming, setConfirming] = useState(false)
  const close = () => setConfirming(false)
  const range = dataset.start_date ? `${dataset.start_date} to ${dataset.end_date}` : 'Dates not available'
  const scale = dataset.n_stores ? `${dataset.n_stores} x ${dataset.n_skus}` : 'Scale not available'

  return (
    <Card className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between md:gap-8">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="truncate text-[15px] leading-[22px] font-semibold text-text">{dataset.name}</h2>
          {dataset.is_synthetic && <Badge tone="warn">Simulated</Badge>}
          <Badge tone="accent">Tier {dataset.tier}</Badge>
        </div>
        <p className="mt-2 text-[13px] leading-5 text-muted tabular-nums">
          {scale} · {range} · {formatFull(dataset.n_rows)} rows
        </p>
      </div>
      <div className="flex items-start justify-between gap-4 md:justify-end">
        <div className="min-w-0 md:max-w-xs md:text-right">
          <QualityStatus state={quality} />
        </div>
        <button
          type="button"
          onClick={() => setConfirming(true)}
          className="h-8 shrink-0 cursor-pointer rounded-md px-2.5 text-[13px] font-medium text-loss transition-colors duration-150 hover:bg-loss-soft"
        >
          Delete
        </button>
      </div>
      {confirming && (
        <DeleteDialog
          name={dataset.name}
          onCancel={close}
          onConfirm={() => {
            close()
            onDelete(dataset.dataset_id)
          }}
        />
      )}
    </Card>
  )
}

function UploadCard({ onAdd, notify }) {
  const [file, setFile] = useState(null)
  const [tier, setTier] = useState(3)
  const [simulated, setSimulated] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [progress, setProgress] = useState(null)
  const [error, setError] = useState('')
  const inputRef = useRef(null)

  const pickFile = (picked) => {
    if (!picked) return
    if (!/\.csv$/i.test(picked.name)) {
      setFile(null)
      setError('Please choose a .csv file.')
      return
    }
    setError('')
    setFile(picked)
  }

  const upload = async () => {
    setError('')
    setProgress(0)
    try {
      const text = await file.text()
      const rows = Math.max(0, text.split(/\r?\n/).filter(Boolean).length - 1)
      for (const p of [20, 40, 60, 80, 100]) {
        await wait(150)
        setProgress(p)
      }
      onAdd({
        dataset_id: `upload-${Date.now()}`,
        name: file.name.replace(/\.csv$/i, ''),
        is_synthetic: simulated,
        tier,
        n_stores: null,
        n_skus: null,
        start_date: null,
        end_date: null,
        n_rows: rows,
      })
      notify(`${file.name} added to your datasets.`)
      setFile(null)
      setSimulated(false)
    } catch {
      setError("Couldn't read this file. Try exporting it again.")
    } finally {
      setProgress(null)
    }
  }

  return (
    <Card className="flex flex-col gap-5">
      <SectionTitle title="Add a dataset" caption="One row per sale or day" />
      <div
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDragging(false)
          pickFile(e.dataTransfer.files[0])
        }}
        className={`flex min-h-40 flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-border-strong p-6 text-center transition-colors duration-150 ${
          dragging ? 'bg-subtle' : ''
        }`}
      >
        <p className="text-sm text-text">{file ? file.name : 'Drag a .csv file here'}</p>
        <Button variant="secondary" onClick={() => inputRef.current?.click()}>
          Choose file
        </Button>
        <input
          ref={inputRef}
          type="file"
          accept=".csv,text/csv"
          aria-label="Choose a CSV file"
          className="sr-only"
          onChange={(e) => pickFile(e.target.files[0])}
        />
      </div>

      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:gap-6">
          <div className="flex flex-col gap-2">
            <label htmlFor="tier-select" className="text-xs leading-4 font-medium text-muted">
              Data tier
            </label>
            <select
              id="tier-select"
              value={tier}
              onChange={(e) => setTier(Number(e.target.value))}
              className="h-9 cursor-pointer rounded-lg border border-border bg-surface px-3 text-sm text-text transition-colors duration-150 hover:border-border-strong"
            >
              {TIERS.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </div>
          <label className="flex h-9 cursor-pointer items-center gap-2.5 text-sm text-text">
            <input
              type="checkbox"
              checked={simulated}
              onChange={(e) => setSimulated(e.target.checked)}
              className="size-4 cursor-pointer accent-[var(--accent)]"
            />
            This is simulated data
          </label>
        </div>
        <Button className="md:self-end" disabled={!file || progress !== null} onClick={upload}>
          Upload
        </Button>
      </div>

      {error && (
        <p role="alert" className="text-sm text-loss">
          {error}
        </p>
      )}
      {progress !== null && (
        <div className="flex flex-col gap-2">
          <div role="progressbar" aria-label="Upload progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress} className="h-1 w-full overflow-hidden rounded-full bg-subtle">
            <div className="h-full rounded-full bg-accent transition-[width] duration-300" style={{ width: `${progress}%` }} />
          </div>
          <p className="text-xs text-muted tabular-nums">Uploading {progress}%</p>
        </div>
      )}
    </Card>
  )
}

export default function Data({ datasets, onAddDataset, onDeleteDataset, notify }) {
  const handleDelete = (id) => {
    onDeleteDataset(id)
    notify('Dataset removed.')
  }

  return (
    <>
      <PageHeader title="Data" subtitle="The datasets Atlas analyzes, their quality checks, and how to add more." />

      {datasets.length === 0 ? (
        <EmptyState title="No datasets yet">Upload a CSV below to add one.</EmptyState>
      ) : (
        <div className="flex flex-col gap-3">
          {datasets.map((d) => (
            <DatasetRow key={d.dataset_id} dataset={d} onDelete={handleDelete} />
          ))}
        </div>
      )}

      <UploadCard onAdd={onAddDataset} notify={notify} />

      <Card className="flex flex-col gap-5">
        <h2 className="text-[15px] leading-[22px] font-semibold text-text">Data tiers</h2>
        <dl className="grid gap-5 md:grid-cols-3">
          {TIER_NOTES.map((t) => (
            <div key={t.tier} className="flex flex-col gap-1">
              <dt className="text-sm leading-[22px] font-medium text-text">Tier {t.tier}</dt>
              <dd className="text-sm leading-[22px] text-muted">{t.body}</dd>
            </div>
          ))}
        </dl>
      </Card>
    </>
  )
}
