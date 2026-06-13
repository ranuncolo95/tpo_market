import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { fetchDebugStep, fetchRange, fetchSymbols, type AnalysisParams } from './api'
import Controls, { type FormState } from './components/Controls'
import TPOChart, { type LineSeries } from './components/TPOChart'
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

type BandKey = 'valueShift' | 'netInitiative' | 'conviction' | 'balance'

interface BandDef {
  key: BandKey
  label: string
  source: string // chiave della metrica nella riga di dayIndicators
  mode: 'cum' | 'raw' // somma progressiva nel tempo, o valore del singolo giorno
  decimals?: number // decimali in banda (default: quelli del prezzo)
  unit?: string
}

// indicatori selezionabili nella banda inferiore del giornaliero (dropdown)
const BAND_INDICATORS: BandDef[] = [
  { key: 'valueShift', label: 'Value Shift cum.', source: 'Value Shift', mode: 'cum' },
  { key: 'netInitiative', label: 'Net Initiative cum.', source: 'Net Initiative', mode: 'cum', decimals: 0 },
  { key: 'conviction', label: 'Conviction cum.', source: 'Conviction', mode: 'cum', decimals: 0 },
  { key: 'balance', label: 'Balance Volume %', source: 'Balance Volume %', mode: 'raw', decimals: 1, unit: '%' },
]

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
  // indicatore mostrato nella banda inferiore del giornaliero (dropdown)
  const [bandIndicator, setBandIndicator] = useState<BandKey>('valueShift')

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

  // serie del grafico a linee nella banda inferiore del giornaliero, scelta dal
  // dropdown. Un punto per colonna (allineato alla data); le serie "cum" sono
  // sommate progressivamente, le "raw" mostrano il valore del singolo giorno
  // (null = giorno senza riferimento -> niente punto).
  const bandSeries = useMemo<LineSeries>(() => {
    const def = BAND_INDICATORS.find((d) => d.key === bandIndicator) ?? BAND_INDICATORS[0]
    const decimals = def.decimals ?? data?.decimals ?? 2
    if (!data) return { label: def.label, values: [], decimals, unit: def.unit }
    if (def.mode === 'cum') {
      let acc = 0
      const values = data.dayIndicators.map((row) => {
        const v = row[def.source]
        acc += typeof v === 'number' ? v : 0
        return Math.round(acc * 1e6) / 1e6
      })
      return { label: def.label, values, decimals, unit: def.unit }
    }
    const values = data.dayIndicators.map((row) => {
      const v = row[def.source]
      return typeof v === 'number' ? v : null
    })
    return { label: def.label, values, decimals, unit: def.unit }
  }, [data, bandIndicator])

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
                  <span className="meta"> indicatore per data nella banda inferiore</span>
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
              <div className="view-actions">
                {showDaily && (
                  <select
                    className="band-select"
                    value={bandIndicator}
                    onChange={(e) => setBandIndicator(e.target.value as BandKey)}
                    title="Indicatore mostrato nella banda inferiore"
                  >
                    {BAND_INDICATORS.map((d) => (
                      <option key={d.key} value={d.key}>
                        {d.label}
                      </option>
                    ))}
                  </select>
                )}
                <button
                  type="button"
                  className="view-toggle"
                  onClick={() => setShowDaily((v) => !v)}
                >
                  {showDaily ? 'Mostra composite' : 'Mostra giornalieri'}
                </button>
              </div>
            </div>
            {showDaily ? (
              <TPOChart
                profiles={data.daily}
                tick={data.tick}
                decimals={data.decimals}
                kind="daily"
                lineSeries={bandSeries}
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
