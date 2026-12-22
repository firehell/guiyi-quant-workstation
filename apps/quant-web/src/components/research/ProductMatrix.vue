<script setup lang="ts">
import '@/pages/workstation/researchCenter.css'
import { computed, onMounted, onScopeDispose, ref } from 'vue'
import { useRoute } from 'vue-router'
import SprintNine from './SprintNine.vue'
import SprintEight from './SprintEight.vue'
import PaperReview from './PaperReview.vue'
import request from '@/api/request'

const endpoint = '/statistics-research/product-matrix'
const tabs = { htdy: '火天大有 · 60m', subing: '苏冰历史研究', donchian: 'Donchian · 60m', portfolios: '共享资金', sprint8: '资金与成本复核', sprint9: '品种与因子检验', paper: '历史模拟复盘' }
const groups = { ht: '火天六品种', jm: '苏冰焦煤', both: '共同账户', risk: '共同账户 · 限开' }
const reasons: Record<string,string> = {
  INDEX_NOT_ADMITTED: '股指组合未获执行资格', LIMIT_ONLY: '仅支持限价委托', ORDER_RULES_UNVERIFIED: '委托规则待核实',
  ROLL_EXIT_UNFILLED: '换月平仓未成交', WARMUP: '预热不足', DONCHIAN_DATED_QUANTITY_LIMITS_MISSING: '缺历史手数限制',
  PLUS_COST_PROFILE_COVERAGE_MISSING: '缺费用或保证金依据', PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE: '缺当时可知的交易参数',
  POINT_IN_TIME_RANK1_EVIDENCE_MISSING: '缺当日主力映射证据',
}
type Row = {
  other_windows?: Row[]
  by_loss: {direction:string;role:string;count:number;amount:string}[]
  by_size: {lots:number;closed:number;open:number;closed_net:string;net:string}[]; quarters: Record<string, string>; mean_trade: string | null; payoff: string | null; profit_factor: string | null
  losses: number; worst_trade: string; loss_amount: string; longest_underwater: number; terminal_underwater: number
  peak_settlement_margin_pct: string; commission: string; order_reporting_fees:string; independent_slippage: string | null; top_share_pct: string | null
  submitted: number; no_fill: number
  product: string; ticks: number; strategy: string; status: string; reason?: string; assessment: string
  start: string; end: string; days: number; net_pnl: string; max_drawdown_pct: string; closed: number; open: number
  wins: number; without_best: string; loss_streak: number; first_half: string; second_half: string; run_id: string
  folds: { start: string; end: string; train_net: string; test_net: string }[]
}
type Portfolio = {
  capital: string; tick: string; group: keyof typeof groups; net: string; dd_pct: string; closed: string
  ht_net: string; jm_net: string; peak_margin_pct: string; rejected: string; commission: string; slippage: string; run_id: string
}
type Shared = {
  items: Portfolio[]
  curves: Record<string,string[]>
  affected: { baseline:string;target:string;capital:string;tick:string;contract:string;direction:string;signal_available_at:string;kind:string;target_rejection:string;base_net:string;target_net:string;delta:string }[]
  blocked: { group:keyof typeof groups; capital:string; tick:string; reason:string; at:string }[]
  attribution: { capital:string; tick:string; group:string; scope:string; net:string; closed:string; held_days:string; loss_days:string; rejected:string }[]
  comparison: { capital:string; tick:string; baseline:string; target:string; scope:string; avoided_n:string; avoided:string; missed_n:string; missed:string; new_net:string; matched_delta:string; delta:string }[]
  overlap: { capital:string; tick:string; group:string; both_held_days:string; both_loss_days:string; joint_loss:string; correlation:string }[]
}
type Detail = {
  run_id: string; days: { trading_day: string; equity: string; fees: string }[]
  fills: { trading_day: string; modeled_fill_at: string; native_fill_at:string; role:string; contract: string; direction: string; position_effect: string; price: string; quantity: number; fee: string }[]
}
const initialTab = useRoute().query.tab
const tab = ref<keyof typeof tabs>(initialTab === 'subing' || initialTab === 'paper' || initialTab === 'sprint8' || initialTab === 'sprint9' ? initialTab : 'htdy')
const rows = ref<Row[]>()
const portfolio = ref<Shared>()
const version = ref('v1')
function changeVersion() {
  portfolio.value = undefined
  return switchTab('portfolios')
}
const level = ref('1')
const profile = ref('risk')
const attribution = computed(() => portfolio.value?.attribution.filter(match))
const overlap = computed(() => portfolio.value?.overlap.find(match))
const changed = computed(() => portfolio.value?.affected.filter(r => r.capital===account.value && r.tick===level.value && r.target==='risk' && r.baseline==='both'))
const activeShared = computed(() => portfolio.value?.items.find(match))
const sharedPoints = computed(() => {
  const r = activeShared.value
  const curve = r && portfolio.value?.curves[r.run_id]
  return curve ? line([Number(account.value),...curve.map(Number)]) : ''
})
const impact = computed(() => portfolio.value?.comparison.find(r => r.capital===account.value && r.tick===level.value && r.scope==='ALL' && r.target==='risk' && r.baseline==='both'))
function match(r:{capital:string;tick:string;group:string}) {
  return r.capital===account.value && r.tick===level.value && r.group===profile.value
}
const account = ref('200000')
const product = ref('')
const filter = ref('')
const selected = ref<Row>()
const detail = ref<Detail>()
const error = ref(false)
const pError = ref(false)
const dError = ref(false)
const controller = new AbortController()
let child: AbortController | undefined
onScopeDispose(() => { controller.abort(); child?.abort() })
onMounted(async () => {
  try {
    const data = await request.get<unknown, { items: Row[] }>(endpoint, { signal: controller.signal })
    rows.value = data.items
  } catch { error.value = true }
})
async function switchTab(key: keyof typeof tabs) {
  tab.value = key
  selected.value = undefined
  filter.value = ''
  product.value = ''
  child?.abort()
  if (key === 'portfolios' && !portfolio.value) {
    pError.value = false
    const local = new AbortController()
    try {
      child = local
      const data = await request.get<unknown, Shared>(endpoint + (version.value==='v1'?'/portfolios':'/portfolios-v2'), { signal: local.signal })
      if (!local.signal.aborted) portfolio.value = data
    } catch { if (!local.signal.aborted) pError.value = true }
  }
}
const pairs = computed(() => {
  const series = (rows.value ?? []).filter(r => r.strategy === tab.value)
  const stress = new Map(series.filter(r => r.ticks === 2).map(r => [r.product, r]))
  return series.filter(r => r.ticks === 1).map(r => [r, stress.get(r.product)!])
})
const options = computed(() => [...new Set(pairs.value.map(pair => pair[0]!.assessment))])
const visible = computed(() => pairs.value.filter(([r]) => r && (!filter.value || r.assessment === filter.value)
  && r.product.includes(product.value.trim().toUpperCase())))
const other = computed(() => visible.value.flatMap(pair => pair[0]?.other_windows ?? []))
const complete = computed(() => pairs.value.filter(pair => pair.every(r => r.status === 'COMPLETED')).length)
const compare = computed(() => (portfolio.value?.items ?? []).filter(r => r.capital === account.value)
  .sort((a,b) => a.tick.localeCompare(b.tick) || Object.keys(groups).indexOf(a.group) - Object.keys(groups).indexOf(b.group)))
const fmt = (s: string) => Number(s).toLocaleString('zh-CN', { maximumFractionDigits: 2, minimumFractionDigits: 2 })
const optional = (s: string | null) => s == null ? '—' : fmt(s)
const pct = (s: string) => fmt(s) + '%'
const day = ref('')
const fills = computed(() => detail.value?.fills.filter(f => !day.value || f.trading_day === day.value))
async function open(row: Row) {
  child?.abort()
  const local = new AbortController()
  child = local
  selected.value = row
  detail.value = undefined
  day.value = ''
  dError.value = false
  try {
    const data = await request.get<unknown, Detail>(endpoint + '/' + row.run_id, { signal: local.signal })
    if (data.run_id !== row.run_id) throw Error()
    if (!local.signal.aborted) detail.value = data
  } catch { if (!local.signal.aborted) dError.value = true }
}
const points = computed(() => line([1000000, ...(detail.value?.days.map(d => Number(d.equity)) ?? [])]))
function line(equity: number[]) {
  const low = Math.min(...equity)
  const high = Math.max(...equity)
  return equity.map((v,i) => [i * 900 / (equity.length - 1), high === low ? 50 : 96 - 92 * (v-low)/(high-low)].join(',')).join(' ')
}
</script>

<template>
  <section class="research-stack matrix" aria-label="多品种研究">
    <div class="research-card">
      <header class="research-card-header"><h2>多品种研究</h2><small>{{ tab === 'paper' ? '本地模拟日结 · 元' : '回测中心 · 历史研究 · 元' }}</small></header>
      <div class="research-card-body">
        <div class="research-subnav">
          <button v-for="(label,key) in tabs" :key="key" type="button" :aria-current="tab === key ? 'page' : undefined" @click="switchTab(key)">{{ label }}</button>
        </div>
        <PaperReview v-if="tab === 'paper'" />
        <SprintNine v-else-if="tab === 'sprint9'" />
        <SprintEight v-else-if="tab === 'sprint8'" />
        <template v-else-if="tab === 'portfolios'">
          <p>2023-12-04 至 2026-03-31，561 个交易日。统一独立扣滑点，焦煤沿用 4 手。限开组仅在开仓预估保证金超 30% 时限制新增风险。持仓期间的实际占用可能超过 30%。</p>
          <label>执行版本 <select v-model="version" @change="changeVersion"><option value="v1">本批 v1 · 核查重试</option><option value="v2">复跑 v2 · 强制延后重试</option></select></label>　
          <label>初始资金 <select v-model="account"><option v-for="v in [10,20,50,100]" :key="v" :value="String(v*10000)">{{ v }} 万</option></select></label>
          <p v-if="pError" role="status">该版本暂无完整可核对的 32 项结果。</p>
          <p v-else-if="!portfolio">正在核对组合日结…</p>
          <div v-else class="research-table-wrap">
            <table class="research-table" aria-label="共享资金比较">
              <thead><tr><th>方案</th><th>单边跳</th><th>净损益</th><th>日结回撤</th><th>火天贡献</th><th>焦煤贡献</th><th>保证金峰值</th><th>限开次数</th><th>已平</th><th>手续费</th><th>滑点</th></tr></thead>
              <tbody><tr v-for="r in compare" :key="r.run_id"><td><details><summary>{{ groups[r.group] }}</summary><code>{{ r.run_id }}</code></details></td>
                <td>{{ r.tick }}</td><td>{{ fmt(r.net) }}</td><td>{{ pct(r.dd_pct) }}</td><td>{{ fmt(r.ht_net) }}</td><td>{{ fmt(r.jm_net) }}</td>
                <td>{{ pct(r.peak_margin_pct) }}</td><td>{{ r.rejected }}</td><td>{{ r.closed }}</td><td>{{ fmt(r.commission) }}</td><td>{{ fmt(r.slippage) }}</td>
              </tr></tbody>
            </table>
          </div>
          <template v-if="portfolio">
            <p v-for="b in portfolio.blocked.filter(x => x.capital === account)" :key="b.group+b.tick" role="status">
              {{ groups[b.group] }} · {{ b.tick }} 跳在 {{ b.at }} 受阻，{{ b.reason.includes('CASH_OR_MARGIN') ? '资金或保证金检查未通过' : b.reason }}，无完整收益。
            </p>
            <h3>共同账户归因</h3>
            <div class="tools">
              <label>单边滑点 <select v-model="level"><option value="1">1 跳</option><option value="2">2 跳</option></select></label>
              <label>账户 <select v-model="profile"><option value="risk">30% 限开</option><option value="both">不另限开</option></select></label>
            </div>
            <template v-if="activeShared && sharedPoints">
              <svg viewBox="0 0 900 100" role="img" aria-label="共享账户日结权益走势"><polyline :points="sharedPoints" fill="none" stroke="currentColor" stroke-width="2" /></svg>
              <div class="research-between"><small>2023-12-04　{{ fmt(account) }} 元</small><small>2026-03-31　{{ fmt(portfolio.curves[activeShared.run_id]!.at(-1)!) }} 元</small></div>
            </template>
            <p v-if="overlap">共同持仓 {{ overlap.both_held_days }} 日　同时亏损 {{ overlap.both_loss_days }} 日（合计 {{ fmt(overlap.joint_loss) }} 元）　日贡献相关系数 {{ overlap.correlation ? fmt(overlap.correlation) : '—' }}</p>
            <p v-if="impact">同本金、同滑点下，限开相对不限开避亏 {{ impact.avoided_n }} 笔 {{ fmt(impact.avoided) }}，错失 {{ impact.missed_n }} 笔 {{ fmt(impact.missed) }}，保留交易变化 {{ fmt(impact.matched_delta) }}，新增交易 {{ fmt(impact.new_net) }}，净差 {{ fmt(impact.delta) }}。</p>
            <details v-if="changed?.length">
              <summary>查看限开前后 {{ changed.length }} 笔变化（含期末盯市）</summary>
              <p>只列实际成交发生变化的交易。两组均未成交的信号不进入本表，限开次数包含这些信号。</p>
              <div class="research-table-wrap tape"><table class="research-table" aria-label="限开交易差异">
                <thead><tr><th>信号可知时刻</th><th>合约</th><th>方向</th><th>变化</th><th>不限开</th><th>限开</th><th>净差</th></tr></thead>
                <tbody><tr v-for="(r,i) in changed" :key="i"><td>{{ r.signal_available_at }}</td><td>{{ r.contract }}</td><td>{{ r.direction === 'LONG' ? '多' : '空' }}</td>
                  <td>{{ r.target_rejection ? '保证金限开' : r.kind === 'new' ? '新增' : r.kind === 'changed' ? '成交变化' : '未再出现' }}</td>
                  <td>{{ optional(r.base_net || null) }}</td><td>{{ optional(r.target_net || null) }}</td><td>{{ fmt(r.delta) }}</td>
                </tr></tbody>
              </table></div>
            </details>
            <div v-if="overlap" class="research-table-wrap"><table class="research-table" aria-label="共同账户贡献">
              <thead><tr><th>品种 / 合计</th><th>净贡献</th><th>已平</th><th>持仓日</th><th>亏损日</th><th>限开次数</th></tr></thead>
              <tbody><tr v-for="r in attribution" :key="r.scope"><th>{{ r.scope === 'HT' ? '火天合计' : r.scope === 'ALL' ? '全账户' : r.scope }}</th><td>{{ fmt(r.net) }}</td><td>{{ r.closed }}</td><td>{{ r.held_days }}</td><td>{{ r.loss_days }}</td><td>{{ r.rejected }}</td></tr></tbody>
            </table></div>
            <p v-else>该账户未完成，无法核算贡献。</p>
          </template>
        </template>
        <template v-else>
          <p>每户 100 万，单边 1 跳主检、2 跳压力。各账户独立核算，不同日期及执行规则分开看。点击净损益查原始成交与日结。</p>
          <p class="research-muted">{{ tab === 'htdy' ? '仅使用当时最近 32 根完成线的末端，滑点独立扣费。' : tab === 'subing' ? 'V5 是已归档的 15 分钟独立账户研究。结果不计入现役共享 Paper。分批平仓按开仓成交合并，多晶硅单列窗口，滑点计入成交价。' : '双向 20/10，12 日短窗仅核验执行流程。滑点计入成交价。' }}</p>
          <details><summary>评价口径与批量重算</summary>
            <p>优先复验要求两档都盈利、各平仓至少 30 笔、去掉最大盈利后仍为正且前后半段均盈利。已见样本只能用于筛选。缺证不计为零。</p>
            <p>在开发仓库运行以下命令，一次处理三套策略的全部 43 个品种。苏冰 V5 只复核已归档的研究账户。此页只读。</p>
            <code class="command">services/quant-api/.venv/bin/python scripts/run_strategy_batch.py</code>
          </details>
          <p v-if="error" role="status">完整研究结果尚不可读，未展示未经核验的账户。</p>
          <p v-else-if="!rows">正在读取研究结果…</p>
          <div v-else class="tools">
            <strong>两档完成 {{ complete }} / {{ pairs.length }}</strong>
            <label>品种 <input v-model="product" type="search" placeholder="输入代码" @input="selected = undefined" /></label>
            <label>评价 <select v-model="filter" @change="selected = undefined"><option value="">全部</option><option v-for="o in options" :key="o">{{ o }}</option></select></label>
            <small>显示 {{ visible.length }} 个</small>
          </div>
        </template>
      </div>
    </div>
    <div v-if="tab === 'htdy' && other.length" class="research-card research-card-body">
      <strong>多晶硅 · 另列重叠窗口，不进入三年对比</strong>
      <div class="tools"><button class="research-text-button" v-for="r in other" :key="r.run_id" @click="open(r)">{{ r.days }} 日 · {{ r.ticks }} 跳　{{ fmt(r.net_pnl) }}</button></div>
    </div>
    <section v-if="selected" class="research-card">
      <header class="research-card-header"><h2>{{ selected.product }} · 单边 {{ selected.ticks }} 跳</h2>
        <button class="research-button" @click="selected = undefined; child?.abort()">收起</button>
      </header>
      <div class="research-card-body">
        <p v-if="dError" role="alert">原始 Run 缺失或校验失败。</p>
        <template v-else-if="detail">
          <small>Run {{ detail.run_id }}</small>
          <p>前半段 {{ fmt(selected.first_half) }}　后半段 {{ fmt(selected.second_half) }}　扣除最大盈利后 {{ fmt(selected.without_best) }}（静态）　最长连亏 {{ selected.loss_streak }} 笔</p>
          <p>平仓均值 {{ optional(selected.mean_trade) }}<small v-if="Number(selected.order_reporting_fees)">（逐笔指标未分摊申报费，账户已扣除）</small>　平均盈亏比 {{ optional(selected.payoff) }}　盈利因子 {{ optional(selected.profit_factor) }}　最大盈利占总盈利 {{ selected.top_share_pct == null ? '—' : pct(selected.top_share_pct) }}</p>
          <p>亏损 {{ selected.losses }} 笔，合计 {{ fmt(selected.loss_amount) }}　单笔最差亏损 {{ fmt(selected.worst_trade) }}　最长未收复 {{ selected.longest_underwater }} 日，期末 {{ selected.terminal_underwater }} 日</p>
          <p>日结保证金峰值 {{ pct(selected.peak_settlement_margin_pct) }}　手续费 {{ fmt(selected.commission) }}　申报费 {{ fmt(selected.order_reporting_fees) }}　独立滑点费用 {{ optional(selected.independent_slippage) }}　未成交委托 {{ selected.no_fill }} / {{ selected.submitted }}</p>
          <div class="tools"><strong>按开仓手数</strong><span v-for="b in selected.by_size" :key="b.lots">{{ b.lots }} 手 · 已平 {{ b.closed }} 笔 {{ fmt(b.closed_net) }} 元，未平 {{ b.open }} 笔</span></div>
          <details v-if="selected.by_loss?.length"><summary>亏损按方向和最终退出动作分组（含前期减仓）</summary>
            <div v-for="b in selected.by_loss" :key="b.direction+b.role">{{ b.direction === 'LONG' ? '多' : '空' }} · {{ b.role }}　{{ b.count }} 笔　{{ fmt(b.amount) }} 元</div>
          </details>
          <details><summary>按季度查看净变动</summary><div class="tools"><span v-for="(v,k) in selected.quarters" :key="k">{{ k }}　{{ fmt(v) }}</span></div></details>
          <svg viewBox="0 0 900 100" role="img" aria-label="日结权益走势"><polyline :points="points" fill="none" stroke="currentColor" stroke-width="2" /></svg>
          <div class="research-between"><small>{{ selected.start }} · 100 万</small><small>{{ selected.end }} · {{ fmt(detail.days.at(-1)!.equity) }}</small></div>
          <p v-if="selected.folds.length">滚动观察 · 每段 121 日净变动（已见样本）</p>
          <div v-for="f in selected.folds" :key="f.start">{{ f.start }} 至 {{ f.end }}　{{ fmt(f.test_net) }}</div>
          <p><label>交易日 <select v-model="day"><option value="">全部</option><option v-for="d in detail.days" :key="d.trading_day" :value="d.trading_day">{{ d.trading_day }}　权益 {{ fmt(d.equity) }}　费用 {{ fmt(d.fees) }}</option></select></label>　{{ fills?.length }} 条成交</p>
          <div class="research-table-wrap tape">
            <table class="research-table" aria-label="回测成交明细"><thead><tr><th>模拟成交时刻</th><th>引擎记账时刻</th><th>用途</th><th>实月</th><th>方向</th><th>开平</th><th>手数</th><th>成交价</th><th>费用</th></tr></thead>
              <tbody><tr v-for="(f,i) in fills" :key="i"><td>{{ f.modeled_fill_at }}</td><td>{{ f.native_fill_at }}</td><td>{{ f.role }}</td><td>{{ f.contract }}</td><td>{{ f.direction }}</td><td>{{ f.position_effect }}</td><td>{{ f.quantity }}</td><td>{{ f.price }}</td><td>{{ fmt(f.fee) }}</td></tr></tbody>
            </table>
          </div>
        </template>
        <p v-else>核验原始账户中…</p>
      </div>
    </section>
    <div v-if="tab !== 'portfolios' && tab !== 'paper' && tab !== 'sprint8' && tab !== 'sprint9' && rows" class="research-card research-table-wrap grid">
      <table class="research-table" aria-label="品种两档对照">
        <thead><tr><th>品种</th><th>评价</th><th>研究窗口</th><template v-for="n in [1,2]" :key="n"><th>{{ n }} 跳净损益</th><th>日结回撤</th><th>已平 / 未平</th></template></tr></thead>
        <tbody><tr v-for="pair in visible" :key="pair[0]!.product">
          <th>{{ pair[0]!.product }}</th><td>{{ pair[0]!.assessment }}<small v-if="pair[0]!.by_size?.length > 1"> · 手数有变化</small></td>
          <td>{{ pair[0]!.start ? pair[0]!.start + ' 至 ' + pair[0]!.end : '—' }}</td>
          <template v-for="r in pair" :key="r.ticks">
            <template v-if="r.status === 'COMPLETED'"><td><button class="research-text-button" @click="open(r)">{{ fmt(r.net_pnl) }}</button></td>
              <td>{{ pct(r.max_drawdown_pct) }}</td><td>{{ r.closed }} / {{ r.open }}</td></template>
            <td v-else colspan="3" class="research-muted research-wrap" :title="r.reason">{{ reasons[r.reason ?? ''] ?? r.reason }}</td>
          </template>
        </tr></tbody>
      </table>
    </div>
  </section>
</template>
<style scoped>
.matrix { font-size: 13px; min-width: 0; overflow-wrap: anywhere; }
.tools { display: flex; align-items: center; flex-wrap: wrap; gap: 14px; }
input, select { padding: 6px 8px; color: inherit; background: var(--gy-bg-panel); border: 1px solid var(--gy-border); border-radius: 5px; }
input { width: 110px; }
.grid { overflow: auto; max-height: 66vh; }
.tape { max-height: 240px; }
thead th { position: sticky; top: 0; z-index: 1; }
td, th { text-align: right; }
td:first-child, th:first-child, td:nth-child(2), th:nth-child(2) { text-align: left; }
svg { width: 100%; max-height: 165px; color: var(--gy-link); }
code { display: block; white-space: normal; max-width: 180px; }
.command { max-width: 100%; user-select: all; }
summary { cursor: pointer; }
</style>
