import type { NewowChartValue } from '../types/newowProduct.ts'

export const CHART_CAUTION_VERSION = 'newow_chart_ding_a_v3_5_11'
export const CHART_CAUTION_TITLE = '小心 · 照妖镜几何峰'
export const CHART_CAUTION_HELP = '按收盘价的 5% 转向定位峰位，仅显示十根峰窗口的上升沿。随行情回看重绘。期货缺少原站日线状态表，使用公开几何分支。'

interface PriceRow {
  index: number
  time: string
  day: string
  close: number
  contract: string
  segment: string
}
export interface ChartCautionMark {
  kind: 'geometry_peak'
  event_id: string
  physical_contract: string
  bar_end: string
  trading_day: string
}

// Only the public solid style survives _xxMarkKindForRawIdx. Local home events
// do not supply original-site daily state rows.
export function chartCautionVisible(dingA: number, frequency: string, age: number, state?: string) {
  if (dingA !== 50) return false
  if (frequency !== '1d') return true
  return state !== '预警' && state !== '观察中' && !(state === '已失效' && age <= 30)
}

function geometricEdges(rows: readonly PriceRow[]) {
  if (rows.length < 20) return []
  let rising = true
  let extreme = rows[0]!.close
  let peak = 0
  const peaks: number[] = []
  for (let i = 1; i < rows.length; i++) {
    const price = rows[i]!.close
    if (rising) {
      if (price > extreme) {
        extreme = price
        peak = i
      } else if (price <= extreme * .95) {
        peaks.push(peak)
        rising = false
        extreme = price
      }
    } else if (price < extreme) {
      extreme = price
    } else if (price >= extreme * 1.05) {
      rising = true
      extreme = price
      peak = i
    }
  }
  if (rising) peaks.push(peak)
  // var38 covers [peak, peak + 9]. Peaks ten bars apart form a single run.
  return peaks.filter((index, i) => index < rows.length - 1 && (i === 0 || index - peaks[i - 1]! > 10))
}

export function chartCautionMarks(rows: readonly PriceRow[], frequency: string, dailyStates?: ReadonlyMap<string, string>) {
  const result: ChartCautionMark[] = []
  let group: PriceRow[] = []
  function finish() {
    for (const i of geometricEdges(group)) {
      const row = group[i]!
      if (!chartCautionVisible(50, frequency, rows.at(-1)!.index - row.index, dailyStates?.get(row.day))) continue
      result.push({
        kind: 'geometry_peak',
        event_id: [CHART_CAUTION_VERSION, row.contract, row.segment, row.time].join('/'),
        bar_end: row.time, physical_contract: row.contract, trading_day: row.day,
      })
    }
    group = []
  }
  for (const row of rows) {
    const previous = group.at(-1)
    if (previous && (row.contract !== previous.contract || row.segment !== previous.segment || row.index !== previous.index + 1)) finish()
    if (!row.contract || !row.segment || !Number.isFinite(row.close) || row.close <= 0) {
      finish()
      continue
    }
    group.push(row)
  }
  finish()
  return result
}

interface ChartBar {
  bar_end: string
  trading_day: string
  physical_contract: string
  segment_id: string
  calculation_segment_id?: string | null
  close: string
}

export function cautionPriceRow(bar: ChartBar, index: number) {
  return {
    index, time: bar.bar_end, day: bar.trading_day, contract: bar.physical_contract,
    segment: bar.segment_id && bar.calculation_segment_id ? JSON.stringify([bar.segment_id, bar.calculation_segment_id]) : '',
    close: Number(bar.close),
  }
}

export function productChartCautions(chart: NewowChartValue, frequency: string) {
  // matchedArchiveChart retains the original frame timeline when it drops
  // unverified prices. Preserve those gaps for the geometric lookback.
  const positions = new Map(chart.frames.map((frame, i) => [frame.bar_end, i]))
  const rows = chart.bars.map(bar => {
    const index = positions.get(bar.bar_end)
    const row = cautionPriceRow(bar, index ?? -1)
    if (index === undefined || !bar.completed || !bar.observation_eligible) row.close = NaN
    return row
  })
  return chartCautionMarks(rows, frequency)
}
