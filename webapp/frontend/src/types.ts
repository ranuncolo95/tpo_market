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
  direction: number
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

export interface AnalysisResponse {
  symbol: string
  tick: number
  decimals: number
  daily: Profile[]
  composites: Profile[]
  events: CompositeEvent[]
  dayIndicators: Record<string, IndicatorValue>[] // una riga per giorno (composito attivo)
}

export interface SymbolRange {
  first: string
  last: string
}
