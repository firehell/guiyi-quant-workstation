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
import { homeSnapshotCache } from '@/api/homeSnapshotCache'
import { readMarketWatchPreference, saveMarketWatchPreference, useMarketWatchPreference, watchText } from '@/utils/marketWatchPreferences'
import { isRetiredProduct } from '@/utils/retiredProducts'

const props = defineProps<{ options: ProductOption[]; directoryStatus: 'ready' | 'loading' | 'error'; reloadSequence: number }>()
const emit = defineEmits<{ openNewow: [event: NewowMessage] }>()
const today = localDay(new Date())
const rangeStart = new Date(); rangeStart.setDate(rangeStart.getDate() - 6)
const defaults: UnifiedMessageQuery = { startDay: localDay(rangeStart), endDay: today, symbol: '', strategy: '', frequency: '', action: '', search: '' }
const storageKey = 'guiyi.market-home.messages.v3'
const messages = useUnifiedMessages(undefined, 'market-home-newow', homeSnapshotCache)
const periods = [{ value: '', label: '全部周期' }, { value: '60m', label: '60分钟' }, { value: '1d', label: '日线' }, { value: '1w', label: '周线' }]
const validActions = [['BUILD','建仓'],['CLEAR','清仓'],['REDUCE','减仓']] as const
const query = ref<UnifiedMessageQuery>(loadQuery())
const displayedQuery = ref({ ...query.value })
const currentQuery = computed(() => messageQueryIdentity(displayedQuery.value) === messageQueryIdentity(query.value))
const validRange = computed(() => query.value.startDay <= query.value.endDay && (Date.parse(query.value.endDay) - Date.parse(query.value.startDay)) / 86400000 <= 93)
const page = computed(() => currentQuery.value && validRange.value ? messages.page.value : null)
const selectedId = useMarketWatchPreference('messages:selected', '', value => watchText(value, 160))
const items = computed(() => page.value?.items ?? [])
const selected = computed(() => validRange.value ? items.value.find(row => row.id === selectedId.value) ?? items.value[0] : null)
function reset() { selectedId.value = ''; query.value = { ...defaults } }
const listStatus = computed(() => {
  if (!currentQuery.value) return { text: '正在应用查询条件…', warning: false }
  const result = page.value
  const pendingSource = messages.pendingUpdate.value?.page.sources.newow
  const count = result?.available_count
  const cached = result && result.sources.newow.status === 'ready' ? ` 已保留上次快照（${count} 条）。` : ''
  const error = messages.error.value
  if (error === 'stale') return { text: `查询快照已变化，请刷新后继续。${cached}`, warning: true }
  if (error === 'timeout') return { text: `消息来源读取超时，请刷新重试。${cached}`, warning: true }
  if (error === 'filter-unverified') return { text: `服务端动作筛选未能核验，请刷新重试。${cached}`, warning: true }
  if (messages.loading.value) return { text: result ? '正在重新核验当前快照…' : '正在读取消息…', warning: false }
  if (error === 'failed' || pendingSource?.status === 'unavailable' || result?.sources.newow.status === 'unavailable') {
    return { text: `消息来源读取失败，请刷新重试。${cached}`, warning: true }
  }
  if (!result) return null
  if (result.coverage === 'partial') {
    const source = result.sources.newow
    const details = [source.truncated ? `仅扫描最近 ${source.limit} 条` : '',
      source.excluded_streams ? `${source.excluded_streams} 个匹配策略流尚未就绪` : ''].filter(Boolean)
    return { text: `来源覆盖不完整，当前读到 ${count} 条。${details.length ? `${details.join('，')}。` : ''}`, warning: true }
  }
  return count === 0 ? { text: '来源读取正常，当前查询范围暂无匹配消息。', warning: false } : null
})
const periodLabel = (frequency: string) => periods.find(row => row.value === frequency)?.label ?? frequency
const strategyName = (value: string) => newowMessageStrategies.find(row => row.value === value)?.label ?? value
const productName = (event: NewowMessage) => props.options.find(row => row.symbol === event.symbol)?.name ?? event.symbol.toUpperCase()
let mounted = false
let scrollGeneration = 0
const searchScheduler = createMessageQueryScheduler(() => { void load() })
async function load(force = false) {
  searchScheduler.cancel()
  if (!validRange.value) { messages.dispose(); return }
  const changed = !currentQuery.value
  if (changed) rememberScroll(displayedQuery.value)
  displayedQuery.value = { ...query.value }
  const current = ++scrollGeneration
  const pending = messages.load({ ...query.value }, force)
  const restoredCache = changed && page.value !== null
  if (restoredCache) await restoreScroll(current)
  await pending
  if ((changed && !restoredCache || force) && current === scrollGeneration) await restoreScroll(current, force)
}
function applyUpdate() { messages.applyUpdate(); homeScrollElement()?.scrollTo({ top: 0 }); rememberScroll() }
function persist() { saveMarketWatchPreference(storageKey, query.value) }
function storedScroll() {
  return readMarketWatchPreference<Record<string, number>>('messages:scroll', value =>
    value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, number> : {}, {})
}
function rememberScroll(value = displayedQuery.value) {
  const saved = storedScroll()
  const key = messageQueryIdentity(value)
  delete saved[key]
  saved[key] = homeScrollElement()?.scrollTop ?? 0
  saveMarketWatchPreference('messages:scroll', Object.fromEntries(Object.entries(saved).slice(-8)))
}
async function restoreScroll(current = scrollGeneration, reset = false) {
  if (!mounted) return
  await nextTick()
  if (!mounted || current !== scrollGeneration) return
  try {
    const top = reset ? 0 : storedScroll()[messageQueryIdentity(displayedQuery.value)] ?? 0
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
watch(() => page.value !== null, (ready, before) => { if (ready && !before) void restoreScroll() })
onBeforeUnmount(() => { mounted = false; scrollGeneration++; searchScheduler.cancel(); rememberScroll(); messages.dispose() })
function localDay(value: Date) { return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).format(value) }
function time(value: string) { return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(value)) }
function loadQuery(): UnifiedMessageQuery {
  try {
    const previous = sessionStorage.getItem(storageKey)
    const value = readMarketWatchPreference(storageKey, value => value as UnifiedMessageQuery | null,
      previous ? JSON.parse(previous) : readPreviousNewowQuery())
    if (!value || typeof value !== 'object') return { ...defaults }
    const strategy = newowMessageStrategies.some(row => row.value === value.strategy) ? value.strategy : ''
    const frequency = periods.some(row => row.value === value.frequency) ? value.frequency : ''
    const range = typeof value.startDay === 'string' && typeof value.endDay === 'string'
      && /^\d{4}-\d{2}-\d{2}$/.test(value.startDay) && /^\d{4}-\d{2}-\d{2}$/.test(value.endDay)
      && value.startDay <= value.endDay && Date.parse(value.endDay) - Date.parse(value.startDay) <= 93 * 86400000
      ? { startDay: value.startDay, endDay: value.endDay } : {}
    return { ...defaults, ...range, strategy, frequency, action: validActions.some(([key]) => key === value.action) ? value.action : '', search: typeof value.search === 'string' ? value.search.slice(0, 80) : '' }
  } catch { return { ...defaults } }
}
function readPreviousNewowQuery() {
  const previous = JSON.parse(sessionStorage.getItem('guiyi.market-home.messages.v2') ?? 'null')
  return previous?.source === 'newow' ? previous : null
}
</script>

<template>
  <div class="board-heading"><div><h1>消息与信号</h1><p>牛哇已保存参考动作 · 按交易日查询</p></div><button @click="load(true)" :disabled="messages.loading.value || !validRange">刷新</button></div>
  <div class="board-message-grid"><section class="board-panel" aria-label="历史消息">
    <div class="board-msg-filter"><label>交易日 <input type="date" v-model="query.startDay" aria-label="开始交易日"></label><span>至</span><input type="date" v-model="query.endDay" aria-label="结束交易日">
      <select v-model="query.strategy" aria-label="筛选策略"><option value="">全部策略</option><option v-for="strategy in newowMessageStrategies" :key="strategy.value" :value="strategy.value">{{ strategy.label }}</option></select>
      <select v-model="query.frequency" aria-label="筛选周期"><option v-for="period in periods" :key="period.value" :value="period.value">{{ period.label }}</option></select>
      <select v-model="query.action" aria-label="筛选动作"><option value="">全部动作</option><option v-for="[kind,label] in validActions" :key="kind" :value="kind">{{ label }}</option></select>
      <input v-model="query.search" @keydown.enter.prevent="load()" maxlength="80" type="search" aria-label="搜索消息" placeholder="品种 / 合约"><button class="board-link" @click="reset">重置</button>
    </div>
    <header class="board-panel-head"><h2>参考动作记录</h2><small v-if="page?.sources.newow.status === 'ready' && page.available_count > 0">已加载 {{ items.length }} / 可读取 {{ page.available_count }} 条</small></header>
    <p v-if="!validRange" class="board-warning" role="alert">日期范围无效，日期最多相隔 93 天。</p>
    <p v-if="directoryStatus === 'error'" class="board-warning" role="status">品种目录读取失败，保留可用名称。</p>
    <p v-if="validRange && listStatus" :class="listStatus.warning ? 'board-warning' : 'board-body'" role="status">{{ listStatus.text }}</p>
    <p v-if="page && messages.pendingUpdate.value?.page.sources.newow.status === 'ready'" class="board-notice"><button @click="applyUpdate">消息已更新，点击查看</button></p>
    <template v-if="page">
      <article v-for="row in items" :key="row.id" class="board-event" :class="{selected: row.id === selected?.id}">
        <span class="event-icon" :class="recordingPointLabel(row.event.point) === '建仓' ? 'positive' : recordingPointLabel(row.event.point) === '清仓' ? 'negative' : ''">{{ recordingPointLabel(row.event.point) === '建仓' ? 'B' : recordingPointLabel(row.event.point) === '清仓' ? 'C' : '·' }}</span>
        <button class="event-select" :aria-pressed="row.id === selected?.id" @click="selectedId = row.id"><strong>{{ productName(row.event) }} <small>{{ row.event.contract ?? row.symbol.toUpperCase() }}</small>　{{ recordingPointLabel(row.event.point) }}</strong><small>牛哇 · {{ strategyName(row.event.strategy) }} · {{ periodLabel(row.event.frequency) }} · 参考动作</small></button>
        <time :datetime="row.event.bar_end">{{ row.event.trading_day }}<br>{{ time(row.event.bar_end).split(' ').at(-1) }}</time><button v-if="!isRetiredProduct(row.symbol)" class="board-link" @click="open(row)">定位图表 ›</button><small v-else>品种已退役</small>
      </article>
      <p v-if="messages.retentionCapped.value" class="board-notice" role="status">达到本页显示上限，查询范围可能仍有其他记录。</p>
      <button v-if="page.next_cursor && !messages.retentionCapped.value" :disabled="messages.loading.value || messages.loadingMore.value || messages.error.value === 'stale'" @click="messages.loadMore()">{{ messages.loadingMore.value ? '读取中…' : '加载更多' }}</button>
    </template>
    <footer>站内只读记录 · 已就绪牛哇策略流的留存参考动作</footer></section>
    <aside class="board-side"><section class="board-panel"><header class="board-panel-head"><h2>动作详情</h2></header><template v-if="selected"><div class="board-body"><strong>{{ productName(selected.event) }} · {{ selected.event.contract ?? '合约未记录' }}</strong><p>{{ strategyName(selected.event.strategy) }} · {{ periodLabel(selected.event.frequency) }} · {{ recordingPointLabel(selected.event.point) }}</p></div>
      <dl class="board-kv"><dt>交易日</dt><dd>{{ selected.event.trading_day }}</dd><dt>Bar 截止</dt><dd>{{ time(selected.event.bar_end) }}</dd><dt>记录时间</dt><dd>{{ time(selected.event.observed_at) }}</dd><dt>参考价格</dt><dd>{{ formatMarketDecimal(selected.event.point.value.reference_price == null ? null : String(selected.event.point.value.reference_price)) }}</dd><dt>动作性质</dt><dd>{{ selected.event.point.value.retrospective ? '回看提示' : '策略参考' }}</dd></dl>
      <div v-if="!isRetiredProduct(selected.symbol)" class="board-body"><button class="board-primary board-full" @click="open(selected)">查看对应 K 线</button></div></template><p v-else class="board-empty">选择记录查看详情</p></section>
      <section class="board-panel"><header class="board-panel-head"><h2>来源状态</h2></header><dl class="board-kv"><dt>来源</dt><dd>牛哇已存参考动作</dd><dt>查询起止</dt><dd>{{ query.startDay }} 至 {{ query.endDay }}</dd><dt>快照截止</dt><dd>{{ validRange && page ? time(page.snapshot.cutoff) : '—' }}</dd></dl></section>
    </aside>
  </div>
</template>
