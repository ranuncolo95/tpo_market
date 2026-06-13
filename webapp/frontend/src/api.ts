import type { AnalysisResponse, DebugStepResponse, SymbolRange } from './types'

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

function analysisQuery(params: AnalysisParams): URLSearchParams {
  const query = new URLSearchParams({ symbol: params.symbol, recheck: String(params.recheck) })
  if (params.start) query.set('start', params.start)
  if (params.end) query.set('end', params.end)
  if (params.tick) query.set('tick', String(params.tick))
  return query
}

export function fetchAnalysis(params: AnalysisParams) {
  return getJson<AnalysisResponse>(`/api/analysis?${analysisQuery(params)}`)
}

export function fetchDebugStep(params: AnalysisParams, step: number) {
  const query = analysisQuery(params)
  query.set('step', String(step))
  return getJson<DebugStepResponse>(`/api/analysis/debug?${query}`)
}
