import { newowMacdStructure } from './newowMacdStructure.ts'
import { newowStarMarks } from './newowStarMarks.ts'
import type { ChartAnnotationPreferences } from './newowVisualOverlays.ts'

export const NEWOW_CHART_MARKS_VERSION = 'newow_chart_annotations_v3_5_11_v1'

interface MarkBar { owner: string; open: number; high: number; low: number; close: number }
export interface SharedPriceMark {
  index: number
  side: 'high' | 'low'
  price: number
  kind: 'structure' | 'dull' | 'star'
  text: string
  color: string
}

/** Run on the whole verified price window. A contract, segment or unmatched row starts a new lookback. */
export function newowSharedMarks(bars: readonly MarkBar[], preferences: Pick<ChartAnnotationPreferences, 'pure' | 'macdStructure' | 'starMarks'>): SharedPriceMark[] {
  if (preferences.pure || (!preferences.macdStructure && !preferences.starMarks)) return []
  const result: SharedPriceMark[] = []
  for (let start = 0; start < bars.length;) {
    if (!bars[start]!.owner) { start++; continue }
    let end = start + 1
    while (end < bars.length && bars[end]!.owner === bars[start]!.owner) end++
    const segment = bars.slice(start, end)
    if (preferences.macdStructure) for (const mark of newowMacdStructure(segment)) {
      const below = mark.kind.startsWith('bottom')
      const structure = mark.kind.endsWith('structure')
      const bar = segment[mark.index]!
      result.push({ index: start + mark.index, side: below ? 'low' : 'high',
        price: below ? bar.low * (structure ? 1 : 0.99) : bar.high,
        text: structure ? '' : below ? '□' : '○', kind: structure ? 'structure' : 'dull',
        color: structure ? below ? '#ff3b30' : '#34c759' : '#F0A020' })
    }
    if (preferences.starMarks) for (const mark of newowStarMarks(segment)) {
      const bar = segment[mark.index]!
      result.push({ index: start + mark.index, side: mark.below ? 'low' : 'high',
        price: mark.below ? bar.low * 0.99 : bar.high, text: mark.text, color: mark.color, kind: 'star' })
    }
    start = end
  }
  return result.sort((a, b) => a.index - b.index)
}
