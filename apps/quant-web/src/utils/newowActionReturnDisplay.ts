import type { NewowProductStrategy, NewowReferenceTrade } from '../types/newowProduct.ts'
import type { KlineReferenceCallout } from '../types/referenceCallout.ts'
import { previewInstant } from './candidatePreviewInstant.ts'
import { comparePositiveDecimalText, formatMarketDecimal } from './marketDisplay.ts'
import { referencePercentDisplay } from './newowDetailPresentation.ts'

function sameInstant(left: string | null, right: string): boolean {
  const instant = previewInstant(left ?? '')
  return instant !== null && instant === previewInstant(right)
}

export type NewowChartClosedTrade = Pick<NewowReferenceTrade, 'status' | 'strategy_code' | 'exit_signal_id'
  | 'physical_contract' | 'calculation_segment_id' | 'exit_bar_end' | 'exit_reference_price' | 'reference_return_pct'>

export function matchNewowClosedReturn(
  callout: Pick<KlineReferenceCallout, 'id' | 'time' | 'physicalContract' | 'price'>,
  strategy: string,
  trades: readonly NewowChartClosedTrade[],
  calculationSegment?: string,
) {
  const matches = trades.filter(trade => trade?.status === 'CLOSED'
    && trade.strategy_code === strategy && trade.exit_signal_id === callout.id
    && trade.physical_contract === callout.physicalContract
    && (calculationSegment === undefined || trade.calculation_segment_id === calculationSegment)
    && typeof trade.exit_bar_end === 'string' && sameInstant(trade.exit_bar_end, callout.time)
    && typeof trade.exit_reference_price === 'string' && comparePositiveDecimalText(trade.exit_reference_price, callout.price) === 0)
  const value = matches.length === 1 ? matches[0]?.reference_return_pct : null
  if (typeof value !== 'string') return null
  const result = referencePercentDisplay(value)
  return result.text === '—' ? null : result
}

/** Decorate only an exact, closed reference trade; never infer pairing or calculate PnL. */
export function newowActionReturnDisplay(
  callout: KlineReferenceCallout,
  strategy: NewowProductStrategy,
  trades: readonly NewowReferenceTrade[],
): { text: string; direction: 'up' | 'down' | 'neutral' } {
  const price = `${callout.above ? '' : '建仓价:'}${formatMarketDecimal(callout.price)}`
  if (!callout.above) return { text: price, direction: 'neutral' }
  const result = matchNewowClosedReturn(callout, strategy, trades)
  return result ? { text: `${price}(${result.text})`, direction: result.direction } : { text: price, direction: 'neutral' }
}

/** Entry-linked interruption badges never borrow a later exit or imply a closed return. */
export function newowActionStatus(callout: KlineReferenceCallout, strategy: NewowProductStrategy, trades: readonly NewowReferenceTrade[]): string | null {
  if (callout.above) return null
  const matches = trades.filter(trade => trade.strategy_code === strategy
    && trade.entry_signal_id === callout.id && sameInstant(trade.entry_bar_end, callout.time)
    && trade.physical_contract === callout.physicalContract && comparePositiveDecimalText(trade.entry_reference_price, callout.price) === 0)
  if (matches.length !== 1) return null
  return matches[0]!.status === 'ROLLOVER_INTERRUPTED' ? '换月中断'
    : matches[0]!.status === 'DATA_INTERRUPTED' ? '数据中断' : null
}
