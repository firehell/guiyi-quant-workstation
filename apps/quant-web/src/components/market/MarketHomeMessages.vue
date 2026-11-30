<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ProductOption } from '@/utils/productSearch'
import { newowMessageStrategies, type NewowMessage } from '@/api/newowMessages'
import { messageQueryIdentity, type UnifiedMessage, type UnifiedMessageQuery } from '@/api/marketMessages'
import { useUnifiedMessages } from '@/composables/useUnifiedMessages'
import { formatMarketDecimal } from '@/utils/marketDisplay'
import { recordingPointLabel } from '@/utils/newowRecording'
import { createMessageQueryScheduler } from '@/utils/messageQueryScheduler'
import { homeScrollElement } from '@/utils/marketHomeWorkspace'

const props = defineProps<{ options: ProductOption[]; directoryStatus: 'ready' | 'loading' | 'error'; reloadSequence: number }>()
const emit = defineEmits<{ openNewow: [event: NewowMessage] }>()
const today = localDay(new Date())
const rangeStart = new Date(); rangeStart.setDate(rangeStart.getDate() - 6)
const defaults: UnifiedMessageQuery = { startDay: localDay(rangeStart), endDay: today, symbol: '', strategy: '', frequency: '', search: '' }
const storageKey = 'guiyi.market-home.messages.v3'
const messages = useUnifiedMessages(undefined, 'market-home-newow')
const page = messages.page
const periods = [{ value: '', label: '全部周期' }, { value: '60m', label: '60分钟' }, { value: '1d', label: '日线' }, { value: '1w', label: '周线' }]
const query = ref<UnifiedMessageQuery>(loadQuery())
const validRange = computed(() => query.value.startDay <= query.value.endDay && (Date.parse(query.value.endDay) - Date.parse(query.value.startDay)) / 86400000 <= 93)
const todayCount = computed(() => page.value?.items.filter(row => row.event.trading_day === today).length ?? 0)
const sourceIssue = computed(() => {
  const source = page.value?.sources.newow
  if (!source) return null
  if (source.status === 'unavailable') return '读取失败，覆盖不完整'
  if (source.truncated) return `仅扫描本范围最近${source.limit}条，当前范围仅显示部分记录`
  if (source.excluded_streams) return `${source.excluded_streams}个匹配策略流尚未就绪，覆盖不完整`
  return null
})
const periodLabel = (frequency: string) => periods.find(row => row.value === frequency)?.label ?? frequency
const strategyName = (value: string) => newowMessageStrategies.find(row => row.value === value)?.label ?? value
const productName = (event: NewowMessage) => props.options.find(row => row.symbol === event.symbol)?.name ?? event.symbol.toUpperCase()
let mounted = false
let displayedQuery = { ...query.value }
let scrollGeneration = 0
const searchScheduler = createMessageQueryScheduler(() => { void load() })
async function load(force = false) {
  searchScheduler.cancel()
  if (!validRange.value) { messages.dispose(); return }
  const changed = messageQueryIdentity(displayedQuery) !== messageQueryIdentity(query.value)
  if (changed) rememberScroll(displayedQuery)
  displayedQuery = { ...query.value }
  const current = ++scrollGeneration
  const pending = messages.load({ ...query.value }, force)
  const restoredCache = changed && page.value !== null
  if (restoredCache) await restoreScroll(current)
  await pending
  if ((changed && !restoredCache || force) && current === scrollGeneration) await restoreScroll(current, force)
}
function applyUpdate() { messages.applyUpdate(); homeScrollElement()?.scrollTo({ top: 0 }); rememberScroll() }
function persist() { try { sessionStorage.setItem(storageKey, JSON.stringify(query.value)) } catch {} }
function scrollKey(value = displayedQuery) { return `guiyi.market-home.messages.scroll:${messageQueryIdentity(value)}` }
function rememberScroll(value = displayedQuery) { try { sessionStorage.setItem(scrollKey(value), String(homeScrollElement()?.scrollTop ?? 0)) } catch {} }
async function restoreScroll(current = scrollGeneration, reset = false) {
  if (!mounted) return
  await nextTick()
  if (!mounted || current !== scrollGeneration) return
  try {
    const top = reset ? 0 : Number(sessionStorage.getItem(scrollKey()) ?? 0)
    requestAnimationFrame(() => { if (mounted && current === scrollGeneration) homeScrollElement()?.scrollTo({ top: Number.isFinite(top) ? top : 0 }) })
  } catch {}
}
function open(row: UnifiedMessage) { rememberScroll(); persist(); emit('openNewow', row.event) }
watch(() => ({ ...query.value }), (next, previous) => {
  persist()
  if (!mounted) return
  const filtersChanged = messageQueryIdentity({ ...next, search: '' }) !== messageQueryIdentity({ ...previous, search: '' })
  searchScheduler.schedule(filtersChanged)
}, { flush: 'sync' })
watch(() => props.reloadSequence, () => { if (mounted) load(true) })
onMounted(async () => { mounted = true; if (!validRange.value) return; const pending = messages.load({ ...query.value }); const cached = page.value !== null; if (cached) await restoreScroll(); await pending; if (!cached) await restoreScroll() })
onBeforeUnmount(() => { mounted = false; scrollGeneration++; searchScheduler.cancel(); rememberScroll(); messages.dispose() })
function localDay(value: Date) { return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(value) }
function time(value: string) { return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(value)) }
function loadQuery(): UnifiedMessageQuery {
  try {
    const saved = sessionStorage.getItem(storageKey)
    const value = saved ? JSON.parse(saved) : readPreviousNewowQuery()
    if (!value || typeof value !== 'object') return { ...defaults }
    const strategy = newowMessageStrategies.some(row => row.value === value.strategy) ? value.strategy : ''
    const frequency = periods.some(row => row.value === value.frequency) ? value.frequency : ''
    return { ...defaults, strategy, frequency, search: typeof value.search === 'string' ? value.search.slice(0, 80) : '' }
  } catch { return { ...defaults } }
}
function readPreviousNewowQuery() {
  const previous = JSON.parse(sessionStorage.getItem('guiyi.market-home.messages.v2') ?? 'null')
  return previous?.source === 'newow' ? previous : null
}
</script>

<template>
  <section class="market-home-messages" aria-label="历史消息">
    <header class="market-message-header"><h1>消息</h1></header>
    <div class="market-message-kinds" aria-label="参考策略">
      <button type="button" :aria-pressed="query.strategy === ''" @click="query.strategy = ''">全部策略</button>
      <button v-for="strategy in newowMessageStrategies" :key="strategy.value" type="button" :aria-pressed="query.strategy === strategy.value" @click="query.strategy = strategy.value">{{ strategy.label }}</button>
    </div>
    <div class="market-message-kinds" aria-label="信号周期"><button v-for="period in periods" :key="period.value" type="button" :aria-pressed="query.frequency === period.value" @click="query.frequency = period.value">{{ period.label }}</button></div>
    <div class="market-message-search"><input v-model="query.search" @keydown.enter.prevent="load()" maxlength="80" type="search" aria-label="搜索消息" placeholder="搜索查询范围内的品种名称/代码/合约…" /></div>
    <div class="market-message-stats"><span>今日已加载 {{ todayCount }} 条</span><span>当前已加载 {{ page?.items.length ?? 0 }} 条<span v-if="page"> · 本次可读取 {{ page.available_count }} 条{{ page.coverage === 'partial' ? '（覆盖不完整）' : '' }}</span></span></div>

    <p v-if="!validRange" class="market-dashboard-page__error" role="alert">日期范围无效，日期最多相隔 93 天。</p>
    <p v-if="directoryStatus === 'loading'" class="market-message-status">正在读取品种目录…</p>
    <p v-else-if="directoryStatus === 'error'" class="market-dashboard-page__error" role="alert">品种目录刷新失败；保留可用品种名称。</p>
    <p v-if="messages.loading.value" class="market-message-status">{{ page ? '正在刷新；下方保留上次快照。' : '正在读取消息…' }}</p>
    <p v-if="messages.pendingUpdate.value" class="market-message-note" role="status"><button type="button" @click="applyUpdate">消息已更新，点击查看</button></p>
    <p v-if="messages.error.value" class="market-dashboard-page__error" role="alert">{{ messages.error.value === 'stale' ? '消息来源或查询快照已变化，请重新打开消息页后继续。' : '消息读取失败；如有旧快照则已保留，请重新打开消息页重试。' }}</p>
    <template v-if="validRange && page">
      <p class="market-message-note">快照截止 {{ time(page.snapshot.cutoff) }} · 按信号时间排序 · 搜索在服务端查询范围内执行</p>
      <p v-if="sourceIssue" class="market-message-note" role="status">牛哇参考：{{ sourceIssue }}。</p>
      <div v-if="page.items.length" class="market-message-list" aria-label="牛哇参考消息列表">
        <button v-for="row in page.items" :key="row.id" type="button" @click="open(row)">
          <span class="market-message-row1"><strong>{{ productName(row.event) }}</strong><span class="market-message-code">({{ row.symbol.toUpperCase() }})</span><span class="market-message-rule">{{ strategyName(row.event.strategy) }}</span><span class="market-message-period" :data-frequency="row.event.frequency">{{ periodLabel(row.event.frequency) }}</span><time :datetime="row.bar_end">{{ time(row.bar_end) }}</time></span>
          <span class="market-message-row2"><span class="market-message-action" :class="{ 'is-sell': ['CLEAR', 'CLOSE_LONG', 'CLOSE', 'REDUCE'].includes(String(row.event.point.value.kind)) }">{{ recordingPointLabel(row.event.point) }}{{ row.event.point.kind === 'action' ? '参考' : '' }}</span><span>{{ row.event.contract ?? '合约未记录' }}</span><span v-if="row.event.point.value.reference_price">参考价 {{ formatMarketDecimal(String(row.event.point.value.reference_price)) }}</span></span>
          <small>策略参考信号<span v-if="row.event.point.value.retrospective"> · 回看提示</span> · 记录于 {{ time(row.event.observed_at) }}</small>
        </button>
      </div>
      <div v-else-if="!messages.loading.value && !messages.error.value && !messages.retentionCapped.value" class="market-message-empty"><p>{{ page.coverage === 'complete' ? '当前查询范围暂无匹配消息' : '当前可读取范围内暂无匹配消息，覆盖不完整' }}</p></div>
      <p v-if="messages.retentionCapped.value" class="market-message-note" role="status">已达到本页记录显示上限，当前范围无法继续加载；这不代表完整历史已读取。</p>
      <button v-if="page.next_cursor && !messages.retentionCapped.value" class="market-message-more" type="button" :disabled="messages.loading.value || messages.loadingMore.value || messages.error.value === 'stale'" @click="messages.loadMore()">{{ messages.loadingMore.value ? '读取中…' : '加载更多' }}</button>
    </template>
    <p class="market-message-note">显示已就绪牛哇策略流的留存参考记录。</p>
  </section>
</template>
