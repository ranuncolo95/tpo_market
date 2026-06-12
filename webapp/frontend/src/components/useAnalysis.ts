import { useCallback, useState } from 'react'
import { fetchAnalysis, type AnalysisParams } from '../api'
import type { AnalysisResponse } from '../types'

export function useAnalysis() {
  const [data, setData] = useState<AnalysisResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const run = useCallback(async (params: AnalysisParams) => {
    setLoading(true)
    setError(null)
    try {
      setData(await fetchAnalysis(params))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(false)
    }
  }, [])

  return { data, loading, error, run }
}
