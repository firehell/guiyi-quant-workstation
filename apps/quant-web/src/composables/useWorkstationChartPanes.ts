import type { useNewowHistoricalChart } from './useNewowHistoricalChart'
import { computed, ref, watch } from 'vue'
import { paneAvailability, readWorkstationLayers, type WorkstationPane } from '../utils/workstationChartPanes.ts'

const storageKey = 'guiyi.workstation.chart.layers.v1'
type HistoricalWindow = NonNullable<ReturnType<typeof useNewowHistoricalChart>['window']['value']>

function preferences(strategy?: string) {
  try {
    const common = JSON.parse(localStorage.getItem(storageKey) ?? '{}')
    const savedPanes = strategy ? localStorage.getItem(storageKey + '.' + strategy) : null
    return readWorkstationLayers(savedPanes === null ? common : { ...common, panes: JSON.parse(savedPanes) })
  } catch { return readWorkstationLayers(null) }
}
export function useWorkstationChartPanes(activeStrategy: () => string | undefined,
  current: () => HistoricalWindow | null, historical: ReturnType<typeof useNewowHistoricalChart>) {
  const layers = ref(preferences(activeStrategy()))
  watch(activeStrategy, strategy => {
    if (strategy) layers.value = preferences(strategy)
  }, { flush: 'sync' })
  watch(layers, ({ panes, ...common }) => {
    const strategy = activeStrategy()
    if (!strategy) return
    try {
      localStorage.setItem(storageKey + '.' + strategy, JSON.stringify(panes))
      localStorage.setItem(storageKey, JSON.stringify(common))
    } catch { /* optional storage */ }
  }, { flush: 'sync' })
  const panes = computed(() => {
    const window = historical.enabled.value ? historical.window.value : current()
    return layers.value.panes.map((spec): WorkstationPane => {
      if (spec.id === 'macd') return { ...spec, chart: null, auxiliary: null, message: null }
      const auxiliary = window?.auxiliaries[spec.id] ?? null
      if (!window || !auxiliary) return { ...spec, chart: null, auxiliary: null,
        message: historical.error.value ?? '等待可核验的行情窗口' }
      return { ...spec, chart: window.chart, auxiliary, message: paneAvailability(window.chart, auxiliary) }
    })
  })
  return { layers, panes }
}
