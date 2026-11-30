import type { BarData, KlineMarker } from '../types/market.ts'
import type { HistoricalChartAction } from '../types/historicalChartAction.ts'
export interface HtdyReplayMarker extends KlineMarker { physicalContract: string; actionId: string; signalId: string }
export function htdyReplayMarkers(actions: readonly HistoricalChartAction[], bars: readonly BarData[], snapshotId: string): HtdyReplayMarker[] {
 return actions.filter(a => bars.some(b => Date.parse(b.time) === Date.parse(a.bar_end) && b.physicalContract?.toUpperCase() === a.physical_contract.toUpperCase()
  && (!b.calculationSegmentId || b.calculationSegmentId === a.calculation_segment_id))).map(a => {
  const buying = a.role === 'BUILD' ? a.side === 'LONG' : a.side === 'SHORT'
  const label = a.role === 'BUILD' ? a.side === 'LONG' ? '建多' : '建空' : a.side === 'LONG' ? '平多' : '平空'
  return {id:`replay:${snapshotId}:${a.action_id}`,time:a.bar_end,label:`${label} · 回放补充`,tooltip:`历史回放参考 · ${label} ${a.reference_price} · ${a.physical_contract} · 快照 ${snapshotId} · 动作 ${a.action_id} · 不是实际成交`,tone:buying?'up':'down',position:buying?'belowBar':'aboveBar',shape:buying?'arrowUp':'arrowDown',physicalContract:a.physical_contract,actionId:a.action_id,signalId:a.signal_id}
 })
}
