<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { RuntimeLiveMarketHealth, RuntimeWeeklyAuditHealth } from '@/api/runtime'
import DevelopNightRepair from './DevelopNightRepair.vue'
import ContractHourCoverage from './ContractHourCoverage.vue'
import DataSystemContractMonth from './DataSystemContractMonth.vue'
import { useDetailOverlay } from '@/components/market/detail/overlay/useDetailOverlay'
import { MARKET_FREQUENCIES } from '@/types/market'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { displayCoverage, coverageLabel, coverageWindowLink, healthLabel, liveCoverageBreakdown, liveCoverageIssue, needsAttention, type LiveCoverageFilter } from '@/utils/workstationHealth'

const props = defineProps<{
  live?: RuntimeLiveMarketHealth
  audit?: RuntimeWeeklyAuditHealth | null
  gaps: [string, number][]
  loading: boolean
  refreshRevision: number
}>()
const develop = import.meta.env.MODE === 'develop'
const route = useRoute()
const router = useRouter()
const scrollTop = defineModel<number>('scrollTop', { default: 0 })
const mode = computed(() => {
  const value = route.query.live_coverage
  return value === 'gap' || value === 'unverified' ? value : ''
})
const filter = ref(typeof route.query.live_search === 'string' ? route.query.live_search : '')
watch(() => route.query.live_search, value => { filter.value = typeof value === 'string' ? value : '' })
const selected = ref('')
const dialog = useTemplateRef<HTMLDialogElement>('evidence')
const coverageHeading = useTemplateRef<HTMLElement>('coverageHeading')
const list = useTemplateRef<HTMLElement>('coverageList')
const displayed = computed(() => displayCoverage(props.live))
const coverage = computed(() => Object.entries(displayed.value))
const sourceIssue = computed(() => {
  const live = props.live
  if (!live) return null
  if (live.status === 'disabled' || live.configured_enabled === false) {
    return { status: 'disabled', label: '盘中行情已停用' }
  }
  if (live.error_type === 'live_heartbeat_stale') {
    return { status: 'unverified', label: '盘中行情心跳已过期' }
  }
  if (live.error_type || !['ok', 'degraded'].includes(live.status)) {
    return { status: 'unverified', label: '盘中行情来源不可用' }
  }
  return null
})
const coverageStatus = computed(() => sourceIssue.value?.status ?? coverageLabel(props.live))
const counts = computed(() => liveCoverageBreakdown(displayed.value))
const rows = computed(() => {
  const query = filter.value.trim().toLowerCase()
  return coverage.value
    .filter(([, row]) => !mode.value || liveCoverageIssue(row) === mode.value)
    .filter(([product, row]) => product.toLowerCase().includes(query) || row.contract?.toLowerCase().includes(query))
    .sort(([a, left], [b, right]) => Number(!!right.first_missing_bar_end) - Number(!!left.first_missing_bar_end) || a.localeCompare(b))
})
const fact = computed(() => displayed.value[selected.value])
const historyLink = computed(() => {
  const target = fact.value && coverageWindowLink(selected.value, fact.value)
  return target && { ...target, query: { ...target.query, live_coverage: mode.value || undefined, live_search: filter.value || undefined } }
})
const maintenanceLink = computed(() => historyLink.value
  ? { ...historyLink.value, hash: '#maintenance' }
  : { name: 'system', hash: '#maintenance' })
const close = () => { selected.value = '' }
const { onNativeClose, onBackdrop } = useDetailOverlay({ panel: dialog, open: () => !!fact.value, close, native: true })
const historyWindow = useTemplateRef<HTMLElement>('historyWindow')
const historyHeading = useTemplateRef<HTMLElement>('historyHeading')
function focusCoverage() {
  coverageHeading.value?.scrollIntoView({ block: 'start' })
}
async function changeMode(value: LiveCoverageFilter | '', focus = false) {
  if (value !== mode.value) {
    await router.replace({ name: 'system', hash: '#quality',
      query: { ...route.query, live_coverage: value || undefined, live_search: filter.value || undefined } })
    scrollTop.value = 0
    if (list.value) list.value.scrollTop = 0
  }
  if (focus) {
    focusCoverage()
    coverageHeading.value?.focus({ preventScroll: true })
  }
}
function rememberSearch() {
  if (filter.value !== (route.query.live_search ?? '')) {
    void router.replace({ name: 'system', hash: '#quality', query: { ...route.query, live_search: filter.value || undefined } })
  }
}
watch(list, async viewport => {
  await nextTick()
  if (viewport) viewport.scrollTop = scrollTop.value
})
watch([mode, coverageHeading], ([value, heading]) => {
  if (heading && value && !route.query.coverage_day) focusCoverage()
}, { flush: 'post' })
function showHistory() {
  historyWindow.value?.scrollIntoView({ block: 'start' })
  historyHeading.value?.focus({ preventScroll: true })
}
watch([() => route.fullPath, historyWindow], () => {
  close()
  if (route.hash === '#quality' && typeof route.query.endpoint === 'string') showHistory()
}, { flush: 'post' })
</script>

<template>
  <div class="system-grid">
    <DevelopNightRepair v-if="develop && route.query.night_repair === '1'" :refresh-revision="refreshRevision" />
    <DataSystemContractMonth view="quality" :refresh-revision="refreshRevision" />
    <section class="ws-panel system-wide">
      <div class="system-panel-heading">
        <div><h2 ref="coverageHeading" tabindex="-1" class="system-coverage-heading">实时覆盖</h2><p class="ws-subtle">盘中完成的 1m Bar · 北京时间</p></div>
        <button v-if="route.query.endpoint" type="button" class="ws-button" @click="showHistory">跳到当前核对窗口</button>
      </div>
      <p v-if="sourceIssue" class="system-source-warning" role="status">
        {{ sourceIssue.label }}。<template v-if="coverage.length">下方为上次报告，当前覆盖待核验。</template>
        <span v-if="live?.last_heartbeat_at"> 最近心跳 {{ formatBeijingInstant(live.last_heartbeat_at) }}</span>
      </p>
      <div class="ws-metrics">
        <div><small>{{ sourceIssue && coverage.length ? '上次报告 · ' : '' }}已订阅 / 运行范围</small><strong>{{ sourceIssue && !coverage.length ? '— / —' : (live?.subscribed_count ?? '—') + ' / ' + (live?.operational_count ?? '—') }}</strong></div>
        <div><small>盘中覆盖状态</small><strong :class="{ 'ws-attention': needsAttention(coverageStatus), 'ws-good': coverageStatus === 'ok' }">{{ healthLabel(coverageStatus) }}</strong></div>
        <div><small>缺口品种</small><button v-if="!sourceIssue && coverage.length" class="system-count" type="button"
          :aria-label="`筛选 ${counts.gap} 个缺口品种`" :aria-pressed="mode === 'gap'" @click="changeMode('gap', true)">{{ counts.gap }}</button><strong v-else>—</strong></div>
        <div><small>覆盖待核验</small><button v-if="!sourceIssue && coverage.length" class="system-count" type="button"
          :aria-label="`筛选 ${counts.unverified} 个覆盖待核验品种`" :aria-pressed="mode === 'unverified'" @click="changeMode('unverified', true)">{{ counts.unverified }}</button><strong v-else>—</strong></div>
        <div><small>{{ sourceIssue ? '上次报告完成 1m' : '最近完成 1m' }}</small><strong>{{ formatBeijingInstant(live?.last_bar_at) }}</strong></div>
      </div>
      <div v-if="!sourceIssue && gaps.length">
        <h3>本交易日首个缺口</h3>
        <ul><li v-for="[at, count] in gaps" :key="at">{{ formatBeijingInstant(at) }} · {{ count }} 个品种</li></ul>
      </div>
      <div class="system-filters">
        <label>筛选品种或合约 <input v-model="filter" type="search" placeholder="JM 或 JM2701" @change="rememberSearch"></label>
        <label>{{ sourceIssue ? '上次报告覆盖筛选' : '覆盖筛选' }}
          <select :value="mode" @change="changeMode(($event.target as HTMLSelectElement).value as LiveCoverageFilter | '')">
            <option value="">全部品种</option><option value="gap">有分钟缺口</option><option value="unverified">覆盖待核验</option>
          </select>
        </label>
      </div>
      <p v-if="!coverage.length" role="status">{{ loading ? '正在读取盘中覆盖' : '暂无可核验的分品种覆盖读回。' }}</p>
      <p v-else-if="!rows.length" role="status">没有符合筛选条件的品种。</p>
      <div v-else ref="coverageList" class="system-scroll" @scroll.passive="scrollTop = ($event.target as HTMLElement).scrollTop">
        <table class="system-coverage-table" aria-label="盘中覆盖">
          <thead><tr><th>品种 / 合约</th><th>交易日</th><th>应到端点</th><th>最新观察</th><th>首缺端点</th><th>{{ sourceIssue ? '上次报告覆盖' : '覆盖' }}</th><th>操作</th></tr></thead>
          <tbody><tr v-for="[product, item] in rows" :key="product">
            <th scope="row"><code>{{ product.toUpperCase() }}</code><small>{{ item.contract || '合约待核验' }}</small></th>
            <td>{{ item.trading_day ?? '—' }}</td>
            <td>{{ formatBeijingInstant(item.expected_bar_end) }}</td>
            <td>{{ formatBeijingInstant(item.last_observed_bar_end) }}</td>
            <td :class="{ 'ws-attention': item.first_missing_bar_end }">
              {{ formatBeijingInstant(item.first_missing_bar_end) }}
              <small v-if="item.first_missing_bar_end && !coverageWindowLink(product, item)" class="system-unbound-gap">合约或交易日归属待核验</small>
              <small v-if="item.archived_first_missing_bar_end">已补齐 {{ formatBeijingInstant(item.archived_first_missing_bar_end) }}</small>
            </td>
            <td><span class="system-state" :data-tone="sourceIssue ? 'neutral' : liveCoverageIssue(item) ? 'warning' : item.state === 'ok' ? 'ok' : 'neutral'">{{ healthLabel(item.state) }}</span></td>
            <td><button type="button" class="ws-button" :aria-label="'查看 ' + product.toUpperCase() + ' 覆盖证据'" @click="selected = product">查看证据</button></td>
          </tr></tbody>
        </table>
      </div>
    </section>
    <section ref="historyWindow" class="ws-panel system-wide">
      <h2 ref="historyHeading" tabindex="-1">历史质量</h2>
      <dl><dt>全历史审计</dt><dd>{{ healthLabel(audit?.status) }}</dd><dt>覆盖截至</dt><dd>{{ audit?.through ?? '—' }}</dd>
        <dt>审计发现数</dt><dd>{{ audit?.finding_count ?? '—' }}</dd>
        <dt>完成时刻（北京）</dt><dd>{{ formatBeijingInstant(audit?.finished_at) }}</dd>
      </dl>
      <ContractHourCoverage :refresh-revision="refreshRevision" />
    </section>
  </div>
  <Teleport to="body">
    <dialog ref="evidence" class="gy-detail-dialog system-evidence" aria-labelledby="system-evidence-title" @close="onNativeClose" @click="onBackdrop">
      <header class="system-panel-heading">
        <div><h2 id="system-evidence-title">{{ selected.toUpperCase() }} 覆盖证据</h2><p class="ws-subtle">Live observation · 北京时间</p></div>
        <button type="button" class="ws-button" autofocus @click="close">关闭</button>
      </header>
      <section v-if="fact" class="system-evidence-body">
        <p v-if="sourceIssue" class="system-source-warning">
          {{ sourceIssue.label }}。以下为上次报告，当前覆盖待核验。
          <span v-if="live?.last_heartbeat_at"> 最近心跳 {{ formatBeijingInstant(live.last_heartbeat_at) }}</span>
        </p>
        <dl>
          <dt>物理合约</dt><dd>{{ fact.contract ?? '—' }}</dd><dt>交易日</dt><dd>{{ fact.trading_day ?? '—' }}</dd>
          <dt>{{ sourceIssue ? '上次报告覆盖' : '覆盖状态' }}</dt><dd>{{ healthLabel(fact.state) }}</dd><dt>应到 1m 端点</dt><dd>{{ formatBeijingInstant(fact.expected_bar_end) }}</dd>
          <dt>最新观察端点</dt><dd>{{ formatBeijingInstant(fact.last_observed_bar_end) }}</dd>
          <dt>首缺 1m 端点</dt><dd :class="{ 'ws-attention': fact.first_missing_bar_end }">
            {{ formatBeijingInstant(fact.first_missing_bar_end) }}
            <small v-if="fact.first_missing_bar_end && !historyLink" class="system-unbound-gap">合约或交易日归属待核验</small>
          </dd>
          <template v-if="fact.archived_first_missing_bar_end">
            <dt>盘后已补齐的首缺</dt><dd>{{ formatBeijingInstant(fact.archived_first_missing_bar_end) }} · {{ fact.archived_gap_trading_day }} 交易日</dd>
          </template>
        </dl>
        <h3>交易时段</h3>
        <ul v-if="fact.sessions?.length"><li v-for="window in fact.sessions" :key="window.start">{{ formatBeijingInstant(window.start) }} → {{ formatBeijingInstant(window.end) }}</li></ul>
        <p v-else class="ws-subtle">时段待核验。</p>
        <h3>盘中应到端点</h3>
        <dl><template v-for="period in MARKET_FREQUENCIES.slice(0, 5)" :key="period"><dt>{{ period }}</dt><dd>{{ formatBeijingInstant(fact.expected_by_frequency?.[period] ?? (period === '1m' ? fact.expected_bar_end : null)) }}</dd></template></dl>
      </section>
      <footer class="system-evidence-actions">
        <RouterLink v-if="historyLink" class="ws-button" :to="historyLink" @click="close">核对历史窗口</RouterLink>
        <RouterLink class="ws-button" :to="maintenanceLink" @click="close">查看维护任务</RouterLink>
      </footer>
    </dialog>
  </Teleport>
</template>

<style scoped>
.system-coverage-heading { scroll-margin-top: 16px; }
.system-count {
  justify-self: start;
  padding: 0;
  border: 0;
  background: none;
  color: var(--gy-link);
  text-decoration: underline;
  font: inherit;
  font-weight: 600;
  cursor: pointer;
}
.system-count[aria-pressed="true"] { color: var(--gy-accent); }
</style>
