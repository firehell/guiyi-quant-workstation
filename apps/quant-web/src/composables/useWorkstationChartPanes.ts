import { computed, ref, shallowRef, watch } from 'vue'
import type { BarData } from '../types/market.ts'
import type { MarketDetailIdentity } from '../types/marketDetail.ts'
import { NEWOW_PRODUCT_FREQUENCIES } from '../types/newowProduct.ts'
import { getMarketBarsPage } from '../api/market.ts'
import { readNewowIndicatorArchive, type ArchivedNewowIndicators } from '../api/newowIndicatorArchive.ts'
import { matchedIndicatorBars, parseIndicatorPanes, readNewowIndicators, type IndicatorSnapshot } from '../api/newowIndicators.ts'
import { paneAvailability, readWorkstationLayers, type ArchivePane } from '../utils/workstationChartPanes.ts'
import { previewInstant } from '../utils/candidatePreviewInstant.ts'
import { historicalDisplayBar } from '../utils/marketBarDisplay.ts'

const storageKey = 'guiyi.workstation.chart.indicators.v1'

function preferences() {
  try {
    const saved = localStorage.getItem(storageKey)
    if (saved !== null) return readWorkstationLayers(JSON.parse(saved))
    const legacyKey = 'guiyi.workstation.chart.layers.v1'
    const previous = JSON.parse(localStorage.getItem(legacyKey) ?? '{}')
    const panes = localStorage.getItem(legacyKey + '.trend')
    return readWorkstationLayers(panes === null ? previous : { ...previous, panes: JSON.parse(panes) })
  } catch { return readWorkstationLayers(null) }
}

export function useWorkstationChartPanes(
  identity: () => MarketDetailIdentity | null,
  marketBars: () => readonly BarData[],
  canonicalEnd: () => string | null,
) {
  const layers = ref(preferences())
  watch(layers, value => {
    try { localStorage.setItem(storageKey, JSON.stringify(value)) } catch { /* optional storage */ }
  })
  const current = shallowRef<IndicatorSnapshot | null>(null)
  const loading = ref(false)
  const error = ref<string | null>(null)
  const retry = ref(0)
  const archived = shallowRef<ArchivedNewowIndicators | null>(null)
  const archiveSnapshot = shallowRef<IndicatorSnapshot | null>(null)
  const archiveError = ref(false)
  const archiveLoading = ref(false)
  const useArchive = ref(false)
  const historyMode = computed(() => identity()?.newowSource === 'canonical-recompute')
  const scope = computed(() => {
    const selected = identity()
    const frequency = NEWOW_PRODUCT_FREQUENCIES.find(value => value === selected?.frequency)
    if (selected?.view !== 'newow' || !frequency || selected.seriesKind !== 'actual_dominant') return null
    return { product: selected.symbol, frequency, trading_day: selected.newowTradingDay }
  })
  const scopeKey = () => JSON.stringify(scope.value)
  watch([scopeKey, () => historyMode.value ? null : canonicalEnd(), retry], async (_, _prior, cleanup) => {
    const query = scope.value
    loading.value = !!query
    error.value = null
    current.value = null
    if (!query) return
    const abort = new AbortController()
    cleanup(() => abort.abort())
    try {
      const result = await readNewowIndicators(query, abort.signal)
      if (abort.signal.aborted) return
      const expected = identity()?.newowRevision
      if (expected && expected !== result.revision) {
        error.value = '指标来源版本已变化，请在交易复盘查看原始截图。'
      } else {
        current.value = result
      }
    } catch (failure) {
      if (abort.signal.aborted) return
      const code = (failure as { response?: { data?: { detail?: { code?: string } } } })?.response?.data?.detail?.code
      error.value = '当前交易日或周期没有可核验的牛哇指标。' + (typeof code === 'string' && /^[A-Z_0-9]{1,80}$/.test(code) ? ' ' + code : '')
    } finally {
      if (!abort.signal.aborted) loading.value = false
    }
  }, { immediate: true, flush: 'sync' })
  watch(scopeKey, () => { useArchive.value = false }, { flush: 'sync' })
  watch([scopeKey, useArchive, canonicalEnd, retry], async (_, _prior, cleanup) => {
    archived.value = null
    archiveSnapshot.value = null
    archiveError.value = false
    const query = scope.value
    archiveLoading.value = !!query && useArchive.value && !historyMode.value
    if (!query || !archiveLoading.value) return
    const abort = new AbortController()
    cleanup(() => abort.abort())
    try {
      const archive = await readNewowIndicatorArchive(query.product, query.frequency, abort.signal)
      if (!archive || abort.signal.aborted) return
      const sameInput = (snapshot: IndicatorSnapshot | null) => snapshot && snapshot.revision === archive.revision
        && snapshot.trading_day === archive.trading_day && previewInstant(snapshot.cutoff) === previewInstant(archive.cutoff)
      const snapshot = sameInput(current.value)
        ? current.value : await readNewowIndicators({ ...query, trading_day: archive.trading_day }, abort.signal)
      if (abort.signal.aborted) return
      archived.value = archive
      if (!snapshot || !sameInput(snapshot)) return
      const page = await getMarketBarsPage({ symbol: query.product, frequency: query.frequency, series_kind: 'actual_dominant',
        before: archive.cutoff, inclusive_before: true, limit: snapshot.bars.length }, abort.signal)
      if (abort.signal.aborted) return
      if (page.request.symbol !== query.product || page.request.frequency !== query.frequency
        || page.request.series_kind !== 'actual_dominant') throw new Error('NEWOW_INDICATOR_INPUT_CONFLICT')
      const canonical = page.bars.map(bar => historicalDisplayBar(page, bar))
      if (matchedIndicatorBars(snapshot.bars, canonical).length !== snapshot.bars.length) throw new Error('NEWOW_INDICATOR_INPUT_CONFLICT')
      archiveSnapshot.value = snapshot
    } catch {
      if (!abort.signal.aborted) archiveError.value = true
    } finally {
      if (!abort.signal.aborted) archiveLoading.value = false
    }
  }, { flush: 'sync' })
  const snapshot = computed(() => useArchive.value ? archiveSnapshot.value : current.value)
  const matched = computed(() => {
    const current = snapshot.value
    if (!current) return null
    const bars = matchedIndicatorBars(current.bars, marketBars())
    return bars.length ? { revision: current.revision, frequency: current.frequency, bars } : null
  })
  const archivePanes = computed(() => {
    const result = archived.value, source = archiveSnapshot.value
    if (!result || !source) return null
    const panes = parseIndicatorPanes(result.pane_data, source.bars, result.cutoff)
    for (const [component, pane] of panes) {
      if (pane.value.formula_version !== source.panes.get(component)?.value.formula_version) panes.delete(component)
    }
    return panes
  })
  const sourceNotice = computed(() => {
    if (!scope.value) return '当前合约或周期仅显示行情。'
    if (useArchive.value) {
      if (archiveError.value) return '盘后归档副图暂不可用。'
      if (archiveLoading.value) return '正在读取盘后归档与对应的 Canonical K 线。'
      if (!archived.value) return '当前窗口暂无盘后归档。'
      if (!archivePanes.value) return '盘后归档和对应 Canonical K 线的版本或截止时间不一致。'
      return matched.value ? null : '盘后归档的行情指纹未能匹配。'
    }
    if (loading.value) return '正在读取牛哇指标…'
    if (error.value) return error.value
    if (!matched.value) return '指标窗口与当前 Canonical K 线未能匹配。'
    return null
  })
  const panes = computed(() => layers.value.panes.map((spec): ArchivePane => {
    if (spec.id === 'macd') return { ...spec, source: null, auxiliary: null, message: null }
    const current = snapshot.value, source = matched.value
    const panes = useArchive.value ? archivePanes.value : current?.panes
    const auxiliary = panes?.get(spec.id) ?? null
    const last = source?.bars.at(-1)
    return { ...spec, source, auxiliary,
      message: last && auxiliary ? paneAvailability({ bar_end: last.time, physical_contract: last.physicalContract,
        calculation_segment_id: last.calculationSegmentId }, auxiliary) : sourceNotice.value ?? '当前指标不可用' }
  }))
  const paneArchiveCount = computed(() => useArchive.value ? panes.value.filter(pane => pane.auxiliary !== null && pane.source !== null).length : 0)
  return { layers, panes, snapshot, loading, useArchive, archived, archiveSnapshot, paneArchiveCount, sourceNotice, retry }
}
