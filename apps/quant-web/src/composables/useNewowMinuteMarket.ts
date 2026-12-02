import { computed, onScopeDispose, ref, shallowRef, watch, type Ref } from 'vue'
import type { MarketBarsPageRequest, MarketBarsPageResponse } from '../types/market.ts'
import type { MarketDetailIdentity } from '../types/marketDetail.ts'
import { candidatePreview } from '../utils/candidatePreview.ts'
import { previewInstant } from '../utils/candidatePreviewInstant.ts'
import { checkMinutePage, minutePoints, minuteSessionGrid, physicalMinuteOwner, type MinuteSession } from '../utils/newowMinuteMarket.ts'
import { useMarketSeries, type MarketSeriesDependencies } from './useMarketSeries.ts'

interface Dependencies extends MarketSeriesDependencies {
  fetchSession?: (symbol: string, day: string, signal: AbortSignal) => Promise<MinuteSession>
}

export function useNewowMinuteMarket(identity: Readonly<Ref<MarketDetailIdentity>>, asOf: Readonly<Ref<string | null>>,
  dependencies: Dependencies = {}) {
  const fetchPage = dependencies.fetchPage ?? (async (request, signal) =>
    (await import('../api/market.ts')).getMarketBarsPage(request, signal))
  const checkedPage = async (request: MarketBarsPageRequest, signal?: AbortSignal): Promise<MarketBarsPageResponse> =>
    checkMinutePage(await fetchPage(request, signal), request)
  const fetchSession = dependencies.fetchSession ?? (async (symbol, day, signal) =>
    (await import('../api/market.ts')).getMinuteSession(symbol, day, signal))
  const series = useMarketSeries({ ...dependencies, fetchPage: checkedPage })
  async function priorClose(request: MarketBarsPageRequest, day: string, signal: AbortSignal) {
    try {
      const prior = (await checkedPage(request, signal)).bars.at(-1)
      if (prior && prior.trading_day > day) throw new Error('MINUTE_PRIOR_DAY_CONFLICT')
      return { price: prior?.trading_day === day && prior.close > 0 ? prior.close : null, restricted: false }
    } catch (error) {
      const response = (error as {response?: {status: number; data?: {detail?: {code?: string}}}})?.response
      const code = response?.data?.detail?.code
      if (response?.status === 409 && ['DATASET_OR_PARTITION_MISSING', 'QUERY_WINDOW_EMPTY', 'PRICE_UNAVAILABLE'].includes(code ?? '')) return {price: null, restricted: false}
      // Restricted candidate previews can prohibit physical-contract reads.
      if (candidatePreview.enabled && response?.status === 403 && code === 'PREVIEW_PRODUCT_OUT_OF_SCOPE') return {price: null, restricted: true}
      throw error
    }
  }
  const retry = ref(0)
  const error = ref('')
  const loading = ref(false)
  const detailsLoading = ref(false)
  const detailError = ref('')
  const previousClose = ref<number | null>(null)
  const baselineRestricted = ref(false)
  const priceLimits = shallowRef<{upper: number; lower: number} | null>(null)
  const metadata = shallowRef<MinuteSession | null>(null)
  const grid = shallowRef<ReturnType<typeof minuteSessionGrid> | null>(null)
  const selectedSession = shallowRef<MinuteSession | null>(null)
  const cutoff = ref(Infinity)
  const snapshot = computed(() => [asOf.value, identity.value.focusBarEnd, identity.value.homeContext?.as_of,
    candidatePreview.enabled ? candidatePreview.asOf : null].filter((v): v is string => !!v))

  watch(() => [identity.value.symbol, identity.value.seriesKind, identity.value.contract, identity.value.newowTradingDay,
    ...snapshot.value, retry.value].join('|'), async (_, __, onCleanup) => {
    const abort = new AbortController()
    onCleanup(() => abort.abort())
    const id = identity.value
    selectedSession.value = null
    series.clearSeries()
    error.value = ''
    loading.value = true
    try {
      const cutoffs = snapshot.value.map(value => {
        if (previewInstant(value) === null) throw new Error('MINUTE_CUTOFF_INVALID')
        return Date.parse(value)
      })
      if (id.newowTradingDay) {
        const session = await fetchSession(id.symbol, id.newowTradingDay, abort.signal)
        if (abort.signal.aborted) return
        const slots = minuteSessionGrid(session, id.symbol, id.newowTradingDay)
        cutoffs.push(Date.parse(slots.times.at(-1)!))
        selectedSession.value = session
      }
      if (candidatePreview.enabled && !cutoffs.length) cutoffs.push(Date.now())
      cutoff.value = cutoffs.length ? Math.min(Date.now(), ...cutoffs) : Infinity
      const before = Number.isFinite(cutoff.value) ? new Date(
        candidatePreview.enabled && candidatePreview.asOf && cutoff.value === Date.parse(candidatePreview.asOf)
          ? cutoff.value : cutoff.value + 1).toISOString() : undefined
      await series.replaceSeries({symbol: id.symbol, seriesKind: id.seriesKind, contract: id.contract, frequency: '1m'},
        before ? {before} : undefined)
    } catch {
      if (!abort.signal.aborted) error.value = '分钟行情或交易时段读取失败'
    } finally {
      if (!abort.signal.aborted) loading.value = false
    }
  }, {immediate: true, flush: 'sync'})

  const currentState = computed(() => {
    const state = series.marketState.value, id = identity.value
    return state?.symbol === id.symbol && state.frequency === '1m' && state.series_kind === id.seriesKind ? state : null
  })
  const usableBars = computed(() => series.bars.value.filter(bar => {
    if (bar.marketSource === 'canonical') return true
    const state = currentState.value
    return bar.marketSource === 'completed_live' && !!state && bar.trading_day === state.trading_day
      && bar.physicalContract === state.live_contract
  }))
  const owner = computed(() => {
    const id = identity.value, state = currentState.value
    const latest = usableBars.value.at(-1)
    const sessionDay = id.newowTradingDay || (state?.live_eligible && state.trading_day &&
      (!latest?.trading_day || state.trading_day >= latest.trading_day) ? state.trading_day : latest?.trading_day)
    if (!sessionDay) return null
    const contract = state?.live_eligible && state.trading_day === sessionDay && state.live_contract
      ? state.live_contract : latest?.trading_day === sessionDay ? latest.physicalContract : undefined
    if (!physicalMinuteOwner(id.symbol, contract) || (id.seriesKind === 'contract' && contract !== id.contract?.toUpperCase())
      || (id.homeContext?.physical_contract && contract !== id.homeContext.physical_contract)) return null
    return {symbol: id.symbol, day: sessionDay, contract: contract!}
  })
  watch(() => [owner.value?.symbol, owner.value?.day, owner.value?.contract, retry.value].join('|'),
    async (_, __, onCleanup) => {
      const abort = new AbortController()
      onCleanup(() => abort.abort())
      const target = owner.value
      previousClose.value = null
      baselineRestricted.value = false
      metadata.value = null
      grid.value = null
      detailError.value = ''
      detailsLoading.value = !!target
      if (!target) return
      try {
        const session = selectedSession.value ?? await fetchSession(target.symbol, target.day, abort.signal)
        if (abort.signal.aborted) return
        const slots = minuteSessionGrid(session, target.symbol, target.day)
        const request: MarketBarsPageRequest = {symbol: target.symbol, contract: target.contract, series_kind: 'contract',
          frequency: '1d', limit: 1, before: session.windows[0].start}
        const firstSlot = Date.parse(slots.times[0])
        while (series.hasMoreBefore.value && Date.parse(series.bars.value[0]?.time ?? '') > firstSlot) {
          const previousStart = Date.parse(series.bars.value[0].time)
          await series.loadMoreBefore()
          if (abort.signal.aborted) return
          if (Date.parse(series.bars.value[0]?.time ?? '') >= previousStart) throw new Error('MINUTE_CURSOR_STALLED')
        }
        const baseline = await priorClose(request, session.previous_trading_day, abort.signal)
        if (abort.signal.aborted) return
        previousClose.value = baseline.price
        baselineRestricted.value = baseline.restricted
        grid.value = slots
        metadata.value = session
      } catch {
        if (!abort.signal.aborted) detailError.value = '交易时段、分钟分页或昨收读取未能核实'
      } finally {
        if (!abort.signal.aborted) detailsLoading.value = false
      }
    }, {immediate: true, flush: 'sync'})

  const result = computed(() => {
    if (!owner.value || !metadata.value || !grid.value) return null
    try {
      const observed = minutePoints(usableBars.value, metadata.value, owner.value.contract, grid.value.slots, cutoff.value)
      const {points} = observed
      return { ...observed, times: grid.value.times, contract: owner.value.contract, day: owner.value.day,
        asOf: observed.observedEnd === null ? null : grid.value.times[observed.observedEnd],
        baseline: previousClose.value ?? points[0]?.price, fallback: previousClose.value === null, baselineRestricted: baselineRestricted.value,
        priceLimits: priceLimits.value,
        live: usableBars.value.some(b => b.trading_day === owner.value!.day && b.marketSource === 'completed_live') }
    } catch { return null }
  })
  const sessionEnd = computed(() => Date.parse(metadata.value?.windows.at(-1)?.end ?? ''))
  const sessionCloseObserved = computed(() => Date.parse(usableBars.value.at(-1)?.time ?? '') >= sessionEnd.value)
  watch(() => [owner.value?.symbol, owner.value?.day, owner.value?.contract,
    metadata.value, cutoff.value, sessionCloseObserved.value, retry.value] as const, async (_, __, onCleanup) => {
    const abort = new AbortController()
    onCleanup(() => abort.abort())
    priceLimits.value = null
    const target = owner.value
    const session = metadata.value
    if (!target || !session || session.trading_day !== target.day) return
    const dayEnd = sessionEnd.value
    if (!Number.isFinite(dayEnd) || dayEnd > Math.min(Date.now(), cutoff.value)) return
    const previewEnd = candidatePreview.enabled ? previewInstant(candidatePreview.asOf) : null
    const endNanos = BigInt(dayEnd) * 1_000_000n
    if (previewEnd !== null && previewEnd <= endNanos) return
    const before = previewEnd !== null && previewEnd < endNanos + 1_000_000n
      ? candidatePreview.asOf : new Date(dayEnd + 1).toISOString()
    try {
      const page = await checkedPage({ symbol: target.symbol, contract: target.contract, series_kind: 'contract',
        frequency: '1d', limit: 1, before }, abort.signal)
      if (abort.signal.aborted) return
      const bar = page.bars.at(-1)
      if (bar?.trading_day === target.day && Date.parse(bar.bar_end) === dayEnd &&
          bar.limit_up !== undefined && bar.limit_down !== undefined &&
          Number.isFinite(bar.limit_up) && bar.limit_up > bar.limit_down && bar.limit_down > 0) {
        priceLimits.value = { upper: bar.limit_up, lower: bar.limit_down }
      }
    } catch {
      // Limits are optional. The minute series and its prior-close baseline stay available.
    }
  }, { immediate: true, flush: 'sync' })
  const message = computed(() => error.value || detailError.value || (loading.value || detailsLoading.value
    ? '正在读取分时行情…' : !owner.value ? '暂无对应交易日的分钟行情' : !result.value
    ? '分钟行情与交易时段或合约身份不一致' : !result.value.points.length ? '等待已完成的分钟行情' : ''))
  const preview = shallowRef<{price: number; time: string} | null>(null)
  watch(() => [currentState.value, owner.value, grid.value, series.quote.value, series.studyActivity.value,
    series.liveUnavailable.value, series.bars.value.at(-1)] as const, (_, __, onCleanup) => {
    preview.value = null
    const state = currentState.value, current = owner.value, schedule = grid.value
    if (Number.isFinite(cutoff.value) || !current || !schedule || !state?.display_preview ||
      state.phase !== 'TRADING' || series.liveUnavailable.value) return
    const activity = series.studyActivity.value, quote = series.quote.value
    const candidates = [
      ...(quote && !quote.stale ? [{day: quote.trading_day, contract: quote.contract, price: Number(quote.last_price),
        observed: quote.observed_at, received: quote.received_at}] : []),
      ...(activity ? [{day: activity.bar.trading_day, contract: activity.bar.physicalContract, price: activity.bar.close,
        observed: activity.observedAt, received: activity.receivedAt}] : []),
    ]
    const now = Date.now(), latest = usableBars.value.at(-1)
    const recent = candidates.filter(item => {
      const observed = Date.parse(item.observed), received = Date.parse(item.received)
      return item.day === current.day && item.contract === current.contract && item.price > 0 &&
        Number.isFinite(item.price) && observed <= received && received <= now && now - observed < 30_000 &&
        schedule.slots.has(Math.ceil(observed / 60_000) * 60_000) && (!latest || Date.parse(latest.time) < observed)
    }).sort((a, b) => Date.parse(b.observed) - Date.parse(a.observed))[0]
    if (!recent) return
    preview.value = {price: recent.price, time: recent.observed}
    const expiry = setTimeout(() => { preview.value = null }, Date.parse(recent.observed) + 30_000 - now)
    onCleanup(() => clearTimeout(expiry))
  }, {flush: 'sync'})
  onScopeDispose(() => series.dispose())
  return { result, message, loading: computed(() => loading.value || detailsLoading.value),
    disconnected: series.liveUnavailable, preview, refresh: () => { retry.value++ } }
}
