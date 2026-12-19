<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { readMaintenanceHistory, readMonthCoverage, type CoverageCell } from '@/api/dataSystem'
import { useWorkstationRead } from '@/composables/useWorkstationRead'
import { MARKET_FREQUENCIES, type MarketFrequency } from '@/types/market'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const props = defineProps<{ view: 'assets' | 'quality' | 'maintenance'; refreshRevision: number }>()
const route = useRoute()
const router = useRouter()
const symbol = ref('')
const contract = ref('')
const month = ref('')
const detail = useTemplateRef<HTMLElement>('detail')
const labels: Record<CoverageCell['state'], string> = {
  complete: '已核验', missing: '缺失', not_applicable: '不适用', unknown: '待核验',
}
const target = computed(() => {
  const { symbol, contract, month } = route.query
  if (typeof symbol === 'string' && /^[a-z]{1,8}$/.test(symbol)
    && typeof contract === 'string' && /^[A-Z]{1,8}[0-9]{3,4}$/.test(contract)
    && typeof month === 'string' && /^(19[0-9]{2}|2[01][0-9]{2})-(0[1-9]|1[0-2])$/.test(month)) {
    return { symbol, contract, month }
  }
})
const manualRead = ref(false)
const { value: coverage, state: coverageState, refresh: refreshCoverage } = useWorkstationRead(
  signal => readMonthCoverage(target.value!, props.view === 'assets', signal),
  manualRead,
)
const { value: history, state: historyState, refresh: refreshHistory } = useWorkstationRead(
  signal => readMaintenanceHistory(target.value!, signal),
  manualRead,
)
const selection = computed(() => {
  const { coverage_day: day, coverage_frequency: frequency } = route.query
  if (typeof day !== 'string' || !MARKET_FREQUENCIES.includes(frequency as MarketFrequency)) return
  const cell = coverage.value?.days.find(row => row.day === day)?.cells[frequency as MarketFrequency]
  if (cell) return { day, frequency, cell, verified: new Set(cell.verified) }
})
const title = computed(() => ({ assets: 'Catalog 分区', quality: '历史覆盖', maintenance: '人工维护记录' })[props.view])
const identity = computed(() => target.value && [target.value.symbol, target.value.contract, target.value.month].join('/'))
const liveQuery = computed(() => ({ live_coverage: route.query.live_coverage, live_search: route.query.live_search }))
const monthQuery = computed(() => ({ ...target.value, coverage_day: route.query.coverage_day, coverage_frequency: route.query.coverage_frequency, ...liveQuery.value }))

function refresh() {
  if (!target.value) return
  if (props.view === 'maintenance') void refreshHistory()
  else void refreshCoverage()
}
watch(() => props.refreshRevision, refresh)
watch(identity, refresh, { immediate: true })
watch([() => route.query.symbol, () => route.query.contract, () => route.query.month], ([nextSymbol, nextContract, nextMonth]) => {
  symbol.value = typeof nextSymbol === 'string' ? nextSymbol.toUpperCase() : ''
  contract.value = typeof nextContract === 'string' ? nextContract : ''
  month.value = typeof nextMonth === 'string' ? nextMonth : ''
}, { immediate: true })

function submit() {
  const query = { symbol: symbol.value.toLowerCase(), contract: contract.value.toUpperCase(), month: month.value }
  if ([query.symbol, query.contract, query.month].join('/') === identity.value) refresh()
  void router.push({ name: 'system', hash: route.hash || '#assets', query: { ...query, ...liveQuery.value } })
}

async function selectCell(day: string, frequency: MarketFrequency) {
  await router.replace({ name: 'system', hash: '#quality', query: { ...target.value, coverage_day: day, coverage_frequency: frequency, ...liveQuery.value } })
  await nextTick()
  detail.value?.focus({ preventScroll: true })
  detail.value?.scrollIntoView({ block: 'nearest' })
}
</script>

<template>
  <section class="ws-panel system-wide">
    <h2>{{ title }}</h2>
    <form class="system-filters" @submit.prevent="submit">
      <label>查询品种 <input v-model.trim="symbol" required pattern="[A-Za-z]{1,8}" maxlength="8" placeholder="JM"></label>
      <label>查询合约 <input v-model.trim="contract" required pattern="[A-Za-z]{1,8}[0-9]{3,4}" maxlength="12" placeholder="JM2701"></label>
      <label>交易月份 <input v-model="month" required type="month" min="1900-01" max="2199-12"></label>
      <button class="ws-button" type="submit">查询{{ title }}</button>
    </form>
    <template v-if="target && view === 'maintenance'">
      <RouterLink :to="{ name: 'system', hash: '#quality', query: monthQuery }">返回历史覆盖</RouterLink>
      <p v-if="historyState === 'loading'" role="status">正在读取人工维护凭证</p>
      <p v-else-if="historyState === 'error'" role="alert">人工维护凭证读取失败或完整性待核验。</p>
      <p v-else-if="history?.state === 'no_evidence'" role="status">该合约与月份暂无可关联凭证，维护结果待核验。</p>
      <details v-for="item in history?.items" :key="item.receipt_sha256" class="system-maintenance-record">
        <summary>{{ item.command === 'data.contract-warmup' ? '合约补齐' : '时段修复' }} · {{ item.start }} — {{ item.through }} · {{ item.status }}</summary>
        <p>周期 {{ item.frequencies.join('、') }} · 回执记载提交 {{ item.applied }} · 阻塞 {{ item.blocked }} · 失败 {{ item.failed }}</p>
        <p v-for="(session, index) in item.sessions" :key="index">{{ formatBeijingInstant(session.start) }} → {{ formatBeijingInstant(session.end) }}</p>
        <p>计划 SHA-256 <code>{{ item.plan_sha256 }}</code></p>
        <p>原生回执 SHA-256 <code>{{ item.receipt_sha256 }}</code></p>
        <p v-for="part in item.publications" :key="part.frequency">{{ part.frequency }} 发布内容 SHA-256 <code>{{ part.content_sha256 }}</code></p>
        <p v-if="!item.publications.length" class="ws-subtle">原生回执未提供该月份的分区发布指纹。</p>
        <p class="ws-subtle">端点当前状态以历史覆盖重新读回为准。</p>
      </details>
    </template>
    <template v-else-if="target">
      <p v-if="coverageState === 'loading'" role="status">正在读取{{ title }}</p>
      <p v-else-if="coverageState === 'error'" role="alert">{{ title }}读取失败。请核对物理合约和 Catalog 来源。</p>
      <template v-else-if="coverage">
        <template v-if="view === 'assets'">
          <p class="ws-subtle">Catalog 登记范围与行数 · 北京时间</p>
          <div class="system-scroll">
            <table aria-label="Catalog 分区">
              <thead><tr><th>周期</th><th>状态</th><th>行数</th><th>价格范围</th><th>来源范围</th><th>质量摘要</th></tr></thead>
              <tbody>
                <tr v-for="frequency in MARKET_FREQUENCIES" :key="frequency">
                  <th scope="row">{{ frequency }}</th>
                  <template v-if="coverage.partitions[frequency]">
                    <td>已登记</td><td>{{ coverage.partitions[frequency]?.rows }}</td>
                    <td>{{ formatBeijingInstant(coverage.partitions[frequency]?.start) }} → {{ formatBeijingInstant(coverage.partitions[frequency]?.end) }}</td>
                    <td>{{ formatBeijingInstant(coverage.partitions[frequency]?.source_start) }} → {{ formatBeijingInstant(coverage.partitions[frequency]?.source_end) }}</td>
                    <td><details v-if="coverage.partitions[frequency]?.quality_sha256"><summary>查看指纹</summary><code>{{ coverage.partitions[frequency]?.quality_sha256 }}</code></details><span v-else>—</span></td>
                  </template>
                  <td v-else colspan="5">未登记</td>
                </tr>
              </tbody>
            </table>
          </div>
          <RouterLink :to="{ name: 'system', hash: '#quality', query: { ...target, ...liveQuery } }">查看该合约历史覆盖</RouterLink>
        </template>
        <template v-else>
          <p class="ws-subtle">{{ coverage.contract }} · Catalog / Canonical · 核验时刻 {{ formatBeijingInstant(coverage.as_of) }}</p>
          <div class="system-scroll">
            <table aria-label="历史覆盖矩阵">
              <thead><tr><th>交易日</th><th v-for="frequency in MARKET_FREQUENCIES" :key="frequency">{{ frequency }}</th></tr></thead>
              <tbody>
                <tr v-for="row in coverage.days" :key="row.day">
                  <th scope="row">{{ row.day }}</th>
                  <td v-for="frequency in MARKET_FREQUENCIES" :key="frequency">
                    <span v-if="row.cells[frequency].state === 'not_applicable'" class="ws-subtle">不适用</span>
                    <button v-else class="ws-button coverage-cell" type="button"
                      :aria-label="row.day + ' ' + frequency + ' ' + labels[row.cells[frequency].state]"
                      :aria-pressed="selection?.day === row.day && selection?.frequency === frequency"
                      :class="{ 'ws-attention': row.cells[frequency].state === 'missing', 'ws-good': row.cells[frequency].state === 'complete' }"
                      @click="selectCell(row.day, frequency)">
                      {{ labels[row.cells[frequency].state] }}
                      <template v-if="row.cells[frequency].expected.length">{{ row.cells[frequency].verified.length }}/{{ row.cells[frequency].expected.length }}</template>
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <section v-if="selection" ref="detail" class="system-coverage-detail" aria-label="历史覆盖端点" tabindex="-1">
            <h3>{{ selection.day }} · {{ selection.frequency }} · {{ labels[selection.cell.state] }}</h3>
            <p v-if="selection.cell.reason"><code>{{ selection.cell.reason }}</code></p>
            <p v-if="selection.cell.first_missing">首缺端点 {{ formatBeijingInstant(selection.cell.first_missing) }}</p>
            <details v-if="selection.cell.expected.length">
              <summary>查看应有与实有端点</summary>
              <ul><li v-for="end in selection.cell.expected" :key="end">{{ formatBeijingInstant(end) }} · {{ selection.verified.has(end) ? '已核验' : '缺失' }}</li></ul>
            </details>
          </section>
          <RouterLink :to="{ name: 'system', hash: '#maintenance', query: monthQuery }">查看人工维护记录</RouterLink>
        </template>
      </template>
    </template>
  </section>
</template>

<style scoped>
.coverage-cell { white-space: nowrap; }
.coverage-cell[aria-pressed="true"] { outline: 1px solid currentColor; }
.system-coverage-detail { margin-block: 1rem; }
.system-coverage-detail ul { max-height: 16rem; overflow: auto; }
.system-maintenance-record { margin-block: .75rem; overflow-wrap: anywhere; }
</style>
