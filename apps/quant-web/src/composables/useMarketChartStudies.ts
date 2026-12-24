import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { candidatePreview } from '../utils/candidatePreview.ts'
import {
  marketChartStudyBaseExpired, marketChartStudyIssue, marketChartStudyRequest, marketChartStudyTailRequest,
  projectMarketChartStudyDisplay, projectMarketChartStudyTail,
  type MarketChartStudyContext, type MarketChartStudyDemand, type MarketChartStudyDisplay, type MarketChartStudyIssue,
  type MarketChartStudyTailDemand, type MarketStudySelection,
} from '../utils/marketChartStudies.ts'
import type { BarData } from '../types/market.ts'

const MIN_TAIL_INTERVAL_MS = 250

export function useMarketChartStudies(
  context: () => MarketChartStudyContext | null,
  bars: () => readonly BarData[],
  selection: () => readonly MarketStudySelection[],
  api?: Pick<typeof import('../api/market'), 'getMarketChartStudyDisplay' | 'getMarketChartStudyTail'>,
) {
  const visible = ref(typeof document === 'undefined' || document.visibilityState !== 'hidden')
  const syncVisibility = () => { visible.value = document.visibilityState !== 'hidden' }
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', syncVisibility)
    onScopeDispose(() => document.removeEventListener('visibilitychange', syncVisibility))
  }
  const demand = computed(() => {
    const market = context()
    if (!market || candidatePreview.enabled || market.revisionPending.value) return null
    return marketChartStudyRequest(market.identity, selection(), bars(), market.revision.value)
  })
  const history = shallowRef<{ demand: MarketChartStudyDemand; display: MarketChartStudyDisplay } | null>(null)
  const compatibleHistory = computed(() => {
    const saved = history.value
    return saved && saved.demand.windowKey === demand.value?.windowKey ? saved : null
  })
  const canonical = computed(() => compatibleHistory.value?.display ?? null)
  const canonicalIssue = shallowRef<MarketChartStudyIssue | null>(null)
  const baseRefresh = ref(0)
  const baseLoading = ref(false)
  let recoveredBase: string | null = null

  watch([() => demand.value?.key, visible, baseRefresh], async ([_key, isVisible], _old, onCleanup) => {
    const current = demand.value
    canonicalIssue.value = null
    baseLoading.value = false
    if (!current) {
      history.value = null
      recoveredBase = null
      return
    }
    if (!compatibleHistory.value) history.value = null
    if (!isVisible || current.query.series_kind === 'continuous') return
    const controller = new AbortController()
    const isCurrent = () => !controller.signal.aborted && visible.value && demand.value?.key === current.key
    onCleanup(() => controller.abort())
    baseLoading.value = true
    try {
      const { getMarketChartStudyDisplay } = api ?? await import('../api/market')
      if (!isCurrent()) return
      const payload = await getMarketChartStudyDisplay(current.query, controller.signal)
      if (!isCurrent()) return
      const display = projectMarketChartStudyDisplay(payload, current)
      history.value = display ? { demand: current, display } : null
      if (!display) canonicalIssue.value = { status: 'missing_input', reason: 'MARKET_CHART_STUDY_WINDOW_UNAVAILABLE' }
    } catch (error) {
      if (isCurrent()) {
        canonicalIssue.value = marketChartStudyIssue(error)
        if (!compatibleHistory.value) history.value = null
      }
    } finally {
      if (isCurrent()) baseLoading.value = false
    }
  }, { immediate: true })

  const wanted = computed(() => {
    const market = context()
    const saved = compatibleHistory.value
    if (!saved || !market?.allowTail || !market.allowCompleted.value || !visible.value
      || (baseLoading.value && saved.demand.key === demand.value?.key)) return null
    return marketChartStudyTailRequest(saved.demand, saved.display, bars())
  })
  const completedResult = shallowRef<{ demand: MarketChartStudyTailDemand; display: MarketChartStudyDisplay } | null>(null)
  const tailIssue = shallowRef<MarketChartStudyIssue | null>(null)
  const completed = computed(() => {
    const current = wanted.value
    const result = completedResult.value
    if (!current || !result || current.baseKey !== result.demand.baseKey
      || !result.demand.barKeys.every((key, index) => key === current.barKeys[index])) return null
    return result.display
  })

  let pending: { controller: AbortController; baseKey: string } | null = null
  let sentKey: string | null = null
  let nextReadAt = 0
  let timer: ReturnType<typeof setTimeout> | undefined
  let disposed = false

  function readLatest() {
    if (disposed || pending || timer || !wanted.value || wanted.value.key === sentKey) return
    const delay = nextReadAt - performance.now()
    if (delay > 0) {
      timer = setTimeout(() => { timer = undefined; readLatest() }, delay)
      return
    }
    const requested = wanted.value
    const controller = new AbortController()
    const flight = { controller, baseKey: requested.baseKey }
    pending = flight
    sentKey = requested.key
    nextReadAt = performance.now() + MIN_TAIL_INTERVAL_MS
    void (async () => {
      try {
        const { getMarketChartStudyTail } = api ?? await import('../api/market')
        if (controller.signal.aborted) return
        const payload = await getMarketChartStudyTail(requested.query, controller.signal)
        const current = wanted.value
        if (controller.signal.aborted || !current || current.key !== requested.key) return
        const result = projectMarketChartStudyTail(payload, current)
        if (result.completed || result.issue === null) recoveredBase = null
        completedResult.value = result.completed ? { demand: current, display: result.completed } : null
        tailIssue.value = result.issue
      } catch (error) {
        const current = wanted.value
        if (controller.signal.aborted || !current || current.key !== requested.key) return
        completedResult.value = null
        tailIssue.value = marketChartStudyIssue(error)
        if (marketChartStudyBaseExpired(error) && recoveredBase !== current.baseKey) {
          recoveredBase = current.baseKey
          baseLoading.value = true
          baseRefresh.value++
        }
      } finally {
        if (pending === flight) pending = null
        readLatest()
      }
    })()
  }

  watch(() => wanted.value?.key, (_key, previous) => {
    const current = wanted.value
    if (!current || previous === undefined) tailIssue.value = null
    if (!current || pending?.baseKey !== current.baseKey) pending?.controller.abort()
    if (!current) {
      clearTimeout(timer)
      timer = undefined
      sentKey = null
      completedResult.value = null
    }
    readLatest()
  }, { immediate: true })
  onScopeDispose(() => {
    disposed = true
    pending?.controller.abort()
    clearTimeout(timer)
  })

  function retry() {
    if (canonicalIssue.value && demand.value && !baseLoading.value) {
      recoveredBase = null
      baseRefresh.value++
    } else if (tailIssue.value && wanted.value) {
      tailIssue.value = null
      sentKey = null
      readLatest()
    }
  }

  const historyUnavailable = computed(() => demand.value?.query.series_kind === 'continuous' || (canonical.value === null && canonicalIssue.value !== null))
  return { demand, canonical, canonicalIssue, historyUnavailable, baseLoading, completed, tailIssue, retry }
}
