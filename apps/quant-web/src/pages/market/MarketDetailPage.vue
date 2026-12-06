<script setup lang="ts">
import { newowObservationSourceLabels } from '@/utils/observationCapture'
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
import { newowRecordingWindow, recordingStateLabel } from '@/utils/newowRecording'
import { useNewowHistoricalChart, useHistoricalStatus } from '@/composables/useNewowHistoricalChart'
import { useWorkstationChartPanes } from '@/composables/useWorkstationChartPanes'
import { useNewowBacktestFills } from '@/composables/useNewowBacktestFills'
import { matchingNewowFillRuns, newowFillStrategyLabel, type NewowFillStrategy } from '@/utils/newowBacktestFills'
import type { KlineBarWindow } from '@/types/market'
import MarketKlineStage from '@/components/market/detail/MarketKlineStage.vue'
import DetailPricePreview from '@/components/market/detail/DetailPricePreview.vue'
import { useMarketDetailQuote, projectMarketDetailQuoteHeader } from '@/composables/useMarketDetailQuote'
import { formatBeijingInstant, marketFrequencyLabel } from '@/utils/marketDisplay'
import { candidatePreview } from '@/utils/candidatePreview'
import { isGenericChartProfile, MARKET_CHART_STUDY_CONTEXT, type FreeChartStudy } from '@/utils/marketChartStudies'
import { computed, onBeforeUnmount, onUnmounted, provide, ref, shallowRef, watch } from 'vue'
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
import { backtestFrequencies } from '@/utils/newowBacktestReader'
import NewowMinuteWorkspace from '@/components/market/detail/newow/NewowMinuteWorkspace.vue'
import NewowProductWorkspace from '@/components/market/detail/newow/NewowProductWorkspace.vue'
import NewowAiAnalysisDialog from '@/components/market/detail/newow/NewowAiAnalysisDialog.vue'
import type { AiCombo } from '@/api/newowAiAnalysis'
import '@/styles/marketDetailUnified.css'
import { newowDisplayLabel, projectNewowDetail } from '@/utils/newowDetailPresentation'
import { useNewowCapabilities } from '@/composables/useNewowCapabilities'
import { useMarketDetailController } from '@/composables/useMarketDetailController'
import { buildMarketDetailHeaderModel } from '@/utils/marketDetailViewModel'
import type { MarketDetailIdentity } from '@/types/marketDetail'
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
import { isMarketDetailPeriodSwitch, isNewowStrategySwitch, originalNewowCombinationSupported, parseMarketDetailRoute, serializeMarketDetailIdentity } from '@/utils/marketDetailRoute'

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
    freeStudies: profile === 'free' ? preferences.value.free.studies : undefined,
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
const showExecutions = ref(typeof window !== 'undefined' && window.history.state?.showWorkstationExecutions === true)
const { rows: accountActivity, subing, subingAccount } = useWorkstationAccounts(() =>
  explicitIdentity.value?.view !== 'newow' || contractsOpen.value || showExecutions.value)
const verifiedAccountSources = computed(() => ({
  htdy: false,
  subing: subing.status.value === 'ready' && subingAccount.value.verified,
}))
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
let persistCurrentViewport = false
const chartSession = createDetailChartSession({
  createChart,
  rememberViewport: () => persistCurrentViewport,
})
provide(DETAIL_CHART_SESSION, chartSession)
const marketAxisKey = computed(() => {
  const identity = explicitIdentity.value
  return identity ? [identity.symbol, identity.seriesKind, identity.contract ?? '', identity.frequency,
    ...(historyMode.value ? ['canonical-recompute', identity.newowTradingDay ?? 'latest', identity.newowRevision ?? ''] : [])].join(':') : 'invalid'
})
const retainedPeriodChart = shallowRef<{ frequency: MarketDetailIdentity['frequency']; image: string; cutoff: string } | null>(null)
watch([marketAxisKey, explicitIdentity], ([key, identity], [_previousKey, previous]) => {
  if (route.name !== 'market-chart') return
  if (identity && previous && isMarketDetailPeriodSwitch(previous, identity)) {
    const captured = chartSession.capturePeriodPreview(previous.frequency)
    if (captured) retainedPeriodChart.value = { ...captured, frequency: previous.frequency }
    else if (retainedPeriodChart.value?.frequency === identity.frequency) retainedPeriodChart.value = null
  } else retainedPeriodChart.value = null
  chartSession.setIdentity(key)
  persistCurrentViewport = Boolean(identity && !identity.focusBarEnd && !candidatePreview.enabled)
}, { immediate: true, flush: 'sync' })
const loadingPeriodChart = computed(() => historyMode.value ? historical.loading.value : controller.state.value.loading)
watch(() => {
  const identity = explicitIdentity.value
  if (!retainedPeriodChart.value || !identity || loadingPeriodChart.value || !chartBars.value.length) return false
  if (historyMode.value) return historical.window.value?.chart.meta.identity.frequency === identity.frequency
  const current = controller.state.value
  return current.error === null && current.identity?.frequency === identity.frequency
}, ready => { if (ready) retainedPeriodChart.value = null })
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
const showCachedPrice = computed(() => {
  const target = explicitIdentity.value
  const active = controller.state.value.identity
  return Boolean(target && active && !target.focusBarEnd && !historyMode.value && !retainedPeriodChart.value
    && target.symbol === active.symbol && target.contract === active.contract && target.seriesKind === active.seriesKind
    && target.frequency === active.frequency && !controller.bars.value.length && controller.cachedPriceBars?.value?.length)
})
const detailPricePreview = {
  bars: computed(() => showCachedPrice.value ? controller.cachedPriceBars.value : controller.bars.value),
  cached: showCachedPrice, loading: computed(() => controller.state.value.loading),
  error: computed(() => controller.state.value.error), refresh: () => { if (explicitIdentity.value) void controller.switchIdentity(explicitIdentity.value) },
  cutoff: computed(() => (showCachedPrice.value ? controller.cachedPriceBars.value : controller.bars.value).at(-1)?.time ?? null),
}
const newowHistoricalAsOf = ref<string | null>(null)
const detailQuote = useMarketDetailQuote({ identity: explicitIdentity,
  enabled: computed(() => !candidatePreview.enabled && !historyMode.value), snapshotBefore: computed(() => newowHistoricalAsOf.value) })
const aiOpen = ref(false)
const aiAsOf = ref<string | null>(null)
const aiAvailable = computed(() => !newowAfterMarketOnly.value || canRecomputeNewow)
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
  ? [...backtestFrequencies] : newowCapabilities.openFrequenciesFor(explicitIdentity.value?.symbol ?? ''))
const archiveNotice = ref<string | null>('正在读取盘后归档')
const savedReference = ref<{ source: MarketAfterCloseReference; snapshot: string } | null>(null)
const savedPresentation = ref<(MarketAfterClosePresentation & { sourceRevision: string }) | null>(null)
const savedChartStatus = ref<'waiting' | 'loading' | 'ready' | 'unavailable'>('waiting')
const savedChartError = ref<string | null>(null)
const savedVisibleFrom = ref<string | null>(null)
const savedStrategy = computed(() => explicitIdentity.value?.newowMode === 'dual' ? 'dual_fusion' : explicitIdentity.value?.strategy ?? 'trend')
const savedChartSpan = computed(() => {
  const source = savedReference.value?.source
  if (!source || !marketFoundation || explicitIdentity.value?.view !== 'newow') return ''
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
const automaticIdentity = computed<MarketDetailIdentity | null>((previous) => {
  const id = explicitIdentity.value
  if (!canRecomputeNewow || !newowAfterMarketOnly.value || historyMode.value || !singleChartVisible.value || minuteView.value
    || !controller.canonicalCoverage.value?.end
    || id?.view !== 'newow' || id.seriesKind !== 'actual_dominant' || id.frequency === '1m'
    || id.newowTest || id.focusBarEnd) return null
  if (previous?.symbol === id.symbol && previous.strategy === id.strategy && previous.frequency === id.frequency) return previous
  return { view: 'newow', symbol: id.symbol, strategy: id.strategy, seriesKind: id.seriesKind,
    frequency: id.frequency, newowSource: 'canonical-recompute' }
})
const canonicalEnd = () => controller.canonicalCoverage.value?.end ?? null
const automaticRetry = ref(0)
const comparisonRetry = ref(0)
const automaticHistory = useNewowHistoricalChart(automaticIdentity, () => canonicalEnd() + ':' + automaticRetry.value)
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
const fillViewport = ref<KlineBarWindow | null>(null)
const fillStrategy = ref<NewowFillStrategy>('trend')
const chartFillRuns = computed(() => {
  const id = explicitIdentity.value
  return id?.view === 'newow' && newowAfterMarketOnly.value && singleChartVisible.value
    && !candidatePreview.enabled && !minuteView.value && !pureNewow.value && !id.newowTest
    && !id.newowMode && id.strategy !== 'main_rise' && !route.query.ref_trade
    ? matchingNewowFillRuns(id.symbol, id.frequency) : []
})
const chartFillRun = computed(() => chartFillRuns.value.find(run => run.strategy === fillStrategy.value) ?? null)
const chartFills = useNewowBacktestFills(
  () => chartFillRun.value, () => chartBars.value, () => fillViewport.value,
  () => historyMode.value ? historical.window.value?.evidence.revision ?? null : controller.studyRevision.value,
)
watch([marketAxisKey, singleChartVisible, minuteView], () => { fillViewport.value = null }, { flush: 'sync' })
watch([() => explicitIdentity.value?.symbol, () => explicitIdentity.value?.frequency, () => explicitIdentity.value?.strategy],
  () => { fillStrategy.value = explicitIdentity.value?.strategy === 'oscillation' ? 'oscillation' : 'trend' }, { immediate: true, flush: 'sync' })
const showPublishedRunLink = import.meta.env.MODE !== 'develop'
const newowProjection = computed(() => historyMode.value ? historical.window.value?.projection
  : usingCanonicalChart.value ? automaticWindow.value?.projection : savedChart.value)
const mainRiseState = computed(() => {
  const frame = newowProjection.value?.matched.at(-1)
  if (savedStrategy.value !== 'main_rise' || frame?.strategy !== 'main_rise' || !frame.availability?.status) return null
  return { label: recordingStateLabel({ main_state: frame.main_state, availability: frame.availability.status }),
    cutoff: formatBeijingInstant(frame.bar_end) }
})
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
const dualComparison = useNewowHistoricalChart(dualComparisonIdentity, () =>
  JSON.stringify([comparisonRetry.value, automaticHistory.window.value?.evidence.revision]))
const dualComparisonWindow = computed(() => {
  const id = dualComparisonIdentity.value, current = automaticWindow.value, peer = dualComparison.window.value
  if (!id || !current || !peer || peer.evidence.cutoff !== current.evidence.cutoff) return null
  const projection = projectMarketReferenceChart(peer.projection.matched, chartBars.value,
    id.symbol, 'oscillation', id.frequency, peer.evidence.revision)
  const chart = matchedArchiveChart({ status: 'ready', chart: peer.chart }, projection.matched, chartBars.value)
  return chart && newowComparisonCompatible(current.chart, chart) ? { projection, chart, closedTrades: peer.closedTrades } : null
})
const comparisonNotice = computed(() => {
  if (dualComparison.error.value) return dualComparison.error.value
  if (dualComparison.window.value && !dualComparisonWindow.value && dualComparisonIdentity.value)
    return '趋势与震荡输入的截止或行情窗口未能匹配'
  return null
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
// Resolve the second verified track before scheduling the optional cross-period status read.
const publicStatus = useHistoricalStatus(() => savedStrategy.value === 'dual_fusion' && !dualComparisonWindow.value
  ? null : publicStatusChart.value)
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
  const source = newowObservationSourceLabels[sourceEvidence.value?.kind
    ?? (historyMode.value || usingCanonicalChart.value ? 'canonical_recompute' : 'formal_archive')]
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
  const detailed = layers.detail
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
  return { kind: source.source_kind ?? 'formal_archive' as const, trading_day: source.through, cutoff: source.cutoff,
    revision: source.revision_id, receipt: source.receipt ?? null }
})
function chooseChartSource(recompute: boolean, day?: string) {
  const identity = explicitIdentity.value
  if (!identity || !canRecomputeNewow || (day && day > newowRecordingWindow().through)) return
  selectIdentity({ ...identity, newowSource: recompute ? 'canonical-recompute' : 'after-market',
    newowTradingDay: recompute ? day || undefined : undefined, newowRevision: undefined,
    focusBarEnd: undefined, homeContext: undefined, newowTest: undefined })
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
const selectedProductName = computed(() => {
  const symbol = explicitIdentity.value?.symbol
  return productOptions.value.find(item => item.symbol === symbol)?.name ?? symbol?.toUpperCase() ?? ''
})
const productSelectorStatus = computed(() => productOptions.value.length > 0
  ? 'ready' as const
  : controller.state.value.loading ? 'loading' as const : 'error' as const)
const quoteSourceNote = computed(() => {
  if (historyMode.value) return 'Canonical 历史复算 · 行情截止 ' + (historical.window.value?.evidence.trading_day ?? '待读取')
  const quote = detailQuote.quote.value
  return quote ? `${quote.source === 'completed_1m' ? '已完成 1 分钟行情' : '已完成日线'} · ${quote.physicalContract} · 截至 ${formatBeijingInstant(quote.asOf)}` : '详情报价不可用'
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

function toggleFreeStudy(id: FreeChartStudy) {
  const free = preferences.value.free
  const selected = free.studies ?? []
  updateFreePreferences({ ...free, studies: selected.includes(id) ? selected.filter(item => item !== id) : [...selected, id] })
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
    <MarketNavigation active-tab="market">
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
        :product-name="header?.productName ?? selectedProductName"
        :symbol="routeResult.identity.symbol"
        :display-contract="header?.displayContract ?? routeResult.identity.contract ?? null"
        history-label="参考记录"
        :actions="{ canOpenHistory: !newowAfterMarketOnly && routeResult.identity.view === 'newow' && newowFrequencyOpen && newowCapabilities.state.value === 'ready' && newowCapabilities.isSectionOpen('reference') }"
        @back="goBack"
        @select-symbol="contractsOpen = true"
        @open-history="openHistory"
      />
      <MarketDetailQuoteHeader v-if="header" :header="header" :source-note="quoteSourceNote" :quote="historyMode ? null : detailQuote.quote.value" :identity-key="identityKey" :unified="isWorkspacePreview" :newow="true" :hide-extended-facts="['htdy', 'free'].includes(routeResult.identity.view)" />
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
        :restore="{ newow: preferences.newow, htdy: preferences.htdy, free: preferences.free }"
        @select="selectIdentity"
        @contract-cleared="selectContractCleared"
        @ai-analysis="aiOpen = true"
        @settings="settingsOpen = true"
      >
        <template #display-controls>
          <div v-if="isNewowView" class="chart-navigation" role="group" aria-label="牛哇图表类型">
            <button type="button" :aria-pressed="!minuteView" @click="minuteView = false">K线</button>
            <button type="button" :aria-pressed="minuteView" @click="minuteView = true">分时</button>
          </div>
          <label v-if="!historyMode && !pureNewow" class="execution-toggle"><input v-model="showExecutions" type="checkbox"> 委托/成交</label>
          <button v-if="isNewowView" class="history-tool" type="button" :aria-pressed="historyMode" :disabled="minuteView || !!historicalBlock"
            :title="historicalBlock || '选择已归档行情的交易日'" @click="chooseChartSource(!historyMode)"><MarketDetailIcon name="history" :size="16" />历史回看</button>
        </template>
      </MarketDetailViewNav>
      <NewowAiAnalysisDialog v-if="isNewowView" :available="aiAvailable" :product-label="[selectedProductName, header?.displayContract].filter(Boolean).join(' · ')" :open="aiOpen" :product="routeResult.identity.symbol" :as-of="newowAiCutoff" :identity-key="identityKey" @close="aiOpen = false" @adopt="adoptAiRecommendation" />
      <NewowChartSettings v-if="isNewowView && newowAfterMarketOnly" workstation :open="settingsOpen"
        :context-label="[selectedProductName, header?.displayContract, marketFrequencyLabel(routeResult.identity.frequency), savedStrategy === 'dual_fusion' ? '双策略' : newowDisplayLabel(savedStrategy)].filter(Boolean).join(' · ')"
        :identity-key="identityKey" v-model:annotations="chartAnnotations" v-model:overlays="chartOverlays" v-model:layers="newowLayers"
        :dual="savedStrategy === 'dual_fusion'" :oscillation="savedStrategy === 'oscillation' || savedStrategy === 'dual_fusion'"
        :track-controls="usingCanonicalChart"
        @close="settingsOpen = false" @reset="resetNewowSettings" />
      <NewowDetailDialog v-if="settingsOpen && flexibleView && chartStudyContext" :open="settingsOpen" :identity-key="identityKey" title="图表设置" wide @close="settingsOpen = false">
        <p class="dialog-context">{{ selectedProductName }} · {{ marketFrequencyLabel(routeResult.identity.frequency) }} · {{ flexibleView === 'free' ? '自由看盘' : '火天大有' }}</p>
        <GenericChartSettings :profile="flexibleView" :settings="preferences[flexibleView]" :macd="chartStudyContext.talibMacd" @update="updateGenericSettings" @toggle-macd="chartStudyContext.toggleMacd()" />
        <template #footer><div class="dialog-footer"><button type="button" @click="resetGenericSettings">恢复默认</button><button type="button" @click="settingsOpen = false">完成</button></div></template>
      </NewowDetailDialog>
      <NewowDetailDialog v-if="sourceOpen && routeResult.identity.view !== 'free'" :open="sourceOpen" :identity-key="identityKey" title="行情来源" @close="sourceOpen = false">
        <dl class="source-facts">
          <dt>行情来源</dt><dd>{{ chartSourceLabel }}</dd>
          <dt>物理合约</dt><dd>{{ lastChartBar?.physicalContract ?? routeResult.identity.contract ?? '待核验' }}</dd>
          <dt>图表周期</dt><dd>{{ routeResult.identity.frequency }}</dd>
          <dt>图表截止</dt><dd>{{ lastChartBar ? formatBeijingInstant(lastChartBar.time) : '尚无已核验行情' }}</dd>
          <dt v-if="sourceEvidence">策略来源</dt><dd v-if="sourceEvidence">{{ newowObservationSourceLabels[sourceEvidence.kind] }}</dd>
          <dt v-if="sourceEvidence">参考截止</dt><dd v-if="sourceEvidence">{{ formatBeijingInstant(sourceEvidence.cutoff) }}</dd>
          <dt v-if="sourceEvidence">参考版本</dt><dd v-if="sourceEvidence">{{ sourceEvidence.revision }}</dd>
        </dl>
      </NewowDetailDialog>
        <ArchivedTradeLocation v-if="route.query.ref_trade" :query="route.query" :identity="routeResult.identity"
          :bars="controller.bars.value" :loading="controller.state.value.loading" @verified="archiveEndpoint = $event" />
        <p v-if="migrationNotice" class="market-detail-page__notice" data-testid="market-detail-migration-notice" role="status">{{ migrationNotice }}</p>
        <NewowMinuteWorkspace v-if="minuteView && minuteIdentity" :identity="minuteIdentity"
          :as-of="historyMode ? historical.window.value?.evidence.cutoff : candidatePreview.enabled ? candidatePreview.asOf : newowHistoricalAsOf" />
        <p v-else-if="minuteView" role="status">{{ historical.error.value ?? '正在核对复算交易日、合约与截止时间…' }}</p>
        <MarketChartDesk v-if="!route.query.ref_trade || archiveEndpoint" v-show="!minuteView" v-model:favorites="favorites" :inactive="minuteView" :frequencies="isNewowView ? newowOpenFrequencies : undefined" :quotes="historyMode || candidatePreview.enabled ? undefined : detailQuote.items.value" :stale-quotes="detailQuote.stale.value" :fixed-endpoint="!!route.query.ref_trade" :identity="routeResult.identity" :session="chartSession" :products="productOptions" :status="productSelectorStatus"
          :preferences="{ chart: preferences, workstation: workstationLayers, ...(route.query.ref_trade && archiveEndpoint ? { reference_endpoint: archiveEndpoint } : {}) }"
          :free-studies="preferences.free.studies" @toggle-free-study="toggleFreeStudy"
          :newow-evidence="sourceEvidence"
          :bars="historyMode ? chartBars : controller.studyActivity.value?.bar ? [...controller.bars.value, controller.studyActivity.value.bar] : controller.bars.value"
          @single="singleChartVisible = $event" @select="selectProduct" @period="selectIdentity({ ...routeResult.identity, frequency: $event, focusBarEnd: undefined })">
          <template #periods="{ quad }">
            <DetailChartToolbar :identity="routeResult.identity" :disabled="quad" :frequencies="isNewowView ? newowOpenFrequencies : undefined" :show-reference-prices="false"
              @select="selectIdentity({ ...routeResult.identity, frequency: $event, focusBarEnd: undefined })" />
          </template>
          <template #below-tools="{ quad }">
            <div v-if="!quad && routeResult.identity.view !== 'free'" class="chart-source-bar"><span class="source-dot" aria-hidden="true" /><strong>{{ chartSourceLabel }}</strong>
              <span v-if="lastChartBar">{{ lastChartBar.physicalContract }} · {{ formatBeijingInstant(lastChartBar.time) }}</span>
              <strong v-if="routeResult.identity.view === 'htdy'" class="repaint-label">历史重绘观察 · 仅供回看</strong>
              <span v-if="sourceEvidence && isNewowView">· {{ newowObservationSourceLabels[sourceEvidence.kind] }}</span>
              <button type="button" @click="sourceOpen = true">来源详情</button>
            </div>
          </template>
          <template #settings>
            <WorkstationChartSettings v-if="routeResult.identity.view === 'newow' && newowAfterMarketOnly" v-model="workstationLayers" :strategy="savedStrategy" />
            <GenericChartSettings v-else-if="flexibleView && chartStudyContext" :profile="flexibleView" :settings="preferences[flexibleView]" :macd="chartStudyContext.talibMacd"
              @update="updateGenericSettings" @toggle-macd="chartStudyContext.toggleMacd()" />
            <button v-if="flexibleView || newowAfterMarketOnly" type="button" class="settings-link" @click="settingsOpen = true">图表详细设置</button>
          </template>
        <section
          class="market-detail-page__workspace"
          v-if="workspaceVisible"
          data-detail-section="workspace-slot"
          :data-active-view="routeResult.identity.view"
          :aria-busy="controller.state.value.loading"
        >
          <figure v-if="retainedPeriodChart" class="market-detail-page__retained" data-testid="market-retained-period-chart">
            <figcaption role="status">
              {{ loadingPeriodChart ? '正在加载' : '暂未读到' }}{{ marketFrequencyLabel(routeResult.identity.frequency) }}图表 ·
              当前显示上一份{{ marketFrequencyLabel(retainedPeriodChart.frequency) }}图层 · 截至 {{ formatBeijingInstant(retainedPeriodChart.cutoff) }}
            </figcaption>
            <img :src="retainedPeriodChart.image" :alt="`上一份${marketFrequencyLabel(retainedPeriodChart.frequency)}图层`">
          </figure>
          <template v-if="showCachedPrice">
            <DetailPricePreview :identity="routeResult.identity" :preview="detailPricePreview" :axis-key="marketAxisKey"
              :mutation="{ kind: 'replace' }" :has-more-before="false" :loading-before="false" :history-error="null" />
            <button v-if="controller.state.value.error" type="button" @click="controller.switchIdentity(routeResult.identity, true)">重新读取当前窗口</button>
          </template>
          <p v-else-if="controller.state.value.loading && routeResult.identity.view !== 'newow'" class="market-detail-page__loading" :class="{ 'market-detail-page__loading--retained': retainedPeriodChart }" :aria-hidden="!!retainedPeriodChart" role="status">正在加载当前图表…</p>
          <MarketDetailUnavailable
            v-else-if="routeResult.identity.view !== 'newow' && (controller.state.value.error || !header || !chartBars.length)"
            title="当前窗口缺少可核验的行情"
            :can-recover="true" recovery-label="重新读取当前窗口" @recover="controller.switchIdentity(routeResult.identity, true)"
            :message="controller.state.value.error || '当前身份没有可用的已完成 Bar。'"
            :can-return-market="true"
            @return-market="goBack"
          />
          <template v-else-if="routeResult.identity.view === 'newow' && newowAfterMarketOnly">
            <div v-if="historyMode && canRecomputeNewow" class="workstation-quick-pane history-bar" role="group" aria-label="历史回看">
              <strong>历史回看</strong><label>交易日 <input type="date" aria-label="复算交易日" :max="newowRecordingWindow().through"
                :value="routeResult.identity.newowTradingDay ?? historical.window.value?.evidence.trading_day ?? ''"
                @change="chooseChartSource(true, ($event.target as HTMLInputElement).value)" /></label>
              <button type="button" @click="chooseChartSource(false)">返回最新图表</button>
            </div>
            <p v-if="historyMode && !historical.error.value" role="status" data-testid="newow-recompute-source">
              <template v-if="historical.loading.value">正在核对 Canonical 行情与牛哇复算输入…</template>
              <template v-else-if="historical.window.value">Canonical 历史复算 · {{ historical.window.value.evidence.trading_day }} ·
                {{ historical.window.value.bars.at(-1)?.physicalContract }} · {{ historical.window.value.bars.length }} 根已核验
                · 输入 {{ historical.window.value.evidence.revision.slice(0, 12) }}</template>
            </p>
            <div v-if="!pureNewow && !historyMode" class="chart-context-cards">
              <NewowPublicStatusPanels workstation :chart="publicStatusChart" :checking="automaticHistory.loading.value || publicStatus.loading.value"
                :decision="publicStatus.decision.value" :observation-at="publicObservationAt" :live-observation="!!publicObservationAt" :strategy="savedStrategy"
                :main-rise-state="mainRiseState" :dominant="publicDual?.dominant" :dominant-ready="!!publicDual" :dominant-as-of="publicStatusChart?.meta.as_of" />
              <section class="chart-price-card"><h3>参考价格</h3>
                <div>目标参考 <b>{{ chartPriceSummary.target?.display_value ?? '—' }}</b></div>
                <div>吸筹参考 <b>{{ chartPriceSummary.absorb?.display_value ?? '—' }}</b></div>
                <small v-if="sourceEvidence && (chartPriceSummary.target || chartPriceSummary.absorb)">{{ newowObservationSourceLabels[sourceEvidence.kind] }} · {{ formatBeijingInstant(sourceEvidence.cutoff) }}</small>
                <small v-else>当前快照暂无已核验参考价格</small>
              </section>
            </div>
            <div v-if="!historyMode && (automaticHistory.error.value || comparisonNotice || publicStatus.unavailable.value)" class="chart-recovery" role="status">
              <template v-if="automaticHistory.error.value">{{ automaticHistory.error.value }} <button type="button" @click="automaticRetry++">重读策略主图</button></template>
              <template v-else-if="comparisonNotice">震荡对照 · {{ comparisonNotice }} <button type="button" @click="comparisonRetry++">重读震荡对照</button></template>
              <template v-else>跨周期状态暂不可用 <button type="button" @click="publicStatus.refresh()">重读跨周期状态</button></template>
            </div>
            <ChartBarFacts :bar="lastChartBar" :period="routeResult.identity.frequency" />
            <MarketDetailUnavailable v-if="historyMode && historical.error.value"
              title="当前窗口缺少可核验的行情" :message="historical.error.value" :can-recover="true" :can-return-market="false"
              recovery-label="重新读取当前交易日" @recover="historicalRequest++" />
            <MarketDetailUnavailable v-else-if="!historyMode && !controller.state.value.loading && !chartBars.length"
              title="当前窗口缺少可核验的行情" :message="controller.state.value.error || '当前合约和周期没有可用的已完成 K 线。'"
              :can-recover="true" recovery-label="重新读取当前窗口" @recover="controller.switchIdentity(routeResult.identity, true)" @return-market="goBack" />
            <MarketKlineStage v-else-if="(!historyMode || historical.window.value) && !retainedPeriodChart" hide-layer-diagnostics
              :workstation-panes="pureNewow ? [] : workstationPanes" :workstation-styles="workstationLayers.strokes" :log-price="workstationLayers.logPrice"
              :key="marketAxisKey" :identity-key="marketAxisKey" :bars="chartBars" :mutation="historyMode ? historicalMutation : controller.mutation.value"
              :loading="historyMode ? historical.loading.value : controller.state.value.loading" :error="historyMode ? historical.error.value : controller.state.value.error"
              :period="routeResult.identity.frequency" :series-kind="routeResult.identity.seriesKind"
              :visible-main-indicators="pureNewow ? [] : workstationLayers.overlays" range-detector-source-identity="" :range-detector-anchor-time="null"
              :volume-scoring="false" :show-derived-markers="false" :marker-selection-enabled="false"
              :research-markers="[...newowChartDisplay.markers, ...chartFills.markers.value]" :reference-callouts="newowChartDisplay.callouts"
              :saved-reference-lines="newowChartDisplay.lines" :reference-levels="newowChartDisplay.levels"
              :newow-main="newowChartDisplay.main" :newow-identity="identityKey"
              @visible-from-change="!historyMode && (savedVisibleFrom = $event)"
              @visible-window-change="fillViewport = $event"
              :focus-bar-end="routeResult.identity.focusBarEnd"
              :has-more-before="!historyMode && controller.hasMoreBefore.value" :loading-before="controller.loadingBefore.value"
              :history-error="controller.historyError.value"
              @load-earlier="!historyMode && controller.loadMoreBefore()" @focus-resolved="resolveFocus"
            >
              <template #pane-toolbar>
                <div v-if="!pureNewow" class="workstation-chart-controls">
                  <div class="workstation-quick-pane" role="group" aria-label="切换首个副图">
                    <button v-for="option in paneOptions.filter(item => item.id !== 'macd')" :key="option.id"
                      type="button" :aria-pressed="workstationLayers.panes[0]?.id === option.id"
                      @click="workstationLayers = selectPrimaryPane(workstationLayers, option.id)">{{ option.label }}</button>
                    <select aria-label="添加副图对照" value="" :disabled="workstationLayers.panes.length >= MAX_AUXILIARY_PANES"
                      @change="addComparison(($event.target as HTMLSelectElement).value as PaneId); ($event.target as HTMLSelectElement).value = ''">
                      <option value="" disabled>{{ workstationLayers.panes.length >= MAX_AUXILIARY_PANES ? `已添加 ${MAX_AUXILIARY_PANES} 个副图` : '＋ 对照' }}</option>
                      <option v-for="option in paneOptions.filter(item => !workstationLayers.panes.some(p => p.id === item.id))" :key="option.id" :value="option.id">{{ option.label }}</option>
                    </select>
                  </div>
                  <p v-if="usingCanonicalChart && automaticWindow" class="workstation-chart-source" role="status"
                    data-testid="newow-auto-source">Canonical 历史复算 · 截至 {{ formatBeijingInstant(automaticWindow.evidence.cutoff) }}<template v-if="savedStrategy === 'dual_fusion' && !dualComparisonWindow"> · {{ comparisonNotice ? '震荡对照暂不可用' : '正在读取震荡对照' }}</template></p>
                  <p v-else-if="!historyMode && savedChart.matched.length" class="workstation-chart-source" role="status"
                    data-testid="newow-auto-source">{{ newowObservationSourceLabels[savedReference?.source.source_kind ?? 'formal_archive'] }} · 截至 {{ formatBeijingInstant(savedReference?.source.cutoff) }}</p>
                  <p v-else-if="automaticHistory.loading.value" class="workstation-chart-source" role="status">正在读取 Canonical 历史复算…</p>
                  <div v-if="chartFillRuns.length" class="workstation-quick-pane" role="group" aria-label="回测成交">
                    <button v-for="run in chartFillRuns" :key="run.runId" type="button"
                      :aria-pressed="chartFillRun?.runId === run.runId" @click="fillStrategy = run.strategy">
                      {{ newowFillStrategyLabel[run.strategy] }}
                    </button>
                    <RouterLink v-if="chartFillRun && showPublishedRunLink" :to="{ name: 'backtests', params: { runId: chartFillRun.runId } }">回测成交截至 {{ chartFillRun.through }}</RouterLink>
                    <span v-else-if="chartFillRun">回测成交截至 {{ chartFillRun.through }}</span>
                    <span v-if="chartFills.failed.value" role="status">部分回测成交暂不可用</span>
                    <button v-if="chartFills.failed.value" type="button" @click="chartFills.retry.value++">重读成交</button>
                  </div>
                </div>
              </template>
            </MarketKlineStage>
            <p v-if="!historyMode && routeResult.identity.newowTest" role="status">此历史策略入口不属于盘后系列。</p>
            <p v-else-if="!newowFrequencyOpen" role="status">当前周期没有牛哇盘后结果，保留行情底图。</p>
            <div v-if="newowFrequencyOpen && !historyMode && (!usingCanonicalChart || marketFoundation)" class="market-detail-page__reference-note">
              <p role="status" :data-saved-newow-chart-status="marketFoundation ? savedChartStatus : 'unavailable'">
                <template v-if="archiveChartNotice">{{ archiveChartNotice }}。</template>
                <template v-else-if="savedChart.matched.length">已绑定 {{ savedChart.matched.length }} 根权威行情与 {{ savedChart.markers.length }} 个盘后参考动作。</template>
                <template v-else>当前图表范围没有与权威行情版本匹配的盘后主图事实。</template>
                <template v-if="usingCanonicalChart"> · 主图和副图继续显示复算结果</template>
                <template v-else-if="automaticHistory.error.value"> · {{ automaticHistory.error.value }}</template>
              </p>
              <details v-if="savedLatest">
                <summary>盘后主图事实与版本</summary>
                <p>{{ formatBeijingInstant(savedLatest.bar_end) }} · {{ savedLatest.physical_contract }} · {{ savedLatest.main_state }}</p>
                <p>{{ savedLatest.formula_versions.join(' · ') }} · {{ savedLatest.availability?.status ?? '状态未保存' }}</p>
                <p v-if="savedLatest.hints.length">提示 {{ savedLatest.hints.map(item => item.kind).join('、') }}</p>
              </details>
            </div>
            <NewowMarketReferencePanel v-if="marketFoundation && !historyMode && newowFrequencyOpen && !routeResult.identity.newowTest"
              :product="routeResult.identity.symbol" :frequency="routeResult.identity.frequency"
              :strategy="savedStrategy" :require-receipt="marketFoundation" :refresh-key="canonicalEnd()"
              @notice="archiveNotice = $event" @selected="savedReference = $event" />
          </template>
          <NewowProductWorkspace
            v-else-if="routeResult.identity.view === 'newow' && newowCapabilities.capabilities.value && newowFrequencyOpen"
            ref="newowWorkspace"
            :identity="routeResult.identity"
            :capabilities="newowCapabilities.capabilities.value"
            :price-preview="detailPricePreview"
            strategy-menu-target="#newow-strategy-test-anchor"
            @focus-resolved="resolveFocus"
            @snapshot-mode="newowHistoricalAsOf = $event"
            @daily-snapshot-as-of="newowDailyAsOf = $event"
            @daily-snapshot-pending="newowDailyPending = $event"
            @daily-chart="newowDailyChart = $event"
            @weekly-quote-context="newowWeeklyQuoteContext = $event"
            @analysis-as-of="aiAsOf = $event"
            @select-identity="selectIdentity"
          >
          </NewowProductWorkspace>
          <template v-else-if="routeResult.identity.view === 'newow'">
          <DetailPricePreview :identity="routeResult.identity" :preview="detailPricePreview" :axis-key="marketAxisKey"
              :mutation="controller.mutation.value" :has-more-before="controller.hasMoreBefore.value"
              :loading-before="controller.loadingBefore.value" :history-error="controller.historyError.value"
              @load-earlier="controller.loadMoreBefore" @focus-resolved="resolveFocus" />
          <MarketDetailUnavailable
            :title="newowCapabilities.state.value === 'loading' || newowCapabilities.state.value === 'not_requested' ? '正在读取牛哇开放能力' : newowCapabilities.state.value === 'unavailable' ? '牛哇开放能力不可用' : '当前牛哇周期未开放'"
            :message="newowCapabilities.state.value === 'loading' || newowCapabilities.state.value === 'not_requested' ? '正在确认当前发布阶段及周期能力。' : newowCapabilities.state.value === 'unavailable' ? (newowCapabilities.error.value ?? '无法确认开放范围。') : newowFrequencyOpen ? '正在确认当前发布阶段。' : `${routeResult.identity.frequency} 尚未开放（${newowCapabilities.deferredFrequencyReason(routeResult.identity.frequency as '1w' | '1d' | '5m' | '15m' | '30m' | '60m') ?? 'NEWOW_FREQUENCY_NOT_OPEN'}）。`"
            :recovery-label="newowCapabilities.state.value === 'unavailable' ? '重试能力配置' : '切换到已开放日线'"
            :can-recover="newowCapabilities.state.value === 'unavailable' || (newowCapabilities.state.value === 'ready' && !newowFrequencyOpen && newowOpenFrequencies.length > 0)"
            :can-return-market="true"
            @recover="newowCapabilities.state.value === 'unavailable' ? newowCapabilities.load(true) : switchNewowToOpenFrequency()"
            @return-market="goBack"
          />
          </template>
          <FreeChartWorkspace
            v-else-if="routeResult.identity.view === 'free' && header"
            :canonical-end="controller.canonicalCoverage.value?.end ?? null"
            :identity="routeResult.identity"
            :header="header"
            :bars="controller.bars.value"
            :active-bar="routeResult.identity.focusBarEnd ? null : controller.activeBar.value"
            :quote="routeResult.identity.focusBarEnd ? null : controller.quote.value"
            :mutation="controller.mutation.value"
            :loading="controller.state.value.loading"
            :error="controller.state.value.error"
            :research="controller.research.value"
            :research-error="controller.researchError.value"
            :preferences="preferences.free"
            :has-more-before="controller.hasMoreBefore.value"
            :loading-before="controller.loadingBefore.value"
            :history-error="controller.historyError.value"
            :load-earlier="controller.loadMoreBefore"
            :identity-warning="identityWarning"
            @update-preferences="updateFreePreferences"
            @focus-resolved="resolveFocus"
          >

          </FreeChartWorkspace>
          <HtdyDetailWorkspace
            v-else-if="routeResult.identity.view === 'htdy' && header"
            :identity="routeResult.identity"
            :header="header"
            :bars="controller.bars.value"
            :mutation="controller.mutation.value"
            :loading="controller.state.value.loading"
            :error="controller.state.value.error"
            :preferences="preferences.htdy"
            :has-more-before="controller.hasMoreBefore.value"
            :loading-before="controller.loadingBefore.value"
            :history-error="controller.historyError.value"
            :load-earlier="controller.loadMoreBefore"
            :identity-warning="identityWarning"
            @update-preferences="updateHtdyPreferences"
            @focus-resolved="resolveFocus"
          >

          </HtdyDetailWorkspace>
          <MarketChartProgress v-if="routeResult.identity.view !== 'free' && !candidatePreview.enabled && !historyMode && !retainedPeriodChart" :key="identityKey"
            :identity="routeResult.identity" :historical="!!newowHistoricalAsOf" />
        </section>
        </MarketChartDesk>
        <RouterLink v-if="explicitIdentity?.view === 'newow'" :to="{ name: 'backtests', query: { view: 'archive', product: explicitIdentity.symbol, strategy: explicitIdentity.strategy, frequency: explicitIdentity.frequency } }">牛哇历史实验 P3/P4</RouterLink>
      <section v-if="showExecutions && !historyMode" class="execution-details" aria-label="只读委托与成交">
        <h2>只读委托与成交</h2>
        <p>苏冰模型成交。图点按原始时间与价格定位，坐标缺乏依据时保留记录。</p>
        <p v-if="subing.status.value === 'error'" role="status">部分账户记录读取失败。</p>
        <p>苏冰待处理动作按模型原始状态列示。</p>
        <ul>
          <li v-for="row in activeOrderRows" :key="row.source + row.contract">
            {{ row.account }} · {{ row.contract }}
            <div v-for="(action, index) in row.actions" :key="index">{{ action.label }} · {{ formatBeijingInstant(action.at) }}</div>
          </li>
          <li v-for="record in executions" :key="record.source + record.id">
            {{ record.source }} · {{ record.account }} · {{ record.contract }} · <time>{{ record.time }}</time> · {{ record.price }}
          </li>
        </ul>
      </section>
    </template>
  </main>
</template>

<style scoped>
.workstation-market .ws-quote-band { grid-template-columns: max-content minmax(0,1fr) auto; min-height: 64px; padding: 7px 12px; background: var(--gy-bg-panel); }
.quote-favorite { background:transparent; border:none; color:var(--gy-text-muted); font-size:21px; cursor:pointer; }
.quote-favorite[aria-pressed=true] { color:#e6ba74; }
.quote-pending { display:flex; align-items:center; gap:14px; color:var(--gy-text-muted); font-size:12px; }
.quote-pending b { color:var(--gy-text-primary); font-size:25px; }
.history-tool, .chart-source-bar { display:flex; align-items:center; gap:6px; }
.chart-source-bar { padding:5px 9px; min-height:24px; background:var(--gy-bg-selected); border-bottom:1px solid var(--gy-border); color:var(--gy-text-secondary); font-size:11px; }
.chart-source-bar strong { font-weight:500; }
.chart-source-bar button { margin-left:auto; padding:0; color:var(--gy-link); border:0; background:none; cursor:pointer; }
.source-dot { width:6px; height:6px; border-radius:50%; background:var(--gy-link); }
.source-facts { display:grid; grid-template-columns:auto minmax(0,1fr); gap:10px 16px; margin:0; }
.source-facts dt, .dialog-context { color:var(--gy-text-muted); font-size:12px; }
.source-facts dd { margin:0; overflow-wrap:anywhere; }
.dialog-context { margin:0 0 12px; }
.dialog-footer { display:flex; align-items:center; justify-content:space-between; width:100%; gap:12px; }
.dialog-footer button, .settings-link { cursor:pointer; padding:5px 10px; border:1px solid var(--gy-border); border-radius:4px; background:var(--gy-bg-panel); color:inherit; }
.dialog-footer button:last-child { background:var(--gy-accent); color:var(--gy-text-on-accent); }
.history-bar { align-items:center; background:var(--gy-status-warning-soft); color:var(--gy-status-warning); font-size:12px; }
.history-bar button { margin-inline-start:auto; }
.history-bar input { padding:3px 5px; font:inherit; color:var(--gy-text-primary); background:var(--gy-bg-app); border:1px solid var(--gy-border); }
.chart-source-bar .repaint-label { color: var(--gy-status-warning); }
.chart-context-cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(205px,100%),1fr)); gap:6px; padding:6px; background:var(--gy-bg-app); }
.chart-context-cards:empty { display:none; }
.chart-context-cards > :deep(section), .chart-price-card, .chart-context-cards > p { background:var(--gy-bg-panel); border:1px solid var(--gy-border); border-radius:5px; padding:6px 9px; margin:0; min-width:0; }
.chart-context-cards > p { color:var(--gy-text-muted); font-size:12px; }
.chart-price-card { display:grid; grid-template-columns:1fr 1fr; gap:4px 8px; font-size:11px; color:var(--gy-text-secondary); }
.chart-recovery { display:flex; align-items:center; gap:8px; padding:4px 9px; font-size:12px; }
.chart-price-card small { grid-column:1/-1; }
.chart-context-cards :deep(h3) { font-size:12px; margin:0 0 4px; }
.chart-context-cards :deep(.strategy-status p) { margin:4px 0; font-size:12px; }
.chart-price-card h3 { grid-column:1/-1; font-size:12px; margin:0; color:var(--gy-text-primary); }
.chart-price-card b { display:block; color:var(--gy-text-primary); font:600 17px var(--gy-font-mono); }
@media(max-width:650px) { .workstation-market .ws-quote-band { grid-template-columns:minmax(0,1fr) auto; } .ws-quote-band > :deep(.quote-header), .quote-pending { grid-row:2; grid-column:1/-1; } .quote-favorite { grid-row:1; grid-column:2; } }
.execution-toggle { padding-inline: 8px; white-space: nowrap; }
.execution-details { padding: 12px; border-top: 1px solid var(--gy-border); }
.execution-details h2 { margin: 0; font-size: 16px; }
.execution-details p, .execution-details li { margin-block: 8px; font-size: 13px; }


.market-detail-page {
  position: relative;
  min-height: 100vh;
  padding: 0 clamp(16px, 4vw, 64px) var(--gy-space-6);
  color: var(--gy-text-primary);
  background: var(--gy-detail-page-bg);
}

.market-detail-page__loading {
  min-height: 320px;
  margin: 0;
  display: grid;
  place-items: center;
  color: var(--gy-text-muted);
  background: var(--gy-bg-panel);
}
.market-detail-page__loading--retained { display: none; }
.market-detail-page__retained { margin: 0 0 var(--gy-space-2); }
.market-detail-page__retained figcaption { padding: 8px 12px; color: var(--gy-status-warning); background: var(--gy-status-warning-soft); font-size: var(--gy-font-size-sm); }
.market-detail-page__retained img { display: block; width: 100%; height: auto; }

.market-detail-page__workspace {
  min-height: 420px;
  padding: var(--gy-space-2) 0 var(--gy-space-5);
}

.market-detail-page__notice {
  margin: var(--gy-space-2) 0 0;
  padding: 8px 12px;
  border: 1px solid var(--gy-detail-warning-border);
  color: var(--gy-status-warning);
  background: var(--gy-status-warning-soft);
  font-size: var(--gy-font-size-sm);
}

.chart-navigation { display: flex; gap: 4px; }
.chart-navigation button { padding: 4px 8px; border: 1px solid var(--gy-border); border-radius: 4px; background: var(--gy-bg-panel); color: inherit; font: inherit; white-space: nowrap; }
.chart-navigation button[aria-pressed="true"] { color: var(--gy-text-on-accent); background: var(--gy-accent); }
.chart-navigation button:not(:disabled) { cursor: pointer; }

@media (max-width: 480px) {
  .market-detail-page { padding-inline: var(--gy-space-3); }
}
</style>

<style scoped>
.workstation-chart-controls { display: flex; flex-wrap: wrap; align-items: center; background: var(--gy-bg-panel); }
.workstation-chart-source { margin: 0 8px 0 auto; padding-block: 5px; color: var(--gy-text-muted); font-size: var(--gy-font-size-xs); }
.workstation-quick-pane { display: flex; flex-wrap: wrap; gap: 5px; padding: 5px 8px; }
.workstation-quick-pane select { background: var(--gy-bg-panel); color: var(--gy-text-primary); border: 1px solid var(--gy-border); border-radius: 4px; padding: 3px 7px; cursor: pointer; }
.workstation-quick-pane button { cursor: pointer; color: inherit; background: var(--gy-bg-panel); border: 1px solid var(--gy-border); border-radius: 4px; padding: 3px 9px; }
.workstation-quick-pane button[aria-pressed=true] { border-color: var(--gy-color-primary, #5782cc); }
</style>
