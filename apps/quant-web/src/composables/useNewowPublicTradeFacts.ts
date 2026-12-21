import { computed, shallowRef, watch } from 'vue'
import type { NewowProductSectionResponse } from '../types/newowProduct.ts'
import type { Cdv2, DecisionPriceSource, NewowDecisionV2 } from '../types/newowDecisionV2.ts'
import { previewInstant } from '../utils/candidatePreviewInstant.ts'
import type { NewowPublicTradeFacts, PublicSessionPhase } from '../utils/newowPublicTradeState.ts'

type Kind = NewowPublicTradeFacts['kind']
type Trade = NewowPublicTradeFacts['latestTrade']
type Chart = NewowProductSectionResponse<'chart'>
export interface StatusQuery {
  symbol: string
  trading_day: string
  status_contract: string
  status_kind: Kind
  status_at: string
  status_period: string
  status_source: 'canonical' | 'latest_completed'
}
export interface StatusObservation {
  version: 'guiyi_futures_completed_minute_cross_v1'
  symbol: string
  chartDay: string
  contract: string
  asOf: string
  tradingDay: string | null
  phase: PublicSessionPhase
  sessionCloseAt?: string
  minutesToOpen?: number
  minutesToConfirm?: number
  buyToday: boolean | null
  weekVersion?: string
  weekKey?: string
  weekClosed?: boolean
  weekDistancePct?: string
  buyThisWeek?: boolean
  weekTriggeredAt?: string | null
  previewDailySignal?: 'buy' | 'hold' | 'sell' | 'wait' | null
  trendLine?: string
  missingMinuteEnds?: string[]
  baseBarEnd?: string
  price?: string
  priceAt?: string
  reason: string | null
}

const price = (value: unknown) => {
  if (typeof value !== 'string' && typeof value !== 'number') return null
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? n : null
}
function sameTime(a: string | undefined, b: string | undefined) {
  if (!a || !b) return false
  const at = previewInstant(a)
  return at !== null && at === previewInstant(b)
}
function through(value: string | null | undefined, cutoff: string) {
  const at = value && previewInstant(value), end = previewInstant(cutoff)
  return typeof at === 'bigint' && end !== null && at <= end
}
const phases = new Set<PublicSessionPhase>(['pre', 'open', 'near_close', 'post', 'closed', 'break', 'unknown'])
export function statusQuery(chart: Chart | null, kind: Kind | null, observationAt?: string | null, live = false): StatusQuery | null {
  const bar = chart?.value?.bars.at(-1)
  const identity = chart?.meta.identity
  if (!kind || !chart || !bar?.completed || !bar.observation_eligible || !identity ||
      identity.strategy !== (kind === 'osc' ? 'oscillation' : 'trend') ||
      !bar.physical_contract || !bar.segment_id || !bar.calculation_segment_id || !through(bar.bar_end, chart.meta.as_of)) return null
  const at = observationAt ?? chart.meta.as_of
  if (!through(chart.meta.as_of, at)) return null
  return { symbol: identity.product, trading_day: bar.trading_day, status_contract: bar.physical_contract,
    status_kind: kind, status_at: at, status_period: identity.frequency, status_source: live && observationAt ? 'latest_completed' : 'canonical' }
}

function tradingWeek(day: string) {
  const d = new Date(day + 'T00:00:00Z')
  if (!Number.isFinite(d.getTime())) return ''
  d.setUTCDate(d.getUTCDate() - (d.getUTCDay() + 6) % 7)
  return d.toISOString().slice(0, 10)
}
function validObservation(query: StatusQuery, o: StatusObservation | null) {
  return !!o && o.version === 'guiyi_futures_completed_minute_cross_v1' && o.symbol === query.symbol &&
    o.contract === query.status_contract && o.chartDay === query.trading_day && sameTime(o.asOf, query.status_at) &&
    !!o.tradingDay && /^\d{4}-\d{2}-\d{2}$/.test(o.tradingDay) && phases.has(o.phase) &&
    (o.buyToday === null || typeof o.buyToday === 'boolean' && through(o.baseBarEnd, o.asOf) && price(o.trendLine) !== null)
}

function tradeFromChart(chart: Chart, fact?: Cdv2['facts'][number]): Trade {
  const value = chart.value, bar = value?.bars.at(-1)
  if (!value || !bar) return undefined
  const frame = value.frames.find(f => f.bar_end === bar.bar_end)
  if (frame?.status.status !== 'ready') return undefined
  if (frame.main_state === 'CLEAR' || frame.main_state === 'FLAT') return { holding: false, buyPrice: null }
  if (frame.main_state !== 'BUILD' && frame.main_state !== 'HOLD') return undefined
  const actions = value.actions.filter(a => a.physical_contract === bar.physical_contract && a.segment_id === bar.segment_id &&
    a.calculation_segment_id === bar.calculation_segment_id && through(a.bar_end, bar.bar_end))
  const latest = actions.at(-1)
  if (latest?.kind === 'BUILD' && latest.trade_eligibility === 'ELIGIBLE' && price(latest.reference_price)) {
    return { holding: true, buyPrice: price(latest.reference_price) }
  }
  const last = fact?.last_signal
  if (!latest && last?.kind === 'BUILD' && last.calculation_segment_id === bar.calculation_segment_id &&
      through(last.bar_end, bar.bar_end) && price(last.price)) {
    return { holding: true, buyPrice: price(last.price) }
  }
  return undefined
}

export function projectNewowPublicTradeFacts(chart: Chart | null, decision: NewowDecisionV2 | null,
  kind: Kind | null, observation: StatusObservation | null, latestTrade?: () => Trade, observationAt?: string | null): NewowPublicTradeFacts | null {
  const query = statusQuery(chart, kind, observationAt)
  if (!query || !chart?.value || !kind) return null
  const bar = chart.value.bars.at(-1)!, frequency = chart.meta.identity.frequency
  const owns = (f: { physical_contract: string | null; segment_id: string | null; bar_end: string | null; frequency: string; calculation_segment_id?: string | null }) =>
    f.physical_contract === bar.physical_contract && f.segment_id === bar.segment_id && through(f.bar_end, query.status_at) &&
    !!f.calculation_segment_id && (f.frequency !== frequency || f.calculation_segment_id === bar.calculation_segment_id)
  const facts = decision?.cdv2 && sameTime(decision.cdv2.as_of, chart.meta.as_of) ? decision.cdv2.facts : []
  const axis = kind === 'osc' ? 'oscillation' : 'trend'
  const find = (suffix: string, interval: string) => facts.find(f => f.role === axis + '_' + suffix &&
    f.status === 'ready' && f.frequency === interval && owns(f))
  const daily = find('day', '1d'), weekly = find('week', '1w')
  const tradeFact = frequency === '1w' ? weekly : frequency === '1d' ? daily : frequency === '60m' ? find('m60', '60m') : undefined
  const osc = (f?: Cdv2['facts'][number]) => f?.state === 'buy' || f?.state === 'hold' ? 'holding' :
    f?.state === 'sell' || f?.state === 'wait' ? 'flat' : null
  const prices = decision?.prices && sameTime(decision.prices.as_of, chart.meta.as_of) ? decision.prices : null
  // The weekly status surface can override shared LLV. Never put a raw
  // channel back into the reminder after the page guard rejected it.
  const read = (p?: DecisionPriceSource | null) => p && owns(p) ? price(p.display_value ?? p.raw) : null
  const surface = prices?.status_card ?? prices?.shared
  const target = surface?.target, absorb = surface?.absorb
  const weeklyPath = decision?.daily_weekly_path
  const wp = weeklyPath && sameTime(weeklyPath.as_of, chart.meta.as_of) ? weeklyPath.periods.find(p => p.frequency === '1w' && p.status === 'ready') : undefined
  const anchor = chart.value.frames.find(f => f.bar_end === bar.bar_end)
  const o = validObservation(query, observation) ? observation : null
  const intraday = o && ['open', 'near_close', 'break'].includes(o.phase)
  const sameDayFrame = frequency === '1d' && anchor?.status.status === 'ready' && anchor.bar_end === bar.bar_end
  const officialState = daily?.state ?? (sameDayFrame ? { BUILD: 'buy', HOLD: 'hold', CLEAR: 'sell', FLAT: 'wait', UNAVAILABLE: null }[anchor.main_state] : null)
  const d = intraday ? o.previewDailySignal : o?.phase === 'post' &&
    !sameTime(daily?.bar_end ?? (sameDayFrame ? bar.bar_end : undefined), o.sessionCloseAt) ? null : officialState
  const tooOldForClose = frequency !== '1w' && o?.phase === 'post' && (o.tradingDay !== bar.trading_day ||
    (o.sessionCloseAt == null || !through(o.sessionCloseAt, bar.bar_end)))
  const week = kind === 'trend' && frequency === '1w' && !o?.reason && o?.weekVersion === 'newow_week_cross_futures_v1' &&
    o.tradingDay && o.weekKey === tradingWeek(o.tradingDay) && typeof o.buyThisWeek === 'boolean' &&
    typeof o.weekClosed === 'boolean' && price(o.trendLine) && through(o.baseBarEnd, o.asOf) &&
    (o.weekClosed ? bar.trading_day === o.tradingDay : bar.trading_day < o.weekKey) &&
    (o.buyThisWeek ? through(o.weekTriggeredAt, o.asOf) && through(o.baseBarEnd, o.weekTriggeredAt!) : o.weekTriggeredAt === null)
    ? { key: o.weekKey, closed: o.weekClosed, distance: o.weekDistancePct, triggered: o.buyThisWeek, at: o.weekTriggeredAt,
        signal: weekly?.state ?? (anchor?.status.status === 'ready' ?
          { BUILD: 'buy', HOLD: 'hold', CLEAR: 'sell', FLAT: 'wait', UNAVAILABLE: null }[anchor.main_state] : null) } : null
  return {
    week,
    tradingDay: o?.tradingDay ?? null, chartDay: bar.trading_day, missingMinuteEnds: o?.missingMinuteEnds,
    kind, period: frequency, ready: !!(daily || kind === 'osc' || decision || o || sameDayFrame),
    dailySignal: kind === 'trend' && (d === 'buy' || d === 'hold' || d === 'sell' || d === 'wait') ? d : null,
    clock: o && !tooOldForClose ? { phase: o.phase, tradingDay: o.tradingDay, asOf: o.asOf, minutesToOpen: o.minutesToOpen, minutesToConfirm: o.minutesToConfirm } : null,
    buyToday: o?.buyToday ?? null, trendLine: price(o?.trendLine),
    latestTrade: latestTrade ? latestTrade() : tradeFromChart(chart, tradeFact),
    price: o?.priceAt && through(o.priceAt, query.status_at) && through(bar.bar_end, o.priceAt) ? price(o.price) ?? price(bar.close) : price(bar.close),
    oscLine: kind === 'osc' && anchor?.status.status === 'ready' ? price(anchor.main_values.lower) : null,
    oscDay: kind === 'osc' ? osc(daily) : null, oscWeek: kind === 'osc' ? osc(weekly) : null,
    target: read(target), targetType: read(target) !== null ? 'target' : null,
    weeklyTarget: frequency === '1w' ? read(target) ?? read(wp?.target) :
      target?.frequency === '1w' ? read(target) : read(wp?.target),
    weeklyCost: absorb?.frequency === '1w' ? read(absorb) : null,
  }
}

export function useNewowPublicTradeFacts(options: {
  chart: () => Chart | null; decision: () => NewowDecisionV2 | null; kind: () => Kind | null
  observationAt?: () => string | null
  liveObservation?: () => boolean
  latestTrade?: () => Trade
  fetch?: (query: StatusQuery, signal: AbortSignal) => Promise<StatusObservation>
}) {
  const observation = shallowRef<StatusObservation | null>(null)
  // Keep only the last verified final trigger in this panel. Historical reads
  // never inherit it, and missing/negative evidence never becomes a trigger.
  let final: { key: string; at: string } | null = null
  const owner = () => {
    const bar = options.chart()?.value?.bars.at(-1)
    return [bar?.segment_id, bar?.calculation_segment_id]
  }
  const query = computed(() => statusQuery(options.chart(), options.kind(), options.observationAt?.(), options.liveObservation?.()))
  watch(() => JSON.stringify([query.value, owner()]), (_, __, onCleanup) => {
    observation.value = null
    const request = query.value
    if (!request) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    const fetch = options.fetch ?? (async (q, signal) => (await import('../api/market.ts')).getNewowStatusObservation(q, signal))
    void fetch(request, controller.signal).then(result => {
      if (controller.signal.aborted || !validObservation(request, result)) return
      if (request.status_source === 'latest_completed' && request.status_kind === 'trend' &&
          request.status_period === '1w' && result.buyThisWeek === true && result.weekKey && !result.reason) {
        const key = JSON.stringify([request.symbol, request.status_contract, ...owner(), result.weekKey,
          result.baseBarEnd, result.trendLine, result.weekTriggeredAt])
        if (result.weekClosed === false && final?.key === key && through(final.at, result.asOf)) {
          result = { ...result, weekClosed: true }
        }
        const projected = projectNewowPublicTradeFacts(options.chart(), null, 'trend', result, undefined, request.status_at)
        if (projected?.week?.closed) final = { key, at: result.asOf }
      }
      observation.value = result
    }).catch(() => { /* The phase and observation stay explicitly unknown. */ })
  }, { immediate: true, flush: 'sync' })
  return computed(() => projectNewowPublicTradeFacts(options.chart(), options.decision(), options.kind(), observation.value, options.latestTrade, options.observationAt?.()))
}
