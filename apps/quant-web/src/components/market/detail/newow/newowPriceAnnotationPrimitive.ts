import type { IPrimitivePaneRenderer, IPrimitivePaneView, ISeriesPrimitive, SeriesAttachedParameter, Time } from 'lightweight-charts'

import { MAIN_RISE_LABEL_FONT, reserveNewowLabel } from '../../../../utils/newowProcessHintDisplay.ts'
import type { SharedPriceMark } from '../../../../utils/newowSharedMarks.ts'

export interface NewowPriceAnnotation {
  time: Time
  index: number
  price: number
  side: 'high' | 'low'
  text: string
  kind: 'extremum' | 'nine' | SharedPriceMark['kind']
  color?: string
  count?: number
}

type Projected = { mark: NewowPriceAnnotation; x: number; y: number }

export class NewowPriceAnnotationPrimitive implements ISeriesPrimitive<Time> {
  private attachment: SeriesAttachedParameter<Time> | null = null
  private marks: readonly NewowPriceAnnotation[] = []
  private dark = false
  private readonly view: IPrimitivePaneView = {
    zOrder: () => 'normal',
    renderer: () => ({ draw: target => this.draw(target) }),
  }

  attached(value: SeriesAttachedParameter<Time>): void { this.attachment = value }
  detached(): void { this.attachment = null; this.marks = [] }
  paneViews(): readonly IPrimitivePaneView[] { return [this.view] }

  setData(marks: readonly NewowPriceAnnotation[], dark: boolean): void {
    this.marks = marks
    this.dark = dark
    this.attachment?.requestUpdate()
  }

  private visible(width: number, height: number): Projected[] {
    const attachment = this.attachment
    const scale = attachment?.chart.timeScale()
    const range = scale?.getVisibleLogicalRange()
    if (!attachment || !scale || !range || !this.marks.length) return []
    // Companion layers can insert times between primary bars.
    let lo = 0, hi = this.marks.length
    while (lo < hi) {
      const mid = (lo + hi) >>> 1
      const logicalIndex = scale.timeToIndex(this.marks[mid]!.time)
      if (logicalIndex === null) { lo = 0; break }
      if (logicalIndex < Math.floor(range.from)) lo = mid + 1
      else hi = mid
    }
    const visible: Projected[] = []
    for (let i = lo; i < this.marks.length; i++) {
      const mark = this.marks[i]!
      const x = scale.timeToCoordinate(mark.time)
      if (x === null || x < 0) continue
      if (x > width) break
      const y = attachment.series.priceToCoordinate(mark.price)
      if (y !== null && y >= 0 && y <= height) visible.push({ mark, x, y })
    }
    return visible
  }

  private textPositions(points: Projected[]): Projected[] {
    const occupied: {x: number; y: number}[] = []
    const labels: Projected[] = []
    for (const kind of ['dull', 'star'] as const) for (const { mark, x, y } of points) {
      if (mark.kind !== kind) continue
      const below = mark.side === 'low'
      const anchor = y + (below ? 3 : -3)
      const placed = reserveNewowLabel(occupied, x, anchor, below, kind === 'dull' ? 0.5 : 12)
      if (placed !== null) labels.push({ mark, x, y: placed })
    }
    return labels
  }

  reservedTextSlots(width: number, height: number) {
    return this.textPositions(this.visible(width, height))
  }

  private draw(target: Parameters<IPrimitivePaneRenderer['draw']>[0]): void {
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      const points = this.visible(mediaSize.width, mediaSize.height)
      context.font = '600 10px system-ui, sans-serif'
      context.textAlign = 'center'
      for (const { mark, x, y } of points) {
        const upper = mark.side === 'high'
        if (mark.kind === 'structure') {
          const direction = upper ? -1 : 1
          context.beginPath()
          context.moveTo(x, y + direction * 4)
          context.lineTo(x + 6, y + direction * 15)
          context.lineTo(x - 6, y + direction * 15)
          context.closePath()
          context.fillStyle = mark.color!
          context.fill()
          context.lineJoin = 'round'
          context.lineWidth = 1.8
          context.strokeStyle = this.dark ? 'rgba(255,255,255,0.94)' : 'rgba(0,0,0,0.86)'
          context.stroke()
          continue
        }
        if (mark.kind === 'dull' || mark.kind === 'star') continue
        const distance = mark.kind === 'extremum' ? 2 : upper ? 18 : 24
        const green = upper ? mark.count === 9 : mark.count !== 9
        context.fillStyle = mark.kind === 'extremum'
          ? (this.dark ? '#d1d5db' : '#334155')
          : green ? (this.dark ? '#4ade80' : '#067647') : (this.dark ? '#f472b6' : '#a31665')
        context.textBaseline = upper ? 'bottom' : 'top'
        const half = context.measureText(mark.text).width / 2
        context.fillText(mark.text, Math.max(half, Math.min(mediaSize.width - half, x)),
          upper ? Math.max(10, y - distance) : Math.min(mediaSize.height - 10, y + distance))
      }
      context.font = MAIN_RISE_LABEL_FONT
      for (const { mark, x, y } of this.textPositions(points)) {
        context.textBaseline = mark.side === 'low' ? 'top' : 'bottom'
        context.lineJoin = 'round'
        context.lineWidth = 2.4
        context.strokeStyle = this.dark ? 'rgba(0,0,0,0.78)' : 'rgba(255,255,255,0.92)'
        context.strokeText(mark.text, x, y)
        context.fillStyle = mark.color!
        context.fillText(mark.text, x, y)
      }
    })
  }
}
