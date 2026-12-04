import type { BarData, MarketFrequency } from '../types/market.ts'
import type { PatternGeometry, PatternPoint } from './newowPatternDisplay.ts'

export const classicPatternNames = {
  double_bottom: '双底', double_top: '双顶', inverse_head_shoulders: '头肩底', head_shoulders: '头肩顶',
  ascending_triangle: '上升三角形', descending_triangle: '下降三角形', symmetric_triangle: '对称三角形',
  rectangle: '箱体', rising_trendline: '上升趋势线', falling_trendline: '下降趋势线',
  rising_channel: '上升通道', falling_channel: '下降通道',
} as const

export const classicPatternStates = {
  FORMING: '形成中', CANDIDATE: '候选', CONFIRMED: '已确认',
  BREAKOUT: '已突破', RETEST: '已回试', INVALID: '已失效',
} as const

interface ClassicPoint {
  bar_end: string
  trading_day: string
  price: number
  side: 'high' | 'low'
  confirmation_bar_end: string | null
}

export interface ClassicPatternEvent {
  pattern_id: string
  kind: keyof typeof classicPatternNames
  state: keyof typeof classicPatternStates
  reason: string
  bar_end: string
  available_at: string
  first_available_at: string
  physical_contract: string
  source: 'canonical' | 'completed_live'
  source_revision: string
  points: ClassicPoint[]
  boundaries: { role: string; start: ClassicPoint; end_price: number; end_bar: string; end_trading_day: string }[]
}

export interface ClassicPatternRead {
  source_revision: string | null
  unavailable_reason?: string | null
  tail_unavailable_reason?: string | null
  patterns?: { status: string; formula_version: string; events: ClassicPatternEvent[] }
}

export function classicGeometry(
  event: ClassicPatternEvent, timeline: ClassicPatternEvent[], bars: BarData[], frequency: MarketFrequency, formula: string,
): PatternGeometry | null {
  const byTime = new Map(bars.map(bar => [Date.parse(bar.time), bar]))
  const belongs = (bar: BarData | undefined) =>
    bar?.physicalContract?.toLowerCase() === event.physical_contract.toLowerCase()
  const point = (value: ClassicPoint): PatternPoint | null => {
    const bar = byTime.get(Date.parse(value.bar_end))
    if (!bar || !belongs(bar) || bar.trading_day !== value.trading_day
        || !Number.isFinite(value.price) || Math.abs(value.price - bar[value.side]) > 1e-8) return null
    return { barEnd: bar.time, tradingDay: value.trading_day, price: value.price }
  }
  const anchorLabels = event.kind.includes('head_shoulders')
    ? ['左肩', '颈点', '头部', '颈点', '右肩']
    : event.kind === 'double_bottom' ? ['底一', '颈点', '底二']
      : event.kind === 'double_top' ? ['顶一', '颈点', '顶二'] : []
  const anchors = event.points.flatMap((value, index) => {
    const resolved = point(value)
    return resolved ? [{ ...resolved, label: anchorLabels[index] ?? (value.side === 'high' ? '高点' : '低点') }] : []
  })
  const lines: PatternGeometry['lines'] = []
  if (anchors.length >= 2) lines.push({ points: anchors, dashed: false })
  for (const boundary of event.boundaries) {
    const start = point(boundary.start)
    const end = byTime.get(Date.parse(boundary.end_bar))
    if (start && end && belongs(end) && end.trading_day === boundary.end_trading_day && Number.isFinite(boundary.end_price)) {
      lines.push({ points: [start, { barEnd: end.time, tradingDay: boundary.end_trading_day, price: boundary.end_price }], dashed: true })
    }
  }
  for (const state of ['CONFIRMED', 'BREAKOUT', 'RETEST'] as const) {
    const transition = timeline.find(item => item.state === state && item.reason !== 'TOUCH')
    const bar = transition && byTime.get(Date.parse(transition.bar_end))
    if (bar && belongs(bar) && bar.trading_day) {
      anchors.push({ barEnd: bar.time, tradingDay: bar.trading_day, price: bar.close, label: classicPatternStates[state] })
    }
  }
  return anchors.length ? {
    identity: { formula, source: event.source_revision },
    label: classicPatternNames[event.kind], frequency, lines, anchors } : null
}
