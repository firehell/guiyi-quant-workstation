import type { useNewowHistoricalChart } from './useNewowHistoricalChart'
import { computed, ref, shallowRef, watch } from 'vue'
import { readNewowIndicatorArchive, type ArchivedNewowIndicators } from '../api/newowIndicatorArchive.ts'
import { NEWOW_PRODUCT_FREQUENCIES } from '../types/newowProduct.ts'
import { readArchivedNewowIndicator } from '../utils/newowProductTypes.ts'
import { paneAvailability, readWorkstationLayers, type ArchivePane } from '../utils/workstationChartPanes.ts'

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
  historical: ReturnType<typeof useNewowHistoricalChart>, automatic: () => HistoricalWindow | null,
  formalArchive: boolean, refresh: () => unknown) {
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
  const archived = shallowRef<ArchivedNewowIndicators | null>(null)
  watch([() => scope()?.product, () => scope()?.frequency, refresh], async ([product, frequency], _, cleanup) => {
    archived.value = null
    if (!formalArchive || !product || !frequency || !NEWOW_PRODUCT_FREQUENCIES.some(value => value === frequency)) return
    const abort = new AbortController()
    cleanup(() => abort.abort())
    try {
      const result = await readNewowIndicatorArchive(product, frequency, abort.signal)
      if (!abort.signal.aborted) archived.value = result
    } catch { /* Canonical chart remains available while the independent archive is unavailable. */ }
  }, { immediate: true })

  const useCanonical = computed(() => automatic() !== null)
  const window = computed(() => historical.enabled.value ? historical.window.value : automatic())
  const matchingArchive = computed(() => {
    const result = archived.value
    const evidence = window.value?.evidence
    return result && evidence && !historical.enabled.value && result.revision === evidence.market_input_sha256
      && result.trading_day === evidence.trading_day && Date.parse(result.cutoff) === Date.parse(evidence.cutoff) ? result : null
  })
  const panes = computed(() => layers.value.panes.map((spec): ArchivePane & { archived?: boolean } => {
    if (spec.id === 'macd') return { ...spec, chart: null, auxiliary: null, message: null }
    const current = window.value
    const matching = matchingArchive.value
    let auxiliary = current?.auxiliaries[spec.id] ?? null
    let archived = false
    if (auxiliary && matching) {
      try {
        auxiliary = readArchivedNewowIndicator(matching.pane_data[spec.id], spec.id, auxiliary)
        archived = true
      }
      catch { /* A malformed archive value cannot replace the verified Canonical value. */ }
    }
    return { ...spec, chart: current?.chart ?? null, auxiliary, archived,
      message: current && auxiliary ? paneAvailability(current.chart, auxiliary) : historical.error.value ?? '正在读取历史复算' }
  }))
  const paneArchiveCount = computed(() => panes.value.filter(pane => pane.archived).length)
  return { layers, panes, useCanonical, paneArchiveCount }
}
