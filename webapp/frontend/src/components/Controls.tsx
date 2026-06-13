export interface FormState {
  symbol: string
  start: string
  end: string
  tick: string // vuoto = automatico
  recheck: boolean
}

interface ControlsProps {
  symbols: string[]
  value: FormState
  onChange: (value: FormState) => void
  onSubmit: () => void
  onDebug: () => void
  loading: boolean
  resolvedTick: number | null
}

export default function Controls({
  symbols,
  value,
  onChange,
  onSubmit,
  onDebug,
  loading,
  resolvedTick,
}: ControlsProps) {
  const set = (patch: Partial<FormState>) => onChange({ ...value, ...patch })

  return (
    <form
      className="controls"
      onSubmit={(e) => {
        e.preventDefault()
        onSubmit()
      }}
    >
      <label>
        Simbolo
        <input
          list="tpo-symbols"
          value={value.symbol}
          onChange={(e) => set({ symbol: e.target.value.toUpperCase() })}
          placeholder="es. AAT"
        />
        <datalist id="tpo-symbols">
          {symbols.map((s) => (
            <option key={s} value={s} />
          ))}
        </datalist>
      </label>
      <label>
        Da
        <input type="date" value={value.start} onChange={(e) => set({ start: e.target.value })} />
      </label>
      <label>
        A
        <input type="date" value={value.end} onChange={(e) => set({ end: e.target.value })} />
      </label>
      <label>
        Tick
        <input
          type="number"
          step="any"
          min="0"
          value={value.tick}
          onChange={(e) => set({ tick: e.target.value })}
          placeholder={resolvedTick !== null ? `auto (${resolvedTick})` : 'auto'}
        />
      </label>
      <label className="check">
        <input
          type="checkbox"
          checked={value.recheck}
          onChange={(e) => set({ recheck: e.target.checked })}
        />
        recheck merge
      </label>
      <button type="submit" disabled={loading || !value.symbol}>
        {loading ? 'Analisi…' : 'Analizza'}
      </button>
      <button
        type="button"
        onClick={onDebug}
        disabled={loading || !value.symbol}
        title="Passo-passo: un giorno alla volta con la valutazione di merge/inversione"
      >
        Debug
      </button>
    </form>
  )
}
