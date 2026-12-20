import { computed, ref, shallowRef, watch } from 'vue'
import { readBacktestChartFills, readLatestNewowBacktest } from '@/api/backtestCenter'
import type { BarData, KlineBarWindow } from '../types/market.ts'
import {
  isRegisteredNewowBacktest, newowBacktestStrategyId, newowFillMarkers, newowFillWindows, readNewowChartRun,
  type NewowChartFill, type NewowChartRun, type NewowFillSelection, type NewowFillWindow,
} from '../utils/newowBacktestFills.ts'
import { createSessionResources } from '../utils/newowSessionResources.ts'

const pageSize = 200
const discoveryTtl = 30_000
const discoveryCache = createSessionResources({ maxEntries: 120, maxBytes: 384 * 1024, ttl: discoveryTtl, immutable: true })
const fillsCache = createSessionResources({ maxEntries: 96, maxBytes: 8 * 1024 * 1024, ttl: 30 * 60_000, immutable: true })
type Discovery = { run: NewowChartRun | null; checkedAt: number }

async function readWindow(run: NewowChartRun, window: NewowFillWindow, signal: AbortSignal) {
  const items: NewowChartFill[] = []
  const fillIds = new Set<string>()
  const after = Date.parse(window.after), through = Date.parse(window.through)
  let total: number | undefined
  do {
    const page = await readBacktestChartFills(run.runId, window, items.length, pageSize, signal, run)
    if (page.run_id !== run.runId || page.product !== run.product || page.strategy_id !== newowBacktestStrategyId(run.strategy)
      || page.signal_frequency !== run.frequency || page.result_digest !== run.resultDigest
      || page.contract !== window.contract || Date.parse(page.after) !== after || Date.parse(page.through) !== through
      || !Number.isSafeInteger(page.total) || page.total < 0 || (total !== undefined && page.total !== total)
      || !Array.isArray(page.items) || page.items.length !== Math.min(pageSize, page.total - items.length)) {
      throw new Error('BACKTEST_FILL_WINDOW_MISMATCH')
    }
    for (const item of page.items) {
      const at = Date.parse(item?.modeled_fill_at)
      if (!item || item.contract !== window.contract || !(at > after && at <= through)
        || typeof item.native_trade_id !== 'string' || !item.native_trade_id || fillIds.has(item.native_trade_id)) {
        throw new Error('BACKTEST_FILL_WINDOW_MISMATCH')
      }
      items.push(item)
      fillIds.add(item.native_trade_id)
    }
    total = page.total
  } while (items.length < total)
  return items
}

export function useNewowBacktestFills(
  selection: () => NewowFillSelection | null,
  bars: () => readonly BarData[],
  viewport: () => KlineBarWindow | null,
  marketRevision: () => string | null,
) {
  const verified = shallowRef<NewowChartRun | null>(null)
  const discovering = ref(false)
  const discoveryFailed = ref(false)
  const fillsFailed = ref(false)
  const retry = ref(0)
  const selectedKey = computed(() => {
    const selected = selection(), range = viewport()
    if (!selected || !isRegisteredNewowBacktest(selected) || !range
      || !(Date.parse(range.from) <= Date.parse(range.through))) return null
    return JSON.stringify([selected.product, selected.strategy, selected.frequency])
  })
  const run = computed(() => {
    const current = verified.value, selected = selection()
    return current && selectedKey.value && current.product === selected?.product
      && current.strategy === selected?.strategy && current.frequency === selected?.frequency ? current : null
  })
  watch([selectedKey, retry], ([key, attempt], [previousKey, previousAttempt], onCleanup) => {
    if (key !== previousKey) verified.value = null
    const selected = selection(), activeKey = key
    discovering.value = !!activeKey && !verified.value
    discoveryFailed.value = false
    if (!activeKey || !selected) return
    const abort = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    onCleanup(() => { clearTimeout(timer); abort.abort() })
    const apply = (entry: Discovery) => {
      if (abort.signal.aborted) return
      if (JSON.stringify(verified.value) !== JSON.stringify(entry.run)) verified.value = entry.run
      timer = setTimeout(refresh, Math.max(1, entry.checkedAt + discoveryTtl - Date.now()))
    }
    const refresh = async (force = false) => {
      try {
        const cached = force ? undefined : discoveryCache.peek<Discovery>(activeKey)
        const entry = cached && cached.checkedAt + discoveryTtl > Date.now() ? cached
          : await discoveryCache.load(activeKey, async signal => ({
            run: readNewowChartRun(selected, await readLatestNewowBacktest(selected, signal)), checkedAt: Date.now(),
          }), item => item.run?.resultDigest ?? '', abort.signal, true)
        if (abort.signal.aborted) return
        discoveryFailed.value = false
        discovering.value = false
        apply(entry)
      } catch {
        if (abort.signal.aborted) return
        discovering.value = false
        verified.value = null
        discoveryFailed.value = true
        timer = setTimeout(refresh, discoveryTtl)
      }
    }
    const force = key === previousKey && attempt !== previousAttempt
    void refresh(force)
  }, { immediate: true, flush: 'sync' })

  const requestedWindows = computed(() => {
    const current = run.value, range = viewport()
    if (!current || !range) return []
    const { runId, resultDigest, source } = current
    const revision = marketRevision()
    return newowFillWindows(current, bars(), range).map(window => ({
      key: JSON.stringify([runId, resultDigest, source, revision, window]), window,
    }))
  })
  const demand = computed(() => JSON.stringify(requestedWindows.value.map(item => item.key)))
  const visibleWindows = shallowRef(new Map<string, readonly NewowChartFill[]>())
  watch([demand, retry], (_, __, onCleanup) => {
    const current = run.value
    const requested = requestedWindows.value
    const available = new Map<string, readonly NewowChartFill[]>()
    for (const { key } of requested) {
      const items = visibleWindows.value.get(key) ?? fillsCache.peek<readonly NewowChartFill[]>(key)
      if (items) available.set(key, items)
    }
    visibleWindows.value = available
    fillsFailed.value = false
    if (!current || available.size === requested.length) return
    const abort = new AbortController()
    const timer = setTimeout(async () => {
      for (const { key, window } of requested) {
        if (abort.signal.aborted) return
        if (available.has(key)) continue
        try {
          const items = await fillsCache.load(key, signal => readWindow(current, window, signal), () => current.resultDigest, abort.signal)
          if (abort.signal.aborted) return
          available.set(key, items)
          visibleWindows.value = new Map(available)
        } catch {
          if (!abort.signal.aborted) fillsFailed.value = true
        }
      }
    }, 120)
    onCleanup(() => { clearTimeout(timer); abort.abort() })
  }, { immediate: true, flush: 'sync' })

  const markers = computed(() => {
    const current = run.value
    return current ? newowFillMarkers(current, bars(), [...visibleWindows.value.values()].flat()) : []
  })
  const failed = computed(() => discoveryFailed.value || fillsFailed.value)
  return { markers, failed, retry, run, discovering, discoveryFailed }
}
