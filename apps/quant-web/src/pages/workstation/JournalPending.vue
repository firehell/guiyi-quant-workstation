<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { readPendingFills, readUnreviewed, type PendingFills, type PendingSource, type UnreviewedCases } from '@/api/tradeJournal'
import {
  fillActions, isJournalDay, isJournalFill, isJournalIdentity, journalAccounts, journalFillLink,
  mergePendingFills, paperSources,
} from '@/utils/journalRoutes'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const emit = defineEmits<{ version: [value: string] }>()
const route = useRoute()
const router = useRouter()
const source = ref<PendingSource | ''>('')
const product = ref('')
const day = ref('')
const reload = ref(0)
const filters = computed(() => {
  const { pendingSource, product, day } = route.query
  const source = paperSources.find(key => key === pendingSource)
  if ((pendingSource !== undefined && !source) ||
    (product !== undefined && (typeof product !== 'string' || !/^[a-zA-Z]{1,3}$/.test(product))) ||
    (day !== undefined && !isJournalDay(day))) return null
  return { source, product: product?.toUpperCase(), day }
})
const sources = computed(() => filters.value?.source ? [filters.value.source] : paperSources)
function apply(clear = false) {
  const query = clear ? { tab: 'pending' } : {
    tab: 'pending', pendingSource: source.value || undefined, product: product.value.trim().toUpperCase() || undefined,
    day: day.value || undefined,
  }
  if (router.resolve({ query }).fullPath === route.fullPath) reload.value++
  else void router.push({ query })
}

const pageSize = 20
const pages = shallowRef<Partial<Record<PendingSource, PendingFills>>>({})
const errors = ref<Partial<Record<PendingSource, string>>>({})
const page = ref(0)
const loading = ref(false)
const ordered = computed(() => mergePendingFills(pages.value))
const visible = computed(() => ordered.value.slice(page.value * pageSize, (page.value + 1) * pageSize))
const hasMore = computed(() => ordered.value.length > (page.value + 1) * pageSize
  || sources.value.some(key => pages.value[key]?.next_offset != null))
let requests: AbortController

function accountStatus(source: PendingSource) {
  if (errors.value[source]) return errors.value[source]
  const result = pages.value[source]
  if (!result) return '正在读取…'
  if (result.status === 'AVAILABLE') return result.total + ' 笔待归案'
  if (result.status === 'VERIFIED_EMPTY') {
    if (result.matched_total == null) return '暂无未归案成交'
    return result.matched_total ? result.matched_total + ' 笔已全部归案' : '已核验无成交'
  }
  if (result.status === 'NO_EVIDENCE') return '缺少可核验证据'
  return result.status === 'NOT_CONFIGURED' ? '来源未配置' : '来源暂时无法读取'
}

async function readSource(source: PendingSource, signal: AbortSignal) {
  const previous = pages.value[source]
  const criteria = filters.value
  if (!criteria) return
  const offset = previous?.next_offset ?? 0
  try {
    const result = await readPendingFills({ ...criteria, source, offset, limit: pageSize }, signal)
    if (signal.aborted) return
    if (result.source !== source) throw new Error()
    if (result.status === 'AVAILABLE' || result.status === 'VERIFIED_EMPTY') {
      const seen = new Set(previous?.items.map(row => row.native_id))
      const end = offset + result.items.length
      if (!isJournalIdentity(result.scope) || result.total == null || !Number.isSafeInteger(result.total)
        || result.total < end || (result.status === 'AVAILABLE') !== (result.items.length > 0)
        || result.next_offset !== (end < result.total ? end : null)
        || previous && (previous.scope !== result.scope || previous.total !== result.total)) throw new Error()
      for (const row of result.items) {
        if (row.case_id !== null || !isJournalFill(row, source, criteria.day, criteria.product) || seen.has(row.native_id)) throw new Error()
        seen.add(row.native_id)
      }
    } else if (previous) throw new Error()
    delete errors.value[source]
    pages.value = { ...pages.value, [source]: { ...result, items: [...(previous?.items ?? []), ...result.items] } }
    if (result.component_version) emit('version', result.component_version)
  } catch {
    if (!signal.aborted) errors.value[source] = previous ? '分页读取失败，请刷新后重试' : '成交读取失败'
  }
}

// Each account supplies an ordered prefix. Fetch enough from *each* before advancing the merged page.
async function showPage(index: number) {
  const signal = requests.signal
  const need = sources.value.filter(key => {
    const result = pages.value[key]
    return !result ? !errors.value[key] : result.next_offset != null && result.items.length < (index + 1) * pageSize
  })
  loading.value = true
  await Promise.all(need.map(source => readSource(source, signal)))
  if (signal.aborted) return
  loading.value = false
  if (!need.some(key => errors.value[key] && pages.value[key])) page.value = index
}

const cases = shallowRef<UnreviewedCases>()
const caseError = ref(false)
const caseOffset = ref(0)
const caseLimit = 10
watch([filters, reload], ([criteria], _, cleanup) => {
  requests = new AbortController()
  cleanup(() => requests.abort())
  source.value = criteria?.source ?? ''
  product.value = criteria?.product ?? ''
  day.value = criteria?.day ?? ''
  pages.value = {}
  errors.value = {}
  page.value = caseOffset.value = 0
  if (criteria) void showPage(0)
}, { immediate: true })
watch([filters, caseOffset, reload], async ([criteria, offset], _, cleanup) => {
  cases.value = undefined
  caseError.value = false
  if (!criteria) return
  const abort = new AbortController()
  cleanup(() => abort.abort())
  try {
    const result = await readUnreviewed({ ...criteria, offset, limit: caseLimit }, abort.signal)
    if (abort.signal.aborted) return
    if (!Number.isSafeInteger(result.total) || result.items.some(row => !row.closed || row.reviewed)) throw new Error()
    cases.value = result
    if (result.component_version) emit('version', result.component_version)
  } catch {
    if (!abort.signal.aborted) caseError.value = true
  }
}, { immediate: true })
</script>

<template>
  <form class="criteria" aria-label="待复盘筛选" @submit.prevent="apply()">
    <label>来源账户
      <select v-model="source">
        <option value="">全部账户</option>
        <option v-for="id in paperSources" :key="id" :value="id">{{ journalAccounts[id] }}</option>
      </select>
    </label>
    <label>品种<input v-model="product" pattern="[a-zA-Z]{1,3}" placeholder="全部品种"></label>
    <label>交易日<input v-model="day" type="date"></label>
    <button type="submit">筛选</button>
    <button type="button" @click="apply(true)">清空筛选</button>
    <button type="button" class="refresh" @click="reload++">刷新</button>
  </form>
  <p v-if="!filters" role="alert">筛选条件无效，请重新选择账户、品种或交易日。</p>
  <div v-else class="queues">
    <section aria-label="未归案成交">
      <header><h2>未归案成交</h2><small>{{ filters.day || '全部交易日' }} · 北京时间倒序</small></header>
      <div class="accounts">
        <div v-for="id in sources" :key="id" :title="pages[id]?.scope || undefined">
          <strong>{{ journalAccounts[id] }}</strong>
          <span :class="{ warning: errors[id] || (pages[id] && !['AVAILABLE', 'VERIFIED_EMPTY'].includes(pages[id]!.status)) }">
            {{ accountStatus(id) }}
          </span>
        </div>
      </div>
      <p v-if="loading" role="status">正在核对原生成交…</p>
      <div v-if="visible.length" class="rows">
        <RouterLink v-for="{ source: id, scope, fill } in visible" :key="JSON.stringify([id, scope, fill.native_id])"
          :to="journalFillLink(id, scope, fill.trading_day, fill.native_id)" class="fill">
          <span><strong>{{ fill.contract }}</strong><small>{{ journalAccounts[id] }}</small></span>
          <span>{{ fillActions[fill.action] ?? fill.action }} · {{ fill.direction === 'LONG' ? '多' : '空' }}
            <small>{{ fill.quantity ?? '—' }} 手 · {{ fill.price ?? '价格未提供' }}</small>
          </span>
          <span><time>{{ formatBeijingInstant(fill.occurred_at, true).replace(' 北京时间', '') }}</time>
            <small>交易日 {{ fill.trading_day }}</small>
          </span>
          <span class="action">复盘 ›</span>
        </RouterLink>
      </div>
      <nav v-if="page || hasMore" aria-label="未归案成交翻页">
        <button type="button" :disabled="!page || loading" @click="showPage(page - 1)">上一页</button>
        <small>第 {{ page + 1 }} 页</small>
        <button type="button" :disabled="!hasMore || loading" @click="showPage(page + 1)">下一页</button>
      </nav>
    </section>
    <section aria-label="已结案待评价">
      <header><h2>已结案待评价</h2><strong v-if="cases">{{ cases.total }} 个</strong></header>
      <p v-if="caseError" role="alert">待评价案例读取失败。<button type="button" @click="reload++">重试</button></p>
      <p v-else-if="!cases" role="status">正在读取案例…</p>
      <template v-else>
        <p v-if="!cases.items.length">暂无待完成五维评价的案例。</p>
        <RouterLink v-for="row in cases.items" :key="row.id" class="review"
          :to="{ name: 'trade-journal', params: { caseId: row.id }, query: { ...route.query, tab: 'pending', caseView: 'review' } }">
          <span><strong>{{ row.title }}</strong><small>{{ row.contract }} · {{ row.direction === 'LONG' ? '多' : '空' }} · {{ row.trading_day }}</small></span>
          <span class="action">去评价 ›</span>
        </RouterLink>
        <nav v-if="caseOffset || cases.next_offset != null" aria-label="待评价案例翻页">
          <button type="button" :disabled="!caseOffset" @click="caseOffset -= caseLimit">上一页</button>
          <button type="button" :disabled="cases.next_offset == null" @click="caseOffset = cases.next_offset ?? caseOffset">下一页</button>
        </nav>
      </template>
    </section>
  </div>
</template>

<style scoped>
.criteria, label, header, .accounts, .accounts div, nav, .review { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.criteria { gap: 12px; margin-bottom: 16px; }
label, small, p, .accounts { color: var(--gy-text-secondary); font-size: 13px; }
select, input, button { background: var(--gy-bg-panel); color: var(--gy-text-primary); font: inherit; border: 1px solid var(--gy-border-strong); border-radius: 5px; min-height: 34px; padding: 5px 9px; box-sizing: border-box; }
button { cursor: pointer; font-size: 13px; }
button:disabled { opacity: .5; cursor: default; }
button[type=submit] { background: var(--gy-bg-selected); color: var(--gy-accent); border-color: var(--gy-accent); }
input:not([type=date]) { width: 98px; text-transform: uppercase; }
.refresh { margin-left: auto; }
.queues { display: grid; grid-template-columns: minmax(0, 2fr) minmax(270px, 1fr); align-items: start; gap: 16px; }
section { min-width: 0; padding: 16px 18px; border-radius: var(--gy-radius-md); border: 1px solid var(--gy-border); background: var(--gy-bg-panel); }
header, .review { justify-content: space-between; }
header { padding-bottom: 12px; }
h2 { font-size: 17px; margin: 0; }
header strong, .warning, [role=alert] { color: var(--gy-status-warning); }
.accounts { gap: 9px 22px; margin-bottom: 10px; }
.accounts div { gap: 7px; }
.accounts strong { font-weight: 500; color: var(--gy-text-primary); }
.fill { display: grid; grid-template-columns: minmax(130px, 1fr) minmax(100px, 1fr) minmax(145px, 1.1fr) auto; gap: 10px; align-items: center; }
a { text-decoration: none; color: var(--gy-text-primary); border-top: 1px solid var(--gy-border); padding: 12px 4px; overflow-wrap: anywhere; }
a:hover, button:enabled:hover { background: var(--gy-bg-hover); }
a:focus-visible, button:focus-visible, select:focus-visible, input:focus-visible { outline: 2px solid var(--gy-border-focus); }
a small { display: block; margin-top: 4px; font-size: 12px; }
time { font: 13px var(--gy-font-mono); }
.action { color: var(--gy-link); font-size: 13px; white-space: nowrap; }
nav { margin-top: 12px; justify-content: flex-end; }
@media(max-width: 1070px) { .queues { grid-template-columns: minmax(0, 1fr); } }
@media(max-width: 700px) {
  .fill { grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr); }
  section { padding: 14px 12px; }
  .criteria { gap: 8px; }
  .refresh { margin-left: 0; }
  label { font-size: 12px; gap: 6px; }
}
</style>
