<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { forwardGroups, readHtdyPaper, type HtdyPaperAccount } from '@/api/simulationCenter'
import FourComparison from './FourComparison.vue'
import ReturnCurveSvg from '@/components/charts/ReturnCurveSvg.vue'
import { formatBeijingInstant, formatDecimalText, formatMarketPercent } from '@/utils/marketDisplay'
import { returnCurveLayout } from '@/utils/returnCurveLayout'
import { htdyPaperLink } from '@/utils/workstationNavigation'
import { isJournalDay } from '@/utils/journalRoutes'
import { color, htdyCurrent, htdyReview, htdyStatus, htdyValuation, isFourAccount, money, runtimeLabels, valuationLabels } from './paperSnapshot'

const props = defineProps<{ view: string }>()
const route = useRoute()
const effects = { open: '开仓', close_today: '平今', close: '平昨' }
const group = computed(() => forwardGroups.find(g => g === (route.query.account === undefined ? 'FOUR644' : route.query.account)))
const snapshot = shallowRef<HtdyPaperAccount>()
const loading = ref(false)
const failed = ref(false)
const refresh = ref(0)
const comparisonKey = computed(() => JSON.stringify([snapshot.value?.run_id, snapshot.value?.capital, refresh.value]))
const poll = ref(0)
const now = ref(Date.now())
let nextRefresh = Date.now() + 10_000
function checkAccount() {
  now.value = Date.now()
  if (document.hidden || !group.value || loading.value || now.value < nextRefresh) return
  nextRefresh = now.value + 10_000
  poll.value++
}
const tick = window.setInterval(checkAccount, 1000)
document.addEventListener('visibilitychange', checkAccount)
onScopeDispose(() => {
  window.clearInterval(tick)
  document.removeEventListener('visibilitychange', checkAccount)
})
const offset = ref<number>()
const cursor = computed(() => props.view === 'fills' ? offset.value : undefined)
watch([group, () => props.view, refresh], () => { offset.value = undefined }, { flush: 'sync' })
watch([group, cursor, refresh, poll], async ([account, before, , revision], previous, cleanup) => {
  const abort = new AbortController()
  cleanup(() => abort.abort())
  const priorRun = snapshot.value?.run_id
  if (!account || revision === previous[3]) snapshot.value = undefined
  failed.value = false
  loading.value = !!account
  if (!account) return
  try {
    const result = await readHtdyPaper(account, AbortSignal.any([abort.signal, AbortSignal.timeout(20_000)]), before)
    if (abort.signal.aborted) return
    if (!isFourAccount(result) || result.account !== account
      || (before && (result.run_id !== priorRun || result.fills.some(fill => fill.sequence >= before)))) throw Error()
    now.value = Date.now()
    snapshot.value = result
  } catch {
    if (!abort.signal.aborted) {
      failed.value = true
      snapshot.value = undefined
    }
  } finally {
    if (!abort.signal.aborted) loading.value = false
  }
}, { immediate: true })

function pct(value?: string | null) {
  return value == null ? '—' : formatDecimalText(value, { minimumFractionDigits: 4, maximumFractionDigits: 4 }) + '%'
}
const runtimeStatus = computed(() => snapshot.value ? htdyStatus(snapshot.value, now.value) : 'UNKNOWN')
const current = computed(() => htdyCurrent(runtimeStatus.value))
const metrics = computed(() => snapshot.value && htdyValuation(snapshot.value))
const dayNet = computed(() => metrics.value && isJournalDay(snapshot.value?.trading_day) ? snapshot.value.day_net : null)
const fills = computed(() => {
  const row = snapshot.value
  if (!row) return []
  return (props.view === 'overview' ? row.fills.slice(0, 5) : row.fills)
    .map(fill => ({ ...fill, review: htdyReview(row, fill) }))
})
const marks = computed(() => [...new Set(snapshot.value?.positions.map(p => p.mark_at).filter(Boolean))])
const performance = computed(() => snapshot.value?.settlements ?? [])
const curve = computed(() => returnCurveLayout(performance.value.map(row => ({
  value: Number(row.net), date: row.day, position: Date.parse(row.day), segment: snapshot.value!.run_id,
})), { areaBaseline: 'zero', headroom: 1.08, valueUnit: 'currency' }))
</script>

<template>
  <section class="sim-context" aria-label="账户来源与快照">
    <div class="sim-line">
      <small v-if="group">四品种 6/4/4 · FOUR644 · 独立模拟账本</small>
      <nav v-else class="sim-segments" aria-label="本地 Paper 账户">
        <RouterLink :to="htdyPaperLink()">四品种 6/4/4</RouterLink>
      </nav>
      <span class="sim-spacer"></span>
      <RouterLink v-if="view === 'comparison'" :to="htdyPaperLink('performance')">返回绩效</RouterLink>
      <RouterLink v-else-if="group && view === 'overview'" :to="htdyPaperLink('comparison')">同期对比</RouterLink>
      <button type="button" :disabled="loading || !group" @click="refresh++">刷新</button>
    </div>
    <dl v-if="snapshot" class="sim-snapshot">
      <div><dt>交易日</dt><dd>{{ snapshot.trading_day ?? '尚未开始' }}{{ snapshot.execution_transition_day ? ' · 撮合切换日，不计入配对样本' : snapshot.partial_day ? ' · 启动日未覆盖全天' : '' }}</dd></div>
      <div><dt>权益口径</dt><dd>{{ metrics ? valuationLabels[snapshot.valuation] : '估值待核验' }}
        <template v-if="marks.length === 1"> · {{ formatBeijingInstant(marks[0]) }}</template>
        <template v-else-if="marks.length > 1"> · 各合约时点见持仓</template>
      </dd></div>
      <div><dt>运行状态</dt><dd>{{ runtimeLabels[runtimeStatus] }}</dd></div>
      <div><dt>最近心跳</dt><dd>{{ formatBeijingInstant(snapshot.runtime?.heartbeat_at, true) }}</dd></div>
      <div><dt>未决动作</dt><dd>{{ snapshot.pending ?? '—' }}</dd></div>
    </dl>
    <details v-if="snapshot" class="paper-context">
      <summary>风控与账户依据</summary>
      <p>菜油、花生、尿素动态上限 6、4、4 手，苯乙烯按合约最低量。全部 60 分钟，独立前向验证。</p>
      <dl class="sim-snapshot">
        <div><dt>开仓保证金上限</dt><dd>{{ formatMarketPercent(snapshot.margin_cap, 'ratio') }}</dd></div>
        <div><dt>冻结资金</dt><dd>{{ money(snapshot.frozen) }}</dd></div>
        <div><dt>累计拒绝 / 保证金拒绝</dt><dd>{{ snapshot.rejected ?? '—' }} / {{ snapshot.margin_rejections ?? '—' }}</dd></div>
        <div><dt>交易参数就绪</dt><dd>{{ snapshot.runtime?.ready == null ? '—' : snapshot.runtime.ready + ' / 4' }}</dd></div>
        <div><dt>有效日结</dt><dd>{{ snapshot.paired_days ?? '—' }} 天</dd></div>
        <div><dt>读取时间</dt><dd>{{ formatBeijingInstant(snapshot.observed_at, true) }}</dd></div>
      </dl>
      <p>运行编号 {{ snapshot.run_id }} · 启动于 {{ formatBeijingInstant(snapshot.activated, true) }} · 最近账本事件 {{ formatBeijingInstant(snapshot.last_command_at, true) }}</p>
    </details>
  </section>
  <p v-if="!group" class="sim-warning" role="alert">{{ ['A', 'B', 'B_SECTOR', 'CAP30', 'UNCAPPED'].includes(String(route.query.account)) ? '该本地 Paper 账户已封存。' : '未知的本地 Paper 账户。' }} 请选择四品种 6/4/4 查看当前账户。</p>
  <p v-else-if="failed" class="sim-warning" role="alert">火天大有 {{ group }} 账本无法读取或核验，请刷新重试。</p>
  <p v-else-if="loading && !snapshot" role="status">正在核验 {{ group }} 账本…</p>
  <template v-else-if="snapshot">
    <p v-if="!current" class="sim-warning" role="status">运行状态需核对，仅展示最近的账本快照。</p>
    <FourComparison v-if="view === 'comparison' && group === 'FOUR644'" :key="comparisonKey" :account="snapshot" />
    <template v-else>
    <p v-if="!metrics" class="sim-warning" role="status">账户估值待核验，暂不计算当前权益与收益。</p>
    <dl class="sim-metrics" aria-label="Paper 账户摘要">
      <div><dt>账户权益</dt><dd>{{ money(metrics?.equity) }}</dd><small>初始 {{ money(snapshot.capital) }}</small></div>
      <div><dt>日内净损益</dt><dd :class="color(dayNet)">{{ money(dayNet) }}</dd><small>{{ dayNet == null ? '待核验' : '按账本交易日' }}</small></div>
      <div><dt>保证金占用</dt><dd>{{ money(metrics?.margin) }}</dd><small>持仓 {{ snapshot.positions.length }} 个合约</small></div>
      <div><dt>累计净收益</dt><dd :class="color(metrics?.net)">{{ money(metrics?.net) }}</dd><small>{{ pct(metrics?.return_pct) }}</small></div>
      <div><dt>浮动盈亏</dt><dd :class="color(metrics?.floating)">{{ money(metrics?.floating) }}</dd><small>按持仓成本基准</small></div>
    </dl>
    <p v-if="view === 'performance' || view === 'fills'">累计成交 {{ snapshot.fill_count ?? '—' }} 笔 · 平仓 {{ snapshot.closed ?? '—' }} 笔 ·
      累计手续费 {{ money(snapshot.execution_policy === 'htdy_independent_cost_v2' ? snapshot.commission : snapshot.commission ?? snapshot.fees) }}
      <template v-if="snapshot.execution_policy === 'htdy_independent_cost_v2'"> · 累计独立滑点 {{ money(snapshot.execution_cost) }}</template>
      <small> · 净收益已计手续费与滑点，历史价内滑点不重复扣费。</small>
    </p>
    <section v-if="view === 'overview' || view === 'positions'" class="sim-panel">
      <div class="sim-panel-head"><h2>{{ current ? '当前持仓' : '账本持仓' }}</h2>
        <RouterLink v-if="view === 'overview'" :to="htdyPaperLink('positions')">持仓明细</RouterLink>
      </div>
      <p v-if="!snapshot.positions.length">{{ current ? '当前空仓。' : '账本快照为空仓。' }}</p>
      <div v-else class="sim-table" tabindex="0" role="region" aria-label="Paper 持仓">
        <table>
          <thead><tr><th>合约</th><th>方向</th><th>手数</th><th>开仓交易日</th><th>成本基准</th><th>估值价</th><th>浮动盈亏</th><th>估值时点</th></tr></thead>
          <tbody><tr v-for="p in snapshot.positions" :key="p.contract">
            <td>{{ p.contract }}</td><td>{{ p.signed_quantity > 0 ? '多' : '空' }}</td><td>{{ Math.abs(p.signed_quantity) }}</td>
            <td>{{ p.entered }}</td><td>{{ p.basis }}</td><td>{{ metrics ? p.mark ?? '—' : '—' }}</td><td :class="color(p.floating)">{{ money(metrics ? p.floating : null) }}</td>
            <td>{{ p.mark_at ? formatBeijingInstant(p.mark_at) : snapshot.valuation === 'SETTLEMENT' ? '当日日结' : '待核验' }}</td>
          </tr></tbody>
        </table>
      </div>
      <small v-if="snapshot.positions.length">新仓以开仓价为基准，日结后改用结算价。分钟估值按各合约最近留存的已完成分钟计算。</small>
    </section>
    <section v-if="view === 'overview' || view === 'fills'" class="sim-panel">
      <div class="sim-panel-head">
        <h2>{{ view === 'overview' ? '最近成交' : '模拟成交' }}</h2>
        <RouterLink v-if="view === 'overview'" :to="{ query: { ...route.query, view: 'fills' } }">全部成交（{{ snapshot.fill_count }}）</RouterLink>
        <button v-else-if="cursor" type="button" @click="offset = undefined">回到最新</button>
      </div>
      <p v-if="!snapshot.fills.length">{{ snapshot.fill_count === 0 ? '暂无模拟成交。' : '该页成交待核验。' }}</p>
      <div v-else class="sim-table" tabindex="0" role="region" aria-label="Paper 成交">
        <table>
          <thead><tr><th>成交时间（北京）</th><th>交易日</th><th>合约</th><th>买卖 · 开平</th><th>手数</th><th>成交价</th><th>手续费</th><th>滑点</th><th>成交依据</th><th>复盘</th></tr></thead>
          <tbody><tr v-for="f in fills" :key="f.sequence">
            <td :title="'确认时间 ' + formatBeijingInstant(f.known_at, true)">{{ formatBeijingInstant(f.fill_at, true).slice(0, 19) }}</td>
            <td>{{ f.trading_day }}</td><td>{{ f.contract }}</td><td>{{ f.signed_quantity > 0 ? '买入' : '卖出' }} · {{ effects[f.effect] }}</td>
            <td>{{ Math.abs(f.signed_quantity) }}</td><td>{{ f.price }}</td>
            <td>{{ money(f.execution_policy === 'htdy_independent_cost_v2' ? f.commission : f.commission ?? f.fee) }}</td>
            <td>{{ f.execution_policy === 'htdy_independent_cost_v2' ? money(f.execution_cost) : '已计入成交价' }}</td>
            <td><details><summary>账本 #{{ f.sequence }}</summary>
              <p>确认于 {{ formatBeijingInstant(f.known_at, true) }}</p>
              <p>{{ f.role === 'ROLL_CLOSE' ? '换月平仓' : '信号编号 ' + (f.signal ?? '待核验') }}</p>
              <p>账本费用 {{ money(f.fee) }}{{ f.execution_policy === 'htdy_independent_cost_v2' ? '（含独立滑点）' : '' }}</p>
            </details></td>
            <td><RouterLink v-if="f.review" :to="f.review">逐笔复盘</RouterLink><span v-else>身份待核验</span></td>
          </tr></tbody>
        </table>
      </div>
      <button v-if="view === 'fills' && snapshot.next_before" type="button" @click="offset = snapshot.next_before">更早成交</button>
    </section>
    <FourComparison v-if="view === 'performance'" :key="comparisonKey" :account="snapshot" compact />
    <section v-if="view === 'performance'" class="sim-panel sim-chart">
      <h2>日结累计净收益</h2>
      <p>以 {{ money(snapshot.capital) }} 为起点，累计净收益等于账户权益减初始资金。图表仅含最近 60 个已日结交易日，启动日和缺口日的账本收益保留，单独标注样本资格。</p>
      <p v-if="!performance.length" role="status">尚无日结记录。</p>
      <template v-else>
        <ReturnCurveSvg v-if="performance.length > 1" :plot="curve" label="日结累计净收益曲线" area zero-line />
        <div class="sim-table" tabindex="0" role="region" aria-label="Paper 日结">
          <table><thead><tr><th>交易日</th><th>结算权益</th><th>累计净收益</th><th>累计收益率</th><th>配对样本</th></tr></thead>
            <tbody><tr v-for="row in performance.slice().reverse()" :key="row.day">
              <td>{{ row.day }}</td><td>{{ money(row.equity) }}</td><td :class="color(row.net)">{{ money(row.net) }}</td><td>{{ pct(row.return_pct) }}</td><td>{{ row.qualified ? '已计入' : '未计入' }}</td>
            </tr></tbody>
          </table>
        </div>
      </template>
    </section>
    </template>
  </template>
</template>
