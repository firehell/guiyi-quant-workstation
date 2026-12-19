<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from 'vue'
import request from '@/api/request'

const active = { A: 'A · 全部 60m', B: 'B · 沪锌 5m' }
const sector = { B_SECTOR: 'B_SECTOR · 停用归档' }
const labels = { ...active, ...sector }
type Group = keyof typeof labels
type Counts = Record<string, number>
type Product = {
  period: string; contract: string; positions: Counts; signals: Counts; observations: Counts
  rejections: Counts; no_fill: Counts; expired: number; fills: number; net: string
}
type Account = {
  streak_closed?: number
  execution_boundary: string | null; fills_by_policy?: Counts
  settlement_digest: string; settlement_sequence: number; policy_at_settlement: string
  closing_equity: string; daily_change: string; margin: string; available: string; commission: string
  execution_cost: string; fills: number; products: Record<string, Product>; fee_alerts: Record<string, string>
}
type Day = {
  trading_day: string; checked_at: string; issues: string[]; qualified_at_close: boolean
  accounts: Record<Group, Account>
  pair?: { verified: boolean; consecutive: number; cumulative: number; sample_ready?: boolean }
}
const reasons: Record<string, string> = {
  PARTIAL_EXECUTION_POLICY_DAY: '切换日不完整', ESTIMATED_MARGIN_LIMIT: '预估保证金超限',
  JM_OPEN_RECHECK: '焦煤成交前保护检查', FREE_CASH: '可用资金不足',
  PARTIAL_ACTIVATION_DAY: '启动日不完整', COVERAGE_GAP: '时段覆盖有缺口', STREAM_GAP: '实时数据中断',
  EXPIRED: '数据过期', INELIGIBLE: '数据未通过校验', OUTSIDE_MINUTE_RANGE: '价格超出分钟范围',
  SECTOR_ALREADY_RESERVED: '板块额度已占用', SESSION_CLOSED: '已休市', PRICE_LIMIT: '涨跌停限制',
  VOLUME_INSUFFICIENT: '成交量不足', MISSED_INTENT: '错过决策时点', FEE_DIFFERENCE: '手续费有差异',
}
const controller = new AbortController()
type Archive = {
  days: Day[]
  shared: Record<'CAP30' | 'UNCAPPED', { capital: string; fills: number; positions: Counts }>
  sector_stop: { at: string; positions: Counts; fills: number }
}
const closed = ref<Archive>()
const archiveError = ref(false)
const regular = ref<Day[]>([])
const archived = computed(() => selected.value === 'B_SECTOR')
const history = computed(() => archived.value ? closed.value?.days ?? [] : regular.value)
const visible = computed(() => archived.value ? sector : active)
function choose(id: Group) {
  if (archived.value !== (id === 'B_SECTOR')) index.value = 0
  selected.value = id
}
const index = ref(0)
const selected = ref<Group>('A')
const error = ref(false)
const current = computed(() => history.value[index.value])
const account = computed(() => current.value?.accounts[selected.value])
const legacy = computed(() => account.value?.policy_at_settlement === 'htdy_range_v1')
const verified = computed(() => current.value?.pair?.verified ?? current.value?.qualified_at_close)
const issues = computed(() => {
  const byType = new Map<string, string[]>()
  for (const issue of current.value?.issues ?? []) {
    const parts = issue.split(':')
    const reason = parts.pop()!
    const list = byType.get(reason) ?? []
    if (parts.length) list.push(parts.join(' ').toUpperCase())
    byType.set(reason, list)
  }
  return [...byType]
})
const time = (at: string) => new Date(at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const fmt = (value: string) => Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 6 })
const sum = (values: Counts) => Object.values(values).reduce((a,b) => a+b, 0)
const positions = (values: Counts) => Object.entries(values)
  .map(([c, qty]) => c + (qty > 0 ? ' 多 ' : ' 空 ') + Math.abs(qty) + ' 手').join('、') || '无持仓'
const explain = (values: Counts) => Object.entries(values)
  .map(([reason, count]) => (reasons[reason] ?? reason) + ' × ' + count).join('、') || '—'
const blocked = (values: Counts) => Object.entries(values).filter(([key]) => key.startsWith('BLOCKED:'))
  .map(([key, count]) => (reasons[key.slice(8)] ?? key.slice(8)) + ' × ' + count).join('、')

onScopeDispose(() => controller.abort())
onMounted(async () => {
  try {
    closed.value = await request.get<unknown, Archive>('/statistics-research/product-matrix/retired', { signal: controller.signal })
  } catch { if (!controller.signal.aborted) archiveError.value = true }
})
onMounted(async () => {
  try {
    const data = await request.get<unknown, { days: Day[] }>('/statistics-research/product-matrix/paper', { signal: controller.signal })
    if (!data?.days?.length) throw Error()
    regular.value = data.days
  } catch { if (!controller.signal.aborted) error.value = true }
})
</script>

<template>
  <section class="paper-review" aria-label="火天大有本地模拟复盘">
    <h3>五组模拟复盘</h3>
    <div class="research-subnav" aria-label="模拟账户分组">
      <button v-for="(name, id) in active" :key="id" type="button" :aria-pressed="selected === id" @click="choose(id)">{{ name }} · 在用</button>
      <button v-if="closed" type="button" :aria-pressed="archived" @click="choose('B_SECTOR')">B_SECTOR · 停用归档</button>
    </div>
    <p v-if="archiveError" role="status">停用账户归档不可用，请核查复盘原件。</p>
    <template v-if="closed">
      <p v-if="archived" class="paper-note">B_SECTOR 停用前最后记录（北京时间 {{ time(closed.sector_stop.at) }}） · {{ positions(closed.sector_stop.positions) }} · 累计成交 {{ closed.sector_stop.fills }} 笔。下表按所选交易日日结展示。</p>
      <div class="research-table-wrap">
        <table class="research-table" aria-label="停用共享账户归档">
          <thead><tr><th>火天 A + 苏冰 V5 · 已停用</th><th>初始本金</th><th>成交</th><th>持仓</th><th>日结</th></tr></thead>
          <tbody><tr v-for="(book, id) in closed.shared" :key="id">
            <th scope="row">{{ id }} · {{ id === 'CAP30' ? '30% 限开' : '不限开' }}</th>
            <td>{{ fmt(book.capital) }}</td><td>{{ book.fills }} 笔</td><td>{{ positions(book.positions) }}</td><td>未日结，不计收益</td>
          </tr></tbody>
        </table>
      </div>
    </template>
    <p v-if="error && !archived" role="status">日结快照缺失或核验未通过，暂时无法展示模拟账户数据。</p>
    <p v-else-if="!current || !account" role="status">正在读取本地模拟日结快照…</p>
    <template v-else>
      <div class="paper-toolbar">
        <h3>火天大有 · {{ archived ? 'B_SECTOR 历史日结' : 'A、B 本地模拟日结' }}</h3>
        <label>交易日
          <select v-model="index">
            <option v-for="(day, i) in history" :key="day.trading_day" :value="i">{{ day.trading_day }}</option>
          </select>
        </label>
        <span v-if="!archived" class="research-status" :data-status="verified ? 'SUCCEEDED' : 'FAILED'">
          {{ verified ? '计入配对样本' : '未计入配对样本' }}
        </span>
        <span v-if="archived">停用留档 · 不参与现行配对</span>
        <span v-else-if="current.pair">截至所选日 · 当前版本累计有效 {{ current.pair.cumulative }} 日 · 连续 {{ current.pair.consecutive }} 日</span>
        <span v-else>旧快照 · {{ history.length }} 个日结日</span>
      </div>
      <p class="research-muted">北京时间 {{ time(current.checked_at) }} 核验。仅列已结算的模拟账户，金额单位为元，不含后续夜盘。</p>
      <p v-if="!archived && current.pair?.sample_ready !== undefined" class="research-muted">
        连续期内完整开平 · A {{ current.accounts.A.streak_closed }} 笔 · B {{ current.accounts.B.streak_closed }} 笔。
        {{ current.pair.sample_ready ? '已达到首轮复核样本量' : '目标为新版连续 60 个有效配对日且每组至少 30 笔' }}。期前持仓与未平仓不计。
      </p>
      <p v-if="legacy" class="paper-note">旧版滑点已计入成交价，超出该分钟价格范围会导致未成交。此日无法验证新版独立扣费规则。</p>
      <p v-else-if="account.execution_boundary">北京时间 {{ time(account.execution_boundary) }} 起独立扣滑点。所选账户当日旧版成交 {{ account.fills_by_policy?.htdy_range_v1 ?? 0 }} 笔，新版成交 {{ account.fills_by_policy?.htdy_independent_cost_v2 ?? 0 }} 笔。</p>
      <div class="research-table-wrap">
        <table class="research-table" :aria-label="archived ? 'B_SECTOR 历史日结' : 'A、B 模拟账户日结'">
          <thead><tr><th>账户 · 选择查看品种</th><th>当日净变动</th><th>日结权益</th><th>保证金</th><th>可用资金</th><th>成交笔数</th><th>手续费</th><th>独立滑点</th></tr></thead>
          <tbody>
            <tr v-for="(name, id) in visible" :key="id" :class="{ chosen: selected === id }">
              <td><button type="button" class="research-text-button" :aria-pressed="selected === id" @click="choose(id)">{{ name }}</button></td>
              <td><strong>{{ fmt(current.accounts[id].daily_change) }}</strong></td><td>{{ fmt(current.accounts[id].closing_equity) }}</td>
              <td>{{ fmt(current.accounts[id].margin) }}</td><td>{{ fmt(current.accounts[id].available) }}</td>
              <td>{{ current.accounts[id].fills }}</td><td>{{ fmt(current.accounts[id].commission) }}</td>
              <td>{{ legacy ? '已计入价格' : fmt(current.accounts[id].execution_cost) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <details v-if="issues.length" class="paper-note">
        <summary>日结异常 {{ current.issues.length }} 项 · {{ issues.map(([key]) => reasons[key] ?? key).join('、') }}</summary>
        <p v-for="[key, paths] in issues" :key="key"><strong>{{ reasons[key] ?? key }}</strong> {{ paths.join('、') }}</p>
      </details>
      <h3>{{ labels[selected] }} · 六品种贡献</h3>
      <p class="research-muted">机会按已记录的多空信号计数，数据缺口内的信号未知。净贡献含换月旧合约的盈亏及费用，持仓按日结时的物理合约列示。</p>
      <div class="research-table-wrap">
        <table class="research-table" aria-label="品种持仓与净贡献">
          <thead><tr><th>当日主力</th><th>周期</th><th>期末持仓</th><th>净贡献</th><th>观察</th><th>多 / 空信号</th><th>成交</th><th>拒绝</th><th>未成交</th><th>过期</th></tr></thead>
          <tbody>
            <tr v-for="r in account.products" :key="r.contract">
              <td>{{ r.contract }}</td><td>{{ r.period }}</td><td>{{ positions(r.positions) }}</td><td>{{ fmt(r.net) }}</td>
              <td>{{ sum(r.observations) }}<small v-if="blocked(r.observations)"> · 阻断 {{ blocked(r.observations) }}</small></td>
              <td>{{ r.signals.buy ?? 0 }} / {{ r.signals.sell ?? 0 }}</td>
              <td>{{ r.fills }}</td><td>{{ explain(r.rejections) }}</td><td>{{ explain(r.no_fill) }}</td><td>{{ r.expired }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-for="(reason, contract) in account.fee_alerts" :key="contract" class="paper-note">手续费待复核 · {{ contract }} {{ reasons[reason] ?? reason }}</p>
      <details><summary>原账本日结序号 #{{ account.settlement_sequence }}</summary>
        <code>{{ account.policy_at_settlement }} · {{ account.settlement_digest }}</code>
      </details>
    </template>
  </section>
</template>

<style scoped>
.paper-review { display: grid; gap: 14px; min-width: 0; font-size: 13px; }
.paper-review p { line-height: 1.6; margin: 0; }
.paper-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
.paper-toolbar select { border: 1px solid var(--gy-border); background: var(--gy-bg-panel); color: inherit; padding: 5px; border-radius: 4px; }
.paper-note { padding: 8px 12px; border-inline-start: 3px solid var(--gy-status-warning); background: var(--gy-status-warning-soft); }
.chosen { background: var(--gy-status-info-soft); }
.paper-review .research-table td .research-text-button { margin: 0; }
.paper-review button[aria-pressed=true] { font-weight: 700; text-decoration: underline; text-underline-offset: 3px; }
summary { cursor: pointer; }
details[open] summary { margin-bottom: 6px; }
code { overflow-wrap: anywhere; }
</style>
