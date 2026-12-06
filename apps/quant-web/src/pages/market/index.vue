<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { boardRows } from '@/utils/marketHomeBoard'
import { useMarketHomeResearch } from '@/composables/useMarketHomeResearch'
import MarketHomeQuoteBoard from '@/components/market/MarketHomeQuoteBoard.vue'
import MarketHomeScanner from '@/components/market/MarketHomeScanner.vue'
import MarketHomeContracts from '@/components/market/MarketHomeContracts.vue'
import '@/styles/marketHome.css'
import MarketHomeHeader from '@/components/market/MarketHomeHeader.vue'
import { normalizeProductOptions } from '@/utils/productSearch'
import { newowAfterMarketOnly } from '@/utils/newowBacktestReader'
import { homeCardsReloadIdentity } from '@/utils/newowHomeCards'
import MarketHomeStrategyCards from '@/components/market/MarketHomeStrategyCards.vue'
import { newowMessageChartQuery, type NewowMessage } from '@/api/newowMessages'
import MarketHomeMessages from '@/components/market/MarketHomeMessages.vue'
import { getMarketProductDirectory, getMarketHomeOverview, normalizeMarketProductDirectory } from '@/api/market'
import { getRuntimeHealth } from '@/api/runtime'
import { useMarketHome } from '@/composables/useMarketHome'
import { useMarketHomeLive } from '@/composables/useMarketHomeLive'
import { useNewowCapabilities } from '@/composables/useNewowCapabilities'
import { buildMarketHomeViewModel, type MarketHomeRow } from '@/utils/marketHomeViewModel'
import { loadMarketHomePreferences, saveMarketHomePreferences } from '@/utils/marketHomePreferences'
import { marketHomeUnifiedProductChartQuery, marketHomeViewChartQuery } from '@/utils/marketHomeRoutes'
import { filterAndSortMarketHomeRows, homeScrollElement, nextMarketHomeSort, type MarketHomeSort, type MarketHomeSortDirection } from '@/utils/marketHomeWorkspace'
import { projectMarketHomeLiveRows } from '@/utils/marketHomeLiveView'
import { readMarketWatchPreference, saveMarketWatchPreference } from '@/utils/marketWatchPreferences'

import { homeSnapshotCache, homeCacheNamespace } from '@/api/homeSnapshotCache'
import { invalidateWatchPrices } from '@/api/detailPriceCache'
import { validateStoredMarketHomeOverview } from '@/utils/marketHomeTypes'
const router = useRouter()
const route = useRoute()
const initialPreferences = loadMarketHomePreferences()
const sector = ref(initialPreferences.sector)
const sort = ref<MarketHomeSort>(['change', 'target', 'daily', 'weekly', 'trend'].includes(initialPreferences.sort) ? initialPreferences.sort : 'default')
const sortDirection = ref<MarketHomeSortDirection>(initialPreferences.sortDirection)
const compactDensity = ref(initialPreferences.compactDensity)
const panel = computed(() => {
  const value = route.query.panel ?? route.query.tab
  return value === 'scan' || value === 'contracts' || value === 'messages' ? value : 'overview'
})
const activeTab = computed(() => panel.value === 'messages' ? 'messages' : 'market')
const strategyOpen = ref(false)
const research = useMarketHomeResearch()
watch(panel, () => { research.clearStatus(); navigationError.value = null })
const dailyReadRevision = ref(0)
const messageReloadSequence = ref(0)
const cardReloadSequence = ref(0)
const navigationError = ref<string | null>(null)
const newowCapabilities = useNewowCapabilities()
const marketFoundation = import.meta.env?.VITE_GUIYI_MARKET_FOUNDATION === '1'
const receiptOnlyHome = marketFoundation || newowAfterMarketOnly
const developHome = import.meta.env?.MODE === 'develop'
const homeNewowSource = receiptOnlyHome ? 'after-market' : developHome ? 'canonical-recompute' : undefined
const home = useMarketHome({
  fetchOverview: receiptOnlyHome ? undefined : getMarketHomeOverview,
  overviewNeedsRefresh: value => Boolean(value.projection_status && value.projection_status !== 'ready'),
  fetchDirectory: getMarketProductDirectory,
  fetchRuntime: getRuntimeHealth,
  overviewCacheKey: homeCacheNamespace,
  persistence: homeSnapshotCache,
  validateOverview: validateStoredMarketHomeOverview,
  validateDirectory: normalizeMarketProductDirectory,
  directoryMaxAgeMs: developHome ? 0 : 24 * 60 * 60_000,
  onVisibleTick: readVisibleResearch,
  onHidden: research.cancel,
})
const productOptions = computed(() => normalizeProductOptions(home.directory.data.value?.items ?? []))
const directoryStatus = computed(() => home.directory.unavailable.value ? 'error' : home.directory.data.value == null ? 'loading' : 'ready')
const overviewOutdated = computed(() => home.overview.stale.value || Boolean(home.overview.data.value?.projection_status && home.overview.data.value.projection_status !== 'ready'))
const model = computed(() => buildMarketHomeViewModel({ overview: home.overview.data.value ?? null, overviewStale: overviewOutdated.value, runtime: home.runtime.data.value ?? null, runtimeStale: home.runtime.stale.value ?? false }))
const live = useMarketHomeLive({ retainOnReturn: true, onAuthorityChanged: () => {
  research.invalidate(true)
  invalidateWatchPrices()
  home.authorityChanged()
  dailyReadRevision.value += 1
  if (panel.value === 'scan') scanner.value?.revalidate()
} })
const loading = computed(() => Boolean(home.overview.loading.value))
const displayRows = computed(() => projectMarketHomeLiveRows(model.value.rows, live.items.value))
const rows = computed(() => filterAndSortMarketHomeRows(displayRows.value, { query: '', sector: sector.value, filter: 'all', sort: sort.value, sortDirection: sortDirection.value }))
const strategyProducts = computed(() => displayRows.value.map(row => row.symbol))
const sectors = computed(() => home.overview.data.value?.sectors ?? [])
const needsResearch = computed(() => receiptOnlyHome || !home.overview.data.value || overviewOutdated.value || home.overview.data.value.freshness !== 'fresh')
const autoReadDaily = computed(() => panel.value === 'overview' && directoryStatus.value === 'ready' && needsResearch.value
  && (receiptOnlyHome || home.overview.data.value !== null || home.overview.unavailable.value))
watch([autoReadDaily, dailyReadRevision], ([ready]) => {
  if (ready && (typeof document === 'undefined' || document.visibilityState === 'visible')) void research.run()
}, { immediate: true })
const board = computed(() => {
  const directory = home.directory.data.value?.items ?? []
  const snapshots = new Map((receiptOnlyHome ? [] : model.value.rows).map(row => [row.symbol, row]))
  if (needsResearch.value) for (const [symbol, row] of research.reads.value) snapshots.set(symbol, row)
  return boardRows(directory, [...snapshots.values()], live.items.value, research.owners.value)
})
const scanRows = computed(() => {
  const snapshots = new Map((needsResearch.value ? [] : model.value.rows).map(row => [row.symbol, row]))
  if (needsResearch.value) for (const [symbol, row] of research.reads.value) snapshots.set(symbol, row)
  return boardRows(home.directory.data.value?.items ?? [], [...snapshots.values()], live.items.value, research.owners.value)
})
const hourlyScanRows = computed(() => boardRows(home.directory.data.value?.items ?? [], [...research.scanReads.value.values()],
  live.items.value, research.owners.value))
const boardDay = computed(() => board.value.reduce((max, row) => row.dailyAsOf && row.dailyAsOf > max ? row.dailyAsOf : max, '') || null)
function openFree(symbol: string, contract?: string, frequency: '1d' | '1w' | '60m' = '1d') {
  rememberPageState()
  void router.push({ name: 'market-chart', query: { ...marketHomeViewChartQuery('free', symbol, null), frequency,
    ...(contract ? { series_kind: 'contract', contract } : {}) } })
}
const liveStatus = computed(() => {
  const observed = live.observedAt.value ? new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(live.observedAt.value)) : null
  if (live.connection.value === 'connected') return `分钟行情已连接${observed ? ` · ${observed}` : ''}`
  if (live.connection.value === 'stale' || (live.connection.value === 'unavailable' && live.stale.value)) return `断线保留最新快照${observed ? ` · ${observed}` : ''}`
  if (live.connection.value === 'unavailable') return '分钟行情不可用'
  return '分钟行情连接中'
})
let restoreFrame: number | null = null
const scanner = ref<{ revalidate(): void } | null>(null)

function readVisibleResearch() {
  if (autoReadDaily.value) void research.run()
  if (panel.value === 'scan') scanner.value?.revalidate()
}

async function refreshAll() {
  if (activeTab.value === 'messages') {
    void home.directory.refresh()
    messageReloadSequence.value += 1
    return
  }
  research.invalidate()
  invalidateWatchPrices()
  await home.refreshAll()
  dailyReadRevision.value += 1
  if (panel.value === 'scan') scanner.value?.revalidate()
  cardReloadSequence.value += 1
  live.restart()
}

function openProduct(item: MarketHomeRow) {
  if (homeNewowSource) { openView('newow', item.symbol); return }
  const frequencies = newowCapabilities.openFrequenciesFor(item.symbol)
  const frequency = frequencies.includes('1d') ? '1d' : frequencies[0]
  if (newowCapabilities.state.value !== 'ready' || !frequency) {
    navigationError.value = newowCapabilities.error.value ?? '牛哇开放能力仍在读取，暂不能安全进入。'
    return
  }
  rememberPageState()
  navigationError.value = null
  void router.push({
    name: 'market-chart',
    query: marketHomeUnifiedProductChartQuery(item.symbol, frequency),
  })
}

function openNewowEvent(event: NewowMessage) {
  rememberPageState()
  const canRecompute = marketFoundation || developHome
  const source = canRecompute && event.strategy !== 'dual_fusion' ? 'canonical-recompute'
    : homeNewowSource ? 'after-market' : undefined
  void router.push({ name: 'market-chart', query: {
    ...newowMessageChartQuery(event), focus_bar_end: event.bar_end,
    ...(source ? { newow_source: source } : {}),
    ...(source === 'canonical-recompute' ? { trading_day: event.trading_day } : {}),
  } })
}
function openCardChart(symbol: string, strategy: 'trend' | 'oscillation', frequency: '1d' | '1w', focusBarEnd?: string, context?: import('@/utils/newowHomeContext').NewowHomeContext) {
  if (homeNewowSource) {
    rememberPageState()
    void router.push({ name: 'market-chart', query: { ...marketHomeUnifiedProductChartQuery(symbol, frequency, strategy),
      newow_source: homeNewowSource, ...(focusBarEnd ? { focus_bar_end: focusBarEnd } : {}) } })
    return
  }
  if (newowCapabilities.state.value !== 'ready' || !newowCapabilities.openFrequenciesFor(symbol).includes(frequency)) {
    navigationError.value = newowCapabilities.error.value ?? '当前品种尚未开放此周期。'
    return
  }
  rememberPageState()
  navigationError.value = null
  void router.push({ name: 'market-chart', query: {...marketHomeUnifiedProductChartQuery(symbol, frequency, strategy),...(focusBarEnd ? {focus_bar_end:focusBarEnd} : {}),...(context?{home_context:JSON.stringify(context)}:{})} })
}
function openView(view: 'newow' | 'htdy' | 'free', symbol: string) {
  const frequencies = homeNewowSource ? (['1d'] as const) : newowCapabilities.openFrequenciesFor(symbol)
  const frequency = frequencies.includes('1d') ? '1d' : frequencies[0] ?? null
  if (view === 'newow' && !homeNewowSource
    && (newowCapabilities.state.value !== 'ready' || frequency === null)) {
    navigationError.value = newowCapabilities.error.value ?? '牛哇开放能力仍在读取，暂不能安全进入。'
    return
  }
  rememberPageState()
  navigationError.value = null
  void router.push({ name: 'market-chart', query: { ...marketHomeViewChartQuery(view, symbol, frequency), ...(view === 'newow' && homeNewowSource ? { newow_source: homeNewowSource } : {}) } })
}

function rememberPageState(active = panel.value) {
  if (typeof window === 'undefined') return
  if (active === 'messages') return
  saveMarketWatchPreference(`scroll:${active}`, homeScrollElement()?.scrollTop ?? 0)
}

function restorePageScroll() {
  if (typeof window === 'undefined') return
  if (restoreFrame !== null) window.cancelAnimationFrame(restoreFrame)
  if (panel.value === 'messages') return
  const top = readMarketWatchPreference(`scroll:${panel.value}`,
    value => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : 0, 0)
  restoreFrame = window.requestAnimationFrame(() => {
    restoreFrame = window.requestAnimationFrame(() => {
      homeScrollElement()?.scrollTo({ top })
      restoreFrame = null
    })
  })
}

watch(panel, (_active, previous) => {
  rememberPageState(previous)
  void nextTick(restorePageScroll)
}, { flush: 'pre' })

function changeSort(column: MarketHomeSort) {
  const next = nextMarketHomeSort({ sort: sort.value, sortDirection: sortDirection.value }, column)
  sort.value = next.sort
  sortDirection.value = next.sortDirection
}

watch(sectors, (available) => {
  if (home.overview.data.value && sector.value && !available.some((item) => item.sector === sector.value)) sector.value = ''
})
watch([sector, sort, sortDirection, compactDensity], () => saveMarketHomePreferences({
  version: 1, sector: sector.value, sort: sort.value, sortDirection: sortDirection.value,
  compactDensity: compactDensity.value, detailFrequency: initialPreferences.detailFrequency,
  focusRailCollapsed: true,
}))

onMounted(() => {
  home.start()
  live.start()
  if (!homeNewowSource) void newowCapabilities.load()
  void research.restore().then(() => nextTick(restorePageScroll))
})

onBeforeUnmount(() => {
  rememberPageState()
  if (restoreFrame !== null && typeof window !== 'undefined') window.cancelAnimationFrame(restoreFrame)
  home.dispose()
  live.dispose()
})
</script>

<template>
  <div class="market-board-page">
    <MarketHomeHeader :options="productOptions" :directory-status="directoryStatus" :loading="loading" :active-tab="activeTab" @open-view="openView" @refresh="refreshAll" />
    <main class="market-board">
      <p v-if="navigationError" class="board-warning" role="alert">{{ navigationError }}</p>
      <p v-if="directoryStatus === 'error' && productOptions.length" class="board-warning" role="alert">目录刷新失败，已保留上次选项。</p>
      <template v-if="panel === 'overview'">
        <p v-if="directoryStatus === 'error' && !productOptions.length" class="board-warning" role="alert">品种目录读取失败。</p>
        <p v-if="!receiptOnlyHome && overviewOutdated" class="board-warning" role="status">盘后概览正在重新核验，已读取的快照保留原日期。</p>
        <MarketHomeQuoteBoard :rows="board" :sector="sector" :live-status="liveStatus" :daily-as-of="boardDay"
          :stale="needsResearch ? research.stale.value : overviewOutdated" :loading="loading || Boolean(home.directory.loading.value)" :directory-ready="directoryStatus === 'ready'"
          :needs-read="needsResearch" :running="research.running.value" :research-status="research.status.value"
          @sector="sector = $event" @open-view="openView" @refresh="refreshAll"/>
        <details v-if="!receiptOnlyHome && model.rows.length" class="market-dashboard-page board-legacy" @toggle="strategyOpen = ($event.currentTarget as HTMLDetailsElement).open">
          <summary>牛哇盘后策略摘要</summary>
          <MarketHomeStrategyCards v-if="strategyOpen" :active="strategyOpen" :rows="rows" :products="strategyProducts" :authority="homeCardsReloadIdentity(home.overview.data.value)" :refresh-sequence="cardReloadSequence" :sort="sort" :sort-direction="sortDirection" :live-stale="live.stale.value" @sort="changeSort" @open="openProduct" @chart="openCardChart" />
        </details>
      </template>
      <MarketHomeScanner v-else-if="panel === 'scan'" ref="scanner" :rows="scanRows" :hourly-rows="hourlyScanRows" :needs-read="needsResearch" :loading="loading" :stale="needsResearch && research.stale.value"
        :hourly-stale="research.scanStale.value"
        :running="research.running.value" :status="research.status.value" @run="research.run" @cancel="research.cancel"
        @chart="openFree" />
      <MarketHomeContracts v-else-if="panel === 'contracts'" :reload-sequence="cardReloadSequence" @chart="openFree" />
      <MarketHomeMessages v-else :options="productOptions" :directory-status="directoryStatus" :reload-sequence="messageReloadSequence" @open-newow="openNewowEvent" />
    </main>
  </div>
</template>
<style src="@/components/market/marketBoard.css"></style>
