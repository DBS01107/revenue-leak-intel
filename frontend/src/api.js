import * as mock from './mock.js'

export const CURRENCY = ''

const BASE = import.meta.env.VITE_ATLAS_API

async function request(path, params) {
  const query = params ? `?${new URLSearchParams(params).toString()}` : ''
  const res = await fetch(`${BASE}/v1${path}${query}`, { headers: { Accept: 'application/json' } })
  const body = await res.json().catch(() => null)
  if (!res.ok) throw new Error(body?.error?.message || `Request failed (${res.status})`)
  return body
}

export function queryItems(items, { q = '', confidence = 'all', limit = 20 } = {}) {
  const needle = q.trim().toLowerCase()
  const filtered = items.filter((item) => {
    if (confidence !== 'all' && item.confidence !== confidence) return false
    if (!needle) return true
    return `${item.store_id} ${item.sku_id} ${item.store_id}/${item.sku_id}`.toLowerCase().includes(needle)
  })
  return { total: filtered.length, items: filtered.slice(0, limit) }
}

export const datasets = () => (BASE ? request('/datasets') : mock.datasets())

export const summary = (id) => (BASE ? request(`/datasets/${id}/summary`) : mock.summary(id))

export const timeseries = (id, granularity) =>
  BASE ? request(`/datasets/${id}/timeseries`, { granularity }) : mock.timeseries(granularity)

export const leakage = (id) => (BASE ? request(`/datasets/${id}/leakage`) : mock.leakage(id))

export const explanation = (id) => (BASE ? request(`/datasets/${id}/explanation`) : mock.explanation(id))

export async function opportunities(id, sort = 'lost_revenue') {
  const data = BASE
    ? await request(`/datasets/${id}/opportunities`, { sort, limit: 500 })
    : await mock.opportunities(sort)
  return data.items
}

export const opportunity = (id, store, sku) =>
  BASE
    ? request(`/datasets/${id}/opportunities/${encodeURIComponent(store)}/${encodeURIComponent(sku)}`)
    : mock.opportunity(store, sku)

export const quality = (id) => (BASE ? request(`/datasets/${id}/quality`) : mock.quality(id))
