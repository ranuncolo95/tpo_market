export type IndicatorValue = number | string | boolean | null

export interface LevelCell {
  price: number
  letters: string
  count: number
}

export interface Profile {
  name: string
  levels: LevelCell[] // prezzo decrescente, range contiguo del profilo
  pocPrice: number
  vahPrice: number
  valPrice: number
  ibHigh: number
  ibLow: number
  openPrice: number
  closePrice: number
  highPrice: number
  lowPrice: number
  direction: number // dove si trova ora (rinfrescata dopo i merge)
  attemptedDirection: number // direzione del breakout, congelata alla nascita
  inversion: string | null
  mergedNames: string[]
  indicators: Record<string, IndicatorValue>
}

export interface CompositeEvent {
  period: string
  kind: string
  composite: string
  detail: string
}

// zona rifiutata da un tentativo direzionale fallito (fold neutral),
// proiettata in avanti finché un periodo non la raggiunge
export interface InversionZone {
  createdBy: string // periodo che ha risolto l'inversione
  source: string // composite del tentativo fallito
  direction: number // +1: zona sopra la VAH del tentativo, -1: sotto la VAL
  lowPrice: number
  highPrice: number
  touchedBy: string | null // primo periodo che è entrato nella zona
}

export interface AnalysisResponse {
  symbol: string
  tick: number
  decimals: number
  daily: Profile[]
  composites: Profile[]
  events: CompositeEvent[]
  zones: InversionZone[]
  dayIndicators: Record<string, IndicatorValue>[] // una riga per giorno (composito attivo)
}

export interface SymbolRange {
  first: string
  last: string
}

export interface DebugStepResponse {
  symbol: string
  tick: number
  decimals: number
  step: number // indice del giorno applicato (0-based, clampato dal backend)
  totalSteps: number
  periods: string[] // nomi dei giorni, per contatore e slider
  composites: Profile[] // stato dopo i giorni [0..step] applicati
  zones: InversionZone[] // zone rifiutate note allo step corrente
  appliedEvent: CompositeEvent // decisione applicata allo step corrente
  pendingDay: Profile | null // giorno successivo in valutazione (null a fine corsa)
  pendingEvent: CompositeEvent | null // cosa farà il builder quando si avanza
  // metriche stato mercato del giorno pendente vs composite attivo
  pendingMetrics: Record<string, IndicatorValue> | null
}
