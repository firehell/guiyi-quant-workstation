import { computed, readonly, shallowRef, getCurrentScope, onScopeDispose } from 'vue'

import { NEWOW_FREQUENCIES } from '../types/marketDetail.ts'
import { isRetiredProduct } from '../utils/retiredProducts.ts'

import { getNewowProductCapabilities } from '../api/newowProduct.ts'
import type {
  NewowProductCapabilities,
  NewowProductFrequency,
  NewowProductSection,
} from '../types/newowProduct.ts'

type FetchCapabilities = () => Promise<NewowProductCapabilities>
type CapabilityState = 'not_requested' | 'loading' | 'ready' | 'unavailable'

export function useNewowCapabilities(fetchCapabilities: FetchCapabilities = getNewowProductCapabilities) {
  const capabilities = shallowRef<NewowProductCapabilities | null>(null)
  const state = shallowRef<CapabilityState>('not_requested')
  const error = shallowRef<string | null>(null)
  let inFlight: Promise<void> | null = null
  const controller = new AbortController()
  if (getCurrentScope()) onScopeDispose(() => controller.abort())

  function load(force = false): Promise<void> {
    if (!force && state.value === 'ready') return Promise.resolve()
    if (inFlight !== null) return inFlight
    state.value = 'loading'
    error.value = null
    inFlight = (fetchCapabilities === getNewowProductCapabilities ? getNewowProductCapabilities({ refresh: force, signal: controller.signal }) : fetchCapabilities())
      .then((value) => {
        capabilities.value = value
        state.value = 'ready'
      })
      .catch(() => {
        capabilities.value = null
        state.value = 'unavailable'
        error.value = '牛哇开放能力暂不可用，已停止推断默认周期。'
      })
      .finally(() => { inFlight = null })
    return inFlight
  }

  const supportedFrequencies = (frequencies: readonly string[]) => frequencies.filter((item): item is NewowProductFrequency => (NEWOW_FREQUENCIES as readonly string[]).includes(item))
  const openFrequencies = computed<readonly NewowProductFrequency[]>(() => supportedFrequencies(capabilities.value?.open_frequencies ?? []))
  const openFrequenciesFor = (symbol: string): readonly NewowProductFrequency[] => {
    const current = capabilities.value
    const normalized = symbol.toLowerCase()
    if ((current?.schema_version === 'newow_product_capabilities_v36' || current?.schema_version === 'newow_product_capabilities_v37' || current?.schema_version === 'newow_product_capabilities_v38' || current?.schema_version === 'newow_product_capabilities_v39' || current?.schema_version === 'newow_product_capabilities_v40') && isRetiredProduct(normalized)) return []
    if (current?.schema_version === 'newow_product_capabilities_v28' || current?.schema_version === 'newow_product_capabilities_v29' || current?.schema_version === 'newow_product_capabilities_v30' || current?.schema_version === 'newow_product_capabilities_v31' || current?.schema_version === 'newow_product_capabilities_v32' || current?.schema_version === 'newow_product_capabilities_v33' || current?.schema_version === 'newow_product_capabilities_v35' || current?.schema_version === 'newow_product_capabilities_v36' || current?.schema_version === 'newow_product_capabilities_v37' || current?.schema_version === 'newow_product_capabilities_v39') {
      return supportedFrequencies(current.open_frequencies).filter(item =>
        item === '1d' || (item === '1w' ? current.weekly_products?.includes(normalized)
          : current.intraday_products?.includes(normalized)))
    }
    if (current?.schema_version === 'newow_product_capabilities_v40' || current?.schema_version === 'newow_product_capabilities_v38' || current?.schema_version === 'newow_product_capabilities_v34' || current?.schema_version === 'newow_product_capabilities_v4'
      || current?.schema_version === 'newow_product_capabilities_v9'
      || current?.schema_version === 'newow_product_capabilities_v8'
      || current?.schema_version === 'newow_product_capabilities_v10'
      || current?.schema_version === 'newow_product_capabilities_v11'
      || current?.schema_version === 'newow_product_capabilities_v12'
      || current?.schema_version === 'newow_product_capabilities_v13'
      || current?.schema_version === 'newow_product_capabilities_v14'
      || current?.schema_version === 'newow_product_capabilities_v15'
      || current?.schema_version === 'newow_product_capabilities_v16'
      || current?.schema_version === 'newow_product_capabilities_v17'
      || current?.schema_version === 'newow_product_capabilities_v18'
      || current?.schema_version === 'newow_product_capabilities_v19'
      || current?.schema_version === 'newow_product_capabilities_v20'
      || current?.schema_version === 'newow_product_capabilities_v21'
      || current?.schema_version === 'newow_product_capabilities_v22') {
      return supportedFrequencies(current.open_frequencies).filter(item => item !== '1w' || current.weekly_products?.includes(normalized) === true)
    }
    if ((current?.schema_version === 'newow_product_capabilities_v24' || current?.schema_version === 'newow_product_capabilities_v26' || current?.schema_version === 'newow_product_capabilities_v27')) return current.intraday_products?.includes(normalized) ? supportedFrequencies(current.open_frequencies) : []
    if ((current?.schema_version === 'newow_product_capabilities_v23' || current?.schema_version === 'newow_product_capabilities_v25')) return normalized === 'rb' ? supportedFrequencies(current.open_frequencies) : []
    if (current?.schema_version === 'newow_product_capabilities_v5' && normalized !== 'au') return []
    if (current?.schema_version === 'newow_product_capabilities_v6' && normalized !== 'pd' && normalized !== 'pt') {
      return current.open_frequencies.filter((item): item is '1d' => item === '1d')
    }
    if (current?.schema_version === 'newow_product_capabilities_v7' && normalized !== 'ap') {
      return current.open_frequencies.filter((item): item is '1d' => item === '1d')
    }
    return openFrequencies.value
  }
  const isFrequencyOpen = (frequency: NewowProductFrequency, symbol = '') =>
    openFrequenciesFor(symbol).includes(frequency)
  const isStrategyFrequencyOpen = (strategy: 'trend' | 'oscillation' | 'main_rise' | 'dual', frequency: NewowProductFrequency, symbol: string) => {
    if (!openFrequenciesFor(symbol).includes(frequency)) return false
    const supported = capabilities.value?.strategy_frequencies?.[strategy]
    return supported ? supported.includes(frequency) : strategy !== 'main_rise' || frequency === '1d' || frequency === '1w'
  }
  const isLatestCompletedFrequency = (frequency: NewowProductFrequency) => capabilities.value?.latest_completed_frequencies?.includes(frequency) === true
  const isSectionOpen = (section: NewowProductSection) => (capabilities.value?.open_sections as readonly string[] | undefined)?.includes(section) === true
  const deferredFrequencyReason = (frequency: NewowProductFrequency) => capabilities.value?.deferred_frequencies.find(item => item.frequency === frequency)?.reason_code ?? null
  const deferredSectionReason = (section: NewowProductSection) => capabilities.value?.deferred_sections.find(item => item.section === section)?.reason_code ?? null

  return {
    capabilities: readonly(capabilities),
    state: readonly(state),
    error: readonly(error),
    openFrequencies,
    openFrequenciesFor,
    load,
    isFrequencyOpen,
    isSectionOpen,
    isStrategyFrequencyOpen,
    isLatestCompletedFrequency,
    deferredFrequencyReason,
    deferredSectionReason,
  }
}
