<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, shallowRef } from 'vue'
import request from '@/api/request'
import { formatBeijingInstant, formatDecimalText } from '@/utils/marketDisplay'

type Position = { contract: string; lots: number; price: string; expiry: string }
type Fill = { id: string; at: string; contract: string; side: 'B' | 'S'; price: string; lots: number; depth: number; cash: string }
type Account = {
  key: string; closed_groups: number; premium: string; equity: string; cash: string; realized: string
  fees: string; slippage: string; intraday_drawdown_pct: string; orders: number; fills: number
  positions: Record<string, Position>; alerts: string[]; recent: Fill[]
}
type Quote = { symbol: string; status: string; age?: number; delay_ms?: string; bid?: string; ask?: string; bv?: string; av?: string }
type Risk = {
  equity_bid: string | null; hold_new: string[]; warnings: string[]
  entries: Record<string, { contract: string; blocks: string[] }>
  checks: Record<string, { planned?: number; checked_lots: number; blocks: string[]; halved?: boolean; budget?: string }>
  exit_review: Record<string, { lots: number; expiry: string; issues: string[] }>
}
type View = {
  source: string; auto_order: boolean; broker_enabled: boolean; halted: boolean; start: string
  days: number; through: string | null; sha: string; accounts: Account[]
  streams: { product: string; status: string; updated?: string; count?: number; books?: Quote[] }[]
  intraday: { error?: string; at?: string; accounts?: Record<string, Risk> } | null
}
const names: Record<string, string> = { ma: '甲醇', p: '棕榈油', ag: '白银' }
const labels: Record<string, string> = {
  NOT_STARTED: '暂无订阅记录', WAITING: '等首笔报价', SUBSCRIBED: '已确认订阅', CONNECTING: '连接中',
  UNVERIFIED: '待核验', OUT_OF_SESSION: '已休市', STREAM_TIMEOUT: '心跳超时', STALE: '报价过期',
  NO_STREAM: '未接入订阅', LEASE_EXPIRED: '未按时续订', SUBSCRIPTION_PENDING: '等待合约确认',
  POSITION_RECHECK_REQUIRED: '旧仓变化需重新对账', LATE_INTENT: '核验请求迟到',
  NO_TIMELY_CHECK: '未取得委托时点核验', NO_STREAM_BOOK: '未收到订阅盘口', INSUFFICIENT_ASK_DEPTH: '卖一深度不足',
  SHARED_RESERVATION_REQUIRED: '多合约预算待核', TIME_INVALID: '核验超时', NOT_VISIBLE_BEFORE_ENTRY: '委托前不可见',
  NOT_DUE: '尚未到委托时点', ALREADY_HANDLED: '已处理', WINDOW_ELAPSED: '委托已过期', NOT_ADMITTED: '未获准入',
  NO_POST_ORDER_QUOTE: '无委托后报价', ONE_LOT_OVER_BUDGET: '不足一手', CASH_SHORTFALL: '可用资金不足',
  TOTAL_PREMIUM_LIMIT: '权利金超限', HOLIDAY: '长假限制', CHECK_UNVERIFIED: '执行核验异常',
  OK: '有效', INVALID_BOOK: '盘口无效', LIMIT: '触及限价', AMBIGUOUS_QUOTE: '同刻报价冲突',
  MANUAL_HALT: '手动暂停新仓', UNRECONCILED: '账本未核对', EXIT_REVIEW: '退出待核查',
  EXPIRY_NEAR: '临近到期', EXPIRY_UNRESOLVED: '到期未平', OVERNIGHT_EXPOSURE: '隔夜持仓',
  PREMIUM_ABOVE_10PCT: '权利金超过权益 10%', DATA_GAP: '行情缺口', EXIT_DEPTH: '买一深度不足',
}
const text = (code: string) => labels[code] ?? code
const alerts = (codes: string[]) => codes.map(text).join('、') || '—'
const money = (v: string) => formatDecimalText(v, { minimumFractionDigits: 2, maximumFractionDigits: 2, grouping: true })
const accountName = (key: string) => (key.startsWith('AG') ? '白银' : key[0]) + ' · ' + key.slice(-1) + ' 跳'
const data = shallowRef<View>()
const selected = ref('A1')
const current = computed(() => data.value?.accounts.find(a => a.key === selected.value))
const risk = computed(() => data.value?.intraday?.accounts?.[selected.value])
const loading = ref(false)
const failed = ref(false)
const controller = new AbortController()
let timer: ReturnType<typeof setInterval>
async function refresh() {
  if (loading.value) return
  loading.value = true
  try {
    const v = await request.get<unknown, View>('/simulations/option-paper', { signal: controller.signal })
    if (v.source !== 'OEB10_PAPER' || v.auto_order !== false || v.broker_enabled !== false
        || v.accounts.map(a => a.key).join(',') !== 'A1,A2,B1,B2,C1,C2,AG1,AG2') throw Error()
    data.value = v
    failed.value = false
  } catch {
    data.value = undefined
    failed.value = true
  } finally { loading.value = false }
}
onMounted(() => {
  void refresh()
  timer = setInterval(() => { if (!document.hidden) void refresh() }, 10000)
})
onScopeDispose(() => { clearInterval(timer); controller.abort() })
</script>

<template>
  <section class="sim-context" aria-label="期权前瞻状态">
    <div class="sim-line">
      <h2>临期期权买方 · 第十批</h2>
      <span class="sim-badge">仅模拟 · 实盘关闭</span>
      <strong v-if="data?.halted">已暂停新仓</strong>
      <span class="sim-spacer" />
      <button :disabled="loading" @click="refresh">刷新</button>
    </div>
    <p v-if="failed" role="alert">期权前瞻账本未能核验，暂不展示账户数值。</p>
    <p v-else-if="!data">正在核对期权模拟账户…</p>
    <p v-else>参数冻结于 {{ formatBeijingInstant(data.start, true) }} · {{ data.through ? '日结至 ' + data.through : '等待首个日结' }} · 已核对 {{ data.days }} 个交易日 · 账本 {{ data.sha.slice(0, 12) }}</p>
  </section>
  <template v-if="data && current">
    <section class="sim-panel" aria-label="期权账户对照">
      <h2>日结账户对照</h2>
      <p>每套独立起始 10 万元。单边 1 跳统计首 30 个完整平仓组，2 跳仅作压力对照。白银独立一手，各行不合计。</p>
      <div class="sim-table" tabindex="0">
        <table>
          <thead><tr><th>账户</th><th>已平组</th><th>权益（元）</th><th>现金</th><th>权利金</th><th>已平净额</th><th>手续费</th><th>滑点</th><th>盘中最大回撤</th><th>风险提示</th></tr></thead>
          <tbody><tr v-for="a in data.accounts" :key="a.key" :class="{ chosen: selected === a.key, silver: a.key === 'AG1' }">
            <td><button class="sim-link" :aria-pressed="selected === a.key" @click="selected = a.key">{{ accountName(a.key) }}</button></td>
            <td>{{ a.closed_groups }}{{ a.key.endsWith('1') ? ' / 30' : '' }}</td>
            <td>{{ money(a.equity) }}</td><td>{{ money(a.cash) }}</td><td>{{ money(a.premium) }}</td>
            <td>{{ money(a.realized) }}</td><td>{{ money(a.fees) }}</td><td>{{ money(a.slippage) }}</td>
            <td>{{ data.days ? money(a.intraday_drawdown_pct) + '%' : '—' }}</td><td>{{ alerts(a.alerts) }}</td>
          </tr></tbody>
        </table>
      </div>
    </section>
    <section class="sim-panel" aria-label="期权模拟明细">
      <h2>{{ accountName(selected) }} · 日结持仓和模拟成交</h2>
      <p>{{ current.orders }} 条开仓记录 · {{ current.fills }} 条成交明细（最多显示最近 50 条）</p>
      <p v-if="!Object.keys(current.positions).length">账本无未平仓。</p>
      <p v-for="(pos, id) in current.positions" :key="id">{{ pos.contract }} · {{ pos.lots }} 手 · 开仓价 {{ pos.price }} · 到期 {{ pos.expiry }}</p>
      <div v-if="current.recent.length" class="sim-table" tabindex="0"><table>
        <thead><tr><th>北京时间</th><th>策略腿</th><th>合约</th><th>方向</th><th>盘口价</th><th>手数 / 深度</th><th>成交后现金</th></tr></thead>
        <tbody><tr v-for="(f, i) in current.recent" :key="i"><td>{{ f.at }}</td><td>{{ f.id }}</td><td>{{ f.contract }}</td>
          <td>{{ f.side === 'B' ? '买开' : '卖平' }}</td><td>{{ f.price }}</td><td>{{ f.lots }} / {{ f.depth }}</td><td>{{ money(f.cash) }}</td></tr></tbody>
      </table></div>
    </section>
    <section class="sim-panel" aria-label="期权行情与风控">
      <h2>一档订阅与盘中风控</h2>
      <div class="sim-table"><table>
        <thead><tr><th>品种</th><th>连接</th><th>本次推送数</th><th>最近检查</th><th>合约 · 盘口状态 · 买一 / 卖一 · 接收延迟</th></tr></thead>
        <tbody><tr v-for="s in data.streams" :key="s.product">
          <td>{{ names[s.product] }}</td><td>{{ text(s.status) }}</td><td>{{ s.count ?? '—' }}</td><td>{{ s.updated ? formatBeijingInstant(s.updated, true) : '—' }}</td>
          <td><div v-for="q in s.books" :key="q.symbol">{{ q.symbol }} · {{ text(q.status) }}
            <template v-if="q.status === 'OK'">{{ q.bid }} × {{ q.bv }} / {{ q.ask }} × {{ q.av }} · {{ q.delay_ms }} ms · 报价距今 {{ q.age }} 秒</template>
          </div></td>
        </tr></tbody>
      </table></div>
      <p v-if="data.intraday?.error">盘中快照待核验。</p>
      <p v-else-if="!risk || !data.intraday?.at">当前账户暂无盘中风控快照。</p>
      <template v-else>
        <p>{{ accountName(selected) }} · 观察于 {{ formatBeijingInstant(data.intraday.at, true) }} · 当时买一估值 {{ risk.equity_bid === null ? '不可用' : money(risk.equity_bid) }} · 新仓限制 {{ alerts(risk.hold_new) }} · 提示 {{ alerts(risk.warnings) }}</p>
        <p v-for="(exit, code) in risk.exit_review" :key="code">{{ code }} 剩余 {{ exit.lots }} 手 · 到期 {{ exit.expiry }} · {{ alerts(exit.issues) }}</p>
        <p v-for="(entry, key) in risk.entries" :key="key">{{ entry.contract }} · {{ key }} · {{ alerts(entry.blocks) }}</p>
        <p v-for="(check, id) in risk.checks" :key="id">委托前检查 · {{ id }} · 同合约同刻共用预算
          <template v-if="check.budget">{{ money(check.budget) }} 元{{ check.halved ? '（连亏减半）' : '' }} · 核验手数 {{ check.checked_lots }} / {{ check.planned }}</template>
          · {{ alerts(check.blocks) }}（仅预检）</p>
      </template>
    </section>
  </template>
</template>

<style scoped>
.chosen { background: var(--gy-bg-selected); }
.silver td { border-top: 2px solid var(--gy-border-strong); }
</style>
