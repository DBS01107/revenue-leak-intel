import { useCallback, useEffect, useState } from 'react'
import { ChevronDown, Menu, Moon, Sun, X } from 'lucide-react'
import * as api from './api.js'
import { Button, Drawer, EmptyState, Skeleton, Toast, useAsync } from './ui.jsx'
import Overview from './pages/Overview.jsx'
import Opportunities, { OpportunityDetail } from './pages/Opportunities.jsx'
import Data from './pages/Data.jsx'

const THEME_KEY = 'atlas-theme'
const PAGES = { overview: Overview, opportunities: Opportunities, data: Data }
const NAV = [
  { id: 'overview', label: 'Overview' },
  { id: 'opportunities', label: 'Opportunities' },
  { id: 'data', label: 'Data' },
]

function useTheme() {
  const [preference, setPreference] = useState(() => localStorage.getItem(THEME_KEY) || 'system')
  const [systemDark, setSystemDark] = useState(() => window.matchMedia('(prefers-color-scheme: dark)').matches)
  const dark = preference === 'system' ? systemDark : preference === 'dark'

  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = (e) => setSystemDark(e.matches)
    media.addEventListener('change', onChange)
    return () => media.removeEventListener('change', onChange)
  }, [])

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
  }, [dark])

  const toggle = useCallback(() => {
    const next = dark ? 'light' : 'dark'
    localStorage.setItem(THEME_KEY, next)
    setPreference(next)
  }, [dark])

  return { dark, toggle }
}

const readPage = () => {
  const id = window.location.hash.replace(/^#\/?/, '')
  return PAGES[id] ? id : 'overview'
}

function useHashPage() {
  const [page, setPage] = useState(readPage)
  useEffect(() => {
    const onHash = () => setPage(readPage())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])
  return page
}

function DatasetSelect({ datasets, value, onChange, className = '' }) {
  return (
    <div className={`relative ${className}`}>
      <label htmlFor="dataset-switch" className="sr-only">
        Dataset
      </label>
      <select
        id="dataset-switch"
        value={value}
        disabled={datasets.length === 0}
        onChange={(e) => onChange(e.target.value)}
        className="h-8 w-full min-w-0 cursor-pointer appearance-none truncate rounded-lg border border-border bg-surface pr-8 pl-3 text-[13px] font-medium text-text transition-colors duration-150 hover:bg-subtle disabled:opacity-50"
      >
        {datasets.map((d) => (
          <option key={d.dataset_id} value={d.dataset_id}>
            {d.name}
          </option>
        ))}
      </select>
      <ChevronDown size={16} strokeWidth={1.75} aria-hidden="true" className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-muted" />
    </div>
  )
}

function ThemeToggle({ dark, onToggle, className = '' }) {
  const label = dark ? 'Switch to light theme' : 'Switch to dark theme'
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label={label}
      title={label}
      className={`size-8 cursor-pointer place-items-center rounded-lg border border-border bg-surface text-muted transition-colors duration-150 hover:bg-subtle hover:text-text ${className}`}
    >
      {dark ? <Sun size={16} strokeWidth={1.75} aria-hidden="true" className="mx-auto" /> : <Moon size={16} strokeWidth={1.75} aria-hidden="true" className="mx-auto" />}
    </button>
  )
}

function SimulatedChip() {
  return (
    <span className="inline-flex h-6 items-center gap-1.5 rounded-md bg-warn-soft px-2 text-xs font-medium whitespace-nowrap text-warn">
      <span className="size-1.5 rounded-full bg-warn" aria-hidden="true" />
      Simulated data
    </span>
  )
}

function Brand() {
  return (
    <a href="#/overview" className="flex shrink-0 items-center gap-2.5 rounded-md">
      <span className="grid size-6 place-items-center rounded-md bg-text text-bg">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M3 17l5-6 4 3 9-8" />
        </svg>
      </span>
      <span className="text-[15px] font-semibold text-text">Atlas</span>
    </a>
  )
}

export default function App() {
  const { dark, toggle: toggleTheme } = useTheme()
  const page = useHashPage()
  const remote = useAsync(() => api.datasets(), [])
  const [added, setAdded] = useState([])
  const [removedIds, setRemovedIds] = useState([])
  const [activeId, setActiveId] = useState(null)
  const [selected, setSelected] = useState(null)
  const [toast, setToast] = useState(null)
  const [menuOpen, setMenuOpen] = useState(false)

  const datasets = remote.data && [...remote.data, ...added].filter((d) => !removedIds.includes(d.dataset_id))
  const dataset = datasets?.find((d) => d.dataset_id === activeId) ?? datasets?.[0] ?? null

  const notify = useCallback((message) => setToast({ id: Date.now(), message }), [])
  const dismissToast = useCallback(() => setToast(null), [])
  const closeDrawer = useCallback(() => setSelected(null), [])

  useEffect(() => {
    if (!menuOpen) return undefined
    const onKey = (e) => e.key === 'Escape' && setMenuOpen(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [menuOpen])

  const switchDataset = (id) => {
    setActiveId(id)
    setSelected(null)
  }

  const pageProps = {
    dataset,
    datasets,
    selected,
    onOpen: setSelected,
    notify,
    onAddDataset: (ds) => setAdded((list) => [...list, ds]),
    onDeleteDataset: (id) => {
      setRemovedIds((list) => [...list, id])
      if (id === dataset?.dataset_id) setActiveId(null)
      setSelected(null)
    },
  }

  const Page = PAGES[page]
  let content
  if (remote.error) {
    content = (
      <EmptyState title="Couldn't load your datasets" action={<Button variant="secondary" onClick={remote.reload}>Try again</Button>}>
        {remote.error.message}
      </EmptyState>
    )
  } else if (!datasets) {
    content = (
      <div aria-busy="true" aria-label="Loading" className="flex flex-col gap-6">
        <Skeleton className="h-8 w-56" />
        <Skeleton className="h-4 w-80" />
        <Skeleton className="h-40 w-full" />
      </div>
    )
  } else if (!dataset && page !== 'data') {
    content = (
      <EmptyState
        title="No dataset yet"
        action={
          <a href="#/data" className="inline-flex h-9 items-center rounded-lg bg-accent px-3.5 text-sm font-medium text-white transition-opacity duration-150 hover:opacity-90">
            Go to Data
          </a>
        }
      >
        Add a dataset on the Data page to see its results here.
      </EmptyState>
    )
  } else {
    content = <Page key={`${page}-${dataset?.dataset_id}`} {...pageProps} />
  }

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="sticky top-0 z-30 h-14 border-b border-border bg-surface">
        <div className="mx-auto flex h-full w-full max-w-[1200px] items-center justify-between gap-4 px-4 md:px-8">
          <div className="flex h-full min-w-0 items-center gap-6">
            <Brand />
            <nav aria-label="Main" className="hidden h-full items-stretch gap-1 md:flex">
              {NAV.map(({ id, label }) => {
                const active = page === id
                return (
                  <a
                    key={id}
                    href={`#/${id}`}
                    aria-current={active ? 'page' : undefined}
                    className={`relative flex h-full items-center rounded-md px-3 text-sm font-medium transition-colors duration-150 ${
                      active ? 'text-text after:absolute after:inset-x-3 after:bottom-0 after:h-0.5 after:bg-accent' : 'text-muted hover:text-text'
                    }`}
                  >
                    {label}
                  </a>
                )
              })}
            </nav>
          </div>
          <div className="flex items-center gap-2">
            {dataset?.is_synthetic && <SimulatedChip />}
            {datasets?.length > 0 && dataset && (
              <DatasetSelect datasets={datasets} value={dataset.dataset_id} onChange={switchDataset} className="hidden w-44 md:block" />
            )}
            <ThemeToggle dark={dark} onToggle={toggleTheme} className="hidden md:grid" />
            <button
              type="button"
              onClick={() => setMenuOpen((open) => !open)}
              aria-label={menuOpen ? 'Close menu' : 'Open menu'}
              aria-expanded={menuOpen}
              aria-controls="mobile-menu"
              className="grid size-10 cursor-pointer place-items-center rounded-lg text-text transition-colors duration-150 hover:bg-subtle md:hidden"
            >
              {menuOpen ? <X size={20} strokeWidth={1.75} aria-hidden="true" /> : <Menu size={20} strokeWidth={1.75} aria-hidden="true" />}
            </button>
          </div>
        </div>

        {menuOpen && (
          <div id="mobile-menu" className="animate-fade-up absolute inset-x-0 top-full border-b border-border bg-surface shadow-pop md:hidden">
            <nav aria-label="Main" className="flex flex-col p-2">
              {NAV.map(({ id, label }) => {
                const active = page === id
                return (
                  <a
                    key={id}
                    href={`#/${id}`}
                    aria-current={active ? 'page' : undefined}
                    onClick={() => setMenuOpen(false)}
                    className={`flex h-12 items-center rounded-lg px-3 text-[15px] font-medium transition-colors duration-150 hover:bg-subtle ${
                      active ? 'text-text' : 'text-muted'
                    }`}
                  >
                    {label}
                  </a>
                )
              })}
            </nav>
            <div className="flex flex-col gap-2 border-t border-border p-4">
              {datasets?.length > 0 && dataset && (
                <DatasetSelect datasets={datasets} value={dataset.dataset_id} onChange={switchDataset} className="w-full" />
              )}
              <button
                type="button"
                onClick={toggleTheme}
                className="flex h-12 cursor-pointer items-center gap-3 rounded-lg px-1 text-[15px] font-medium text-muted transition-colors duration-150 hover:text-text"
              >
                {dark ? <Sun size={16} strokeWidth={1.75} aria-hidden="true" /> : <Moon size={16} strokeWidth={1.75} aria-hidden="true" />}
                {dark ? 'Light theme' : 'Dark theme'}
              </button>
            </div>
          </div>
        )}
      </header>

      <main className="mx-auto w-full max-w-[1200px] flex-1 px-4 pt-8 md:px-8">
        <div key={page} className="animate-fade-up flex flex-col gap-6">
          {content}
        </div>
      </main>

      <footer className="mx-auto w-full max-w-[1200px] px-4 pt-8 pb-8 text-center text-xs text-muted md:px-8">
        Decision support: a person decides.
      </footer>

      {toast && <Toast key={toast.id} message={toast.message} onDone={dismissToast} />}

      <Drawer open={!!selected} title={selected ? `${selected.store_id}/${selected.sku_id}` : ''} onClose={closeDrawer}>
        {selected && dataset && (
          <OpportunityDetail key={`${selected.store_id}/${selected.sku_id}`} datasetId={dataset.dataset_id} store={selected.store_id} sku={selected.sku_id} />
        )}
      </Drawer>
    </div>
  )
}
