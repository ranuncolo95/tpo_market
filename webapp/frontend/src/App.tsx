import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { fetchDebugStep, fetchRange, fetchSymbols, type AnalysisParams } from './api'
import Controls, { type FormState } from './components/Controls'
import TPOChart, { type IndicatorRow } from './components/TPOChart'
import { useAnalysis } from './components/useAnalysis'
import type { CompositeEvent, DebugStepResponse, IndicatorValue } from './types'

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

const KIND_LABEL: Record<string, string> = {
  start: 'primo composite',
  merge: 'merge nel composite attivo',
  remerge_previous: 'merge, poi ripiegato nel composite precedente',
  new: 'nuovo composite',
  still_direction: 'continuazione: il pullback viene riassorbito',
  keep_inversion: 'inversione confermata: il rimbalzo viene riassorbito',
  neutral:
    'inversione: tentativo direzionale fallito, ripiegato nel composite precedente (zona rifiutata proiettata)',
}

function describeEvent(e: CompositeEvent): string {
  const label = KIND_LABEL[e.kind] ?? e.kind
  const detail = e.detail ? ` — ${e.detail}` : ''
  return `${label} (attivo: ${e.composite})${detail}`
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

  // vista standard: solo il composite; il bottone passa ai grafici giornalieri
  const [showDaily, setShowDaily] = useState(false)

  // modalità debug passo-passo: parametri congelati all'avvio, una richiesta
  // per step (l'id scarta le risposte arrivate fuori ordine, es. slider)
  const [debug, setDebug] = useState<DebugStepResponse | null>(null)
  const [debugLoading, setDebugLoading] = useState(false)
  const [debugError, setDebugError] = useState<string | null>(null)
  const debugParams = useRef<AnalysisParams | null>(null)
  const debugReq = useRef(0)

  const gotoStep = useCallback(async (step: number) => {
    const params = debugParams.current
    if (!params) return
    const id = ++debugReq.current
    setDebugLoading(true)
    try {
      const resp = await fetchDebugStep(params, step)
      if (debugReq.current !== id) return
      setDebug(resp)
      setDebugError(null)
    } catch (err) {
      if (debugReq.current === id)
        setDebugError(err instanceof Error ? err.message : String(err))
    } finally {
      if (debugReq.current === id) setDebugLoading(false)
    }
  }, [])

  const exitDebug = useCallback(() => {
    debugParams.current = null
    debugReq.current += 1
    setDebug(null)
    setDebugError(null)
    setDebugLoading(false)
  }, [])

  const startDebug = () => {
    debugParams.current = {
      symbol: form.symbol,
      start: form.start || undefined,
      end: form.end || undefined,
      tick: form.tick ? Number(form.tick) : undefined,
      recheck: form.recheck,
    }
    setDebug(null)
    gotoStep(0)
  }

  // frecce ←/→ per muoversi tra gli step
  useEffect(() => {
    if (!debug) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'ArrowRight' && debug.step + 1 < debug.totalSteps) {
        e.preventDefault()
        gotoStep(debug.step + 1)
      } else if (e.key === 'ArrowLeft' && debug.step > 0) {
        e.preventDefault()
        gotoStep(debug.step - 1)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [debug, gotoStep])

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

  const submit = () => {
    exitDebug()
    run({
      symbol: form.symbol,
      start: form.start || undefined,
      end: form.end || undefined,
      tick: form.tick ? Number(form.tick) : undefined,
      recheck: form.recheck,
    })
  }

  // righe indicatori allineate alle colonne del grafico giornaliero
  const dayRows = useMemo<IndicatorRow[]>(() => {
    if (!data) return []
    const fromDay = (key: string) => data.daily.map((p) => formatValue(p.indicators[key]))
    // metriche di stato mercato (VA del giorno vs composite di riferimento):
    // stanno in dayIndicators, allineate per indice ai profili giornalieri
    const fromState = (key: string) => data.dayIndicators.map((r) => formatValue(r[key]))
    return [
      { label: 'TPO > POC', values: fromDay('TPO Above POC') },
      { label: 'TPO < POC', values: fromDay('TPO Below POC') },
      { label: 'Rot. Factor', values: fromDay('Rotation Factor') },
      { label: 'Buying Tail', values: fromDay('Buying Tail') },
      { label: 'Selling Tail', values: fromDay('Selling Tail') },
      { label: 'VA Overlap %', values: fromState('VA Overlap %') },
      { label: 'Value Shift', values: fromState('Value Shift') },
      { label: 'POC Shift', values: fromState('POC Shift') },
    ]
  }, [data])

  return (
    <div className="app">
      <header>
        <div className="header-row">
          <Controls
            symbols={symbols}
            value={form}
            onChange={setForm}
            onSubmit={submit}
            onDebug={startDebug}
            loading={loading || debugLoading}
            resolvedTick={data && !form.tick ? data.tick : null}
          />
          {debug && (
            <div className="debug-bar">
              <h2>
                Debug — {debug.symbol}
                <span className="meta">
                  {' '}
                  giorno {debug.step + 1} di {debug.totalSteps} · {debug.periods[debug.step]} ·{' '}
                  {debug.composites.length} compositi
                </span>
              </h2>
              <div className="debug-toolbar">
                <button
                  type="button"
                  onClick={() => gotoStep(debug.step - 1)}
                  disabled={debug.step === 0 || debugLoading}
                >
                  ← Indietro
                </button>
                <button
                  type="button"
                  onClick={() => gotoStep(debug.step + 1)}
                  disabled={debug.step + 1 >= debug.totalSteps || debugLoading}
                >
                  Avanti →
                </button>
                <input
                  type="range"
                  min={0}
                  max={debug.totalSteps - 1}
                  value={debug.step}
                  onChange={(e) => gotoStep(Number(e.target.value))}
                  title={debug.periods[debug.step]}
                />
                <button type="button" onClick={exitDebug}>
                  Esci dal debug
                </button>
              </div>
            </div>
          )}
        </div>
        {(error || loadError || debugError) && (
          <div className="error">{error ?? loadError ?? debugError}</div>
        )}
      </header>

      {debug && (
        <main className="debug-view">
          <section>
            <div className="debug-eval">
              <div>
                <span className="eval-label">Applicato ({debug.appliedEvent.period}):</span>{' '}
                {describeEvent(debug.appliedEvent)}
              </div>
              {debug.pendingEvent ? (
                <>
                  <div>
                    <span className="eval-label eval-pending">
                      In valutazione ({debug.pendingEvent.period}):
                    </span>{' '}
                    {describeEvent(debug.pendingEvent)}
                  </div>
                  {debug.pendingMetrics && (
                    <div>
                      <span className="eval-label">Stato mercato (vs {debug.appliedEvent.composite}):</span>{' '}
                      VA dentro riferimento {formatValue(debug.pendingMetrics['VA Overlap %'])}% ·
                      migrazione valore {formatValue(debug.pendingMetrics['Value Shift'])} ·
                      migrazione POC {formatValue(debug.pendingMetrics['POC Shift'])}
                    </div>
                  )}
                </>
              ) : (
                <div>Fine del debug: tutti i giorni sono stati processati.</div>
              )}
            </div>
            <TPOChart
              profiles={debug.pendingDay ? [...debug.composites, debug.pendingDay] : debug.composites}
              tick={debug.tick}
              decimals={debug.decimals}
              kind="composite"
              fill
              zones={debug.zones}
              pinToEndKey={debug.step}
              pendingIndex={debug.pendingDay ? debug.composites.length : undefined}
              projectVa={
                debug.pendingDay && debug.composites.length
                  ? {
                      vah: debug.composites[debug.composites.length - 1].vahPrice,
                      val: debug.composites[debug.composites.length - 1].valPrice,
                    }
                  : null
              }
            />
          </section>
        </main>
      )}

      {!debug && data && (
        <main className="single-view">
          <section>
            <div className="view-head">
              {showDaily ? (
                <h2>
                  Giornaliero — {data.symbol}
                  <span className="meta"> indicatori per giorno sotto ogni colonna</span>
                </h2>
              ) : (
                <h2>
                  Compositi (merge) — {data.symbol}
                  <span className="meta">
                    {' '}
                    tick {data.tick} · {data.composites.length} compositi da {data.daily.length} giorni
                  </span>
                </h2>
              )}
              <button
                type="button"
                className="view-toggle"
                onClick={() => setShowDaily((v) => !v)}
              >
                {showDaily ? 'Mostra composite' : 'Mostra giornalieri'}
              </button>
            </div>
            {showDaily ? (
              <TPOChart
                profiles={data.daily}
                tick={data.tick}
                decimals={data.decimals}
                kind="daily"
                indicatorRows={dayRows}
                fill
                zones={data.zones}
              />
            ) : (
              <TPOChart
                profiles={data.composites}
                tick={data.tick}
                decimals={data.decimals}
                kind="composite"
                fill
                zones={data.zones}
              />
            )}
          </section>
        </main>
      )}
      {!debug && !data && !loading && (
        <p className="hint">
          Scegli un simbolo (es. AAT), controlla le date e premi Analizza — o Debug per il
          passo-passo.
        </p>
      )}
    </div>
  )
}
