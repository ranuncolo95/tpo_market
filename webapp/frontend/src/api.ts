import type { AnalysisResponse, SymbolRange } from './types'

async function getJson<T>(url: string): Promise<T> {
  const resp = await fetch(url)
  if (!resp.ok) {
    let detail = `${resp.status} ${resp.statusText}`
    try {
      const body = await resp.json()
      if (body.detail) detail = String(body.detail)
    } catch {
      // corpo non JSON: tieni lo status
    }
    throw new Error(detail)
  }
  return resp.json() as Promise<T>
}

export const fetchSymbols = () => getJson<string[]>('/api/symbols')

export const fetchRange = (symbol: string) =>
  getJson<SymbolRange>(`/api/symbols/${encodeURIComponent(symbol)}/range`)

export interface AnalysisParams {
  symbol: string
  start?: string
  end?: string
  tick?: number
  recheck: boolean
}

export function fetchAnalysis(params: AnalysisParams) {
  const query = new URLSearchParams({ symbol: params.symbol, recheck: String(params.recheck) })
  if (params.start) query.set('start', params.start)
  if (params.end) query.set('end', params.end)
  if (params.tick) query.set('tick', String(params.tick))
  return getJson<AnalysisResponse>(`/api/analysis?${query}`)
}
