import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { IndicatorValue, Profile } from '../types'

// Geometria del grafico (px CSS)
const ROW_H = 16
const HEADER_H = 36
const AXIS_W = 92
const COL_PAD = 14
const MIN_COL_W = 64
const IND_ROW_H = 18
const BAND_GAP = 6

const FONT_LETTERS = '12px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'
const FONT_SMALL = '10.5px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'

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
  bandBg: 'rgba(0, 0, 0, 0.25)',
  bandText: '#9fb0c8',
  up: '#38d39f',
  down: '#ff7a7a',
}

function measureCharWidth(): number {
  const ctx = document.createElement('canvas').getContext('2d')
  if (!ctx) return 7.2
  ctx.font = FONT_LETTERS
  return ctx.measureText('M').width
}
const CHAR_W = measureCharWidth()

const INVERSION_LABEL: Record<string, string> = {
  still_direction: 'continuazione',
  keep_inversion: 'inversione',
  neutral: 'neutro',
}

export interface IndicatorRow {
  label: string
  values: string[] // un valore per profilo, stesso ordine di `profiles`
}

interface Layout {
  minLevel: number
  maxLevel: number
  nRows: number
  cols: { x: number; w: number }[]
  totalW: number
  chartH: number
  bandH: number
  contentH: number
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
}

const TOOLTIP_KEYS = [
  'Open',
  'High',
  'Low',
  'Close',
  'P.O.C. Price',
  'V.A. High',
  'V.A. Low',
  'Rotation Factor',
  'IB High',
  'IB Low',
  'Single Prints',
  'Buying Tail',
  'Selling Tail',
  'Direction',
]

function formatValue(value: IndicatorValue): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'boolean') return value ? 'sì' : 'no'
  return String(value)
}

export default function TPOChart({ profiles, tick, decimals, kind, indicatorRows }: TPOChartProps) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const [viewW, setViewW] = useState(0)
  const [tooltip, setTooltip] = useState<TooltipState | null>(null)

  const toLevel = useCallback((price: number) => Math.round(price / tick), [tick])

  const layout = useMemo<Layout>(() => {
    const minLevel = Math.min(...profiles.map((p) => toLevel(p.lowPrice)))
    const maxLevel = Math.max(...profiles.map((p) => toLevel(p.highPrice)))
    const nRows = maxLevel - minLevel + 1
    let x = 0
    const cols = profiles.map((p) => {
      const maxLetters = Math.max(1, ...p.levels.map((l) => l.letters.length))
      const w = Math.max(Math.ceil(maxLetters * CHAR_W) + COL_PAD, MIN_COL_W)
      const col = { x, w }
      x += w
      return col
    })
    const chartH = HEADER_H + nRows * ROW_H
    const bandH = indicatorRows?.length ? BAND_GAP + indicatorRows.length * IND_ROW_H + 4 : 0
    return { minLevel, maxLevel, nRows, cols, totalW: x, chartH, bandH, contentH: chartH + bandH }
  }, [profiles, toLevel, indicatorRows])

  const yOf = useCallback(
    (level: number) => HEADER_H + (layout.maxLevel - level) * ROW_H,
    [layout],
  )

  const draw = useCallback(() => {
    const canvas = canvasRef.current
    const scroller = scrollRef.current
    if (!canvas || !scroller || viewW === 0) return
    const scrollLeft = scroller.scrollLeft
    const { contentH, chartH, cols, minLevel, maxLevel } = layout

    // HiDPI, con guardia sull'area totale del canvas
    let dpr = window.devicePixelRatio || 1
    if (viewW * contentH * dpr * dpr > 80_000_000) dpr = 1
    canvas.width = Math.round(viewW * dpr)
    canvas.height = Math.round(contentH * dpr)
    canvas.style.width = `${viewW}px`
    canvas.style.height = `${contentH}px`
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

    ctx.fillStyle = COLORS.panel
    ctx.fillRect(0, 0, viewW, contentH)

    // striping orizzontale dei livelli
    ctx.fillStyle = COLORS.stripe
    for (let level = maxLevel; level >= minLevel; level -= 2) {
      ctx.fillRect(AXIS_W, yOf(level), viewW - AXIS_W, ROW_H)
    }

    // colonne visibili
    const viewLo = scrollLeft
    const viewHi = scrollLeft + viewW - AXIS_W
    ctx.textBaseline = 'middle'
    profiles.forEach((profile, i) => {
      const col = cols[i]
      if (col.x + col.w < viewLo || col.x > viewHi) return
      const xs = AXIS_W + col.x - scrollLeft

      // banda Value Area
      const vahY = yOf(toLevel(profile.vahPrice))
      const valY = yOf(toLevel(profile.valPrice)) + ROW_H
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
      const ibTop = yOf(toLevel(profile.ibHigh))
      const ibBottom = yOf(toLevel(profile.ibLow)) + ROW_H
      ctx.strokeStyle = COLORS.ib
      ctx.lineWidth = 2
      ctx.beginPath()
      ctx.moveTo(xs + 2, ibTop)
      ctx.lineTo(xs + 2, ibBottom)
      ctx.stroke()

      // lettere TPO
      ctx.font = FONT_LETTERS
      ctx.save()
      ctx.beginPath()
      ctx.rect(xs, HEADER_H, col.w, chartH - HEADER_H)
      ctx.clip()
      const pocLevel = toLevel(profile.pocPrice)
      for (const cell of profile.levels) {
        const level = toLevel(cell.price)
        const y = yOf(level) + ROW_H / 2
        ctx.fillStyle = level === pocLevel ? COLORS.poc : COLORS.letters
        ctx.fillText(cell.letters, xs + 7, y)
      }
      ctx.restore()

      // marker open (sinistra) e close (destra)
      const mark = (level: number, color: string, atRight: boolean) => {
        const y = yOf(level) + ROW_H / 2
        const x0 = atRight ? xs + col.w - 4 : xs + 4
        const dx = atRight ? -5 : 5
        ctx.fillStyle = color
        ctx.beginPath()
        ctx.moveTo(x0, y - 4)
        ctx.lineTo(x0, y + 4)
        ctx.lineTo(x0 + dx, y)
        ctx.closePath()
        ctx.fill()
      }
      mark(toLevel(profile.openPrice), COLORS.open, false)
      mark(toLevel(profile.closePrice), COLORS.close, true)

      // separatore colonna
      ctx.strokeStyle = COLORS.grid
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(xs + col.w - 0.5, 0)
      ctx.lineTo(xs + col.w - 0.5, contentH)
      ctx.stroke()

      // intestazione colonna
      ctx.font = FONT_SMALL
      ctx.save()
      ctx.beginPath()
      ctx.rect(xs, 0, col.w, HEADER_H)
      ctx.clip()
      ctx.fillStyle = COLORS.header
      const name = col.w < 84 ? profile.name.slice(5) : profile.name
      ctx.fillText(name, xs + 7, 11)
      if (kind === 'composite') {
        const days = profile.mergedNames.length + 1
        const arrow = profile.direction > 0 ? '↑' : profile.direction < 0 ? '↓' : '·'
        const inv = profile.inversion ? ` ${INVERSION_LABEL[profile.inversion] ?? profile.inversion}` : ''
        ctx.fillStyle = profile.direction > 0 ? COLORS.up : profile.direction < 0 ? COLORS.down : COLORS.dim
        ctx.fillText(`${days}g ${arrow}${inv}`, xs + 7, 25)
      } else {
        const event = formatValue(profile.indicators['Direction'])
        ctx.fillStyle = event === '1' ? COLORS.up : event === '-1' ? COLORS.down : COLORS.dim
        ctx.fillText(`RF ${formatValue(profile.indicators['Rotation Factor'])}`, xs + 7, 25)
      }
      ctx.restore()

      // banda indicatori sotto la colonna
      if (indicatorRows?.length) {
        ctx.font = FONT_SMALL
        ctx.save()
        ctx.beginPath()
        ctx.rect(xs, chartH, col.w, contentH - chartH)
        ctx.clip()
        ctx.fillStyle = COLORS.bandText
        indicatorRows.forEach((row, r) => {
          const y = chartH + BAND_GAP + r * IND_ROW_H + IND_ROW_H / 2
          ctx.fillText(row.values[i] ?? '', xs + 7, y)
        })
        ctx.restore()
      }
    })

    // sfondo e righe della banda indicatori
    if (indicatorRows?.length) {
      ctx.strokeStyle = COLORS.grid
      ctx.beginPath()
      ctx.moveTo(0, chartH + 0.5)
      ctx.lineTo(viewW, chartH + 0.5)
      ctx.stroke()
    }

    // asse prezzi + etichette banda (sticky a sinistra)
    ctx.fillStyle = COLORS.axis
    ctx.fillRect(0, 0, AXIS_W, contentH)
    ctx.strokeStyle = COLORS.grid
    ctx.beginPath()
    ctx.moveTo(AXIS_W - 0.5, 0)
    ctx.lineTo(AXIS_W - 0.5, contentH)
    ctx.stroke()
    ctx.font = FONT_SMALL
    ctx.fillStyle = COLORS.dim
    ctx.textAlign = 'right'
    const step = Math.max(1, Math.ceil(20 / ROW_H))
    for (let level = maxLevel; level >= minLevel; level -= step) {
      ctx.fillText((level * tick).toFixed(decimals), AXIS_W - 8, yOf(level) + ROW_H / 2)
    }
    ctx.textAlign = 'left'
    if (indicatorRows?.length) {
      ctx.fillStyle = COLORS.bandText
      indicatorRows.forEach((row, r) => {
        ctx.fillText(row.label, 8, chartH + BAND_GAP + r * IND_ROW_H + IND_ROW_H / 2)
      })
    }
  }, [layout, profiles, viewW, tick, decimals, kind, indicatorRows, toLevel, yOf])

  useEffect(() => {
    const scroller = scrollRef.current
    if (!scroller) return
    const observer = new ResizeObserver(() => setViewW(scroller.clientWidth))
    observer.observe(scroller)
    setViewW(scroller.clientWidth)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    draw()
  }, [draw])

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
        return
      }
      const contentX = px - AXIS_W + scroller.scrollLeft
      const index = layout.cols.findIndex((c) => contentX >= c.x && contentX < c.x + c.w)
      if (index < 0) {
        setTooltip(null)
        return
      }
      const profile = profiles[index]
      const level = layout.maxLevel - Math.floor((py - HEADER_H) / ROW_H)
      const cell = profile.levels.find((l) => toLevel(l.price) === level)
      const priceLine =
        py >= HEADER_H && level >= layout.minLevel && level <= layout.maxLevel
          ? `${(level * tick).toFixed(decimals)}  ×${cell ? cell.count : 0}  ${cell ? cell.letters : ''}`
          : ''
      const subtitleParts: string[] = []
      if (kind === 'composite') {
        subtitleParts.push(`${profile.mergedNames.length + 1} giorni`)
        if (profile.inversion) subtitleParts.push(INVERSION_LABEL[profile.inversion] ?? profile.inversion)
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

  if (!profiles.length) return null

  return (
    <div className="tpo-scroll" ref={scrollRef} onScroll={onScroll}>
      <div style={{ width: AXIS_W + layout.totalW, height: layout.contentH }}>
        <canvas
          ref={canvasRef}
          style={{ position: 'sticky', left: 0, display: 'block' }}
          onMouseMove={onMouseMove}
          onMouseLeave={() => setTooltip(null)}
        />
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
