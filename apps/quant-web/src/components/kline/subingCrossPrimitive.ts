import type { IPrimitivePaneRenderer, IPrimitivePaneView, ISeriesPrimitive, SeriesAttachedParameter, Time } from 'lightweight-charts'
import type { SubingChartEvent } from '@/utils/subingCrossVolume'
import { formatDisplayNumber } from '../../utils/marketDisplay.ts'
import { SUBING_VOLUME_TIER_COLORS } from './subingVolumeTierPrimitive.ts'

export interface SubingCrossMark {
  time: Time
  price: number
  event: SubingChartEvent
}

export const SUBING_ACTIONS = {
  LONG: { label: '多', color: '#ff6562' },
  SHORT: { label: '空', color: '#48d587' },
  REDUCE_LONG: { label: '减多', color: '#ffae51' },
  REDUCE_SHORT: { label: '减空', color: '#67b6ff' },
  NEUTRAL: { label: '中性', color: '#acb5c2' },
} as const

export function subingRatioText(ratio: number | null) {
  if (ratio === null) return '—'
  const value = formatDisplayNumber(ratio)
  // Keep rounding from putting a value on the other side of a tier boundary.
  if (ratio > 0 && value === '0.00') return '<0.01×'
  return `${[1, 2, 3].includes(Number(value)) && ratio < Number(value) ? '<' : ''}${value}×`
}

export function subingStrength(event: SubingChartEvent, period: string) {
  const includesCurrent = event.periods.some(p => p.frequency === period)
  return event.sameCount - Number(includesCurrent)
}

interface Box { x: number; y: number; w: number; h: number }

function placeLabel(occupied: Box[], x: number, y: number, sign: number, radius: number,
  w: number, h: number, width: number, height: number) {
  const edge = w / 2 + 2
  if (edge * 2 > width) return
  const aboveOrBelow = y + sign * (radius + 3 + h / 2)
  const cx = Math.max(edge, Math.min(width - edge, x))
  const fits = aboveOrBelow - h / 2 >= 1 && aboveOrBelow + h / 2 <= height - 1
  const cy = Math.max(h / 2 + 2, Math.min(height - h / 2 - 2, y))
  const candidates = fits ? [{ x: cx, y: aboveOrBelow }] : [
    { x: x - edge - radius, y: cy }, { x: x + edge + radius + 8, y: cy },
  ]
  return candidates.find(p => p.x >= edge && p.x <= width - edge
    && !occupied.some(b => Math.abs(p.x - b.x) < (w + b.w) / 2 + 1 && Math.abs(p.y - b.y) < (h + b.h) / 2 + 1))
}

/** Kept separate from the shared strategy / execution marker plugin. */
export class SubingCrossPrimitive implements ISeriesPrimitive<Time> {
  private host: SeriesAttachedParameter<Time> | null = null
  private marks: readonly SubingCrossMark[] = []
  private period = ''
  private renderer: IPrimitivePaneRenderer = { draw: target => target.useMediaCoordinateSpace(({ context, mediaSize }) => {
    if (!this.host) return
    const { chart, series } = this.host
    const { width, height } = mediaSize
    const scale = chart.timeScale()
    const compact = scale.options().barSpacing < 5
    const occupied: Box[] = []
    const visible = this.marks.flatMap(({ time, price, event }) => {
      const x = scale.timeToCoordinate(time)
      if (x === null || !Number.isFinite(x) || x < 0 || x > width) return []
      const anchor = series.priceToCoordinate(price)
      if (anchor === null || !Number.isFinite(anchor) || anchor < 0 || anchor > height) return []
      const sign = event.cross === 'GOLDEN' ? 1 : -1
      const strength = subingStrength(event, this.period)
      const radius = (compact ? 2.5 : 3.5) + strength * 0.6
      const y = anchor + sign * (radius + 3)
      occupied.push({ x, y, w: radius * 2, h: radius * 2 })
      if (event.volumeTier === 2 || event.volumeTier === 3) occupied.push({ x: x + radius + 4, y, w: 8, h: 8 })
      return [{ event, x, y, sign, strength, radius }]
    })
    // Reserve every arrow first. Prioritise strong agreement and volume when labels compete.
    visible.sort((a, b) => b.strength - a.strength || (b.event.volumeTier ?? 0) - (a.event.volumeTier ?? 0))
    context.save()
    context.textAlign = 'center'
    context.textBaseline = 'middle'
    for (const { event, x, y, sign, strength, radius } of visible) {
      const { color, label } = SUBING_ACTIONS[event.action]
      const full = event.sameCount === event.periods.length
      const tier = event.volumeTier
      const boosted = tier === 2 || tier === 3
      context.globalAlpha = tier === 0 ? 0.72 : 1
      context.fillStyle = color
      context.beginPath()
      context.moveTo(x, y - sign * radius)
      context.lineTo(x + radius, y + sign * radius)
      context.lineTo(x - radius, y + sign * radius)
      context.closePath()
      context.fill()
      if (full) {
        context.strokeStyle = '#f5f8ff'
        context.lineWidth = 1
        context.stroke()
      }
      if (boosted) {
        context.fillStyle = SUBING_VOLUME_TIER_COLORS.dark[tier]
        context.beginPath()
        const dx = x + radius + 4
        if (tier === 2) context.arc(dx, y, 2.5, 0, Math.PI * 2)
        else {
          context.moveTo(dx, y - 4)
          context.lineTo(dx + 4, y)
          context.lineTo(dx, y + 4)
          context.lineTo(dx - 4, y)
          context.closePath()
        }
        context.fill()
      }
      const summary = `${label} ${subingRatioText(event.volumeRatio)}`
      const text = strength && !compact ? `${summary} · ${event.sameCount}/4` : summary
      context.font = `${strength >= 2 || boosted ? 700 : 500} ${compact ? 10 : 11}px system-ui, sans-serif`
      const w = Math.ceil(context.measureText(text).width) + 10
      const h = compact ? 15 : 18
      const position = placeLabel(occupied, x, y, sign, radius, w, h, width, height)
      if (!position) continue
      const { x: cx, y: cy } = position
      occupied.push({ x: cx, y: cy, w, h })
      context.beginPath()
      context.roundRect(cx - w / 2, cy - h / 2, w, h, 4)
      context.fillStyle = '#111923e8'
      context.fill()
      if (strength) {
        context.strokeStyle = color
        context.lineWidth = full ? 2 : strength >= 2 ? 1.25 : 0.65
        context.stroke()
      }
      context.fillStyle = color
      context.fillText(text, cx, cy)
    }
    context.restore()
  }) }
  private view: IPrimitivePaneView = { zOrder: () => 'top', renderer: () => this.renderer }
  attached(host: SeriesAttachedParameter<Time>) { this.host = host }
  detached() { this.host = null; this.marks = [] }
  paneViews() { return [this.view] }
  setData(marks: readonly SubingCrossMark[], period: string) {
    this.marks = marks
    this.period = period
    this.host?.requestUpdate()
  }
}
