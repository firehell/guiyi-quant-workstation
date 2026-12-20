<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { forwardGroups, readHtdyPaper, type HtdyPaperAccount } from '@/api/simulationCenter'
import FourComparison from './FourComparison.vue'
import ReturnCurveSvg from '@/components/charts/ReturnCurveSvg.vue'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { returnCurveLayout } from '@/utils/returnCurveLayout'

const props = defineProps<{ view: string }>()
const route = useRoute()
const tabs = [['overview', '账户概览'], ['positions', '持仓'], ['fills', '成交'], ['performance', '绩效']] as const
const labels = { INITIAL: '初始资金', SETTLEMENT: '账本日结', LEDGER: '账本余额', MINUTE: '分钟估算', MISSING: '估值待核验' }
const runtimeLabels: Record<string, string> = {
  RUNNING: '运行中', RUNNING_WAITING_DAY_SESSION: '等待日盘', RUNNING_PARTIAL: '部分品种就绪',
  OBSERVING_TERMS_BLOCKED: '交易参数未就绪', WAITING_SETTLEMENT: '等待结算', SETTLED: '当日已结算',
  RUNNING_ROLL_PENDING: '等待换月', STOPPED: '已停止', BLOCKED: '运行受阻', STALE: '心跳已超时',
  UNKNOWN: '运行状态待核验',
}
const effects = { open: '开仓', close_today: '平今', close: '平昨' }
const group = computed(() => forwardGroups.find(g => g === (route.query.account ?? 'A')))
const snapshot = shallowRef<HtdyPaperAccount>()
const loading = ref(false)
const failed = ref(false)
const refresh = ref(0)
const offset = ref<number>()
const cursor = computed(() => props.view === 'fills' ? offset.value : undefined)
watch([group, () => props.view, refresh], () => { offset.value = undefined }, { flush: 'sync' })
watch([group, cursor, refresh], async ([account, before], _, cleanup) => {
  const abort = new AbortController()
  cleanup(() => abort.abort())
  const priorRun = snapshot.value?.run_id
  snapshot.value = undefined
  failed.value = false
  loading.value = !!account
  if (!account) return
  try {
    const result = await readHtdyPaper(account, abort.signal, before)
    if (abort.signal.aborted) return
    if (result.source !== 'HTDY_LOCAL_PAPER' || result.account !== account || !result.run_id
      || (before && result.run_id !== priorRun)) throw Error()
    snapshot.value = result
  } catch {
    if (!abort.signal.aborted) failed.value = true
  } finally {
    if (!abort.signal.aborted) loading.value = false
  }
}, { immediate: true })

const moneyFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
function money(value?: string | null) { return value == null ? '—' : '¥ ' + moneyFormat.format(Number(value)) }
function pct(value?: string | null) { return value == null ? '—' : Number(value).toFixed(4) + '%' }
function color(value?: string | null) { return Number(value) > 0 ? 'sim-gain' : Number(value) < 0 ? 'sim-loss' : '' }
const metrics = computed(() => snapshot.value?.metrics)
const marks = computed(() => [...new Set(snapshot.value?.positions.map(p => p.mark_at).filter(Boolean))])
const performance = computed(() => snapshot.value?.settlements ?? [])
const curve = computed(() => returnCurveLayout(performance.value.map(row => ({
  value: Number(row.net), date: row.day, position: Date.parse(row.day), segment: snapshot.value!.run_id,
})), { areaBaseline: 'zero', headroom: 1.08, valueUnit: 'currency' }))
</script>

<template>
  <nav class="sim-tabs" aria-label="模拟交易中心导航">
    <RouterLink v-for="[key, label] in tabs" :key="key"
      :to="{ query: { ...route.query, view: key === 'overview' ? undefined : key } }"
      :aria-current="view === key ? 'page' : undefined">{{ label }}</RouterLink>
    <RouterLink v-if="group === 'FOUR644'" :to="{ query: { ...route.query, view: 'comparison' } }"
      :aria-current="view === 'comparison' ? 'page' : undefined">同期对比</RouterLink>
  </nav>
  <section class="sim-context" aria-label="账户来源与快照">
    <div class="sim-line">
      <strong>火天大有</strong>
      <nav class="sim-segments" aria-label="本地 Paper 账户">
        <RouterLink v-for="id in forwardGroups" :key="id" :to="{ query: { ...route.query, account: id, view: view === 'comparison' && id !== 'FOUR644' ? undefined : route.query.view } }"
          :aria-current="group === id ? 'page' : undefined">{{ id === 'FOUR644' ? '四品种 6/4/4' : id }}</RouterLink>
      </nav>
      <small v-if="group === 'FOUR644'">菜油、花生、尿素动态上限 6/4/4 手，苯乙烯按合约最低量。全部 60 分钟，独立前向验证。</small>
      <small v-else-if="snapshot">{{ snapshot.frequencies.zn === '5m' ? '沪锌 5 分钟，其余 60 分钟' : '全部 60 分钟' }}</small>
      <RouterLink to="/research/statistics?view=product-matrix&amp;tab=paper">五组模拟复盘</RouterLink>
      <span class="sim-spacer"></span>
      <button type="button" :disabled="loading || !group" @click="refresh++">刷新</button>
    </div>
    <dl v-if="snapshot" class="sim-snapshot">
      <div><dt>账户来源</dt><dd>本地 Paper · 独立模拟账本</dd></div>
      <div><dt>交易日</dt><dd>{{ snapshot.trading_day ?? '尚未开始' }}{{ snapshot.execution_transition_day ? ' · 撮合切换日，不计入配对样本' : snapshot.partial_day ? ' · 启动日未覆盖全天' : '' }}</dd></div>
      <div><dt>权益口径</dt><dd>{{ labels[snapshot.valuation] }}
        <template v-if="marks.length === 1"> · {{ formatBeijingInstant(marks[0]) }}</template>
        <template v-else-if="marks.length > 1"> · 各合约时点见持仓</template>
      </dd></div>
      <template v-if="group === 'FOUR644'">
        <div><dt>运行状态</dt><dd>{{ runtimeLabels[snapshot.runtime?.status ?? 'UNKNOWN'] ?? runtimeLabels.UNKNOWN }}</dd></div>
        <div><dt>最近心跳</dt><dd>{{ snapshot.runtime?.heartbeat_at ? formatBeijingInstant(snapshot.runtime.heartbeat_at, true) : '—' }}</dd></div>
        <div><dt>交易参数就绪</dt><dd>{{ snapshot.runtime?.ready == null ? '—' : snapshot.runtime.ready + ' / 4' }}</dd></div>
        <div><dt>有效日结</dt><dd>{{ snapshot.paired_days ?? '—' }} 天</dd></div>
      </template>
      <div><dt>读取时间</dt><dd>{{ formatBeijingInstant(snapshot.observed_at, true) }}</dd></div>
    </dl>
  </section>
  <p v-if="!group" class="sim-warning" role="alert">未知的本地 Paper 账户，请选择上方账户。</p>
  <p v-else-if="failed" class="sim-warning" role="alert">火天大有 {{ group }} 账本无法读取或核验，请刷新重试。</p>
  <p v-else-if="loading" role="status">正在核验 {{ group }} 账本…</p>
  <template v-else-if="snapshot">
    <FourComparison v-if="view === 'comparison' && group === 'FOUR644'" :key="refresh" :account="snapshot" />
    <template v-else>
    <p v-if="!metrics" class="sim-warning" role="status">持仓缺少当日分钟估值，暂不计算当前权益与收益。</p>
    <dl class="sim-metrics" aria-label="Paper 账户摘要">
      <div><dt>账户权益</dt><dd>{{ money(metrics?.equity) }}</dd><small>初始 {{ money(snapshot.capital) }}</small></div>
      <div><dt>累计净收益</dt><dd :class="color(metrics?.net)">{{ money(metrics?.net) }}</dd><small>已计手续费和滑点</small></div>
      <div><dt>累计收益率</dt><dd :class="color(metrics?.net)">{{ pct(metrics?.return_pct) }}</dd><small>相对初始资金</small></div>
      <div><dt>浮动盈亏</dt><dd :class="color(metrics?.floating)">{{ money(metrics?.floating) }}</dd><small>按持仓成本基准</small></div>
      <div><dt>累计手续费</dt><dd>{{ money(snapshot.commission ?? snapshot.fees) }}</dd><small>成交 {{ snapshot.fill_count }} 笔 · 平仓 {{ snapshot.closed }} 笔</small></div>
      <div v-if="snapshot.execution_policy === 'htdy_independent_cost_v2'"><dt>累计独立滑点</dt><dd>{{ money(snapshot.execution_cost ?? null) }}</dd><small>历史价内滑点不重复扣费</small></div>
    </dl>
    <section v-if="view === 'overview' || view === 'positions'" class="sim-panel">
      <div class="sim-panel-head"><h2>当前持仓</h2><span>保证金占用 {{ money(metrics?.margin) }}</span></div>
      <p v-if="!snapshot.positions.length">当前空仓。</p>
      <div v-else class="sim-table" tabindex="0" role="region" aria-label="Paper 持仓">
        <table>
          <thead><tr><th>合约</th><th>方向</th><th>手数</th><th>开仓交易日</th><th>成本基准</th><th>估值价</th><th>浮动盈亏</th><th>估值时点</th></tr></thead>
          <tbody><tr v-for="p in snapshot.positions" :key="p.contract">
            <td>{{ p.contract }}</td><td>{{ p.signed_quantity > 0 ? '多' : '空' }}</td><td>{{ Math.abs(p.signed_quantity) }}</td>
            <td>{{ p.entered }}</td><td>{{ p.basis }}</td><td>{{ p.mark ?? '—' }}</td><td :class="color(p.floating)">{{ money(p.floating) }}</td>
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
      <p v-if="!snapshot.fills.length">暂无模拟成交。</p>
      <div v-else class="sim-table" tabindex="0" role="region" aria-label="Paper 成交">
        <table>
          <thead><tr><th>成交时间（北京）</th><th>交易日</th><th>合约</th><th>买卖 · 开平</th><th>手数</th><th>成交价</th><th>手续费</th><th>滑点</th><th>账本序号</th></tr></thead>
          <tbody><tr v-for="f in (view === 'overview' ? snapshot.fills.slice(0, 5) : snapshot.fills)" :key="f.sequence">
            <td :title="'确认时间 ' + formatBeijingInstant(f.known_at, true)">{{ formatBeijingInstant(f.fill_at, true).slice(0, 19) }}</td>
            <td>{{ f.trading_day }}</td><td>{{ f.contract }}</td><td>{{ f.signed_quantity > 0 ? '买入' : '卖出' }} · {{ effects[f.effect] }}</td>
            <td>{{ Math.abs(f.signed_quantity) }}</td><td>{{ f.price }}</td><td>{{ money(f.commission ?? f.fee) }}</td>
            <td>{{ f.execution_policy === 'htdy_independent_cost_v2' ? money(f.execution_cost ?? null) : '已计入成交价' }}</td><td>{{ f.sequence }}</td>
          </tr></tbody>
        </table>
      </div>
      <button v-if="view === 'fills' && snapshot.next_before" type="button" @click="offset = snapshot.next_before">更早成交</button>
    </section>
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
    <small>火天大有 {{ group }} · 启动于 {{ formatBeijingInstant(snapshot.activated, true) }} · 最近账本事件 {{ formatBeijingInstant(snapshot.last_command_at, true) }}</small>
  </template>
</template>
