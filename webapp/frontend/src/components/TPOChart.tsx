import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { IndicatorValue, InversionZone, Profile } from '../types'

// Geometria base (px CSS, a zoom 1)
const BASE_ROW_H = 18
const BASE_FONT = 12
const HEADER_H = 36
const AXIS_W = 92
const BASE_COL_PAD = 14
const BASE_MIN_COL_W = 64
const IND_ROW_H = 17
const LINE_BAND_H = 104 // altezza banda del grafico a linee dell'indicatore
const LINE_PAD_T = 14 // margini interni della banda (sopra/sotto la spezzata)
const LINE_PAD_B = 10
const ZOOM_MIN = 0.2
const ZOOM_MAX = 2.5
const ZOOM_STEP = 1.25

const MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'
const FONT_SMALL = `10.5px ${MONO}`

const COLORS = {
  panel: '#171a21',
  axis: '#1d212b',
  stripe: 'rgba(255, 255, 255, 0.025)',
  grid: 'rgba(255, 255, 255, 0.07)',
  letters: '#aeb8ca',
  poc: '#ffb454',
  vaFill: 'rgba(96, 140, 255, 0.13)',
  vaEdge: 'rgba(96, 140, 255, 0.45)',
  ib: '#38d39f',
  open: '#5cc8ff',
  close: '#ff7a7a',
  header: '#8d99ad',
  dim: '#67718a',
  bandText: '#9fb0c8',
  up: '#38d39f',
  down: '#ff7a7a',
  pending: '#ffd166',
  line: '#5b8cff',
  vaProject: 'rgba(96, 140, 255, 0.85)',
  // tentativo su fallito (ribassista) -> rosso; giù fallito (rialzista) -> verde
  zoneFillBear: 'rgba(255, 122, 122, 0.10)',
  zoneEdgeBear: 'rgba(255, 122, 122, 0.6)',
  zoneFillBull: 'rgba(56, 211, 159, 0.10)',
  zoneEdgeBull: 'rgba(56, 211, 159, 0.6)',
}

function measureCharWidth(): number {
  const ctx = document.createElement('canvas').getContext('2d')
  if (!ctx) return 7.2
  ctx.font = `${BASE_FONT}px ${MONO}`
  return ctx.measureText('M').width
}
const BASE_CHAR_W = measureCharWidth()

const INVERSION_LABEL: Record<string, string> = {
  still_direction: 'continuazione',
  keep_inversion: 'inversione',
  neutral: 'tentativo fallito',
}

export interface IndicatorRow {
  label: string
  values: string[] // un valore per profilo, stesso ordine di `profiles`
}

export interface LineSeries {
  label: string
  // un valore per profilo (stesso ordine di `profiles`); null = nessun dato,
  // spezza la linea senza disegnare un punto
  values: (number | null)[]
  decimals?: number // decimali delle etichette della banda (default: quelli del prezzo)
  unit?: string // suffisso del valore (es. "%")
}

interface TooltipState {
  x: number
  y: number
  title: string
  subtitle: string
  priceLine: string
  rows: [string, string][]
}

interface TPOChartProps {
  profiles: Profile[]
  tick: number
  decimals: number
  kind: 'composite' | 'daily'
  indicatorRows?: IndicatorRow[]
  // grafico a linee nella banda inferiore (al posto di indicatorRows): un punto
  // per colonna, allineato al centro della relativa data
  lineSeries?: LineSeries | null
  height?: string // altezza CSS fissa del pannello (es. "38vh"); ignorata se fill
  fill?: boolean // riempi tutto lo spazio verticale disponibile (layout flex)
  pendingIndex?: number // debug: colonna "in valutazione" (bordo tratteggiato)
  projectVa?: { vah: number; val: number } | null // debug: VA del composite attivo proiettata
  zones?: InversionZone[] // zone rifiutate proiettate fino al tocco (o al bordo destro)
  // quando questo valore cambia, la vista scrolla all'estremo destro (ultimo
  // periodo); tra un cambio e l'altro lo scroll orizzontale resta libero
  pinToEndKey?: number | string
}

const TOOLTIP_KEYS = [
  'Open',
  'High',
  'Low',
  'Close',
  'P.O.C. Price',
  'P.O.C. Count',
  'V.A. High',
  'V.A. Low',
  'Value Area Count',
  'TPO Count',
  'TPO Above POC',
  'TPO Below POC',
  'Rotation Factor',
  'IB High',
  'IB Low',
  'Buying Tail',
  'Selling Tail',
]

function formatValue(value: IndicatorValue): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'boolean') return value ? 'sì' : 'no'
  return String(value)
}

export default function TPOChart({
  profiles,
  tick,
  decimals,
  kind,
  indicatorRows,
  lineSeries,
  height,
  fill,
  pendingIndex,
  projectVa,
  zones,
  pinToEndKey,
}: TPOChartProps) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [view, setView] = useState({ w: 0, h: 0 })
  const [zoom, setZoom] = useState(1)
  const [tooltip, setTooltip] = useState<TooltipState | null>(null)
  const [dragging, setDragging] = useState(false)
  // colonna sotto il cursore: evidenzia il punto allineato nel grafico a linee
  const [hoverIndex, setHoverIndex] = useState<number | null>(null)
  // pan con drag del mouse: posizione iniziale e scrollLeft alla pressione
  const dragRef = useRef<{ x: number; left: number; moved: boolean } | null>(null)
  // stato dell'ultimo draw, per mappare il mouse su livelli/prezzi
  const drawState = useRef({ rowH: BASE_ROW_H, minLevel: 0, maxLevel: 0, bandTop: 0 })
  // ancora per mantenere il punto guardato quando cambia lo zoom
  const zoomAnchor = useRef<{ ratio: number; viewportX: number } | null>(null)

  const toLevel = useCallback((price: number) => Math.round(price / tick), [tick])

  const layout = useMemo(() => {
    const charW = BASE_CHAR_W * zoom
    const pad = Math.max(4, BASE_COL_PAD * zoom)
    const minW = Math.max(20, BASE_MIN_COL_W * zoom)
    let x = 0
    const cols = profiles.map((p) => {
      const maxLetters = Math.max(1, ...p.levels.map((l) => l.letters.length))
      const w = Math.max(Math.ceil(maxLetters * charW) + pad, minW)
      const col = { x, w }
      x += w
      return col
    })
    return { cols, totalW: x, charW }
  }, [profiles, zoom])

  const bandH = lineSeries
    ? LINE_BAND_H
    : indicatorRows?.length
      ? indicatorRows.length * IND_ROW_H + 10
      : 0

  const draw = useCallback(() => {
    const canvas = canvasRef.current
    const scroller = scrollRef.current
    if (!canvas || !scroller || view.w === 0 || view.h === 0) return
    const { w: viewW, h: viewH } = view
    const scrollLeft = scroller.scrollLeft
    const { cols, charW } = layout

    const dpr = window.devicePixelRatio || 1
    canvas.width = Math.round(viewW * dpr)
    canvas.height = Math.round(viewH * dpr)
    canvas.style.width = `${viewW}px`
    canvas.style.height = `${viewH}px`
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

    ctx.fillStyle = COLORS.panel
    ctx.fillRect(0, 0, viewW, viewH)

    // profili visibili -> range di prezzo dinamico
    const viewLo = scrollLeft
    const viewHi = scrollLeft + viewW - AXIS_W
    let visible = profiles
      .map((p, i) => ({ p, col: cols[i], i }))
      .filter(({ col }) => col.x + col.w >= viewLo && col.x <= viewHi)
    if (!visible.length) visible = profiles.map((p, i) => ({ p, col: cols[i], i }))
    const minLevel = Math.min(...visible.map(({ p }) => toLevel(p.lowPrice))) - 1
    const maxLevel = Math.max(...visible.map(({ p }) => toLevel(p.highPrice))) + 1
    const nRows = maxLevel - minLevel + 1
    const bandTop = viewH - bandH
    const chartAreaH = bandTop - HEADER_H
    const rowH = Math.min(chartAreaH / nRows, BASE_ROW_H * zoom)
    const yOf = (level: number) => HEADER_H + (maxLevel - level) * rowH
    drawState.current = { rowH, minLevel, maxLevel, bandTop }

    // mappatura verticale della banda (grafico a linee): scala RELATIVA ai soli
    // periodi visibili (come l'asse prezzi), così su intervalli lunghi la linea
    // non resta schiacciata. Si ricalcola a ogni scroll/zoom.
    let lineLo = 0
    let lineHi = 0
    if (lineSeries) {
      const vis = visible
        .map(({ i }) => lineSeries.values[i])
        .filter((v): v is number => typeof v === 'number' && Number.isFinite(v))
      if (vis.length) {
        lineLo = Math.min(...vis)
        lineHi = Math.max(...vis)
      }
      // finestra con un solo valore (o tutti uguali): centra la linea
      if (lineLo === lineHi) {
        lineLo -= 1
        lineHi += 1
      }
    }
    const lineSpan = lineHi - lineLo || 1
    const yBandOf = (v: number) =>
      bandTop + LINE_PAD_T + ((lineHi - v) / lineSpan) * (bandH - LINE_PAD_T - LINE_PAD_B)
    const xCenterOf = (i: number) => AXIS_W + cols[i].x + cols[i].w / 2 - scrollLeft
    const bandDec = lineSeries?.decimals ?? decimals
    const fmtBand = (v: number) => v.toFixed(bandDec) + (lineSeries?.unit ?? '')

    const fontSize = Math.min(BASE_FONT * zoom, rowH - 1)
    const fontLetters = `${fontSize.toFixed(1)}px ${MONO}`

    // striping orizzontale dei livelli
    if (rowH >= 5) {
      ctx.fillStyle = COLORS.stripe
      for (let level = maxLevel; level >= minLevel; level -= 2) {
        ctx.fillRect(AXIS_W, yOf(level), viewW - AXIS_W, rowH)
      }
    }

    ctx.textBaseline = 'middle'
    let lastLabelEnd = -Infinity
    for (const { p: profile, col, i } of visible) {
      const xs = AXIS_W + col.x - scrollLeft

      // banda Value Area
      const vahY = yOf(toLevel(profile.vahPrice))
      const valY = yOf(toLevel(profile.valPrice)) + rowH
      ctx.fillStyle = COLORS.vaFill
      ctx.fillRect(xs + 1, vahY, col.w - 2, valY - vahY)
      ctx.strokeStyle = COLORS.vaEdge
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(xs + 1, vahY + 0.5)
      ctx.lineTo(xs + col.w - 1, vahY + 0.5)
      ctx.moveTo(xs + 1, valY - 0.5)
      ctx.lineTo(xs + col.w - 1, valY - 0.5)
      ctx.stroke()

      // staffa Initial Balance sul bordo sinistro
      ctx.strokeStyle = COLORS.ib
      ctx.lineWidth = Math.min(2, Math.max(1, 2 * zoom))
      ctx.beginPath()
      ctx.moveTo(xs + 2, yOf(toLevel(profile.ibHigh)))
      ctx.lineTo(xs + 2, yOf(toLevel(profile.ibLow)) + rowH)
      ctx.stroke()

      // lettere TPO (o barre compatte quando il testo non è leggibile)
      ctx.save()
      ctx.beginPath()
      ctx.rect(xs, HEADER_H, col.w, chartAreaH)
      ctx.clip()
      const pocLevel = toLevel(profile.pocPrice)
      const asBars = fontSize < 5
      ctx.font = fontLetters
      for (const cell of profile.levels) {
        const level = toLevel(cell.price)
        const y = yOf(level)
        ctx.fillStyle = level === pocLevel ? COLORS.poc : COLORS.letters
        if (asBars) {
          ctx.fillRect(xs + 4, y + rowH * 0.2, cell.letters.length * charW, Math.max(1, rowH * 0.6))
        } else {
          ctx.fillText(cell.letters, xs + Math.max(4, 7 * zoom), y + rowH / 2)
        }
      }
      ctx.restore()

      // marker open (sinistra) e close (destra)
      const markSize = Math.min(4, Math.max(2, rowH / 3))
      const mark = (level: number, color: string, atRight: boolean) => {
        const y = yOf(level) + rowH / 2
        const x0 = atRight ? xs + col.w - 3 : xs + 3
        const dx = atRight ? -markSize - 1 : markSize + 1
        ctx.fillStyle = color
        ctx.beginPath()
        ctx.moveTo(x0, y - markSize)
        ctx.lineTo(x0, y + markSize)
        ctx.lineTo(x0 + dx, y)
        ctx.closePath()
        ctx.fill()
      }
      mark(toLevel(profile.openPrice), COLORS.open, false)
      mark(toLevel(profile.closePrice), COLORS.close, true)

      // debug: colonna in valutazione, non ancora applicata
      if (i === pendingIndex) {
        ctx.save()
        ctx.strokeStyle = COLORS.pending
        ctx.setLineDash([6, 4])
        ctx.lineWidth = 1.5
        ctx.strokeRect(xs + 2, HEADER_H + 1, col.w - 4, chartAreaH - 2)
        ctx.restore()
      }

      // separatore colonna
      ctx.strokeStyle = COLORS.grid
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(xs + col.w - 0.5, 0)
      ctx.lineTo(xs + col.w - 0.5, viewH)
      ctx.stroke()

      // intestazione colonna (salta le etichette che si sovrapporrebbero)
      if (xs > lastLabelEnd + 4) {
        ctx.font = FONT_SMALL
        ctx.fillStyle = i === pendingIndex ? COLORS.pending : COLORS.header
        const name =
          i === pendingIndex
            ? `${profile.name} ?`
            : col.w < 84
              ? profile.name.slice(5)
              : profile.name
        ctx.fillText(name, xs + 4, 11)
        lastLabelEnd = xs + ctx.measureText(name).width + 4
        if (col.w >= 64) {
          if (kind === 'composite') {
            const days = profile.mergedNames.length + 1
            const arrow = profile.direction > 0 ? '↑' : profile.direction < 0 ? '↓' : '·'
            // mostra il tentativo originale quando differisce dalla direzione
            // attuale (es. ha rotto al ribasso ma i merge l'hanno riportato su)
            const att =
              profile.attemptedDirection !== profile.direction && profile.attemptedDirection !== 0
                ? ` (tent ${profile.attemptedDirection > 0 ? '↑' : '↓'})`
                : ''
            const inv = profile.inversion
              ? ` ${INVERSION_LABEL[profile.inversion] ?? profile.inversion}`
              : ''
            ctx.fillStyle =
              profile.direction > 0 ? COLORS.up : profile.direction < 0 ? COLORS.down : COLORS.dim
            ctx.save()
            ctx.beginPath()
            ctx.rect(xs, 0, col.w, HEADER_H)
            ctx.clip()
            ctx.fillText(`${days}g ${arrow}${att}${inv}`, xs + 4, 25)
            ctx.restore()
          } else {
            const dir = formatValue(profile.indicators['Direction'])
            ctx.fillStyle = dir === '1' ? COLORS.up : dir === '-1' ? COLORS.down : COLORS.dim
            ctx.fillText(`RF ${formatValue(profile.indicators['Rotation Factor'])}`, xs + 4, 25)
          }
        }
      }

      // banda indicatori sotto la colonna (testo per riga; saltata se è attivo
      // il grafico a linee, che viene disegnato dopo il ciclo sulle colonne)
      if (!lineSeries && indicatorRows?.length) {
        ctx.font = FONT_SMALL
        ctx.save()
        ctx.beginPath()
        ctx.rect(xs, bandTop, col.w, bandH)
        ctx.clip()
        ctx.fillStyle = COLORS.bandText
        indicatorRows.forEach((row, r) => {
          ctx.fillText(row.values[i] ?? '', xs + 4, bandTop + 6 + r * IND_ROW_H + IND_ROW_H / 2)
        })
        ctx.restore()
      }
    }

    if (bandH > 0) {
      ctx.strokeStyle = COLORS.grid
      ctx.beginPath()
      ctx.moveTo(0, bandTop + 0.5)
      ctx.lineTo(viewW, bandTop + 0.5)
      ctx.stroke()
    }

    // guida verticale sotto la data in hover: collega la colonna al suo punto
    // nella banda del grafico a linee (allineamento data <-> valore)
    if (hoverIndex != null && cols[hoverIndex]) {
      const x = xCenterOf(hoverIndex)
      if (x >= AXIS_W && x <= viewW) {
        ctx.save()
        ctx.strokeStyle = COLORS.vaEdge
        ctx.setLineDash([4, 4])
        ctx.lineWidth = 1
        ctx.beginPath()
        ctx.moveTo(x + 0.5, HEADER_H)
        ctx.lineTo(x + 0.5, viewH)
        ctx.stroke()
        ctx.restore()
      }
    }

    // banda inferiore: grafico a linee dell'indicatore cumulato, un punto per
    // colonna allineato al centro della relativa data (stesso scroll del grafico)
    if (lineSeries) {
      ctx.save()
      ctx.beginPath()
      ctx.rect(AXIS_W, bandTop, viewW - AXIS_W, bandH)
      ctx.clip()

      // baseline a zero
      const zeroY = yBandOf(0)
      ctx.strokeStyle = COLORS.grid
      ctx.setLineDash([3, 3])
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(AXIS_W, zeroY + 0.5)
      ctx.lineTo(viewW, zeroY + 0.5)
      ctx.stroke()
      ctx.setLineDash([])

      // spezzata su tutta la serie (i tratti fuori vista finiscono nel clip)
      ctx.strokeStyle = COLORS.line
      ctx.lineWidth = 1.5
      ctx.beginPath()
      let started = false
      lineSeries.values.forEach((v, i) => {
        if (typeof v !== 'number' || !Number.isFinite(v)) {
          started = false
          return
        }
        const x = xCenterOf(i)
        const y = yBandOf(v)
        if (started) ctx.lineTo(x, y)
        else ctx.moveTo(x, y)
        started = true
      })
      ctx.stroke()

      // punti (solo quelli visibili)
      ctx.fillStyle = COLORS.line
      lineSeries.values.forEach((v, i) => {
        if (typeof v !== 'number' || !Number.isFinite(v)) return
        const x = xCenterOf(i)
        if (x < AXIS_W - 4 || x > viewW + 4) return
        ctx.beginPath()
        ctx.arc(x, yBandOf(v), 2, 0, Math.PI * 2)
        ctx.fill()
      })

      // punto sotto la data in hover, evidenziato col valore
      if (hoverIndex != null) {
        const v = lineSeries.values[hoverIndex]
        if (typeof v === 'number' && Number.isFinite(v)) {
          const x = xCenterOf(hoverIndex)
          const y = yBandOf(v)
          ctx.fillStyle = COLORS.poc
          ctx.beginPath()
          ctx.arc(x, y, 3.5, 0, Math.PI * 2)
          ctx.fill()
          ctx.font = FONT_SMALL
          ctx.textAlign = 'center'
          ctx.fillText(fmtBand(v), x, y - 8)
          ctx.textAlign = 'left'
        }
      }
      ctx.restore()
    }

    // zone rifiutate (tentativi direzionali falliti): banda proiettata dal
    // composite che le ha generate fino al periodo che le raggiunge, o fino
    // al bordo destro se la price discovery non è ancora avvenuta
    if (zones?.length) {
      const colIndexOf = (period: string) =>
        profiles.findIndex((p) => p.name === period || p.mergedNames.includes(period))
      ctx.save()
      ctx.beginPath()
      ctx.rect(AXIS_W, HEADER_H, viewW - AXIS_W, chartAreaH)
      ctx.clip()
      for (const zone of zones) {
        const startIdx = colIndexOf(zone.createdBy)
        if (startIdx < 0) continue
        const startCol = cols[startIdx]
        const x0 = AXIS_W + startCol.x + startCol.w - scrollLeft
        let x1 = viewW
        if (zone.touchedBy) {
          const endIdx = colIndexOf(zone.touchedBy)
          if (endIdx >= 0) x1 = AXIS_W + cols[endIdx].x + cols[endIdx].w - scrollLeft
        }
        if (x1 <= Math.max(x0, AXIS_W)) continue
        const yTop = yOf(toLevel(zone.highPrice))
        const yBot = yOf(toLevel(zone.lowPrice)) + rowH
        // tentativo ribassista fallito (-1) -> rialzista -> verde; su -> rosso
        const bull = zone.direction < 0
        const fill = bull ? COLORS.zoneFillBull : COLORS.zoneFillBear
        const edge = bull ? COLORS.zoneEdgeBull : COLORS.zoneEdgeBear
        ctx.fillStyle = fill
        ctx.fillRect(x0, yTop, x1 - x0, yBot - yTop)
        ctx.strokeStyle = edge
        ctx.setLineDash([4, 4])
        ctx.lineWidth = 1
        ctx.beginPath()
        ctx.moveTo(x0, yTop + 0.5)
        ctx.lineTo(x1, yTop + 0.5)
        ctx.moveTo(x0, yBot - 0.5)
        ctx.lineTo(x1, yBot - 0.5)
        ctx.stroke()
        ctx.setLineDash([])
        ctx.font = FONT_SMALL
        ctx.fillStyle = edge
        const state = zone.touchedBy ? `→ ${zone.touchedBy}` : 'aperta'
        ctx.fillText(`zona ${zone.source} ${state}`, Math.max(x0, AXIS_W) + 6, yTop + 9)
      }
      ctx.restore()
    }

    // debug: VAH/VAL del composite attivo proiettate su tutto il grafico,
    // per vedere a occhio se POC/close del giorno pendente cadono dentro
    if (projectVa) {
      const vahY = yOf(toLevel(projectVa.vah))
      const valY = yOf(toLevel(projectVa.val)) + rowH
      ctx.save()
      ctx.strokeStyle = COLORS.vaProject
      ctx.setLineDash([8, 5])
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(AXIS_W, vahY + 0.5)
      ctx.lineTo(viewW, vahY + 0.5)
      ctx.moveTo(AXIS_W, valY - 0.5)
      ctx.lineTo(viewW, valY - 0.5)
      ctx.stroke()
      ctx.setLineDash([])
      ctx.font = FONT_SMALL
      ctx.fillStyle = COLORS.vaProject
      ctx.fillText('VAH attiva', AXIS_W + 6, vahY - 6)
      ctx.fillText('VAL attiva', AXIS_W + 6, valY + 8)
      ctx.restore()
    }

    // asse prezzi + etichette banda (fissi a sinistra)
    ctx.fillStyle = COLORS.axis
    ctx.fillRect(0, 0, AXIS_W, viewH)
    ctx.strokeStyle = COLORS.grid
    ctx.beginPath()
    ctx.moveTo(AXIS_W - 0.5, 0)
    ctx.lineTo(AXIS_W - 0.5, viewH)
    ctx.stroke()
    ctx.font = FONT_SMALL
    ctx.fillStyle = COLORS.dim
    ctx.textAlign = 'right'
    const step = Math.max(1, Math.ceil(16 / rowH))
    for (let level = maxLevel; level >= minLevel; level -= step) {
      ctx.fillText((level * tick).toFixed(decimals), AXIS_W - 8, yOf(level) + rowH / 2)
    }
    ctx.textAlign = 'left'
    if (lineSeries) {
      // etichetta serie + estremi del range, nell'asse fisso a sinistra
      ctx.fillStyle = COLORS.bandText
      ctx.fillText(lineSeries.label, 8, bandTop + LINE_PAD_T)
      ctx.fillStyle = COLORS.dim
      ctx.textAlign = 'right'
      ctx.fillText(fmtBand(lineHi), AXIS_W - 8, yBandOf(lineHi))
      if (lineLo !== lineHi) ctx.fillText(fmtBand(lineLo), AXIS_W - 8, yBandOf(lineLo))
      ctx.textAlign = 'left'
    } else if (indicatorRows?.length) {
      ctx.fillStyle = COLORS.bandText
      indicatorRows.forEach((row, r) => {
        ctx.fillText(row.label, 8, bandTop + 6 + r * IND_ROW_H + IND_ROW_H / 2)
      })
    }
  }, [layout, profiles, view, zoom, tick, decimals, kind, indicatorRows, lineSeries, hoverIndex, bandH, toLevel, pendingIndex, projectVa, zones])

  useEffect(() => {
    const scroller = scrollRef.current
    if (!scroller) return
    const observer = new ResizeObserver(() =>
      setView({ w: scroller.clientWidth, h: scroller.clientHeight }),
    )
    observer.observe(scroller)
    setView({ w: scroller.clientWidth, h: scroller.clientHeight })
    return () => observer.disconnect()
  }, [])

  // dopo un cambio di zoom, ripristina il punto che si stava guardando
  useEffect(() => {
    const scroller = scrollRef.current
    if (scroller && zoomAnchor.current) {
      const { ratio, viewportX } = zoomAnchor.current
      zoomAnchor.current = null
      scroller.scrollLeft = ratio * layout.totalW - (viewportX - AXIS_W)
    }
    draw()
  }, [draw, layout.totalW])

  // quando cambia pinToEndKey (es. uno step del debug) porta la vista
  // sull'ultimo periodo; lo scroll manuale tra uno step e l'altro non
  // ritocca questo perché la chiave resta invariata
  const lastPin = useRef<number | string | undefined>(undefined)
  useEffect(() => {
    if (pinToEndKey === undefined || pinToEndKey === lastPin.current) return
    const scroller = scrollRef.current
    if (!scroller || layout.totalW === 0) return
    lastPin.current = pinToEndKey
    scroller.scrollLeft = scroller.scrollWidth
    requestAnimationFrame(draw)
  }, [pinToEndKey, layout.totalW, draw])

  const applyZoom = useCallback(
    (factor: number, viewportX?: number) => {
      const scroller = scrollRef.current
      setZoom((z) => {
        const next = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, z * factor))
        if (next !== z && scroller && layout.totalW > 0) {
          const anchorX = viewportX ?? AXIS_W + (view.w - AXIS_W) / 2
          zoomAnchor.current = {
            ratio: (scroller.scrollLeft + anchorX - AXIS_W) / layout.totalW,
            viewportX: anchorX,
          }
        }
        return next
      })
    },
    [layout.totalW, view.w],
  )

  // rotella: scroll orizzontale; con Ctrl: zoom (listener non-passive per il preventDefault)
  useEffect(() => {
    const scroller = scrollRef.current
    if (!scroller) return
    const onWheel = (e: WheelEvent) => {
      if (e.ctrlKey) {
        e.preventDefault()
        applyZoom(e.deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP, e.offsetX)
      } else if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
        e.preventDefault()
        scroller.scrollLeft += e.deltaY
        requestAnimationFrame(draw)
      }
    }
    scroller.addEventListener('wheel', onWheel, { passive: false })
    return () => scroller.removeEventListener('wheel', onWheel)
  }, [applyZoom, draw])

  const onScroll = useCallback(() => {
    requestAnimationFrame(draw)
  }, [draw])

  const onMouseMove = useCallback(
    (e: React.MouseEvent<HTMLCanvasElement>) => {
      const scroller = scrollRef.current
      if (!scroller) return
      const rect = e.currentTarget.getBoundingClientRect()
      const px = e.clientX - rect.left
      const py = e.clientY - rect.top
      if (px < AXIS_W) {
        setTooltip(null)
        setHoverIndex(null)
        return
      }
      const contentX = px - AXIS_W + scroller.scrollLeft
      const index = layout.cols.findIndex((c) => contentX >= c.x && contentX < c.x + c.w)
      if (index < 0) {
        setTooltip(null)
        setHoverIndex(null)
        return
      }
      setHoverIndex(index)
      const profile = profiles[index]
      const { rowH, minLevel, maxLevel, bandTop } = drawState.current
      const level = maxLevel - Math.floor((py - HEADER_H) / rowH)
      const inChart = py >= HEADER_H && py < bandTop && level >= minLevel && level <= maxLevel
      const cell = inChart ? profile.levels.find((l) => toLevel(l.price) === level) : undefined
      const priceLine = inChart
        ? `${(level * tick).toFixed(decimals)}  ×${cell ? cell.count : 0}  ${cell ? cell.letters : ''}`
        : ''
      const subtitleParts: string[] = []
      if (kind === 'composite') {
        subtitleParts.push(`${profile.mergedNames.length + 1} giorni`)
        const dirArrow = (d: number) => (d > 0 ? '↑' : d < 0 ? '↓' : '·')
        subtitleParts.push(`dir ${dirArrow(profile.direction)}`)
        if (profile.attemptedDirection !== profile.direction && profile.attemptedDirection !== 0)
          subtitleParts.push(`tentativo ${dirArrow(profile.attemptedDirection)}`)
        if (profile.inversion)
          subtitleParts.push(INVERSION_LABEL[profile.inversion] ?? profile.inversion)
      }
      setTooltip({
        x: e.clientX + 14,
        y: e.clientY + 14,
        title: profile.name,
        subtitle: subtitleParts.join(' · '),
        priceLine,
        rows: TOOLTIP_KEYS.map((key) => [key, formatValue(profile.indicators[key])]),
      })
    },
    [layout, profiles, tick, decimals, kind, toLevel],
  )

  // pan trascinando col tasto sinistro; pointer capture per non perdere il
  // drag quando il cursore esce dalla canvas
  const onPointerDown = useCallback((e: React.PointerEvent<HTMLCanvasElement>) => {
    const scroller = scrollRef.current
    if (!scroller || e.button !== 0) return
    dragRef.current = { x: e.clientX, left: scroller.scrollLeft, moved: false }
    setTooltip(null)
    setHoverIndex(null)
    e.currentTarget.setPointerCapture(e.pointerId)
  }, [])

  const onPointerMove = useCallback(
    (e: React.PointerEvent<HTMLCanvasElement>) => {
      const drag = dragRef.current
      if (!drag) {
        onMouseMove(e)
        return
      }
      const scroller = scrollRef.current
      if (!scroller) return
      const dx = e.clientX - drag.x
      if (!drag.moved && Math.abs(dx) > 3) {
        drag.moved = true
        setDragging(true)
      }
      scroller.scrollLeft = drag.left - dx
      requestAnimationFrame(draw)
    },
    [onMouseMove, draw],
  )

  const onPointerUp = useCallback((e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!dragRef.current) return
    dragRef.current = null
    setDragging(false)
    if (e.currentTarget.hasPointerCapture(e.pointerId))
      e.currentTarget.releasePointerCapture(e.pointerId)
  }, [])

  if (!profiles.length) return null

  return (
    <div className={fill ? 'tpo-panel tpo-panel--fill' : 'tpo-panel'}>
      <div className="tpo-toolbar">
        <button type="button" onClick={() => applyZoom(1 / ZOOM_STEP)} title="Zoom out (Ctrl+rotella)">
          −
        </button>
        <span>{Math.round(zoom * 100)}%</span>
        <button type="button" onClick={() => applyZoom(ZOOM_STEP)} title="Zoom in (Ctrl+rotella)">
          +
        </button>
      </div>
      <div className="tpo-scroll" ref={scrollRef} onScroll={onScroll} style={fill ? undefined : { height }}>
        <div style={{ width: AXIS_W + layout.totalW, height: '100%' }}>
          <canvas
            ref={canvasRef}
            style={{
              position: 'sticky',
              left: 0,
              display: 'block',
              cursor: dragging ? 'grabbing' : 'grab',
            }}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onMouseLeave={() => {
              setTooltip(null)
              setHoverIndex(null)
            }}
          />
        </div>
      </div>
      {tooltip && (
        <div className="tpo-tip" style={{ left: tooltip.x, top: tooltip.y }}>
          <div className="tip-title">
            {tooltip.title}
            {tooltip.subtitle && <span className="tip-sub"> {tooltip.subtitle}</span>}
          </div>
          {tooltip.priceLine && <div className="tip-price">{tooltip.priceLine}</div>}
          <table>
            <tbody>
              {tooltip.rows.map(([label, value]) => (
                <tr key={label}>
                  <td>{label}</td>
                  <td>{value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
