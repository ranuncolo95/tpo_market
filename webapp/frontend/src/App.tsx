import { useEffect, useMemo, useState } from 'react'
import { fetchRange, fetchSymbols } from './api'
import Controls, { type FormState } from './components/Controls'
import TPOChart, { type IndicatorRow } from './components/TPOChart'
import { useAnalysis } from './components/useAnalysis'
import type { IndicatorValue } from './types'

function defaultStart(first: string, last: string): string {
  const d = new Date(last)
  d.setMonth(d.getMonth() - 6)
  const start = d.toISOString().slice(0, 10)
  return start < first ? first : start
}

function formatValue(value: IndicatorValue): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'boolean') return value ? 'sì' : 'no'
  return String(value)
}

export default function App() {
  const [symbols, setSymbols] = useState<string[]>([])
  const [form, setForm] = useState<FormState>({
    symbol: '',
    start: '',
    end: '',
    tick: '',
    recheck: false,
  })
  const { data, loading, error, run } = useAnalysis()
  const [loadError, setLoadError] = useState<string | null>(null)

  useEffect(() => {
    fetchSymbols().then(setSymbols).catch((err) => setLoadError(String(err)))
  }, [])

  // simbolo valido scelto -> default date dall'intervallo disponibile
  const symbolValid = symbols.includes(form.symbol)
  useEffect(() => {
    if (!symbolValid) return
    let cancelled = false
    fetchRange(form.symbol)
      .then((range) => {
        if (cancelled) return
        setForm((f) => ({ ...f, start: defaultStart(range.first, range.last), end: range.last }))
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [form.symbol, symbolValid])

  const submit = () =>
    run({
      symbol: form.symbol,
      start: form.start || undefined,
      end: form.end || undefined,
      tick: form.tick ? Number(form.tick) : undefined,
      recheck: form.recheck,
    })

  // righe indicatori allineate alle colonne del grafico giornaliero
  const dayRows = useMemo<IndicatorRow[]>(() => {
    if (!data) return []
    const fromDay = (key: string) => data.daily.map((p) => formatValue(p.indicators[key]))
    const byPeriod = new Map(data.dayIndicators.map((row) => [String(row['Period']), row]))
    const fromComposite = (key: string) =>
      data.daily.map((p) => formatValue(byPeriod.get(p.name)?.[key] ?? null))
    return [
      { label: 'P.O.C.', values: fromDay('P.O.C. Price') },
      { label: 'V.A. High', values: fromDay('V.A. High') },
      { label: 'V.A. Low', values: fromDay('V.A. Low') },
      { label: 'Close', values: fromDay('Close') },
      { label: 'Rot. Factor', values: fromDay('Rotation Factor') },
      { label: 'IB High', values: fromDay('IB High') },
      { label: 'IB Low', values: fromDay('IB Low') },
      { label: 'Singles', values: fromDay('Single Prints') },
      {
        label: 'Tail B/S',
        values: data.daily.map(
          (p) =>
            `${formatValue(p.indicators['Buying Tail'])}/${formatValue(p.indicators['Selling Tail'])}`,
        ),
      },
      { label: 'Direzione', values: fromDay('Direction') },
      { label: 'Evento', values: fromComposite('Event') },
      { label: 'Composito', values: fromComposite('Composite') },
    ]
  }, [data])

  return (
    <div className="app">
      <header>
        <h1>TPO viewer</h1>
        <Controls
          symbols={symbols}
          value={form}
          onChange={setForm}
          onSubmit={submit}
          loading={loading}
          resolvedTick={data && !form.tick ? data.tick : null}
        />
        {(error || loadError) && <div className="error">{error ?? loadError}</div>}
      </header>

      {data && (
        <main>
          <section>
            <h2>
              Compositi (merge) — {data.symbol}
              <span className="meta">
                {' '}
                tick {data.tick} · {data.composites.length} compositi da {data.daily.length} giorni
              </span>
            </h2>
            <TPOChart
              profiles={data.composites}
              tick={data.tick}
              decimals={data.decimals}
              kind="composite"
            />
          </section>
          <section>
            <h2>
              Giornaliero — {data.symbol}
              <span className="meta"> indicatori per giorno sotto ogni colonna</span>
            </h2>
            <TPOChart
              profiles={data.daily}
              tick={data.tick}
              decimals={data.decimals}
              kind="daily"
              indicatorRows={dayRows}
            />
          </section>
        </main>
      )}
      {!data && !loading && (
        <p className="hint">Scegli un simbolo (es. AAT), controlla le date e premi Analizza.</p>
      )}
    </div>
  )
}
