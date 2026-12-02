<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import type { RuntimeLiveMarketHealth, RuntimeWeeklyAuditHealth } from '@/api/runtime'
import ContractHourCoverage from './ContractHourCoverage.vue'
import { useDetailOverlay } from '@/components/market/detail/overlay/useDetailOverlay'
import { MARKET_FREQUENCIES } from '@/types/market'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { coverageWindowLink, healthLabel, needsAttention } from '@/utils/workstationHealth'

const props = defineProps<{
  live?: RuntimeLiveMarketHealth
  audit?: RuntimeWeeklyAuditHealth | null
  loading: boolean
  refreshRevision: number
}>()
const route = useRoute()
const filter = ref('')
const issuesOnly = ref(false)
const selected = ref('')
const dialog = useTemplateRef<HTMLDialogElement>('evidence')
const historyWindow = useTemplateRef<HTMLElement>('historyWindow')
const historyHeading = useTemplateRef<HTMLElement>('historyHeading')
const coverage = computed(() => Object.entries(props.live?.coverage ?? {}))
const issues = computed(() => coverage.value.filter(([, item]) => needsAttention(item.state) || !!item.first_missing_bar_end))
const rows = computed(() => {
  const query = filter.value.trim().toLowerCase()
  return (issuesOnly.value ? issues.value : coverage.value)
    .filter(([product, row]) => product.toLowerCase().includes(query) || row.contract?.toLowerCase().includes(query))
    .sort(([a, left], [b, right]) => Number(!!right.first_missing_bar_end) - Number(!!left.first_missing_bar_end) || a.localeCompare(b))
})
const fact = computed(() => props.live?.coverage?.[selected.value])
const historyLink = computed(() => fact.value && coverageWindowLink(selected.value, fact.value))
const maintenanceLink = computed(() => historyLink.value
  ? { ...historyLink.value, hash: '#maintenance' }
  : { name: 'system', hash: '#maintenance' })
const close = () => { selected.value = '' }
const { onNativeClose, onBackdrop } = useDetailOverlay({ panel: dialog, open: () => !!fact.value, close, native: true })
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
    <section class="ws-panel system-wide">
      <div class="system-panel-heading">
        <div><h2>实时覆盖</h2><p class="ws-subtle">盘中完成的 1m Bar · 北京时间</p></div>
        <button v-if="route.query.endpoint" type="button" class="ws-button" @click="showHistory">跳到当前核对窗口</button>
      </div>
      <div class="ws-metrics">
        <div><small>已订阅 / 运行范围</small><strong>{{ live?.subscribed_count ?? '—' }} / {{ live?.operational_count ?? '—' }}</strong></div>
        <div><small>盘中覆盖状态</small><strong :class="{ 'ws-attention': needsAttention(live?.coverage_state), 'ws-good': live?.coverage_state === 'ok' }">{{ healthLabel(live?.coverage_state) }}</strong></div>
        <div><small>需核对品种</small><strong>{{ coverage.length ? issues.length : '—' }}</strong></div>
        <div><small>最近完成 1m</small><strong>{{ formatBeijingInstant(live?.last_bar_at) }}</strong></div>
      </div>
      <div class="system-filters">
        <label>筛选品种或合约 <input v-model="filter" type="search" placeholder="JM 或 JM2701"></label>
        <label class="system-check"><input v-model="issuesOnly" type="checkbox">只看需核对</label>
      </div>
      <p v-if="!coverage.length" role="status">{{ loading ? '正在读取盘中覆盖' : '暂无可核验的分品种覆盖读回。' }}</p>
      <p v-else-if="!rows.length" role="status">没有符合筛选条件的品种。</p>
      <div v-else class="system-scroll">
        <table class="system-coverage-table" aria-label="盘中覆盖">
          <thead><tr><th>品种 / 合约</th><th>交易日</th><th>应到端点</th><th>最新观察</th><th>首缺端点</th><th>覆盖</th><th>操作</th></tr></thead>
          <tbody><tr v-for="[product, item] in rows" :key="product">
            <th scope="row"><code>{{ product.toUpperCase() }}</code><small>{{ item.contract || '合约待核验' }}</small></th>
            <td>{{ item.trading_day ?? '—' }}</td>
            <td>{{ formatBeijingInstant(item.expected_bar_end) }}</td>
            <td>{{ formatBeijingInstant(item.last_observed_bar_end) }}</td>
            <td :class="{ 'ws-attention': item.first_missing_bar_end }">{{ formatBeijingInstant(item.first_missing_bar_end) }}</td>
            <td><span class="system-state" :data-tone="needsAttention(item.state) || item.first_missing_bar_end ? 'warning' : item.state === 'ok' ? 'ok' : 'neutral'">{{ healthLabel(item.state) }}</span></td>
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
        <dl>
          <dt>物理合约</dt><dd>{{ fact.contract ?? '—' }}</dd><dt>交易日</dt><dd>{{ fact.trading_day ?? '—' }}</dd>
          <dt>覆盖状态</dt><dd>{{ healthLabel(fact.state) }}</dd><dt>应到 1m 端点</dt><dd>{{ formatBeijingInstant(fact.expected_bar_end) }}</dd>
          <dt>最新观察端点</dt><dd>{{ formatBeijingInstant(fact.last_observed_bar_end) }}</dd>
          <dt>首缺 1m 端点</dt><dd :class="{ 'ws-attention': fact.first_missing_bar_end }">{{ formatBeijingInstant(fact.first_missing_bar_end) }}</dd>
        </dl>
        <h3>交易时段</h3>
        <ul v-if="fact.sessions?.length"><li v-for="window in fact.sessions" :key="window.start">{{ formatBeijingInstant(window.start) }} → {{ formatBeijingInstant(window.end) }}</li></ul>
        <p v-else class="ws-subtle">时段待核验。</p>
        <h3>盘中应到端点</h3>
        <dl><template v-for="period in MARKET_FREQUENCIES.slice(0, 5)" :key="period"><dt>{{ period }}</dt><dd>{{ formatBeijingInstant(fact.expected_by_frequency?.[period] ?? (period === '1m' ? fact.expected_bar_end : null)) }}</dd></template></dl>
        <p v-if="fact.first_missing_bar_end && !historyLink" class="ws-subtle">当前交易日、合约或交易时段尚无法定位首缺端点。</p>
      </section>
      <footer class="system-evidence-actions">
        <RouterLink v-if="historyLink" class="ws-button" :to="historyLink" @click="close">核对历史窗口</RouterLink>
        <RouterLink class="ws-button" :to="maintenanceLink" @click="close">查看维护任务</RouterLink>
      </footer>
    </dialog>
  </Teleport>
</template>
