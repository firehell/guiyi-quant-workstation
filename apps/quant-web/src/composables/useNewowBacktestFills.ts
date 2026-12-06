import { computed, ref, shallowRef, watch } from 'vue'
import { readBacktestChartFills } from '@/api/backtestCenter'
import type { BarData, KlineBarWindow } from '@/types/market'
import {
  newowFillMarkers, newowFillWindows,
  type NewowChartFill, type NewowFillRun, type NewowFillWindow,
} from '@/utils/newowBacktestFills'

const pageSize = 200
const maxCachedWindows = 96

async function readWindow(run: NewowFillRun, window: NewowFillWindow, signal: AbortSignal) {
  const items: NewowChartFill[] = []
  let total: number | undefined
  do {
    const page = await readBacktestChartFills(run.runId, window, items.length, pageSize, signal)
    if (page.run_id !== run.runId || page.product !== run.product
      || page.signal_frequency !== run.frequency || page.result_digest !== run.resultDigest
      || page.contract !== window.contract || Date.parse(page.after) !== Date.parse(window.after)
      || Date.parse(page.through) !== Date.parse(window.through) || !Number.isSafeInteger(page.total)
      || page.total < 0 || (total !== undefined && page.total !== total) || !Array.isArray(page.items)
      || page.items.length !== Math.min(pageSize, page.total - items.length)
      || page.items.some(item => item.contract !== window.contract)) throw new Error('BACKTEST_FILL_WINDOW_MISMATCH')
    items.push(...page.items)
    total = page.total
  } while (items.length < total)
  return items
}

export function useNewowBacktestFills(
  selection: () => NewowFillRun | null,
  bars: () => readonly BarData[],
  viewport: () => KlineBarWindow | null,
  marketRevision: () => string | null,
) {
  const fills = shallowRef<NewowChartFill[]>([])
  const failed = ref(false)
  const retry = ref(0)
  const cache = new Map<string, NewowChartFill[]>()
  const windows = computed(() => {
    const run = selection(), range = viewport()
    return run && range ? newowFillWindows(run, bars(), range) : []
  })
  const demand = computed(() => {
    const run = selection()
    return run && windows.value.length ? JSON.stringify([run.runId, run.resultDigest, marketRevision(), windows.value]) : null
  })
  watch([demand, retry], ([key], _, onCleanup) => {
    const run = selection(), selectedWindows = windows.value, revision = marketRevision()
    fills.value = []
    failed.value = false
    if (!key || !run) return
    const abort = new AbortController()
    const timer = setTimeout(async () => {
      for (const window of selectedWindows) {
        if (abort.signal.aborted) return
        const cacheKey = JSON.stringify([run.runId, run.resultDigest, revision, window])
        try {
          let items = cache.get(cacheKey)
          if (!items) {
            items = await readWindow(run, window, abort.signal)
            if (abort.signal.aborted) return
            if (cache.size >= maxCachedWindows) cache.delete(cache.keys().next().value!)
            cache.set(cacheKey, items)
          }
          fills.value = [...fills.value, ...items]
        } catch {
          if (!abort.signal.aborted) failed.value = true
        }
      }
    }, 120)
    onCleanup(() => { clearTimeout(timer); abort.abort() })
  }, { immediate: true, flush: 'sync' })

  const markers = computed(() => {
    const run = selection()
    return run ? newowFillMarkers(run, bars(), fills.value) : []
  })
  return { markers, failed, retry }
}
