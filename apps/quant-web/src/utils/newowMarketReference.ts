import type { BarData, KlineMarker } from '../types/market.ts'
import type { MarketAfterCloseFrame } from '../types/referenceTrading.ts'

const PRICE_LINES: Record<string, { label: string; color: string }> = {
  a: { label: '趋势 A', color: '#b48b16' }, b: { label: '趋势 B', color: '#5079b7' },
  upper: { label: '震荡上沿', color: '#b48b16' }, lower: { label: '震荡下沿', color: '#5079b7' },
  ma35: { label: 'MA35', color: '#b48b16' }, ma45: { label: 'MA45', color: '#5079b7' },
  ma10_display_v1: { label: 'MA10', color: '#8b58a6' },
}

export interface SavedReferenceLine {
  id: string
  label: string
  color: string
  sourceRevision: string | null
  formulaVersion: string | null
  points: { time: string; value: number }[]
  dotted?: boolean
}

export interface ChartReferenceLevel { id: string; label: string; color: string; price: number }

/** Fusion and a single strategy have different formulas but must use the same displayed bars. */
export function archiveCoversRecomputeBars(
  archive: readonly MarketAfterCloseFrame[], recompute: readonly MarketAfterCloseFrame[],
): boolean {
  const saved = new Map(archive.map(frame => [Date.parse(frame.bar_end), frame]))
  return recompute.length > 0 && recompute.every(frame => {
    const peer = saved.get(Date.parse(frame.bar_end))
    return peer?.source_bar_sha256 === frame.source_bar_sha256 && peer.physical_contract === frame.physical_contract
  })
}

/** An archive may replace the displayed recompute only when it proves the whole same window. */
export function archiveMatchesRecompute(
  archive: readonly MarketAfterCloseFrame[], recompute: readonly MarketAfterCloseFrame[],
): boolean {
  if (!recompute.length) return false
  const saved = new Map(archive.map(frame => [Date.parse(frame.bar_end), frame]))
  return recompute.every(frame => {
    const peer = saved.get(Date.parse(frame.bar_end))
    return peer && peer.source_bar_sha256 === frame.source_bar_sha256
      && peer.product === frame.product && peer.strategy === frame.strategy && peer.frequency === frame.frequency
      && peer.trading_day === frame.trading_day && peer.physical_contract === frame.physical_contract
      && peer.calculation_segment_id === frame.calculation_segment_id
      && JSON.stringify(peer.formula_versions) === JSON.stringify(frame.formula_versions)
      && Object.keys(peer.main_values).length === Object.keys(frame.main_values).length
      && Object.entries(frame.main_values).every(([name, value]) => peer.main_values[name] === value)
  })
}

export function projectMarketReferenceChart(
  frames: readonly MarketAfterCloseFrame[], bars: readonly BarData[],
  product: string, strategy: string, frequency: string, sourceRevision: string | null = null, includeArchiveMarkers = true,
) {
  const byTime = new Map<number, MarketAfterCloseFrame>()
  const ambiguous = new Set<number>()
  for (const frame of frames) {
    if (frame.product !== product || frame.strategy !== strategy || frame.frequency !== frequency) continue
    const time = Date.parse(frame.bar_end)
    if (!Number.isFinite(time)) continue
    if (byTime.has(time)) ambiguous.add(time)
    else byTime.set(time, frame)
  }
  const markers: KlineMarker[] = []
  const lines = new Map<string, SavedReferenceLine>()
  const matched: MarketAfterCloseFrame[] = []
  let active = new Map<string, SavedReferenceLine>()
  let owner: string | undefined
  for (const bar of bars) {
    const at = Date.parse(bar.time)
    const frame = byTime.get(at)
    if (!frame || ambiguous.has(at) || bar.confirmed === false ||
        (bar.marketSource !== undefined && bar.marketSource !== 'canonical') ||
        !bar.sourceBarSha256 || bar.sourceBarSha256 !== frame.source_bar_sha256 ||
        bar.trading_day !== frame.trading_day || bar.physicalContract !== frame.physical_contract) {
      active = new Map()
      owner = undefined
      continue
    }
    matched.push(frame)
    const formulaVersion = frame.formula_versions?.join(' / ') || null
    const nextOwner = JSON.stringify([frame.physical_contract, frame.calculation_segment_id, frame.formula_versions])
    if (owner !== nextOwner) active = new Map()
    owner = nextOwner
    for (const [key, style] of Object.entries(PRICE_LINES)) {
      const raw = frame.main_values[key]
      const value = typeof raw === 'string' ? Number(raw) : NaN
      if (!Number.isFinite(value) || value <= 0) {
        active.delete(key)
        continue
      }
      let line = active.get(key)
      if (!line) {
        line = { id: `${key}:${frame.bar_end}`, ...style, sourceRevision, formulaVersion, points: [] }
        active.set(key, line)
        lines.set(line.id, line)
      }
      line.points.push({ time: bar.time, value })
    }
    if (!includeArchiveMarkers) continue
    for (const action of frame.actions) {
      if ((action.calculation_segment_id && action.calculation_segment_id !== frame.calculation_segment_id)
        || (action.segment_id && action.segment_id !== frame.segment_id)
        || (action.physical_contract && action.physical_contract !== frame.physical_contract)
        || (action.bar_end && Date.parse(action.bar_end) !== at)
        || (action.trading_day && action.trading_day !== frame.trading_day)) continue
      if (action.trade_eligibility === 'WARMUP_ONLY' || action.trade_eligibility === 'NO_ELIGIBLE_ENTRY') continue
      const build = action.kind === 'BUILD' || action.kind === 'OPEN_LONG'
      if (!build && action.kind !== 'REDUCE' && action.kind !== 'CLEAR' && action.kind !== 'CLOSE') continue
      const id = action.signal_id ?? action.source_signal_id
      if (typeof id !== 'string' || !id) continue
      const reference = Number(action.reference_price), threshold = Number(action.anchor_price)
      const gap = frame.formula_versions?.includes('newow_gap_fill_price_v1') && threshold > 0 &&
        reference === bar.open && (build ? reference > threshold : action.kind === 'CLEAR' && reference < threshold)
      const label = build ? '建仓观察' : action.kind === 'REDUCE' ? '减仓观察'
        : action.trade_eligibility === 'INITIAL_CLEAR_NO_ENTRY' ? '清仓观察（无入场）' : '清仓观察'
      markers.push({
        id, time: bar.time,
        fact: { layer: 'research_actions', sourceIdentity: sourceRevision ?? id, formulaVersion, physicalContract: frame.physical_contract, frequency: frame.frequency },
        label: gap ? label + '·跳空' : label,
        tooltip: gap ? (build ? '跳空高开' : '跳空低开') + ' · 阈值 ' + action.anchor_price + ' · 开盘参考价 ' + action.reference_price
          : '牛哇历史复算 · 策略动作，仅供观察',
        shape: build ? 'arrowUp' : 'arrowDown',
        position: build ? 'belowBar' : 'aboveBar', tone: build ? 'up' : 'down',
      })
    }
  }
  return { markers, lines: [...lines.values()].filter(line => line.points.length > 1).slice(-64), matched }
}
