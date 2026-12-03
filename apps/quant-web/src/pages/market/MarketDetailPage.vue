<script setup lang="ts">
import { readProductFavorites, saveProductFavorites } from '@/utils/marketProductFavorites'
import ChartBarFacts from '@/components/market/detail/ChartBarFacts.vue'
import GenericChartSettings from '@/components/market/detail/GenericChartSettings.vue'
import NewowDetailDialog from '@/components/market/detail/newow/NewowDetailDialog.vue'
import MarketDetailIcon from '@/components/market/detail/MarketDetailIcon.vue'
import ArchivedTradeLocation from '@/components/market/detail/ArchivedTradeLocation.vue'
import ContractStrip from '@/components/workstation/ContractStrip.vue'
import MarketChartDesk from '@/components/workstation/MarketChartDesk.vue'
import { useWorkstationAccounts } from '@/composables/useWorkstationAccounts'
import { subingChartExecutions, locateChartExecutions } from '@/utils/workstationChartActivity'
import { rememberWorkstationChart, rememberWorkstationNewowMode } from '@/utils/workstationRoutes'
import { archiveReadError, matchedArchiveChart, paneOptions, selectPrimaryPane, type PaneId } from '@/utils/workstationChartPanes'
import { MAX_AUXILIARY_PANES } from '@guiyi/quant-chart'
import WorkstationChartSettings from '@/components/market/detail/newow/WorkstationChartSettings.vue'
import NewowChartSettings from '@/components/market/detail/newow/NewowChartSettings.vue'
import {
  defaultChartAnnotations, defaultNewowLayers, defaultVisualOverlays, readChartAnnotationPreferences,
  readNewowLayers, readVisualOverlayPreferences, saveVisualOverlayPreferences,
} from '@/utils/newowVisualOverlays'
import { emptyWorkstationNewowMain, mergeWorkstationNewowVolume, workstationReferenceDecorations, workstationTradeCallouts } from '@/utils/newowWorkstationOverlays'
import { buildNewowProductChartModel } from '@/components/market/detail/newow/newowProductChartPrimitives'
import { newowOscillationBreakout } from '@/utils/newowBreakoutDisplay'
import { newowProcessHintDisplay } from '@/utils/newowProcessHintDisplay'
import NewowPublicStatusPanels from '@/components/market/detail/newow/NewowPublicStatusPanels.vue'
import { newowComparisonCompatible } from '@/utils/newowComparison'
import { newowDualDominance } from '@/utils/newowDualChartDisplay'
import { newowRecordingWindow } from '@/utils/newowRecording'
import { useNewowHistoricalChart, useHistoricalStatus } from '@/composables/useNewowHistoricalChart'
import { useWorkstationChartPanes } from '@/composables/useWorkstationChartPanes'
import MarketKlineStage from '@/components/market/detail/MarketKlineStage.vue'
import DetailPricePreview from '@/components/market/detail/DetailPricePreview.vue'
import { useMarketDetailQuote, projectMarketDetailQuoteHeader } from '@/composables/useMarketDetailQuote'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { candidatePreview } from '@/utils/candidatePreview'
import { isGenericChartProfile, MARKET_CHART_STUDY_CONTEXT } from '@/utils/marketChartStudies'
import { computed, onBeforeUnmount, onUnmounted, provide, ref, watch } from 'vue'
import { createChart } from 'lightweight-charts'
import { createDetailChartSession, detailChartTime, DETAIL_CHART_SESSION } from '@/utils/detailChartSession'
import { useRoute, useRouter } from 'vue-router'

import MarketNavigation from '@/components/market/MarketNavigation.vue'
import ProductSelector from '@/components/market/ProductSelector.vue'
import MarketDetailQuoteHeader from '@/components/market/detail/MarketDetailQuoteHeader.vue'
import MarketChartProgress from '@/components/market/detail/MarketChartProgress.vue'
import MarketDetailTopBar from '@/components/market/detail/MarketDetailTopBar.vue'
import MarketDetailUnavailable from '@/components/market/detail/MarketDetailUnavailable.vue'
import DetailChartToolbar from '@/components/market/detail/DetailChartToolbar.vue'
import MarketDetailViewNav from '@/components/market/detail/MarketDetailViewNav.vue'
import FreeChartWorkspace from '@/components/market/detail/free/FreeChartWorkspace.vue'
import HtdyDetailWorkspace from '@/components/market/detail/htdy/HtdyDetailWorkspace.vue'
import { getMarketAfterClosePresentation, type ArchivedTradeEndpoint } from '@/api/referenceTrading'
import { archiveCoversRecomputeBars, archiveMatchesRecompute, projectMarketReferenceChart } from '@/utils/newowMarketReference'
import type { MarketAfterClosePresentation, MarketAfterCloseReference } from '@/types/referenceTrading'
import NewowMarketReferencePanel from '@/components/market/detail/newow/NewowMarketReferencePanel.vue'
import NewowMinuteWorkspace from '@/components/market/detail/newow/NewowMinuteWorkspace.vue'
import NewowProductWorkspace from '@/components/market/detail/newow/NewowProductWorkspace.vue'
import NewowAiAnalysisDialog from '@/components/market/detail/newow/NewowAiAnalysisDialog.vue'
import type { AiCombo } from '@/api/newowAiAnalysis'
import '@/styles/marketDetailUnified.css'
import { projectNewowDetail } from '@/utils/newowDetailPresentation'
import { useNewowCapabilities } from '@/composables/useNewowCapabilities'
import { useMarketDetailController } from '@/composables/useMarketDetailController'
import { buildMarketDetailHeaderModel } from '@/utils/marketDetailViewModel'
import { NEWOW_FREQUENCIES, type MarketDetailIdentity } from '@/types/marketDetail'
import type { NewowProductSectionResponse } from '@/types/newowProduct'
import type { ProductOption } from '@/utils/productSearch'
import { productSectorLabel } from '@/utils/productDirectory'
import { normalizeProductOptions } from '@/utils/productSearch'
import {
  defaultMarketDetailPreferences,
  loadMarketDetailPreferences,
  replaceFreeDetailPreferences,
  replaceHtdyDetailPreferences,
  replaceNewowDetailPreferences,
  saveMarketDetailPreferences,
  type FlexibleDetailPreferences,
  type FreeDetailPreferences,
} from '@/utils/marketDetailPreferences'
import { isNewowStrategySwitch, originalNewowCombinationSupported, parseMarketDetailRoute, serializeMarketDetailIdentity } from '@/utils/marketDetailRoute'

const archiveEndpoint = ref<ArchivedTradeEndpoint | null>(null)
const route = useRoute()
const router = useRouter()
const seriesPreferenceMigrated = ref(false)
const preferences = ref(loadMarketDetailPreferences(undefined, () => { seriesPreferenceMigrated.value = true }))
if (seriesPreferenceMigrated.value) saveMarketDetailPreferences(preferences.value)
const workspaceVisible = ref(true)
const minuteView = ref(false)
const contractsOpen = ref(false)
const sourceOpen = ref(false)
const favorites = ref(readProductFavorites())
watch(favorites, saveProductFavorites)
function toggleFavorite(symbol: string) {
  favorites.value = favorites.value.includes(symbol) ? favorites.value.filter(value => value !== symbol) : [...favorites.value, symbol]
}
const controller = useMarketDetailController({ routeQuery: () => ({ ...route.query }) })
const routeResult = computed(() => parseMarketDetailRoute({ ...route.query }))
const explicitIdentity = computed(() => routeResult.value.kind === 'valid' ? routeResult.value.identity : null)
const marketFoundation = import.meta.env?.VITE_GUIYI_MARKET_FOUNDATION === '1'
const canRecomputeNewow = (marketFoundation || import.meta.env.MODE === 'develop') && !candidatePreview.enabled
const historicalRequest = ref(0)
const historical = useNewowHistoricalChart(explicitIdentity, () => String(historicalRequest.value))
const historyMode = historical.enabled
const settingsOpen = ref(false)
const chartAnnotations = ref(readChartAnnotationPreferences())
const chartOverlays = ref(readVisualOverlayPreferences())
const newowLayers = ref(readNewowLayers())
const pureNewow = computed(() => newowAfterMarketOnly.value && explicitIdentity.value?.view === 'newow' && chartAnnotations.value.pure)
watch([chartAnnotations, chartOverlays, newowLayers], ([annotations, overlays, layers]) => {
  saveVisualOverlayPreferences({ ...annotations, ...overlays, layers })
})
function resetNewowSettings() {
  chartAnnotations.value = { ...defaultChartAnnotations }
  chartOverlays.value = { ...defaultVisualOverlays }
  newowLayers.value = { ...defaultNewowLayers }
}
const minuteIdentity = computed(() => {
  const id = explicitIdentity.value
  if (!id || id.view !== 'newow') return null
  if (!historyMode.value) return id
  const source = historical.window.value
  const contract = source?.bars.at(-1)?.physicalContract
  if (!source || !contract) return null
  return { ...id, newowTradingDay: source.evidence.trading_day, seriesKind: 'contract' as const, contract }
})
const chartBars = computed(() => historyMode.value ? historical.window.value?.bars ?? [] : controller.bars.value)
const historicalMutation = computed(() => ({ kind: 'replace' as const, bars: chartBars.value }))
const chartStudyContext = computed(() => {
  const identity = explicitIdentity.value
  if (identity?.view === 'newow' && newowAfterMarketOnly.value) {
    return {
      identity: { ...identity, profile: 'newow' as const }, talibMacd: false, toggleMacd() {},
      active: historyMode.value ? ref(null) : controller.studyActivity,
      allowCompleted: historyMode.value ? ref(false) : controller.studyCompletedAvailable,
      revision: historyMode.value ? computed(() => historical.window.value?.evidence.revision ?? null) : controller.studyRevision,
      revisionPending: historyMode.value ? historical.loading : controller.studyRevisionPending, allowTail: false,
    }
  }
  if (!identity || !isGenericChartProfile(identity.view)) return null
  const profile = identity.view
  const talibMacd = preferences.value.talibMacd?.includes(profile) === true
  return {
    identity: { ...identity, profile },
    talibMacd,
    toggleMacd() {
      const current = preferences.value.talibMacd ?? []
      preferences.value = {
        ...preferences.value,
        talibMacd: talibMacd ? current.filter(value => value !== profile) : [...current, profile],
      }
      saveMarketDetailPreferences(preferences.value)
    },
    active: controller.studyActivity,
    allowCompleted: controller.studyCompletedAvailable,
    revision: controller.studyRevision,
    revisionPending: controller.studyRevisionPending,
    allowTail: !identity.focusBarEnd,
  }
})
provide(MARKET_CHART_STUDY_CONTEXT, chartStudyContext)
const newowAfterMarketOnly = computed(() => marketFoundation || !!explicitIdentity.value?.newowSource)
const { rows: accountActivity, subing, subingAccount } = useWorkstationAccounts()
const verifiedAccountSources = computed(() => ({
  htdy: false,
  subing: subing.status.value === 'ready' && subingAccount.value.verified,
}))
const showExecutions = ref(typeof window !== 'undefined' && window.history.state?.showWorkstationExecutions === true)
const executions = computed(() => {
  const identity = explicitIdentity.value
  if (!identity || historyMode.value || !showExecutions.value) return []
  const bars = controller.bars.value
  const contracts = new Set(bars.map(bar => bar.physicalContract?.toUpperCase()))
  const paper = subing.status.value === 'ready' ? subingChartExecutions(subing.value.value, identity.symbol) : []
  return paper.filter(record => contracts.has(record.contract.toUpperCase())
    && (!identity.contract || record.contract.toUpperCase() === identity.contract))
})
const positionedExecutions = computed(() => {
  const identity = explicitIdentity.value
  return identity ? locateChartExecutions(executions.value, controller.bars.value, identity.frequency) : []
})
const activeOrderRows = computed(() => {
  const identity = explicitIdentity.value
  if (!identity || !showExecutions.value) return []
  const contract = identity.contract ?? controller.bars.value.at(-1)?.physicalContract?.toUpperCase()
  return accountActivity.value.filter(row => row.contract === contract && row.actions.length)
})
watch(explicitIdentity, identity => { if (identity) rememberWorkstationChart(identity) }, { immediate: true })
const chartSession = createDetailChartSession({ createChart })
provide(DETAIL_CHART_SESSION, chartSession)
const marketAxisKey = computed(() => {
  const identity = explicitIdentity.value
  return identity ? [identity.symbol, identity.seriesKind, identity.contract ?? '', identity.frequency,
    ...(historyMode.value ? ['canonical-recompute', identity.newowTradingDay ?? 'latest', identity.newowRevision ?? ''] : [])].join(':') : 'invalid'
})
watch(marketAxisKey, key => chartSession.setIdentity(key), { immediate: true, flush: 'sync' })
watch([positionedExecutions, showExecutions, pureNewow], ([points, enabled, pure]) => {
  const frequency = enabled && !pure ? explicitIdentity.value?.frequency ?? null : null
  chartSession.setExecutions(frequency ? points.map(point => ({
    id: point.id, at: point.time, physicalContract: point.contract.toUpperCase(),
    from: detailChartTime(point.before, frequency), to: detailChartTime(point.after, frequency),
    ratio: point.ratio, price: Number(point.price), source: point.source,
  })) : [], frequency)
}, { immediate: true })

const isWorkspacePreview = computed(() => ['newow', 'free', 'htdy'].includes(explicitIdentity.value?.view ?? 'invalid'))
const isNewowView = computed(() => explicitIdentity.value?.view === 'newow')
const detailPricePreview = {
  bars: computed(() => controller.bars.value), cached: ref(false), loading: computed(() => controller.state.value.loading),
  error: computed(() => controller.state.value.error), refresh: () => { if (explicitIdentity.value) void controller.switchIdentity(explicitIdentity.value) },
  cutoff: computed(() => controller.bars.value.at(-1)?.time ?? null),
}
const newowHistoricalAsOf = ref<string | null>(null)
const detailQuote = useMarketDetailQuote({ identity: explicitIdentity,
  enabled: computed(() => !candidatePreview.enabled && !historyMode.value), snapshotBefore: computed(() => newowHistoricalAsOf.value) })
const aiOpen = ref(false)
const aiAsOf = ref<string | null>(null)
const aiAvailable = computed(() => !newowAfterMarketOnly.value || (canRecomputeNewow && !marketFoundation))
function adoptAiRecommendation(combo: AiCombo) {
  const identity = explicitIdentity.value
  if (!identity || identity.view !== 'newow' || !newowOpenFrequencies.value.includes(combo.frequency)) return
  aiOpen.value = false
  selectIdentity({ view: 'newow', symbol: identity.symbol, strategy: combo.strategy,
    frequency: combo.frequency, seriesKind: 'actual_dominant',
    newowSource: newowAfterMarketOnly.value ? 'after-market' : undefined })
}
const newowDailyAsOf = ref<string | null>(null)
const newowDailyPending = ref(false)
const newowDailyChart = ref<NewowProductSectionResponse<'chart'> | null>(null)
const newowWeeklyQuoteContext = ref<{ asOf: string | null; physicalContract: string | null }>({ asOf: null, physicalContract: null })
const newowCapabilities = useNewowCapabilities()
const newowOpenFrequencies = computed(() => newowAfterMarketOnly.value
  ? NEWOW_FREQUENCIES : newowCapabilities.openFrequenciesFor(explicitIdentity.value?.symbol ?? ''))
const archiveNotice = ref<string | null>('正在读取盘后归档')
const savedReference = ref<{ source: MarketAfterCloseReference; snapshot: string } | null>(null)
const savedPresentation = ref<(MarketAfterClosePresentation & { sourceRevision: string }) | null>(null)
const savedChartStatus = ref<'waiting' | 'loading' | 'ready' | 'unavailable'>('waiting')
const savedChartError = ref<string | null>(null)
const savedVisibleFrom = ref<string | null>(null)
const savedStrategy = computed(() => explicitIdentity.value?.newowMode === 'dual' ? 'dual_fusion' : explicitIdentity.value?.strategy ?? 'trend')
const savedChartSpan = computed(() => {
  const source = savedReference.value?.source
  if (!source || !newowAfterMarketOnly.value || explicitIdentity.value?.view !== 'newow') return ''
  const cutoff = Date.parse(source.cutoff)
  const bars = controller.bars.value.filter(bar => bar.sourceBarSha256 && bar.trading_day
    && source.since <= bar.trading_day && bar.trading_day <= source.through && Date.parse(bar.time) <= cutoff)
  if (!bars.length) return ''
  const anchor = savedVisibleFrom.value ? bars.findIndex(bar => Date.parse(bar.time) >= Date.parse(savedVisibleFrom.value!)) : -1
  const start = anchor < 0 ? Math.max(0, bars.length - 1200) : Math.max(0, Math.floor((anchor - 180) / 400) * 400)
  const first = bars[start]!
  const last = bars[Math.min(start + 1199, bars.length - 1)]!
  return JSON.stringify({ since: first.trading_day, through: last.trading_day, from: first.time, to: last.time })
})
watch([savedReference, savedChartSpan], async ([selection, span], _, onCleanup) => {
  savedPresentation.value = null
  savedChartStatus.value = 'waiting'
  savedChartError.value = null
  if (!selection || !span) return
  const signal = new AbortController()
  onCleanup(() => signal.abort())
  savedChartStatus.value = 'loading'
  try {
    const presentation = await getMarketAfterClosePresentation(selection.source, selection.snapshot, JSON.parse(span), { signal: signal.signal })
    if (signal.signal.aborted) return
    savedPresentation.value = { ...presentation, sourceRevision: selection.source.revision_id }
    savedChartStatus.value = presentation.main_status === 'saved' ? 'ready' : 'unavailable'
  } catch (failure) {
    if (!signal.signal.aborted) {
      savedChartStatus.value = 'unavailable'
      savedChartError.value = archiveReadError(failure)
    }
  }
})
watch(() => {
  const id = explicitIdentity.value
  return id ? [id.view, id.symbol, id.frequency, id.contract, id.newowSource, savedStrategy.value].join(':') : ''
}, () => {
  savedVisibleFrom.value = null
  savedReference.value = null
  savedPresentation.value = null
}, { flush: 'sync' })
const savedChart = computed(() => projectMarketReferenceChart(
  savedPresentation.value?.frames ?? [], controller.bars.value,
  explicitIdentity.value?.symbol ?? '', savedStrategy.value, explicitIdentity.value?.frequency ?? '',
  savedPresentation.value?.sourceRevision ?? null,
))
const singleChartVisible = ref(true)
const automaticIdentity = computed<MarketDetailIdentity | null>(() => {
  const id = explicitIdentity.value
  if (!canRecomputeNewow || !newowAfterMarketOnly.value || historyMode.value || !singleChartVisible.value
    || id?.view !== 'newow' || id.seriesKind !== 'actual_dominant' || id.frequency === '1m'
    || id.newowTest || id.focusBarEnd) return null
  return { view: 'newow', symbol: id.symbol, strategy: id.strategy, seriesKind: id.seriesKind,
    frequency: id.frequency, newowSource: 'canonical-recompute' }
})
const canonicalEnd = () => controller.canonicalCoverage.value?.end ?? null
const automaticHistory = useNewowHistoricalChart(automaticIdentity, canonicalEnd)
const automaticWindow = computed(() => {
  const window = automaticHistory.window.value
  if (!automaticIdentity.value || !window) return null
  const projection = projectMarketReferenceChart(window.projection.matched, chartBars.value,
    automaticIdentity.value.symbol, automaticIdentity.value.strategy ?? 'trend', automaticIdentity.value.frequency, window.evidence.revision)
  const chart = matchedArchiveChart({ status: 'ready', chart: window.chart }, projection.matched, chartBars.value)
  if (!chart || Date.parse(chart.value.bars.at(-1)!.bar_end) !== Date.parse(window.evidence.cutoff)) return null
  return { ...window, chart, projection }
})
const archiveChartNotice = computed(() => {
  if (!marketFoundation) return '当前预览未启用牛哇盘后归档'
  if (archiveNotice.value || savedChartError.value) return archiveNotice.value ?? savedChartError.value
  if (!savedReference.value) return null
  if (savedChartStatus.value === 'loading') return '正在读取已保存的牛哇主图'
  if (savedChartStatus.value === 'unavailable') return '本次归档尚未保存主图'
  if (!savedChartSpan.value) return '当前行情窗口与归档日期没有交集'
  if (savedPresentation.value?.frames.length && !savedChart.value.matched.length) return '归档主图与行情的 Bar 哈希或物理合约不一致'
  return null
})
const workstationChartScope = computed(() => {
  const identity = explicitIdentity.value
  return singleChartVisible.value && newowAfterMarketOnly.value && identity?.view === 'newow'
    ? { product: identity.symbol, strategy: savedStrategy.value, frequency: identity.frequency } : null
})
const { layers: workstationLayers, panes: workstationPanes, archivePanes, useCanonical: usingCanonicalChart } = useWorkstationChartPanes(
  () => workstationChartScope.value, () => savedReference.value?.source ?? null,
  chartBars, () => savedChart.value.matched, historical, () => archiveChartNotice.value,
  { window: () => automaticWindow.value, archiveMatches: () => {
    if (!savedReference.value?.source.receipt) return false
    const covers = savedStrategy.value === 'dual_fusion' ? archiveCoversRecomputeBars : archiveMatchesRecompute
    return covers(savedChart.value.matched, automaticWindow.value?.projection.matched ?? [])
  } },
)
const newowProjection = computed(() => historyMode.value ? historical.window.value?.projection
  : usingCanonicalChart.value ? automaticWindow.value?.projection : savedChart.value)
const displayChart = computed(() => historyMode.value ? historical.window.value?.chart
  : usingCanonicalChart.value ? automaticWindow.value?.chart
    : archivePanes.value.find(pane => pane.chart)?.chart)
const displayChartModel = computed(() => displayChart.value ? buildNewowProductChartModel(displayChart.value) : null)
const chartPriceSummary = computed(() => projectNewowDetail(displayChart.value ?? null, displayChart.value ? 'ready' : 'not_requested',
  null, 'not_requested', false, null, 'not_requested', false, !historyMode.value, historyMode.value))
const dualComparisonIdentity = computed<MarketDetailIdentity | null>((previous) => {
  const id = automaticIdentity.value, window = automaticHistory.window.value
  if (savedStrategy.value !== 'dual_fusion' || !id || !window) return null
  if (previous?.symbol === id.symbol && previous.frequency === id.frequency && previous.newowTradingDay === window.evidence.trading_day) return previous
  return { ...id, strategy: 'oscillation', newowTradingDay: window.evidence.trading_day }
})
const dualComparison = useNewowHistoricalChart(dualComparisonIdentity)
const dualComparisonWindow = computed(() => {
  const id = dualComparisonIdentity.value, current = automaticWindow.value, peer = dualComparison.window.value
  if (!id || !current || !peer || peer.evidence.cutoff !== current.evidence.cutoff) return null
  const projection = projectMarketReferenceChart(peer.projection.matched, chartBars.value,
    id.symbol, 'oscillation', id.frequency, peer.evidence.revision)
  const chart = matchedArchiveChart({ status: 'ready', chart: peer.chart }, projection.matched, chartBars.value)
  return chart ? { projection, chart, closedTrades: peer.closedTrades } : null
})
const publicStatusChart = computed(() => {
  if (!workstationChartScope.value || explicitIdentity.value?.newowTest) return null
  if (historyMode.value) return historical.window.value?.chart ?? null
  const window = automaticWindow.value
  if (!window) return null
  if (usingCanonicalChart.value) return window.chart
  const source = savedReference.value?.source
  if (!source?.receipt || Date.parse(source.cutoff ?? '') !== Date.parse(window.evidence.cutoff)) return null
  const matches = savedStrategy.value === 'dual_fusion' ? archiveCoversRecomputeBars : archiveMatchesRecompute
  return matches(savedChart.value.matched, window.projection.matched) ? window.chart : null
})
const publicStatus = useHistoricalStatus(() => publicStatusChart.value)
// Ask the exchange calendar about the observation instant even when the latest quote is stale.
const publicNow = ref(new Date().toISOString())
watch(() => !!publicStatusChart.value && !historyMode.value && !explicitIdentity.value?.focusBarEnd && !candidatePreview.enabled,
  (active, _, cleanup) => {
    if (!active) return
    publicNow.value = new Date().toISOString()
    const timer = window.setInterval(() => { publicNow.value = new Date().toISOString() }, 60_000)
    cleanup(() => window.clearInterval(timer))
  }, { immediate: true })
const publicObservationAt = computed(() => historyMode.value || explicitIdentity.value?.focusBarEnd || candidatePreview.enabled
  ? null : publicNow.value)
const publicDual = computed(() => {
  const base = publicStatusChart.value, peer = dualComparisonWindow.value?.chart
  if (savedStrategy.value !== 'dual_fusion' || !base || !peer || !newowComparisonCompatible(base, peer)) return null
  const model = buildNewowProductChartModel(base)
  return newowDualDominance(model, [model, buildNewowProductChartModel(peer)])
})
const newowAiCutoff = computed(() => {
  if (!newowAfterMarketOnly.value) return aiAsOf.value
  return sourceEvidence.value?.cutoff ?? chartBars.value.filter(bar => bar.confirmed !== false && bar.marketSource === 'canonical').at(-1)?.time ?? null
})
const newowChartDisplay = computed(() => {
  const mode = explicitIdentity.value?.newowMode === 'dual' ? 'dual_fusion' : explicitIdentity.value?.strategy ?? 'trend'
  const empty = { lines: [], levels: [], markers: [], callouts: [], main: emptyWorkstationNewowMain(mode) }
  const primary = newowProjection.value
  if (pureNewow.value || !primary) return empty
  const layers = newowLayers.value
  const comparison = dualComparisonWindow.value
  const isDual = savedStrategy.value === 'dual_fusion'
  const dual = isDual && usingCanonicalChart.value
  const source = historyMode.value || usingCanonicalChart.value ? 'Canonical 历史复算' : '盘后归档'
  const revision = sourceEvidence.value?.revision ?? null
  const display = workstationReferenceDecorations(primary.matched, chartBars.value,
    displayChart.value?.value ?? null, layers, chartAnnotations.value, chartOverlays.value, revision, mode)
  const model = displayChartModel.value
  if (model && mode === 'main_rise' && layers.hints) {
    const verifiedBars = new Map(model.bars.map(bar => [bar.barEnd, bar]))
    display.main.hints = model.hints.flatMap(hint => {
      const bar = verifiedBars.get(hint.barEnd)
      const style = bar && newowProcessHintDisplay(hint, bar)
      return bar && style ? [{ id: hint.id, time: bar.barEnd, contract: bar.physicalContract,
        price: style.displayPrice, text: style.text, color: style.color, below: style.below }] : []
    })
  }
  if (model && mode === 'oscillation' && layers.breakouts) {
    // A clipped display window may omit rows. Keep only the contiguous verified suffix.
    const last = model.bars.at(-1)
    let index = chartBars.value.findIndex(bar => last && Date.parse(bar.time) === Date.parse(last.barEnd))
    let start = model.bars.length
    while (start > 0 && index >= 0 && Date.parse(model.bars[start - 1]!.barEnd) === Date.parse(chartBars.value[index]!.time)) {
      start--
      index--
    }
    const newest = chartBars.value.filter(bar => bar.confirmed !== false).at(-1)
    const breakout = last && newest && Date.parse(last.barEnd) === Date.parse(newest.time)
      ? newowOscillationBreakout({ ...model, bars: model.bars.slice(start) }) : null
    if (breakout) display.levels.push({ id: 'breakout-reference', label: `突破 ${breakout.displayScore}/7`, color: '#cb8a37', price: breakout.price })
  }
  const showPrimary = !dual || layers.trendTrack
  const showComparison = dual && comparison !== null && layers.oscillationTrack
  const comparisonDisplay = showComparison ? workstationReferenceDecorations(comparison.projection.matched, chartBars.value,
    comparison.chart.value, { ...layers, channel: false },
    { pure: false, extrema: false, nineTurn: false, macdStructure: false, starMarks: false }, defaultVisualOverlays, revision, 'oscillation') : empty
  if (model && dual && showPrimary && showComparison && layers.actions) {
    const peer = buildNewowProductChartModel(comparison.chart)
    const { switches } = newowDualDominance(model, [model, peer])
    display.main.switches = switches.map(({ index, from, to }) => ({ time: model.bars[index]!.barEnd, from, to }))
  }
  const detailed = !isDual || layers.detail
  const primaryClosedTrades = historyMode.value ? historical.window.value?.closedTrades
    : usingCanonicalChart.value ? automaticWindow.value?.closedTrades
    : savedPresentation.value?.closed_trades
  const trend = isDual ? automaticWindow.value : null
  const primaryTrades = !layers.actions ? empty
    : !isDual ? workstationTradeCallouts(primary.matched, primary.markers, source, detailed, '', primaryClosedTrades)
    : trend && layers.trendTrack ? workstationTradeCallouts(trend.projection.matched, trend.projection.markers,
      'Canonical 历史复算', detailed, '趋势', trend.closedTrades) : empty
  const comparisonTrades = layers.actions && comparison && layers.oscillationTrack ? workstationTradeCallouts(comparison.projection.matched,
    comparison.projection.markers, 'Canonical 历史复算', detailed, '震荡', comparison.closedTrades) : empty
  const eventIds = new Set(display.main.events.map(event => event.event_id))
  return {
    callouts: [...primaryTrades.callouts, ...comparisonTrades.callouts],
    markers: [...primaryTrades.markers, ...comparisonTrades.markers],
    lines: [...(layers.structure && showPrimary ? primary.lines : []), ...display.lines,
      ...(layers.structure && showComparison ? comparison.projection.lines : [])],
    levels: dual ? [...display.levels.filter(level => level.id !== 'stop-price'),
      ...comparisonDisplay.levels.filter(level => level.id === 'stop-price')] : display.levels,
    main: {
      ...display.main,
      volumes: mergeWorkstationNewowVolume(showPrimary ? display.main.volumes : empty.main.volumes, comparisonDisplay.main.volumes),
      breakouts: [...display.main.breakouts, ...comparisonDisplay.main.breakouts],
      breakoutBars: comparisonDisplay.main.breakoutBars.length ? comparisonDisplay.main.breakoutBars : display.main.breakoutBars,
      events: [...display.main.events, ...comparisonDisplay.main.events.filter(event => !eventIds.has(event.event_id))],
    },
  }
})
const sourceEvidence = computed(() => {
  if (historyMode.value) return historical.window.value?.evidence
  if (usingCanonicalChart.value) return automaticWindow.value?.evidence
  const source = savedReference.value?.source
  if (!isNewowView.value || !newowAfterMarketOnly.value || !source || !savedChart.value.matched.length) return undefined
  return { kind: 'formal_archive' as const, trading_day: source.through, cutoff: source.cutoff,
    revision: source.revision_id, receipt: source.receipt ?? null }
})
function chooseChartSource(recompute: boolean, day?: string) {
  const identity = explicitIdentity.value
  if (!identity || (day && day > newowRecordingWindow().through)) return
  selectIdentity({ ...identity, newowSource: recompute ? 'canonical-recompute' : 'after-market',
    newowTradingDay: recompute ? day || undefined : undefined, newowRevision: undefined, focusBarEnd: undefined })
}
const savedLatest = computed(() => savedChart.value.matched.at(-1))
const newowFrequencyOpen = computed(() => explicitIdentity.value?.view !== 'newow'
  || ((newowAfterMarketOnly.value || explicitIdentity.value.seriesKind === 'actual_dominant') && explicitIdentity.value.frequency !== '1m'
    && (newowAfterMarketOnly.value || originalNewowCombinationSupported(explicitIdentity.value) && newowCapabilities.isFrequencyOpen(explicitIdentity.value.frequency as '1w' | '1d' | '5m' | '15m' | '30m' | '60m', explicitIdentity.value.symbol))))
const shellReady = computed(() => isWorkspacePreview.value && (
  (isNewowView.value && (newowAfterMarketOnly.value || newowCapabilities.state.value !== 'loading')) || (controller.state.value.header !== null && !controller.state.value.loading)
))
const newowWorkspace = ref<InstanceType<typeof NewowProductWorkspace> | null>(null)
const productOptions = computed(() => normalizeProductOptions(controller.productCatalog.value))
const productSelectorStatus = computed(() => productOptions.value.length > 0
  ? 'ready' as const
  : controller.state.value.loading ? 'loading' as const : 'error' as const)
const quoteSourceNote = computed(() => {
  if (historyMode.value) return 'Canonical 历史复算 · 行情截止 ' + (historical.window.value?.evidence.trading_day ?? '待读取')
  const quote = detailQuote.quote.value
  return quote ? `${quote.source === 'completed_1m' ? '分钟报价' : '日线报价'} ${formatBeijingInstant(quote.asOf)}${quote.daily ? ` · 日行情 ${quote.daily.tradingDay}` : ' · 日行情待确认'}` : '详情报价不可用'
})
const header = computed(() => {
  const identity = explicitIdentity.value
  const product = controller.productCatalog.value.find(item => item.product === identity?.symbol)
  if (historyMode.value) return identity && product && chartBars.value.length ? buildMarketDetailHeaderModel({ identity,
    dominant: null, product, bars: chartBars.value, research: null, marketState: null, overlaySource: 'none',
    canonicalCoverage: null, hasMoreBefore: false, stale: false }) : null
  const base = controller.state.value.header ?? (identity && product ? buildMarketDetailHeaderModel({ identity,
    dominant: null, product, bars: [], research: null, marketState: null, overlaySource: 'none', canonicalCoverage: null,
    hasMoreBefore: false, stale: true }) : null)
  return base ? projectMarketDetailQuoteHeader(base, detailQuote.quote.value) : null
})
const identityWarning = ref(
  typeof window !== 'undefined' && window.history.state?.contractCleared === true
    ? '已切换品种，指定合约已清除并回到真实主力。'
    : null,
)
const migrationNotice = ref<string | null>(
  seriesPreferenceMigrated.value || route.query.series_kind === 'continuous'
    ? '已切换为真实主力序列'

    : null,
)
const identityKey = computed(() => {
  const identity = explicitIdentity.value
  return identity
    ? [identity.view, identity.symbol, identity.strategy ?? '', identity.newowMode ?? '', identity.newowTest ?? '', identity.newowSource ?? '', identity.newowTradingDay ?? '', identity.newowRevision ?? '', identity.seriesKind, identity.contract ?? '', identity.frequency].join(':')
    : 'invalid'
})
watch(identityKey, () => { minuteView.value = false }, { flush: 'sync' })
watch(identityKey, chartSession.restoreInspectionCursor, { flush: 'post' })
let activationGeneration = 0
let activatedIdentity: MarketDetailIdentity | null = null
async function activateRoute() {
  const generation = ++activationGeneration
  const result = routeResult.value
  const strategyOnly = result.kind === 'valid' && isNewowStrategySwitch(activatedIdentity, result.identity)
    && (newowHistoricalAsOf.value === null || activatedIdentity?.strategy === result.identity.strategy)
  activatedIdentity = result.kind === 'valid' ? result.identity : null
  if (!strategyOnly) {
    newowHistoricalAsOf.value = null
    newowDailyAsOf.value = null
    newowDailyPending.value = false
    newowDailyChart.value = null
    newowWeeklyQuoteContext.value = { asOf: null, physicalContract: null }
  }
  if (result.kind !== 'valid' || !['newow', 'free', 'htdy'].includes(result.identity.view)) return
  if (route.query.series_kind === 'continuous' || route.query.view === undefined) {
    if (route.query.series_kind === 'continuous') migrationNotice.value = '已切换为真实主力序列'
    const failure = await router.replace({ path: '/market/chart', query: serializeMarketDetailIdentity(result.identity) })
    if (failure) return
  }
  if (generation !== activationGeneration || routeResult.value.kind !== 'valid'
    || JSON.stringify(routeResult.value.identity) !== JSON.stringify(result.identity)) return
  await controller.switchIdentity(result.identity)
}

function recover() {
  const recovery = routeResult.value.kind === 'invalid' ? routeResult.value.recovery : null
  if (!recovery) return
  void router.replace({ path: '/market/chart', query: serializeMarketDetailIdentity(recovery) })
}

function switchNewowToOpenFrequency() {
  const identity = explicitIdentity.value
  const frequency = newowOpenFrequencies.value[0]
  if (identity?.view !== 'newow' || !frequency) return
  selectIdentity({ ...identity, frequency, focusBarEnd: undefined })
}

function selectIdentity(identity: MarketDetailIdentity) {
  minuteView.value = false
  migrationNotice.value = null
  if (identity.view === 'newow') {
    if (identity.newowRevision && (identity.symbol !== explicitIdentity.value?.symbol || identity.frequency !== explicitIdentity.value?.frequency
      || identity.strategy !== explicitIdentity.value?.strategy || identity.newowMode !== explicitIdentity.value?.newowMode))
      identity = { ...identity, newowRevision: undefined }
    if (identity.newowSource === 'after-market') rememberWorkstationNewowMode(identity)
    preferences.value = replaceNewowDetailPreferences(preferences.value, {
      strategy: identity.strategy,
      frequency: identity.frequency,
      newowTest: identity.newowTest, newowMode: identity.newowMode,
    })
  }
  preferences.value = { ...preferences.value, lastView: identity.view === 'trend' ? 'newow' : identity.view }
  saveMarketDetailPreferences(preferences.value)
  void router.push({ path: '/market/chart', query: serializeMarketDetailIdentity(identity) })
}

function selectContractCleared(identity: MarketDetailIdentity) {
  identityWarning.value = '已切换品种，指定合约已清除并回到真实主力。'
  void router.push({
    path: '/market/chart',
    query: serializeMarketDetailIdentity(identity),
    state: { contractCleared: true },
  })
}

function selectProduct(option: ProductOption) {
  const identity = explicitIdentity.value
  if (!identity || option.symbol === identity.symbol) return
  if (identity.seriesKind === 'contract') {
    selectContractCleared({
      view: identity.view,
      symbol: option.symbol,
      seriesKind: 'actual_dominant',
      frequency: identity.frequency,
      ...(identity.view === 'newow' ? { strategy: identity.strategy } : {}),
    })
    return
  }
  selectIdentity({ ...identity, symbol: option.symbol, focusBarEnd: undefined })
}

function addComparison(pane: PaneId) {
  const layers = workstationLayers.value
  if (layers.panes.length >= MAX_AUXILIARY_PANES || layers.panes.some(p => p.id === pane)) return
  workstationLayers.value = { ...layers, panes: [...layers.panes, { id: pane, height: 144 }] }
}

function updateFreePreferences(free: FreeDetailPreferences) {
  preferences.value = replaceFreeDetailPreferences(preferences.value, free)
  saveMarketDetailPreferences(preferences.value)
}

function updateHtdyPreferences(htdy: FlexibleDetailPreferences) {
  preferences.value = replaceHtdyDetailPreferences(preferences.value, htdy)
  saveMarketDetailPreferences(preferences.value)
}

const flexibleView = computed(() => {
  const view = explicitIdentity.value?.view
  return view === 'free' || view === 'htdy' ? view : null
})
function updateGenericSettings(settings: FreeDetailPreferences) {
  if (flexibleView.value === 'free') updateFreePreferences(settings)
  if (flexibleView.value === 'htdy') updateHtdyPreferences(settings)
}
function resetGenericSettings() {
  const view = flexibleView.value
  if (!view) return
  updateGenericSettings({ ...defaultMarketDetailPreferences()[view], frequency: preferences.value[view].frequency })
  if (chartStudyContext.value?.talibMacd) chartStudyContext.value.toggleMacd()
}
const historicalBlock = computed(() => {
  const id = explicitIdentity.value
  if (!canRecomputeNewow) return '当前运行环境未开放历史复算'
  if (route.query.ref_trade) return '当前图表固定在参考交易端点'
  if (id?.seriesKind !== 'actual_dominant') return '历史复算需要真实主力序列'
  if (id.newowMode === 'dual' || id.frequency === '1m') return '当前策略与周期没有独立历史复算结果'
  return ''
})
const lastChartBar = computed(() => chartBars.value.at(-1))
const chartSourceLabel = computed(() => {
  if (historyMode.value) return 'Canonical 历史复算'
  const kind = lastChartBar.value?.marketSource
  if (kind === 'canonical') return 'Canonical 历史行情'
  if (kind === 'completed_live') return 'Live 已完成行情'
  if (kind === 'retained') return '保留行情'
  return '行情来源待核验'
})

function resolveFocus(focusBarEnd: string) {
  if (route.query.ref_trade || explicitIdentity.value?.seriesKind === 'contract') return
  const identity = explicitIdentity.value
  if ((identity?.view !== 'free' && identity?.view !== 'newow' && identity?.view !== 'htdy') || identity.focusBarEnd !== focusBarEnd) return
  const { focusBarEnd: _focus, ...next } = identity
  void router.replace({ path: '/market/chart', query: serializeMarketDetailIdentity(next) })
}

function openHistory() {
  minuteView.value = false
  const view = explicitIdentity.value?.view
  if (view === 'newow') newowWorkspace.value?.openHistory()
}

function goBack() {
  void router.push('/market')
}

function selectDominant(symbol: string) {
  const identity = explicitIdentity.value
  if (!identity) return
  contractsOpen.value = false
  selectIdentity({ ...identity, symbol, seriesKind: 'actual_dominant', contract: undefined, focusBarEnd: undefined,
    newowSource: historyMode.value ? 'after-market' : identity.newowSource, newowTradingDay: undefined, newowRevision: undefined, homeContext: undefined })
}

function selectPhysicalContract(item: { product: string; contract: string }) {
  const identity = explicitIdentity.value
  if (!identity) return
  contractsOpen.value = false
  selectIdentity({ ...identity, symbol: item.product, contract: item.contract, seriesKind: 'contract',
    ...(historyMode.value ? { view: 'free' as const, strategy: undefined, newowMode: undefined,
      newowSource: undefined, newowTradingDay: undefined, newowRevision: undefined } : {}),
    focusBarEnd: undefined, homeContext: undefined })
}

// Dual mode is a presentation change and retains the same chart input snapshot.
watch(() => {
  const i = explicitIdentity.value
  return i ? [i.view, i.symbol, i.strategy, i.newowTest, i.seriesKind, i.contract, i.frequency].join(':') : 'invalid'
}, () => { aiAsOf.value = null }, { flush: 'sync' })
watch([identityKey, () => route.query.series_kind === 'continuous'], () => {
  aiOpen.value = false
  settingsOpen.value = false
  void activateRoute()
}, { immediate: true })
watch([isNewowView, newowAfterMarketOnly], ([enabled, afterMarket]) => { if (enabled && !afterMarket) void newowCapabilities.load() }, { immediate: true })
onBeforeUnmount(() => { activationGeneration += 1; detailQuote.dispose(); controller.dispose() })
onUnmounted(() => chartSession.dispose())
</script>

<template>
  <main class="market-detail-page workstation-market" :data-detail-ready="shellReady ? 'true' : 'false'">
    <MarketNavigation active-tab="market" mast>
      <template #search>
        <ProductSelector
          :options="productOptions"
          :selected-symbol="explicitIdentity?.symbol ?? null"
          :status="productSelectorStatus"
          :label="marketFoundation ? '搜索品种' : '搜索60品种'"
          @select="selectProduct"
        />
      </template>
      <template v-if="routeResult.kind === 'valid'" #actions>
        <button type="button" class="ws-button ws-contract-toggle" :aria-expanded="contractsOpen" aria-controls="ws-physical-contracts" @click="contractsOpen = !contractsOpen">合约列表</button>
      </template>
    </MarketNavigation>
    <template v-if="routeResult.kind === 'invalid'">
      <MarketDetailUnavailable
        title="详情页地址无效"
        message="当前地址与统一详情页身份合同不一致，已拒绝静默修正。"
        :can-recover="routeResult.recovery !== null"
        :can-return-market="true"
        @recover="recover"
        @return-market="goBack"
      />
    </template>

    <template v-else-if="routeResult.kind === 'valid'">
      <NewowDetailDialog v-if="contractsOpen" :open="contractsOpen" :identity-key="identityKey" wide title="合约列表" @close="contractsOpen = false">
      <ContractStrip id="ws-physical-contracts" :active-contract="routeResult.identity.contract ?? header?.displayContract" :active-product="routeResult.identity.symbol"
        :series-kind="routeResult.identity.seriesKind" :activity="accountActivity" :verified-sources="verifiedAccountSources" @select="selectPhysicalContract" @dominant="selectDominant" />
      </NewowDetailDialog>
      <div class="ws-quote-band">
      <MarketDetailTopBar
        static-identity selectable
        :series-label="(routeResult.identity.seriesKind === 'contract' ? '指定物理合约' : '真实主力') + (header?.sector ? ' · ' + productSectorLabel(header.sector) : '')"
        :display-date="header?.tradingDay"
        hide-back
        :product-name="header?.productName ?? routeResult.identity.symbol.toUpperCase()"
        :symbol="routeResult.identity.symbol"
        :display-contract="header?.displayContract ?? routeResult.identity.contract ?? null"
        history-label="参考记录"
        :actions="{ canOpenHistory: !newowAfterMarketOnly && routeResult.identity.view === 'newow' && newowFrequencyOpen && newowCapabilities.state.value === 'ready' && newowCapabilities.isSectionOpen('reference') }"
        @back="goBack"
        @select-symbol="contractsOpen = true"
        @open-history="openHistory"
      />
      <MarketDetailQuoteHeader v-if="header" :header="header" :source-note="quoteSourceNote" :identity-key="identityKey" :unified="isWorkspacePreview" :newow="true" :hide-extended-facts="['htdy', 'free'].includes(routeResult.identity.view)" />
      <div v-else class="quote-pending"><b>—</b><span>{{ controller.state.value.loading ? '读取报价…' : '详情报价不可用' }}</span></div>
      <button type="button" class="quote-favorite" :aria-pressed="favorites.includes(routeResult.identity.symbol)" :aria-label="favorites.includes(routeResult.identity.symbol) ? '移出自选' : '加入自选'" @click="toggleFavorite(routeResult.identity.symbol)">{{ favorites.includes(routeResult.identity.symbol) ? '★' : '☆' }}</button>
      </div>
      <MarketDetailViewNav
        :identity="routeResult.identity"
        :products="controller.productCatalog.value"
        :newow-frequencies="newowOpenFrequencies"
        :after-market="newowAfterMarketOnly"
        :market-foundation="marketFoundation"
        :show-reference-prices="!pureNewow && (isNewowView || !newowAfterMarketOnly)"
        :ai-available="aiAvailable"
        :settings-open="settingsOpen"
        :single-chart="singleChartVisible"
        :minute-view="minuteView"
        :frequency-in-workspace="true"
