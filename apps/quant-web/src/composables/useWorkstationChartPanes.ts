import type { useNewowHistoricalChart } from './useNewowHistoricalChart'
import { computed, ref, shallowRef, watch } from 'vue'
import { readNewowIndicatorArchive, type ArchivedNewowIndicators } from '../api/newowIndicatorArchive.ts'
import { readArchivedNewowIndicator } from '../utils/newowProductTypes.ts'
import { previewInstant } from '../utils/candidatePreviewInstant.ts'
import { archiveReadError, paneAvailability, readWorkstationLayers, type ArchivePane } from '../utils/workstationChartPanes.ts'

const storageKey = 'guiyi.workstation.chart.layers.v1'
type HistoricalWindow = NonNullable<ReturnType<typeof useNewowHistoricalChart>['window']['value']>

function preferences(strategy?: string) {
  try {
    const common = JSON.parse(localStorage.getItem(storageKey) ?? '{}')
    const savedPanes = strategy ? localStorage.getItem(storageKey + '.' + strategy) : null
    return readWorkstationLayers(savedPanes === null ? common : { ...common, panes: JSON.parse(savedPanes) })
  } catch { return readWorkstationLayers(null) }
}
export function useWorkstationChartPanes(scope: () => { product: string; strategy: string; frequency: string } | null,
  current: () => HistoricalWindow | null, historical: ReturnType<typeof useNewowHistoricalChart>) {
  const activeStrategy = computed(() => scope()?.strategy)
  const layers = ref(preferences(activeStrategy.value))
  watch(activeStrategy, strategy => {
    if (strategy) layers.value = preferences(strategy)
  }, { flush: 'sync' })
  watch(layers, ({ panes, ...common }) => {
    const strategy = activeStrategy.value
    if (!strategy) return
    try {
      localStorage.setItem(storageKey + '.' + strategy, JSON.stringify(panes))
      localStorage.setItem(storageKey, JSON.stringify(common))
    } catch { /* optional storage */ }
  }, { flush: 'sync' })
  const archive = shallowRef<ArchivedNewowIndicators | null>(null)
  const notice = ref('')
  watch([() => scope()?.product, () => scope()?.frequency, () => current()?.evidence.revision],
    async ([product, frequency, revision], _, cleanup) => {
      archive.value = null
      notice.value = ''
      if (!product || !frequency || !revision) return
      const controller = new AbortController()
      cleanup(() => controller.abort())
      notice.value = '盘后副图待核验'
      try {
        const saved = await readNewowIndicatorArchive(product, frequency, controller.signal)
        if (controller.signal.aborted) return
        archive.value = saved
        notice.value = saved ? '' : '盘后副图尚未归档'
      } catch (error) {
        if (!controller.signal.aborted) notice.value = archiveReadError(error)
      }
    }, { immediate: true, flush: 'sync' })

  const panes = computed(() => {
    const window = historical.enabled.value ? historical.window.value : current()
    const saved = historical.enabled.value ? null : archive.value
    return layers.value.panes.map((spec): ArchivePane & { archived?: boolean } => {
      if (spec.id === 'macd') return { ...spec, chart: null, auxiliary: null, message: null }
      const auxiliary = window?.auxiliaries[spec.id] ?? null
      if (!window || !auxiliary) return { ...spec, chart: null, auxiliary: null,
        message: historical.error.value ?? '等待可核验的行情窗口' }
      if (saved && saved.revision === window.evidence.revision && saved.trading_day === window.evidence.trading_day
        && previewInstant(saved.cutoff) === previewInstant(window.evidence.cutoff)) {
        try {
          const pane = readArchivedNewowIndicator(saved.pane_data[spec.id], spec.id, auxiliary)
          if (pane.status.status === 'ready' && JSON.stringify(pane.value) === JSON.stringify(auxiliary.value))
            return { ...spec, chart: window.chart, auxiliary: pane, archived: true, message: paneAvailability(window.chart, pane) }
        } catch { /* A mismatched pane must never replace the verified recomputation. */ }
      }
      return { ...spec, chart: window.chart, auxiliary, archived: false, message: paneAvailability(window.chart, auxiliary) }
    })
  })
  const paneSource = computed(() => {
    const indicators = panes.value.filter(p => p.id !== 'macd')
    if (!current() || !indicators.length) return ''
    if (notice.value) return notice.value + ' · 使用复算副图'
    const count = indicators.filter(p => p.archived).length
    return count === indicators.length ? '盘后副图已核验' : '盘后副图核验 ' + count + '/' + indicators.length + ' · 其余使用复算'
  })
  return { layers, panes, paneSource }
}
