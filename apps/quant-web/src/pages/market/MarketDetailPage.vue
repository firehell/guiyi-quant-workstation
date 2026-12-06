<script setup lang="ts">
import { computed, onBeforeUnmount, onUnmounted, provide, ref, watch } from 'vue'
import { createChart } from 'lightweight-charts'
import { useRoute, useRouter } from 'vue-router'
import { getMarketBarsPage } from '@/api/market'
import ChartBarFacts from '@/components/market/detail/ChartBarFacts.vue'
import GenericChartSettings from '@/components/market/detail/GenericChartSettings.vue'
import NewowDetailDialog from '@/components/market/detail/newow/NewowDetailDialog.vue'
import MarketDetailIcon from '@/components/market/detail/MarketDetailIcon.vue'
import ContractStrip from '@/components/workstation/ContractStrip.vue'
import MarketChartDesk from '@/components/workstation/MarketChartDesk.vue'
import MarketKlineStage from '@/components/market/detail/MarketKlineStage.vue'
import MarketNavigation from '@/components/market/MarketNavigation.vue'
import ProductSelector from '@/components/market/ProductSelector.vue'
import MarketDetailQuoteHeader from '@/components/market/detail/MarketDetailQuoteHeader.vue'
import MarketChartProgress from '@/components/market/detail/MarketChartProgress.vue'
import MarketDetailTopBar from '@/components/market/detail/MarketDetailTopBar.vue'
import MarketDetailUnavailable from '@/components/market/detail/MarketDetailUnavailable.vue'
import DetailChartToolbar from '@/components/market/detail/DetailChartToolbar.vue'
import MarketDetailViewNav from '@/components/market/detail/MarketDetailViewNav.vue'
import FreeChartWorkspace from '@/components/market/detail/free/FreeChartWorkspace.vue'
import WorkstationChartSettings from '@/components/market/detail/newow/WorkstationChartSettings.vue'
import { useMarketDetailController } from '@/composables/useMarketDetailController'
import { projectMarketDetailQuoteHeader, useMarketDetailQuote } from '@/composables/useMarketDetailQuote'
import { useWorkstationAccounts } from '@/composables/useWorkstationAccounts'
import { useWorkstationChartPanes } from '@/composables/useWorkstationChartPanes'
import { useNewowBacktestFills } from '@/composables/useNewowBacktestFills'
import { matchingNewowFillRuns, newowFillStrategyLabel, type NewowFillStrategy } from '@/utils/newowBacktestFills'
import { rememberWorkstationChart } from '@/utils/workstationRoutes'
import { paneOptions, selectPrimaryPane, type PaneId } from '@/utils/workstationChartPanes'
import { MAX_AUXILIARY_PANES } from '@guiyi/quant-chart'
import { candidatePreview } from '@/utils/candidatePreview'
import { createDetailChartSession, detailChartTime, DETAIL_CHART_SESSION } from '@/utils/detailChartSession'
import { MARKET_CHART_STUDY_CONTEXT, type FreeChartStudy } from '@/utils/marketChartStudies'
import { readProductFavorites, saveProductFavorites } from '@/utils/marketProductFavorites'
import { historicalDisplayBar } from '@/utils/marketBarDisplay'
import { formatBeijingInstant, marketFrequencyLabel } from '@/utils/marketDisplay'
import { newowRecordingWindow } from '@/utils/newowRecording'
import { subingChartExecutions, locateChartExecutions } from '@/utils/workstationChartActivity'
import { buildMarketDetailHeaderModel } from '@/utils/marketDetailViewModel'
import type { MarketDetailIdentity } from '@/types/marketDetail'
import { MARKET_FREQUENCIES, type BarData, type KlineBarWindow } from '@/types/market'
import { productSectorLabel } from '@/utils/productDirectory'
import { normalizeProductOptions, type ProductOption } from '@/utils/productSearch'
import { defaultMarketDetailPreferences, loadMarketDetailPreferences, replaceFreeDetailPreferences,
  saveMarketDetailPreferences, type FreeDetailPreferences } from '@/utils/marketDetailPreferences'
import { activeMarketDetailRoute, serializeActiveMarketDetailIdentity } from '@/utils/marketDetailRoute'
import { NEWOW_PRODUCT_FREQUENCIES } from '@/types/newowProduct'
import '@/styles/marketDetailUnified.css'

const route = useRoute()
const router = useRouter()
const seriesPreferenceMigrated = ref(false)
const preferences = ref(loadMarketDetailPreferences(undefined, () => { seriesPreferenceMigrated.value = true }))
if (seriesPreferenceMigrated.value) saveMarketDetailPreferences(preferences.value)
const contractsOpen = ref(false)
const sourceOpen = ref(false)
const settingsOpen = ref(false)
const singleChartVisible = ref(true)
const favorites = ref(readProductFavorites())
watch(favorites, saveProductFavorites)
function toggleFavorite(symbol: string) {
  favorites.value = favorites.value.includes(symbol) ? favorites.value.filter(value => value !== symbol) : [...favorites.value, symbol]
}

const controller = useMarketDetailController({ routeQuery: () => ({ ...route.query }) })
const routeResult = computed(() => activeMarketDetailRoute({ ...route.query }))
const explicitIdentity = computed(() => routeResult.value.kind === 'valid' ? routeResult.value.identity : null)
const isNewowView = computed(() => explicitIdentity.value?.view === 'newow')
const historyMode = computed(() => isNewowView.value && explicitIdentity.value?.newowSource === 'canonical-recompute')
const supportedPanes = computed(() => !candidatePreview.enabled && explicitIdentity.value?.seriesKind === 'actual_dominant'
  && NEWOW_PRODUCT_FREQUENCIES.some(value => value === explicitIdentity.value?.frequency))
const canonicalBars = computed(() => controller.bars.value.filter(bar => bar.marketSource === 'canonical' && bar.confirmed !== false))
const fallbackBars = ref<BarData[]>([])
const fallbackLoading = ref(false)
const fallbackFailed = ref(false)
const chartBars = computed(() => historyMode.value
  ? indicators.snapshot.value?.bars ?? fallbackBars.value
  : isNewowView.value ? indicators.archiveSnapshot.value?.bars ?? canonicalBars.value : controller.bars.value)
const indicators = useWorkstationChartPanes(() => singleChartVisible.value && supportedPanes.value ? explicitIdentity.value : null,
  () => chartBars.value, () => controller.canonicalCoverage.value?.end ?? null)
const { layers: workstationLayers, panes: workstationPanes } = indicators
const pinnedChart = computed(() => historyMode.value || !!indicators.archiveSnapshot.value)

const historicalQuery = computed(() => {
  const id = explicitIdentity.value
  if (!id || !historyMode.value || id.newowRevision) return null
  // The indicator response contains its own Canonical K-line. Retain ordinary
  // historical viewing when the selected frequency has no pane or a read fails.
  if (supportedPanes.value && (indicators.loading.value || indicators.snapshot.value || !indicators.sourceNotice.value)) return null
  const day = id.newowTradingDay
  const before = day ? new Date(Date.parse(day + 'T00:00:00+08:00') + 86_400_000).toISOString() : undefined
  return JSON.stringify({ symbol: id.symbol, series_kind: id.seriesKind, contract: id.contract, frequency: id.frequency, before, limit: 500 })
})
watch([historicalQuery, indicators.retry], async ([query], _, cleanup) => {
  fallbackBars.value = []
  fallbackFailed.value = false
  fallbackLoading.value = !!query
  if (!query) return
  const abort = new AbortController()
  cleanup(() => abort.abort())
  try {
    const selectedDay = explicitIdentity.value?.newowTradingDay
    const result = await getMarketBarsPage(JSON.parse(query), abort.signal)
    if (abort.signal.aborted) return
    const bars = result.bars.filter(bar => !selectedDay || bar.trading_day <= selectedDay)
    if (!bars.length || (selectedDay && bars.at(-1)?.trading_day !== selectedDay)) throw new Error()
    fallbackBars.value = bars.map(bar => historicalDisplayBar(result, bar))
  } catch {
    if (!abort.signal.aborted) fallbackFailed.value = true
  } finally {
    if (!abort.signal.aborted) fallbackLoading.value = false
  }
}, { immediate: true, flush: 'sync' })
const historicalPending = computed(() => historyMode.value && (indicators.loading.value || fallbackLoading.value))
const historicalError = computed(() => historyMode.value && (fallbackFailed.value || (explicitIdentity.value?.newowRevision && !indicators.snapshot.value && !historicalPending.value))
  ? indicators.sourceNotice.value ?? '所选交易日没有已核验的 Canonical K 线。' : null)
const canonicalMutation = computed(() => {
  if (pinnedChart.value) return { kind: 'replace' as const, bars: chartBars.value }
  const mutation = controller.mutation.value
  return mutation.kind === 'prepend'
    ? { ...mutation, bars: mutation.bars.filter(bar => bar.marketSource === 'canonical' && bar.confirmed !== false) }
    : mutation
})
const chartStudyContext = computed(() => {
  const identity = explicitIdentity.value
  if (!identity) return null
  const profile = identity.view === 'newow' ? 'newow' : 'free'
  const talibMacd = profile === 'free' && preferences.value.talibMacd?.includes('free') === true
  return {
    identity: { ...identity, profile },
    talibMacd,
    freeStudies: profile === 'free' ? preferences.value.free.studies : undefined,
    toggleMacd() {
      if (profile !== 'free') return
      const current = preferences.value.talibMacd ?? []
      preferences.value = { ...preferences.value,
        talibMacd: talibMacd ? current.filter(value => value !== 'free') : [...current, 'free'] }
      saveMarketDetailPreferences(preferences.value)
    },
    active: profile === 'free' ? controller.studyActivity : ref(null),
    allowCompleted: profile === 'free' ? controller.studyCompletedAvailable : ref(false),
    revision: pinnedChart.value ? computed(() => indicators.snapshot.value?.revision ?? null) : controller.studyRevision,
    revisionPending: pinnedChart.value ? indicators.loading : controller.studyRevisionPending,
    allowTail: profile === 'free' && !identity.focusBarEnd,
  } as const
})
provide(MARKET_CHART_STUDY_CONTEXT, chartStudyContext)

const chartSession = createDetailChartSession({ createChart })
provide(DETAIL_CHART_SESSION, chartSession)
const marketAxisKey = computed(() => {
  const id = explicitIdentity.value
  const archive = indicators.archiveSnapshot.value
  return id ? [id.symbol, id.seriesKind, id.contract, id.frequency, id.newowSource, id.newowTradingDay, id.newowRevision,
    archive?.trading_day, archive?.revision].join(':') : 'invalid'
})
watch(marketAxisKey, key => chartSession.setIdentity(key), { immediate: true, flush: 'sync' })
const identityKey = computed(() => [explicitIdentity.value?.view, marketAxisKey.value].join(':'))
const fillViewport = ref<KlineBarWindow | null>(null)
const fillStrategy = ref<NewowFillStrategy>('trend')
const chartFillRuns = computed(() => {
  const id = explicitIdentity.value
  return id?.view === 'newow' && singleChartVisible.value && !candidatePreview.enabled
    ? matchingNewowFillRuns(id.symbol, id.frequency) : []
})
const chartFillRun = computed(() => chartFillRuns.value.find(run => run.strategy === fillStrategy.value) ?? null)
const chartFills = useNewowBacktestFills(
  () => chartFillRun.value, () => chartBars.value, () => fillViewport.value,
  () => pinnedChart.value ? indicators.snapshot.value?.revision ?? null : controller.studyRevision.value,
)
watch([identityKey, singleChartVisible], () => { fillViewport.value = null }, { flush: 'sync' })
watch([() => explicitIdentity.value?.symbol, () => explicitIdentity.value?.frequency],
  () => { fillStrategy.value = 'trend' }, { flush: 'sync' })
watch(identityKey, chartSession.restoreInspectionCursor, { flush: 'post' })
watch(explicitIdentity, identity => { if (identity) rememberWorkstationChart(identity) }, { immediate: true })
const { rows: accountActivity, subing, subingAccount } = useWorkstationAccounts(() => !isNewowView.value || contractsOpen.value)
const verifiedAccountSources = computed(() => ({ htdy: false, subing: subing.status.value === 'ready' && subingAccount.value.verified }))
const showExecutions = ref(typeof window !== 'undefined' && window.history.state?.showWorkstationExecutions === true)
const executions = computed(() => {
  const id = explicitIdentity.value
  if (!id || id.view !== 'free' || !showExecutions.value || subing.status.value !== 'ready') return []
  const contracts = new Set(controller.bars.value.map(bar => bar.physicalContract?.toUpperCase()))
  return subingChartExecutions(subing.value.value, id.symbol)
    .filter(record => contracts.has(record.contract.toUpperCase()) && (!id.contract || record.contract.toUpperCase() === id.contract))
})
const activeOrderRows = computed(() => {
  const contract = explicitIdentity.value?.contract ?? controller.bars.value.at(-1)?.physicalContract?.toUpperCase()
  return accountActivity.value.filter(row => row.contract === contract && row.actions.length)
})
watch([executions, explicitIdentity, showExecutions], ([records, identity, enabled]) => {
  const frequency = enabled && identity?.view === 'free' ? identity.frequency : null
  const points = frequency ? locateChartExecutions(records, controller.bars.value, frequency) : []
  chartSession.setExecutions(frequency ? points.map(point => ({
    id: point.id, at: point.time, physicalContract: point.contract.toUpperCase(),
    from: detailChartTime(point.before, frequency), to: detailChartTime(point.after, frequency),
    ratio: point.ratio, price: Number(point.price), source: point.source,
  })) : [], frequency)
}, { immediate: true })

const detailQuote = useMarketDetailQuote({ identity: explicitIdentity, enabled: computed(() => !candidatePreview.enabled && !pinnedChart.value) })
const productOptions = computed(() => normalizeProductOptions(controller.productCatalog.value))
const selectedProductName = computed(() => {
  const symbol = explicitIdentity.value?.symbol
  return productOptions.value.find(item => item.symbol === symbol)?.name ?? symbol?.toUpperCase() ?? ''
})
const productSelectorStatus = computed(() => productOptions.value.length > 0
  ? 'ready' as const : controller.state.value.loading ? 'loading' as const : 'error' as const)
const lastChartBar = computed(() => chartBars.value.at(-1))
const quoteSourceNote = computed(() => {
  if (pinnedChart.value) return 'Canonical 历史行情 · ' + (lastChartBar.value?.trading_day ?? '待读取')
  const quote = detailQuote.quote.value
  return quote ? `${quote.source === 'completed_1m' ? '分钟报价' : '日线报价'} ${formatBeijingInstant(quote.asOf)}` : '详情报价不可用'
})
const header = computed(() => {
  const identity = explicitIdentity.value
  const product = controller.productCatalog.value.find(item => item.product === identity?.symbol)
  if (!identity || !product) return null
  const fallback = buildMarketDetailHeaderModel({ identity, dominant: null, product,
    bars: chartBars.value, research: null, marketState: null, overlaySource: 'none',
    canonicalCoverage: null, hasMoreBefore: false, stale: false })
  return pinnedChart.value ? fallback : projectMarketDetailQuoteHeader(controller.state.value.header ?? fallback, detailQuote.quote.value)
})
const chartSourceLabel = computed(() => {
  const kind = lastChartBar.value?.marketSource
  if (kind === 'canonical') return 'Canonical 历史行情'
  if (kind === 'completed_live') return 'Live 已完成行情'
  if (kind === 'retained') return '保留行情'
  return '行情来源待核验'
})
const identityWarning = ref(typeof window !== 'undefined' && window.history.state?.contractCleared === true
  ? '已切换品种，指定合约已清除并回到真实主力。' : null)
const migrationNotice = ref(seriesPreferenceMigrated.value || route.query.series_kind === 'continuous'
  ? '已切换为真实主力序列' : null)
const shellReady = computed(() => isNewowView.value || (!!header.value && !controller.state.value.loading))
const sourceEvidence = computed(() => {
  const source = indicators.snapshot.value
  if (!isNewowView.value || !source || !workstationPanes.value.some(pane => pane.source && pane.auxiliary)) return undefined
  const archive = indicators.useArchive.value && indicators.paneArchiveCount.value ? indicators.archived.value : null
  return { kind: archive ? 'formal_archive' as const : 'canonical_indicators' as const,
    trading_day: source.trading_day, cutoff: source.cutoff, revision: source.revision, receipt: archive?.receipt ?? null }
})

function selectIdentity(identity: MarketDetailIdentity) {
  migrationNotice.value = null
  preferences.value = { ...preferences.value, lastView: identity.view === 'newow' ? 'newow' : 'free' }
  saveMarketDetailPreferences(preferences.value)
  void router.push({ path: '/market/chart', query: serializeActiveMarketDetailIdentity(identity) })
}
function chooseHistory(enabled: boolean, day?: string) {
  const id = explicitIdentity.value
  if (!id || (day && day > newowRecordingWindow().through)) return
  selectIdentity({ ...id, newowSource: enabled ? 'canonical-recompute' : undefined,
    newowTradingDay: enabled ? day || lastChartBar.value?.trading_day : undefined,
    newowRevision: undefined, focusBarEnd: undefined })
}
function changeFrequency(frequency: MarketDetailIdentity['frequency']) {
  const id = explicitIdentity.value
  if (id) selectIdentity({ ...id, frequency, focusBarEnd: undefined, newowRevision: undefined })
}
function recover() {
  const recovery = routeResult.value.kind === 'invalid' ? routeResult.value.recovery : null
  if (recovery) void router.replace({ path: '/market/chart', query: serializeActiveMarketDetailIdentity(recovery) })
}
function goBack() { void router.push('/market') }
function selectProduct(option: ProductOption) {
  const id = explicitIdentity.value
  if (!id || option.symbol === id.symbol) return
  if (id.seriesKind === 'contract') identityWarning.value = '已切换品种，指定合约已清除并回到真实主力。'
  selectIdentity({ ...id, symbol: option.symbol, seriesKind: 'actual_dominant', contract: undefined,
    focusBarEnd: undefined, newowRevision: undefined })
}
function selectDominant(symbol: string) {
  const id = explicitIdentity.value
  if (!id) return
  contractsOpen.value = false
  selectIdentity({ ...id, symbol, seriesKind: 'actual_dominant', contract: undefined, focusBarEnd: undefined, newowRevision: undefined })
}
function selectPhysicalContract(item: { product: string; contract: string }) {
  const id = explicitIdentity.value
  if (!id) return
  contractsOpen.value = false
  selectIdentity({ ...id, symbol: item.product, contract: item.contract, seriesKind: 'contract', focusBarEnd: undefined,
    newowRevision: undefined })
}
function resolveFocus(focusBarEnd: string) {
  const id = explicitIdentity.value
  if (!id || id.seriesKind === 'contract' || id.focusBarEnd !== focusBarEnd) return
  void router.replace({ path: '/market/chart', query: serializeActiveMarketDetailIdentity({ ...id, focusBarEnd: undefined }) })
}
function addComparison(pane: PaneId) {
  const layers = workstationLayers.value
  if (layers.panes.length >= MAX_AUXILIARY_PANES || layers.panes.some(item => item.id === pane)) return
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
function resetFreeSettings() {
  updateFreePreferences({ ...defaultMarketDetailPreferences().free, frequency: preferences.value.free.frequency })
  if (chartStudyContext.value?.talibMacd) chartStudyContext.value.toggleMacd()
}
watch(identityKey, () => {
  settingsOpen.value = false
  const id = explicitIdentity.value
  if (!id) return
  if (route.query.series_kind === 'continuous' || route.query.view === undefined) {
    void router.replace({ path: '/market/chart', query: serializeActiveMarketDetailIdentity(id) })
  }
  void controller.switchIdentity(id)
}, { immediate: true })
onBeforeUnmount(() => { detailQuote.dispose(); controller.dispose() })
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
          label="搜索品种"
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
        :actions="{ canOpenHistory: false }"
        @back="goBack"
        @select-symbol="contractsOpen = true"
      />
      <MarketDetailQuoteHeader v-if="header" :header="header" :source-note="quoteSourceNote" :identity-key="identityKey" unified newow :hide-extended-facts="!isNewowView" />
      <div v-else class="quote-pending"><b>—</b><span>{{ controller.state.value.loading ? '读取报价…' : '详情报价不可用' }}</span></div>
      <button type="button" class="quote-favorite" :aria-pressed="favorites.includes(routeResult.identity.symbol)" :aria-label="favorites.includes(routeResult.identity.symbol) ? '移出自选' : '加入自选'" @click="toggleFavorite(routeResult.identity.symbol)">{{ favorites.includes(routeResult.identity.symbol) ? '★' : '☆' }}</button>
      </div>
      <MarketDetailViewNav :identity="routeResult.identity" :settings-open="settingsOpen"
        :single-chart="singleChartVisible" @select="selectIdentity" @settings="settingsOpen = true">
        <template #display-controls>
          <label v-if="!isNewowView" class="execution-toggle"><input v-model="showExecutions" type="checkbox"> 委托/成交</label>
          <button v-if="isNewowView" class="history-tool" type="button" :aria-pressed="historyMode" @click="chooseHistory(!historyMode)">
            <MarketDetailIcon name="history" :size="16" />历史回看
          </button>
        </template>
      </MarketDetailViewNav>
      <NewowDetailDialog v-if="settingsOpen && chartStudyContext" :open="settingsOpen" :identity-key="identityKey" title="图表设置" wide @close="settingsOpen = false">
        <p class="dialog-context">{{ selectedProductName }} · {{ marketFrequencyLabel(routeResult.identity.frequency) }}</p>
        <WorkstationChartSettings v-if="isNewowView" v-model="workstationLayers" />
        <GenericChartSettings v-else profile="free" :settings="preferences.free" :macd="chartStudyContext.talibMacd" @update="updateFreePreferences" @toggle-macd="chartStudyContext.toggleMacd()" />
        <template #footer><div class="dialog-footer"><button v-if="!isNewowView" type="button" @click="resetFreeSettings">恢复默认</button><button type="button" @click="settingsOpen = false">完成</button></div></template>
      </NewowDetailDialog>
      <NewowDetailDialog v-if="sourceOpen" :open="sourceOpen" :identity-key="identityKey" title="行情来源" @close="sourceOpen = false">
        <dl class="source-facts">
          <dt>行情来源</dt><dd>{{ chartSourceLabel }}</dd>
          <dt>物理合约</dt><dd>{{ lastChartBar?.physicalContract ?? routeResult.identity.contract ?? '待核验' }}</dd>
          <dt>图表周期</dt><dd>{{ routeResult.identity.frequency }}</dd>
          <dt>图表截止</dt><dd>{{ lastChartBar ? formatBeijingInstant(lastChartBar.time) : '尚无已核验行情' }}</dd>
          <template v-if="sourceEvidence">
            <dt>指标截止</dt><dd>{{ formatBeijingInstant(sourceEvidence.cutoff) }}</dd>
            <dt>指标输入版本</dt><dd>{{ sourceEvidence.revision }}</dd>
            <template v-if="sourceEvidence.receipt"><dt>归档回执</dt><dd>{{ sourceEvidence.receipt }}</dd></template>
          </template>
        </dl>
      </NewowDetailDialog>
      <p v-if="migrationNotice" class="market-detail-page__notice" data-testid="market-detail-migration-notice" role="status">{{ migrationNotice }}</p>
      <MarketChartDesk v-model:favorites="favorites" :frequencies="MARKET_FREQUENCIES"
        :quotes="pinnedChart || candidatePreview.enabled ? undefined : detailQuote.items.value" :stale-quotes="detailQuote.stale.value"
        :identity="routeResult.identity" :session="chartSession" :products="productOptions" :status="productSelectorStatus"
        :preferences="{ chart: preferences, workstation: workstationLayers }"
        :free-studies="preferences.free.studies" :newow-evidence="sourceEvidence"
        :bars="!isNewowView && controller.studyActivity.value?.bar ? [...chartBars, controller.studyActivity.value.bar] : chartBars"
        @single="singleChartVisible = $event" @select="selectProduct" @period="changeFrequency" @toggle-free-study="toggleFreeStudy">
        <template #periods="{ quad }">
          <DetailChartToolbar :identity="routeResult.identity" :disabled="quad" :show-reference-prices="false" @select="changeFrequency" />
        </template>
        <template #below-tools="{ quad }">
          <div v-if="!quad && isNewowView" class="chart-source-bar">
            <span class="source-dot" aria-hidden="true" /><strong>{{ chartSourceLabel }}</strong>
            <span v-if="lastChartBar">{{ lastChartBar.physicalContract }} · {{ formatBeijingInstant(lastChartBar.time) }}</span>
            <button type="button" @click="sourceOpen = true">来源详情</button>
          </div>
        </template>
        <template #settings>
          <WorkstationChartSettings v-if="isNewowView" v-model="workstationLayers" />
          <GenericChartSettings v-else-if="chartStudyContext" profile="free" :settings="preferences.free" :macd="chartStudyContext.talibMacd"
            @update="updateFreePreferences" @toggle-macd="chartStudyContext.toggleMacd()" />
        </template>
        <section class="market-detail-page__workspace" data-detail-section="workspace-slot" :data-active-view="routeResult.identity.view">
          <template v-if="isNewowView">
            <div v-if="historyMode" class="workstation-quick-pane history-bar" role="group" aria-label="历史回看">
              <label>交易日 <input type="date" aria-label="历史交易日" :max="newowRecordingWindow().through"
                :value="routeResult.identity.newowTradingDay ?? lastChartBar?.trading_day ?? ''"
                @change="chooseHistory(true, ($event.target as HTMLInputElement).value)" /></label>
              <button type="button" @click="chooseHistory(false)">返回最新图表</button>
            </div>
            <ChartBarFacts :bar="lastChartBar" :period="routeResult.identity.frequency" />
            <p v-if="historicalPending || (!historyMode && controller.state.value.loading)" class="market-detail-page__loading" role="status">正在读取已完成 K 线…</p>
            <MarketDetailUnavailable v-else-if="!chartBars.length" title="当前窗口缺少可核验的行情"
              :message="historicalError || (historyMode ? '所选交易日暂无已完成 K 线。' : controller.state.value.error || '当前合约和周期没有可用的 Canonical K 线。')"
              :can-recover="true" recovery-label="重新读取当前窗口"
              @recover="historyMode ? indicators.retry.value++ : controller.switchIdentity(routeResult.identity, true)" @return-market="goBack" />
            <MarketKlineStage v-else hide-layer-diagnostics
              :workstation-panes="supportedPanes ? workstationPanes : []" :workstation-styles="workstationLayers.strokes" :log-price="workstationLayers.logPrice"
              :key="marketAxisKey" :identity-key="marketAxisKey" :bars="chartBars" :mutation="canonicalMutation"
              :loading="false" :error="null" :period="routeResult.identity.frequency" :series-kind="routeResult.identity.seriesKind"
              :visible-main-indicators="workstationLayers.overlays" range-detector-source-identity="" :range-detector-anchor-time="null"
              :volume-scoring="false" :show-derived-markers="false" :marker-selection-enabled="false"
              :research-markers="chartFills.markers.value" @visible-window-change="fillViewport = $event"
              :focus-bar-end="pinnedChart ? undefined : routeResult.identity.focusBarEnd" :has-more-before="pinnedChart ? undefined : controller.hasMoreBefore.value"
              :loading-before="!pinnedChart && controller.loadingBefore.value" :history-error="pinnedChart ? null : controller.historyError.value"
              @load-earlier="!pinnedChart && controller.loadMoreBefore()" @focus-resolved="resolveFocus">
              <template v-if="supportedPanes || chartFillRuns.length" #pane-toolbar>
                <div class="workstation-chart-controls">
                  <div v-if="supportedPanes" class="workstation-quick-pane" role="group" aria-label="切换首个副图">
                    <button v-for="option in paneOptions" :key="option.id" type="button" :aria-pressed="workstationLayers.panes[0]?.id === option.id"
                      @click="workstationLayers = selectPrimaryPane(workstationLayers, option.id)">{{ option.label }}</button>
                    <select aria-label="添加副图对照" value="" :disabled="workstationLayers.panes.length >= MAX_AUXILIARY_PANES"
                      @change="addComparison(($event.target as HTMLSelectElement).value as PaneId); ($event.target as HTMLSelectElement).value = ''">
                      <option value="" disabled>＋ 对照</option>
                      <option v-for="option in paneOptions.filter(item => !workstationLayers.panes.some(p => p.id === item.id))" :key="option.id" :value="option.id">{{ option.label }}</option>
                    </select>
                  </div>
                  <div v-if="supportedPanes && !historyMode" class="workstation-quick-pane" role="group" aria-label="指标来源">
                    <button type="button" :aria-pressed="!indicators.useArchive.value" @click="indicators.useArchive.value = false">Canonical 指标</button>
                    <button type="button" :aria-pressed="indicators.useArchive.value" @click="indicators.useArchive.value = true">盘后归档副图</button>
                  </div>
                  <p v-if="indicators.sourceNotice.value" class="workstation-chart-source" role="status">
                    {{ indicators.sourceNotice.value }} <button v-if="!indicators.loading.value" type="button" @click="indicators.retry.value++">重读指标</button>
                  </p>
                  <p v-else-if="sourceEvidence" class="workstation-chart-source" role="status" :data-testid="sourceEvidence.receipt ? 'newow-independent-indicator-archive' : 'newow-indicator-source'">
                    {{ sourceEvidence.receipt ? '盘后归档' : 'Canonical 指标' }} · 截至 {{ formatBeijingInstant(sourceEvidence.cutoff) }}
                  </p>
                  <div v-if="chartFillRuns.length" class="workstation-quick-pane" role="group" aria-label="回测成交">
                    <button v-for="run in chartFillRuns" :key="run.runId" type="button"
                      :aria-pressed="chartFillRun?.runId === run.runId" @click="fillStrategy = run.strategy">
                      {{ newowFillStrategyLabel[run.strategy] }}
                    </button>
                    <RouterLink v-if="chartFillRun" :to="{ name: 'backtests', params: { runId: chartFillRun.runId } }">回测成交截至 {{ chartFillRun.through }}</RouterLink>
                    <span v-if="chartFills.failed.value" role="status">部分回测成交暂不可用</span>
                    <button v-if="chartFills.failed.value" type="button" @click="chartFills.retry.value++">重读成交</button>
                  </div>
                </div>
              </template>
            </MarketKlineStage>
          </template>
          <p v-else-if="controller.state.value.loading" class="market-detail-page__loading" role="status">正在加载当前图表…</p>
          <MarketDetailUnavailable v-else-if="controller.state.value.error || !header || !chartBars.length"
            title="当前窗口缺少可核验的行情" :message="controller.state.value.error || '当前身份没有可用的已完成 Bar。'"
            :can-recover="true" recovery-label="重新读取当前窗口" @recover="controller.switchIdentity(routeResult.identity, true)" @return-market="goBack" />
          <FreeChartWorkspace
            v-else-if="header"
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
          <MarketChartProgress v-if="!candidatePreview.enabled && !isNewowView" :key="identityKey" :identity="routeResult.identity" :historical="false" />
        </section>
      </MarketChartDesk>
      <section v-if="showExecutions && !isNewowView" class="execution-details" aria-label="只读委托与成交">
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
.dialog-footer button { background:var(--gy-accent); color:var(--gy-text-on-accent); }
.history-bar { align-items:center; background:var(--gy-status-warning-soft); color:var(--gy-status-warning); font-size:12px; }
.history-bar button { margin-inline-start:auto; }
.history-bar input { padding:3px 5px; font:inherit; color:var(--gy-text-primary); background:var(--gy-bg-app); border:1px solid var(--gy-border); }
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

.market-detail-page > :deep(.market-navigation) {
  margin-inline: calc(-1 * clamp(16px, 4vw, 64px));
}

@media (max-width: 480px) {
  .market-detail-page { padding-inline: var(--gy-space-3); }
  .market-detail-page > :deep(.market-navigation) { margin-inline: calc(-1 * var(--gy-space-3)); }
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
