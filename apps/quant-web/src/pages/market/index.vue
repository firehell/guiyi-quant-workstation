<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { invalidateWatchPrices } from '@/api/detailPriceCache'
import { useRoute, useRouter } from 'vue-router'
import { boardRows } from '@/utils/marketHomeBoard'
import { useMarketHomeResearch } from '@/composables/useMarketHomeResearch'
import MarketHomeQuoteBoard from '@/components/market/MarketHomeQuoteBoard.vue'
import MarketHomeScanner from '@/components/market/MarketHomeScanner.vue'
import MarketHomeContracts from '@/components/market/MarketHomeContracts.vue'
import '@/styles/marketHome.css'
import MarketHomeHeader from '@/components/market/MarketHomeHeader.vue'
import { normalizeProductOptions } from '@/utils/productSearch'
import { getMarketProductDirectory, normalizeMarketProductDirectory } from '@/api/market'
import { useShellHealth } from '@/composables/useShellHealth'
import { useMarketHome } from '@/composables/useMarketHome'
import { useMarketHomeLive } from '@/composables/useMarketHomeLive'
import { loadMarketHomePreferences, saveMarketHomePreferences } from '@/utils/marketHomePreferences'
import { workstationChartLink } from '@/utils/workstationRoutes'
import { homeScrollElement } from '@/utils/marketHomeWorkspace'

import { homeSnapshotCache, homeCacheNamespace } from '@/api/homeSnapshotCache'
const router = useRouter()
const route = useRoute()
const initialPreferences = loadMarketHomePreferences()
const sector = ref(initialPreferences.sector)
const compactDensity = ref(initialPreferences.compactDensity)
const panel = computed(() => {
  const value = route.query.panel ?? route.query.tab
  return value === 'scan' || value === 'contracts' ? value : 'overview'
})
const research = useMarketHomeResearch()
watch(panel, research.clearStatus)
const cardReloadSequence = ref(0)
const dailyReadRevision = ref(0)
const scanner = ref<{ revalidate(): void } | null>(null)
const health = useShellHealth()
const home = useMarketHome({
  fetchDirectory: getMarketProductDirectory,
  fetchRuntime: health.refresh,
  overviewCacheKey: homeCacheNamespace,
  persistence: homeSnapshotCache,
  validateDirectory: normalizeMarketProductDirectory,
  directoryMaxAgeMs: 24 * 60 * 60_000,
  onVisibleTick: readVisibleResearch,
  onHidden: research.cancel,
})
const productOptions = computed(() => normalizeProductOptions(home.directory.data.value?.items ?? []))
const directoryStatus = computed(() => home.directory.unavailable.value ? 'error' : home.directory.data.value == null ? 'loading' : 'ready')
const live = useMarketHomeLive({ retainOnReturn: true, onAuthorityChanged: () => {
  research.invalidate(true)
  invalidateWatchPrices()
  home.authorityChanged()
  dailyReadRevision.value++
  if (panel.value === 'scan') scanner.value?.revalidate()
} })
const autoReadDaily = computed(() => panel.value === 'overview' && directoryStatus.value === 'ready')
watch([autoReadDaily, dailyReadRevision], ([ready]) => {
  if (ready && (typeof document === 'undefined' || document.visibilityState === 'visible')) void research.run()
}, { immediate: true })
const loading = computed(() => Boolean(home.directory.loading.value))
const board = computed(() => {
  const directory = home.directory.data.value?.items ?? []
  return boardRows(directory, [...research.reads.value.values()], live.items.value, research.owners.value)
})
const scanRows = computed(() => boardRows(home.directory.data.value?.items ?? [], [...research.scanReads.value.values()],
  live.items.value, research.owners.value))
const boardDay = computed(() => board.value.reduce((max, row) => row.dailyAsOf && row.dailyAsOf > max ? row.dailyAsOf : max, '') || null)
function openFree(symbol: string, contract?: string, frequency: '1d' | '1w' | '60m' = '1d') {
  rememberPageState()
  void router.push(workstationChartLink({ view: 'free', symbol, frequency, seriesKind: contract ? 'contract' : 'actual_dominant', contract }))
}
const liveStatus = computed(() => {
  const observed = live.observedAt.value ? new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(live.observedAt.value)) : null
  if (live.connection.value === 'connected') return `分钟行情已连接${observed ? ` · ${observed}` : ''}`
  if (live.connection.value === 'stale' || (live.connection.value === 'unavailable' && live.stale.value)) return `断线保留最新快照${observed ? ` · ${observed}` : ''}`
  if (live.connection.value === 'unavailable') return '分钟行情不可用'
  return '分钟行情连接中'
})
let restoreFrame: number | null = null

function readVisibleResearch() {
  if (autoReadDaily.value) void research.run()
  if (panel.value === 'scan') scanner.value?.revalidate()
}

async function refreshAll() {
  research.invalidate()
  invalidateWatchPrices()
  await home.refreshAll()
  cardReloadSequence.value += 1
  live.restart()
  dailyReadRevision.value++
  if (panel.value === 'scan') scanner.value?.revalidate()
}

function openView(view: 'newow' | 'free', symbol: string) {
  rememberPageState()
  void router.push(workstationChartLink({ view, symbol, frequency: '1d', seriesKind: 'actual_dominant' }))
}

function rememberPageState() {
  if (typeof window === 'undefined') return
  try {
    sessionStorage.setItem('guiyi.market-home.scroll.v1', String(homeScrollElement()?.scrollTop ?? 0))
  } catch {}
}

function restorePageScroll() {
  if (typeof window === 'undefined') return
  let top = 0
  try { top = Number(sessionStorage.getItem('guiyi.market-home.scroll.v1') ?? 0) || 0 } catch {}
  restoreFrame = window.requestAnimationFrame(() => {
    restoreFrame = window.requestAnimationFrame(() => {
      homeScrollElement()?.scrollTo({ top })
      restoreFrame = null
    })
  })
}

watch([sector, compactDensity], () => saveMarketHomePreferences({
  ...initialPreferences, sector: sector.value, compactDensity: compactDensity.value,
}))

// A saved sector can disappear when the operational universe changes.
watch([directoryStatus, home.directory.data], ([status, directory]) => {
  if (status === 'ready' && directory?.items.length && sector.value &&
    !directory.items.some(item => item.sector === sector.value)) sector.value = ''
}, { immediate: true })

onMounted(() => {
  void research.restore()
  home.start()
  live.start()
  void nextTick(restorePageScroll)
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
    <MarketHomeHeader :options="productOptions" :directory-status="directoryStatus" :loading="loading" @open-view="openView" @refresh="refreshAll" />
    <main class="market-board">
      <template v-if="panel === 'overview'">
        <p v-if="home.directory.unavailable.value" class="board-warning" role="alert">品种目录读取失败{{ productOptions.length ? '，保留上次选项。' : '。' }}</p>
        <MarketHomeQuoteBoard :reload-sequence="cardReloadSequence" :rows="board" :sector="sector" :live-status="liveStatus" :daily-as-of="boardDay"
          :stale="research.stale.value" :loading="loading || Boolean(home.directory.loading.value)" :directory-ready="directoryStatus === 'ready'"
          needs-read :running="research.running.value" :research-status="research.status.value"
          @sector="sector = $event" @open-view="openView" @refresh="refreshAll"/>
      </template>
      <MarketHomeScanner v-else-if="panel === 'scan'" ref="scanner" :rows="board" :hourly-rows="scanRows" needs-read :loading="loading"
        :stale="research.stale.value" :hourly-stale="research.scanStale.value"
        :running="research.running.value" :status="research.status.value" @run="research.run" @cancel="research.cancel"
        @chart="openFree" />
      <MarketHomeContracts v-else-if="panel === 'contracts'" :reload-sequence="cardReloadSequence" @chart="openFree" />
    </main>
  </div>
</template>
<style src="@/components/market/marketBoard.css"></style>
