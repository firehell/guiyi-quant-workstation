<script setup lang="ts">
import { pilotLabel, strategyLabel, reasonLabel, traceLabel } from '@/utils/simulationAttribution'
import { isRetiredStrategy } from '@/utils/retiredStrategies'
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  readNativeFillSample, readNativeSample, readSimulationWorkspace, simulationFailureLabel,
  type Fill, type Order, type SimulationDays, type SimulationWorkspace,
} from '@/api/simulationCenter'
import ReturnCurveSvg from '@/components/charts/ReturnCurveSvg.vue'
import { physicalContract } from '@/utils/workstationAccounts'
import { workstationChartLink } from '@/utils/workstationRoutes'
import { journalFillLink } from '@/utils/journalRoutes'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { returnCurveLayout } from '@/utils/returnCurveLayout'
import OptionPaperWorkspace from './OptionPaperWorkspace.vue'
import HtdyPaperWorkspace from './HtdyPaperWorkspace.vue'
import SimulationSources from './SimulationSources.vue'
import PaperAccountCard from './PaperAccountCard.vue'
import { accountViews } from './paperSnapshot'

const tabs = [
  ['overview', '账户概览'], ['accounts', '账户管理'], ['deployments', '策略运行'],
  ['positions', '持仓'], ['orders', '委托'], ['fills', '成交'], ['performance', '绩效'],
  ['risk', '风控'], ['evidence', '账户证据'],
] as const
const statuses: Record<string, string> = {
  ARCHIVED: '已归档', QUERY_RETRY: '查询重试', RECONNECTING: '重新连接', MANUAL_REQUIRED: '等待人工处理',
  WAITING_SESSION: '休市等待',
  REGISTERED: '已登记', CONNECTING: '连接中', RECONCILING: '对账中', OBSERVING: '账户观察',
  DISCONNECTED: '连接中断', READBACK_FAILED: '对账失败', OBSERVER_FAILED: '进程故障', STOPPED: '已停止',
  STALE: '状态过期',
}
const sections: Record<string, string> = { account: '资金', positions: '持仓', orders: '委托', fills: '成交' }
const orderStatuses: Record<string, string> = {
  '0': '全部成交', '1': '部分成交 · 排队', '2': '部分成交 · 已结束',
  '3': '未成交 · 排队', '4': '未成交 · 已结束', '5': '已撤销', a: '未知', b: '尚未触发', c: '已触发',
}
const actions: Record<string, string> = {
  OPEN: '开仓', CLOSE: '平仓', CLOSETODAY: '平今', CLOSEYESTERDAY: '平昨',
}

const route = useRoute()
const router = useRouter()
const view = computed(() => route.query.view === 'records' ? 'positions'
  : tabs.find(([key]) => key === route.query.view)?.[0] ?? 'overview')
const account = computed(() => typeof route.query.account === 'string' ? route.query.account : undefined)
const options = computed(() => route.query.source === 'option-paper')
const overview = computed(() => route.query.source === 'overview')
const cabinet = computed(() => route.query.source === undefined)
const sharedView = computed(() => route.query.view === 'comparison' ? 'performance'
  : accountViews.find(([key]) => key !== 'overview' && key === view.value)?.[0])
const days = computed<SimulationDays>(() => route.query.days === '5' ? 5 : 20)
const refresh = ref(0)
const workspace = shallowRef<SimulationWorkspace>()
const knownAccounts = shallowRef<SimulationWorkspace['accounts']>([])
const fills = shallowRef<Fill[]>([])
const cursor = ref<string | null>()
const loading = ref(false)
const loadingPage = ref(false)
const error = ref(false)
const pageError = ref(false)
const workingOrdersOnly = ref(false)
const dialog = ref<HTMLDialogElement>()
let evidenceRequest: AbortController | undefined
let pageRequest: AbortController | undefined
const selected = computed(() => workspace.value?.accounts.find(row => row.alias === workspace.value?.selected))
const failure = computed(() => selected.value?.last_readback_failure)
const failureActive = computed(() => {
  const item = failure.value
  if (!item || item.recovered_at) return false
  return !selected.value?.observed_at || Date.parse(item.failed_at) >= Date.parse(selected.value.observed_at)
    || (item.retries != null && ['MANUAL_REQUIRED', 'QUERY_RETRY', 'RECONNECTING', 'RECONCILING'].includes(selected.value.status))
})
const evaluations = computed(() => failureActive.value && failure.value?.evaluations
  ? failure.value.evaluations : selected.value?.pilot?.evaluations)
const actionNames: Record<string, string> = {
  AWAITING_ACCOUNT: '待账户核验', OPEN: '开仓信号', CLOSE: '平仓信号', REJECT: '未通过准入', CANCEL: '取消意图', buy: '买入信号', sell: '卖出信号',
}
const snapshot = computed(() => workspace.value?.readback)
const tradingDay = computed(() => snapshot.value?.trading_day)
const observedAt = computed(() => {
  const value = snapshot.value?.observed_at
  return value && Number.isFinite(Date.parse(value)) ? value : null
})
const title = computed(() => selected.value?.alias ?? account.value ?? 'SimNow')
const snapshotStamp = computed(() => observedAt.value
  ? formatBeijingInstant(observedAt.value, true) : '')
const snapshotStatus = computed(() => {
  const hasSnapshot = !!observedAt.value
  if (error.value) return hasSnapshot ? '刷新失败，显示上次快照' : '账户快照读取失败'
  if (loading.value) return hasSnapshot ? '正在刷新，显示上次快照' : '正在读取账户快照'
  if (!hasSnapshot) return '尚无完整柜台读回'
  if (selected.value?.status === 'ARCHIVED') return '已退役，仅展示历史柜台快照'
  if (selected.value?.status === 'WAITING_SESSION') return '休市等待，显示收盘时的柜台快照'
  if (selected.value?.status === 'STALE') return '读回已过期，显示最后完整读回'
  if (selected.value?.status !== 'OBSERVING') return '最新柜台状态待确认，显示最后完整读回'
  return '已取得完整柜台读回'
})
watch([account, days, refresh, cabinet], async ([alias, window, , isCabinet], previous, cleanup) => {
  const abort = new AbortController()
  cleanup(() => { abort.abort(); pageRequest?.abort() })
  pageRequest?.abort()
  loadingPage.value = pageError.value = error.value = false
  if (!previous || alias !== previous[0] || isCabinet !== previous[3]) {
    workspace.value = undefined
    fills.value = []
    cursor.value = null
    workingOrdersOnly.value = false
    dialog.value?.close()
  }
  if (!isCabinet) {
    evidenceRequest?.abort()
    loading.value = false
    return
  }
  loading.value = true
  try {
    const result = await readSimulationWorkspace(abort.signal, alias, undefined, window)
    if (abort.signal.aborted) return
    if (result.source !== 'SIMNOW_CTP' || (alias && result.status === 'AVAILABLE' && result.selected !== alias)) throw Error()
    if (workspace.value?.selected !== result.selected || workspace.value?.readback?.observed_at !== result.readback?.observed_at) {
      dialog.value?.close()
    }
    workspace.value = result
    knownAccounts.value = result.accounts
    fills.value = result.fills
    cursor.value = result.next_fill
  } catch {
    if (!abort.signal.aborted) error.value = true
  } finally {
    if (!abort.signal.aborted) loading.value = false
  }
}, { immediate: true })

async function loadMore() {
  const owner = workspace.value?.selected
  const before = cursor.value
  if (!owner || !before || loading.value || loadingPage.value) return
  const request = new AbortController()
  pageRequest = request
  loadingPage.value = true
  pageError.value = false
  try {
    const result = await readSimulationWorkspace(request.signal, owner, before)
    if (request.signal.aborted) return
    if (result.source !== 'SIMNOW_CTP' || result.selected !== owner || result.next_fill === before) throw Error()
    const seen = new Set(fills.value.map(fill => fill.id))
    for (const fill of result.fills) {
      if (!seen.has(fill.id)) {
        fills.value = [...fills.value, fill]
        seen.add(fill.id)
      }
    }
    cursor.value = result.next_fill
  } catch {
    if (!request.signal.aborted) pageError.value = true
  } finally {
    if (!request.signal.aborted) loadingPage.value = false
  }
}

function setAccount(event: Event) {
  void router.push({ query: { ...route.query, account: (event.target as HTMLSelectElement).value } })
}
function chartLink(id: string) {
  const product = id.replace(/\d+$/, '').toLowerCase()
  const contract = physicalContract(product, id)
  return contract ? workstationChartLink({ view: 'free', symbol: product, contract, seriesKind: 'contract', frequency: '1m' }) : undefined
}
function amount(value?: string | null) { return value == null ? '—' : `¥ ${value}` }
function color(value?: string | null) {
  return Number(value) > 0 ? 'sim-gain' : Number(value) < 0 ? 'sim-loss' : ''
}
function direction(value: string | null) {
  return ({ LONG: '多', SHORT: '空', BUY: '买入', SELL: '卖出' } as Record<string, string>)[value ?? ''] ?? value ?? '—'
}
const nativeAccount = computed(() => snapshot.value?.account)
const portfolioEquity = computed(() => nativeAccount.value?.equity)
const margin = computed(() => nativeAccount.value?.margin)
const metrics = computed(() => [
  ['账户权益', portfolioEquity.value, '柜台权益'],
  ['可用资金', nativeAccount.value?.available, '柜台可用'],
  ['保证金占用', margin.value, '柜台占用'],
  ['浮动盈亏', workspace.value?.floating, '已读回持仓'],
  ['已实现净盈亏', undefined, '逐笔成本证据待核对'],
] as const)
const positions = computed(() => (snapshot.value?.positions ?? []).filter(row => row.quantity > 0))
const positionsKnown = computed(() => !!observedAt.value)
const emptyPositionLabel = computed(() => positionsKnown.value ? '最近完整读回为空仓。' : '持仓待提供。')
const workingOrders = computed(() => (snapshot.value?.orders ?? []).filter(row => ['1', '3'].includes(row.status)))
const orders = computed(() => workingOrdersOnly.value ? workingOrders.value : snapshot.value?.orders ?? [])
const points = computed(() => workspace.value?.daily_equity ??
  (workspace.value?.equity ?? []).map(row => ({
    trading_day: formatBeijingInstant(row.observed_at).slice(0, 10), equity: row.equity, observed_at: row.observed_at,
  })))
const sampledDaily = computed(() => workspace.value?.daily_equity !== undefined)
const coveredPoints = computed(() => points.value.filter(row => row.equity !== null).length)
const curve = computed(() => returnCurveLayout(points.value.map((row, index) => ({
  value: row.equity === null ? null : Number(row.equity), date: row.trading_day, position: row.observed_at ? Date.parse(row.observed_at) : index,
  segment: workspace.value?.selected ?? 'simnow',
})), { areaBaseline: 'bottom', headroom: 1.02, valueUnit: 'currency' }))
const drawdown = computed(() => {
  if (!sampledDaily.value || points.value.length < 2) return null
  let peak = 0
  let largest = 0
  for (const row of points.value) {
    const equity = Number(row.equity)
    if (row.equity === null || !Number.isFinite(equity) || equity <= 0) return null
    peak = Math.max(peak, equity)
    largest = Math.max(largest, (peak - equity) / peak)
  }
  return largest * 100
})
const marginRatio = computed(() => {
  if (portfolioEquity.value == null || margin.value == null) return null
  const equity = Number(portfolioEquity.value)
  const reserved = Number(margin.value)
  return equity > 0 && reserved >= 0 && Number.isFinite(equity) && Number.isFinite(reserved) ? reserved / equity * 100 : null
})
const evidence = computed(() => {
  if (snapshot.value && selected.value) {
    return { name: 'simulation-evidence', query: { source: 'simnow', account: selected.value.alias, at: snapshot.value.observed_at } }
  }
})
const review = computed(() => {
  const scope = workspace.value?.selected
  if (!scope || !tradingDay.value) return undefined
  return { name: 'trade-journal', query: { day: tradingDay.value, source: 'SIMNOW', scope } }
})

const order = shallowRef<Order>()
const archiveFill = shallowRef<Fill>()
const orderIdentity = shallowRef<{ alias: string; id: string; at?: string; generation?: number }>()
const detailLoading = ref(false)
const orderFills = shallowRef<Fill[]>()
const detailError = ref(false)

async function showOrder(id: string, relatedFill?: Fill) {
  const owner = selected.value?.alias
  const at = snapshot.value?.observed_at
  if (!owner || (!at && !relatedFill)) return
  evidenceRequest?.abort()
  detailError.value = false
  orderIdentity.value = { alias: owner, id }
  order.value = relatedFill ? undefined : snapshot.value?.orders.find(row => row.id === id)
  archiveFill.value = relatedFill
  orderFills.value = undefined
  detailLoading.value = true
  if (!dialog.value?.open) dialog.value?.showModal()
  const request = new AbortController()
  evidenceRequest = request
  try {
    const result = relatedFill
      ? await readNativeFillSample(owner, relatedFill.id, request.signal)
      : await readNativeSample(owner, at!, request.signal)
    if (request.signal.aborted) return
    const sampleOrder = result.sample.orders.find(row => row.id === id)
    const linked = result.sample.fills.filter(row => row.order_id === id)
    const matchingSample = relatedFill ? linked.some(row => row.id === relatedFill.id)
      : Date.parse(result.sample.observed_at) === Date.parse(at!)
    if (result.source !== 'SIMNOW_CTP' || result.alias !== owner || !sampleOrder || !matchingSample) throw Error()
    orderIdentity.value = { alias: owner, id, at: result.sample.observed_at, generation: result.sample.generation }
    order.value = { ...sampleOrder, attribution: relatedFill?.attribution ?? order.value?.attribution }
    orderFills.value = linked
  } catch {
    if (!request.signal.aborted) detailError.value = true
  } finally {
    if (!request.signal.aborted) detailLoading.value = false
  }
}
function closeDetail() { if (!dialog.value?.open) evidenceRequest?.abort() }
watch(view, () => dialog.value?.close())
onScopeDispose(() => evidenceRequest?.abort())
</script>

<template>
  <main class="simulation-workspace">
    <template v-if="overview">
      <header class="sim-header">
        <h1>模拟账户</h1>
        <small>两个账户独立记账，金额不合计</small>
      </header>
      <div class="paper-grid">
        <PaperAccountCard source="subing" />
        <PaperAccountCard source="htdy" />
      </div>
      <p class="sim-line"><small>— 表示暂无可核验数据</small><span class="sim-spacer" />
        <RouterLink :to="{ name: 'simulations' }">SimNow 历史对账</RouterLink>
      </p>
    </template>
    <template v-else-if="options">
      <header class="sim-header">
        <h1>期权买方验证</h1>
        <RouterLink :to="{ name: 'backtests', query: { view: 'experiments' } }">返回研究验证</RouterLink>
      </header>
      <OptionPaperWorkspace />
    </template>
    <template v-else-if="route.query.source === 'htdy-paper'">
      <SimulationSources active="htdy" :view="sharedView"><h1>火天大有模拟账户</h1></SimulationSources>
      <HtdyPaperWorkspace :view="route.query.view === 'comparison' ? 'comparison' : sharedView ?? 'overview'" />
    </template>
    <template v-else>
    <SimulationSources active="simnow" :view="sharedView"><h1>SimNow 历史对账</h1></SimulationSources>
    <nav class="sim-tabs" aria-label="模拟交易中心导航">
      <RouterLink v-for="[key, label] in tabs" :key="key"
        :to="{ query: { ...route.query, view: key === 'overview' ? undefined : key } }"
        :aria-current="view === key ? 'page' : undefined">{{ label }}</RouterLink>
    </nav>
    <section class="sim-context" aria-label="账户来源与快照">
      <div class="sim-line">
        <label v-if="knownAccounts.length" class="sim-line">账户
          <select :value="account ?? workspace?.selected ?? ''" @change="setAccount">
            <option v-for="row in knownAccounts" :key="row.alias" :value="row.alias">{{ row.alias }}</option>
          </select>
        </label>
        <strong v-else>{{ title }}</strong>
        <span v-if="selected" class="sim-badge">{{ statuses[selected.status] ?? selected.status }}</span>
        <span class="sim-spacer"></span>
        <button type="button" :disabled="loading" @click="refresh++">刷新</button>
      </div>
      <dl class="sim-snapshot">
        <div><dt>账户来源</dt><dd>SimNow 柜台 · VeighNa CTP</dd></div>
        <div><dt>最近完整柜台读回</dt>
          <dd v-if="observedAt"><time :datetime="observedAt">{{ snapshotStamp }}</time><small v-if="tradingDay"> · 交易日 {{ tradingDay }}</small></dd>
          <dd v-else>未提供</dd>
        </div>
        <div><dt>快照状态</dt><dd role="status">{{ snapshotStatus }}</dd></div>
      </dl>
    </section>
    <p v-if="error" class="sim-warning" role="alert">
      账户证据读取失败。{{ workspace ? ' 当前显示上次读取。' : '' }}
    </p>
    <p v-else-if="loading && !workspace" role="status">正在读取账户证据…</p>
    <p v-else-if="workspace?.status === 'NOT_CONFIGURED'" class="sim-warning" role="status">尚未配置 SimNow 账户读回。</p>
    <p v-else-if="workspace && !selected" class="sim-panel" role="status">暂无已登记的 SimNow 账户。</p>
    <p v-if="failure && selected?.status !== 'ARCHIVED'" :class="failureActive ? 'sim-warning' : 'sim-line'" role="status">
      {{ failureActive ? '当前故障' : '历史故障' }} {{ formatBeijingInstant(failure.failed_at, true) }}
      · {{ simulationFailureLabel(failure.reason) }} · 连接代次 {{ failure.generation }}
      <span v-if="failure.section"> · {{ sections[failure.section] ?? failure.section }}</span>
      <span v-else-if="failure.missing_sections?.length"> · 缺少成功终包 {{ failure.missing_sections.map(section => sections[section] ?? section).join('、') }}</span>
      <span v-if="failure.request_id != null"> · 请求 {{ failure.request_id }}</span>
      <span v-if="failure.native_code != null"> · CTP {{ failure.native_code }}</span>
      <span v-if="failure.elapsed_ms != null"> · {{ failure.elapsed_ms }} 毫秒</span>
      <span v-if="failureActive && failure.retries != null"> · 查询重试 {{ failure.retries }}/2 · 重连 {{ failure.reconnects }}/3</span>
      <span v-if="failureActive && failure.retry_at"> · 下次尝试 {{ formatBeijingInstant(failure.retry_at, true) }}</span>
      <span v-if="failureActive && failure.unresolved_order"> · 委托待核对，暂停报单</span>
      <span v-if="failure.recovered_at"> · 已恢复 {{ formatBeijingInstant(failure.recovered_at, true) }}</span>
    </p>
    <section v-if="selected?.pilot && (view === 'overview' || view === 'deployments')" class="sim-panel" aria-label="共享仿真历史">
      <div class="sim-line">
        <strong>{{ selected.pilot.contract }} · {{ pilotLabel(selected.pilot.status) }}</strong>
        <span v-if="selected.pilot.owner">仓位归属 {{ strategyLabel(selected.pilot.owner) }}</span>
        <span v-if="selected.status === 'ARCHIVED'">历史记录</span>
        <span v-else-if="selected.pilot.status !== 'RUNNING' || !selected.pilot.current">暂停报单</span>
        <span v-else-if="selected.pilot.day_locked">日亏限制，暂停开仓</span>
      </div>
      <div v-for="key in selected.pilot.strategies" :key="key" class="sim-line">
        {{ strategyLabel(key) }}
        <template v-if="evaluations?.[key]">
          · {{ formatBeijingInstant(evaluations[key].at, true) }}
          · {{ evaluations[key].actions.map(a => actionNames[a] ?? a).join('、') || '无新动作' }}
          <span v-if="!evaluations[key].reconciled">仅行情观察</span>
        </template>
        <span v-else>暂无历史评估</span>
      </div>
    </section>
    <p v-if="!selected?.last_readback_failure && selected?.status === 'READBACK_FAILED'" class="sim-warning" role="status">
      柜台对账失败。{{ snapshot ? '当前显示最近一次完整采样。' : '暂无完整柜台采样。' }}
    </p>
    <template v-if="selected">
      <section v-if="view === 'overview'" aria-label="账户摘要">
        <dl class="sim-metrics">
          <div v-for="[label, value, note] in metrics" :key="label">
            <dt>{{ label }}</dt>
            <dd :class="label.includes('盈亏') ? color(value) : ''">{{ amount(value) }}</dd>
            <small>{{ note }}</small>
          </div>
        </dl>
      </section>

      <div v-if="view === 'overview' || view === 'performance'" class="sim-columns">
        <section class="sim-panel sim-chart">
          <div class="sim-panel-head">
            <h2>柜台权益曲线</h2>
            <nav class="sim-segments" aria-label="权益区间">
              <RouterLink v-for="window in [5, 20]" :key="window" :to="{ query: { ...route.query, days: String(window) } }"
                :aria-current="window === days ? 'page' : undefined">近 {{ window }} 个交易日</RouterLink>
            </nav>
          </div>
          <ReturnCurveSvg v-if="coveredPoints" :plot="curve" label="SimNow 账户权益采样" area />
          <p v-else>暂无权益采样。</p>
          <small v-if="coveredPoints">{{ sampledDaily ? '已覆盖 ' + coveredPoints + ' 个交易日 · 每日最近已保存权益' : '柜台原始权益采样 · 交易日区间未提供' }}</small>
        </section>

        <section v-if="view === 'overview'" class="sim-panel">
          <div class="sim-panel-head"><h2>账户读回核验</h2>
            <RouterLink v-if="evidence" :to="evidence">查看证据</RouterLink>
          </div>
          <p v-if="snapshot">最近完整读回 · 代次 {{ snapshot.generation ?? '未提供' }}</p>
          <p v-else>暂无可核验记录。</p>
          <dl v-if="snapshot" class="sim-kv">
            <dt>资金</dt><dd>已保存</dd><dt>持仓</dt><dd>{{ snapshot.positions.length }} 条</dd>
            <dt>委托</dt><dd>{{ snapshot.orders.length }} 条</dd><dt>成交</dt><dd>查看同批证据</dd>
          </dl>
        </section>

        <section v-else class="sim-panel">
          <h2>样本期表现</h2>
          <dl class="sim-kv">
            <dt>最近采样权益</dt><dd>{{ amount(portfolioEquity) }}</dd>
            <dt>采样权益最大降幅（含出入金）</dt><dd>{{ drawdown === null ? '未提供' : drawdown.toFixed(2) + '%' }}</dd>
            <dt>最近采样入金</dt><dd>{{ amount(nativeAccount?.deposits) }}</dd>
            <dt>最近采样出金</dt><dd>{{ amount(nativeAccount?.withdrawals) }}</dd>
          </dl>
          <small>降幅按可核验的权益样本计算。</small>
        </section>
      </div>

      <div v-if="view === 'overview'" class="sim-columns">
        <section class="sim-panel">
          <div class="sim-panel-head"><h2>持仓快照</h2>
            <RouterLink :to="{ query: { ...route.query, view: 'positions' } }">持仓明细</RouterLink>
          </div>
          <div v-if="positions.length" class="sim-table">
            <table><thead><tr><th>合约</th><th>多空</th><th>手数</th><th>持仓均价</th><th>浮动盈亏</th></tr></thead>
              <tbody><tr v-for="row in positions" :key="row.id"><td>{{ row.contract }}</td><td>{{ direction(row.direction) }}</td>
                <td>{{ row.quantity }}</td><td>{{ row.average ?? '未提供' }}</td><td :class="color(row.pnl)">{{ amount(row.pnl) }}</td>
              </tr></tbody>
            </table>
          </div>
          <p v-else>{{ emptyPositionLabel }} <small v-if="positionsKnown">快照 {{ snapshotStamp }}</small></p>
        </section>
        <section class="sim-panel">
          <h2>待处理</h2>
          <template v-if="snapshot">
            <p>{{ workingOrders.length ? workingOrders.length + ' 笔委托仍在排队' : '未发现明确仍在排队的原生委托。' }}
              <small v-if="snapshotStamp">快照 {{ snapshotStamp }}</small></p>
            <button v-if="workingOrders.length" type="button" @click="showOrder(workingOrders[0]!.id)">委托详情</button>
            <p v-if="fills.some(row => row.fee == null)">部分已读回成交的逐笔费用待核对。</p>
            <RouterLink v-if="fills.length" :to="{ query: { ...route.query, view: 'fills' } }">查看成交</RouterLink>
          </template>
          <p v-else>暂无已核验的待处理事项。</p>
        </section>
      </div>

      <section v-if="view === 'accounts'" class="sim-panel">
        <h2>账户登记</h2>
        <div class="sim-table"><table>
          <thead><tr><th>账户别名</th><th>来源</th><th>运行状态</th><th>最近状态变更</th></tr></thead>
          <tbody><tr v-for="row in knownAccounts" :key="row.alias">
            <td><RouterLink :to="{ query: { ...route.query, account: row.alias } }">{{ row.alias }}</RouterLink></td>
            <td>SimNow CTP</td><td>{{ statuses[row.status] ?? row.status }}</td><td>{{ formatBeijingInstant(row.status_at) }}</td>
          </tr></tbody>
        </table></div>
      </section>

      <section v-if="view === 'deployments'" class="sim-panel">
        <h2>策略与账户绑定</h2>
        <template v-if="selected?.pilot">
          <p>共享账户 {{ selected.alias }} · {{ selected.pilot.contract }} · {{ pilotLabel(selected.pilot.status) }}</p>
          <p v-for="id in selected.pilot.strategies" :key="id">
            <span v-if="isRetiredStrategy(id)">{{ strategyLabel(id) }}</span>
            <RouterLink v-else :to="{ name: 'strategies', params: { strategyId: id }, query: { tab: 'detail', section: 'runtime' } }">{{ strategyLabel(id) }}</RouterLink>
            · {{ selected.pilot.current && selected.pilot.owner === id ? '持仓归属' : '共享资金' }}
          </p>
          <small>执行对账 {{ formatBeijingInstant(selected.pilot.observed_at) }} · {{ selected.pilot.risk_policy_version }}</small>
        </template>
        <dl v-else-if="selected?.deployment" class="sim-kv">
          <dt>策略</dt><dd>
            <span v-if="isRetiredStrategy(selected.deployment.strategy_id)">{{ strategyLabel(selected.deployment.strategy_id) }}</span>
            <RouterLink v-else :to="{ name: 'strategies', params: { strategyId: selected.deployment.strategy_id } }">
              {{ strategyLabel(selected.deployment.strategy_id) }}
            </RouterLink>
          </dd>
          <dt>绑定账户</dt><dd>{{ selected.alias }}</dd>
          <dt>公式版本</dt><dd>{{ selected.deployment.formula_version }}</dd>
          <dt>参数 Profile</dt><dd>{{ selected.deployment.profile_id }}</dd>
          <dt>风险政策</dt><dd>{{ selected.deployment.risk_policy_version }}</dd>
          <dt>物理合约</dt><dd>{{ selected.deployment.instruments.join('、') }}</dd>
          <dt>执行证据</dt><dd><RouterLink v-if="evidence" :to="evidence">核对该账户原生读回</RouterLink><span v-else>待读回</span></dd>
        </dl>
        <p v-else>此账户暂无已登记的策略部署。{{ selected?.status === 'OBSERVING' ? '仅账户观察，未见策略执行证据。' : '' }}</p>
      </section>

      <section v-if="view === 'positions'" class="sim-panel">
        <h2>持仓明细</h2>
        <p v-if="!positions.length">{{ emptyPositionLabel }} <small v-if="positionsKnown">快照 {{ snapshotStamp }}</small></p>
        <div v-else class="sim-table" tabindex="0" role="region" aria-label="持仓数据表"><table>
          <thead><tr><th>物理合约</th><th>归属策略</th><th>多空</th><th>手数</th><th>均价</th><th>今仓</th><th>昨仓</th><th>冻结</th><th>可平</th><th>浮动盈亏</th></tr></thead>
          <tbody><tr v-for="row in positions" :key="row.id">
            <td><RouterLink v-if="chartLink(row.contract)" :to="chartLink(row.contract)!">{{ row.contract }}</RouterLink><span v-else>{{ row.contract }}</span><small v-if="row.exchange"> · {{ row.exchange }}</small></td>
            <td>{{ strategyLabel(selected?.pilot?.current && selected.pilot.contract === row.contract && selected.pilot.side === row.direction && selected.pilot.quantity === row.quantity ? selected.pilot.owner : undefined) }}</td>
            <td>{{ direction(row.direction) }}</td><td>{{ row.quantity }}</td><td>{{ row.average ?? '未提供' }}</td>
            <td>{{ row.today ?? '—' }}</td><td>{{ row.yesterday ?? '—' }}</td><td>{{ row.frozen ?? '—' }}</td>
            <td>{{ row.available_to_close ?? '未提供' }}</td><td :class="color(row.pnl)">{{ amount(row.pnl) }}</td>
          </tr></tbody>
        </table></div>
      </section>

      <section v-if="view === 'orders'" class="sim-panel">
        <div class="sim-panel-head"><h2>当日委托</h2>
          <label v-if="snapshot" class="sim-line"><input type="checkbox" v-model="workingOrdersOnly">仅明确在排队</label>
        </div>
        <p v-if="!orders.length">{{ observedAt ? (workingOrdersOnly ? '该读回无明确仍在排队的委托。' : '该交易日截至读回无柜台委托。') : '委托待提供。' }}
          <small v-if="observedAt">快照 {{ snapshotStamp }}</small></p>
        <div v-else class="sim-table" tabindex="0" role="region" aria-label="委托数据表"><table>
          <thead><tr><th>原生委托</th><th>合约</th><th>方向 · 开平</th><th>委托价</th><th>成交 / 委托</th><th>未成交</th><th>状态</th><th>报单时间</th><th>归属与原因</th></tr></thead>
          <tbody><tr v-for="row in orders" :key="row.id"><td><button class="sim-link" type="button" @click="showOrder(row.id)">{{ row.id }}</button></td>
            <td>{{ row.contract }}</td><td>{{ direction(row.direction) }} · {{ actions[row.offset] ?? row.offset }}</td><td>{{ row.price }}</td>
            <td>{{ row.filled }} / {{ row.quantity }} 手</td><td>{{ row.quantity - row.filled }} 手</td>
            <td><span class="sim-badge">{{ orderStatuses[row.status] ?? row.status }}</span></td><td>{{ row.occurred_at ? formatBeijingInstant(row.occurred_at) : '未提供' }}</td><td>{{ traceLabel(row.attribution) }}</td>
          </tr></tbody>
        </table></div>
      </section>

      <section v-if="view === 'fills'" class="sim-panel">
        <div class="sim-panel-head"><h2>柜台成交</h2>
          <RouterLink v-if="review" :to="review">复盘此交易日</RouterLink>
        </div>
        <p v-if="!fills.length">{{ snapshot ? '暂无已归档柜台成交。' : '成交待提供。' }}</p>
        <div v-else class="sim-table" tabindex="0" role="region" aria-label="成交数据表"><table>
          <thead><tr><th>原生成交</th><th>委托</th><th>合约</th><th>方向 · 开平</th><th>价</th><th>手数</th><th>柜台时间</th><th>手续费</th><th>归属与原因</th></tr></thead>
          <tbody><tr v-for="row in fills" :key="row.id"><td>{{ row.id }}</td>
            <td><button class="sim-link" type="button" @click="showOrder(row.order_id, row)">{{ row.order_id }}</button></td>
            <td>{{ row.contract }}</td><td>{{ direction(row.direction) }} · {{ actions[row.offset] ?? row.offset }}</td><td>{{ row.price }}</td><td>{{ row.quantity }}</td>
            <td>{{ formatBeijingInstant(row.occurred_at) }}</td><td>{{ row.fee ?? '未提供' }}</td><td>{{ traceLabel(row.attribution) }}
              <RouterLink v-if="selected" :to="journalFillLink('SIMNOW', selected.alias, row.id.split(':')[0]!, row.id)">逐笔复盘</RouterLink>
              <RouterLink v-if="selected" :to="{ name: 'research', query: { view: 'accounts', simnow: selected.alias,
                day: row.id.split(':')[0], contract: row.contract } }">成交研究</RouterLink>
            </td>
          </tr></tbody>
        </table></div>
        <p v-if="pageError" class="sim-warning" role="alert">更早成交读取失败。</p>
        <button v-if="cursor" type="button" :disabled="loading || loadingPage" @click="loadMore">加载更早成交</button>
      </section>

      <div v-if="view === 'risk'" class="sim-columns">
        <section class="sim-panel">
          <h2>账户风险</h2>
          <dl class="sim-kv">
            <dt>保证金占用</dt><dd>{{ amount(margin) }}</dd>
            <dt>保证金占权益</dt><dd>{{ marginRatio === null ? '未提供' : marginRatio.toFixed(2) + '%' }}</dd>
            <dt>可用资金</dt><dd>{{ amount(nativeAccount?.available) }}</dd>
            <dt>单品种保证金集中度</dt><dd>未提供</dd>
            <dt>风险政策</dt><dd>{{ selected?.pilot?.risk_policy_version ?? selected?.deployment?.risk_policy_version ?? '未提供' }}</dd>
          </dl>
        </section>
        <section class="sim-panel">
          <h2>风控记录</h2>
          <p v-if="selected?.pilot?.day_locked">{{ formatBeijingInstant(selected.pilot.observed_at) }} 对账时已触发日亏限制，两策略当时禁止新增风险。</p>
          <p v-if="selected?.pilot?.rejection">最近拒绝 · {{ formatBeijingInstant(selected.pilot.rejection.observed_at) }} · {{ strategyLabel(selected.pilot.rejection.strategy) }} · {{ reasonLabel(selected.pilot.rejection.reasons) }}</p>
          <p v-else-if="!selected?.pilot?.day_locked">当前未提供独立风险记录。柜台委托状态可在「委托」页核查。</p>
        </section>
      </div>

      <section v-if="view === 'evidence'" class="sim-panel">
        <h2>柜台四段原生读回</h2>
        <dl v-if="snapshot" class="sim-kv">
          <dt>账户</dt><dd>{{ selected?.alias }}</dd><dt>交易日</dt><dd>{{ snapshot.trading_day }}</dd>
          <dt>采样时间</dt><dd>{{ formatBeijingInstant(snapshot.observed_at) }}</dd>
          <dt>采样代次</dt><dd>{{ snapshot.generation ?? '未提供' }}</dd>
        </dl>
        <RouterLink v-if="evidence" :to="evidence">查看完整采样与原生关联</RouterLink>
        <p v-else>暂无可核验记录。</p>
      </section>
    </template>

    <dialog ref="dialog" class="sim-dialog" aria-labelledby="simulation-order-title" @close="closeDetail">
      <div class="sim-panel-head"><h2 id="simulation-order-title">委托详情</h2><button type="button" autofocus @click="dialog?.close()">关闭</button></div>
      <p>{{ orderIdentity?.alias }} · {{ orderIdentity?.id }}</p>
      <p v-if="orderIdentity?.at">
        {{ archiveFill ? '首次留存此成交的完整采样' : '完整采样' }}
        · 代次 {{ orderIdentity.generation }} · {{ formatBeijingInstant(orderIdentity.at, true) }}
      </p>
      <dl v-if="order" class="sim-kv">
        <dt>归属与原因</dt><dd>{{ traceLabel(order.attribution) }}</dd>
        <template v-if="order.attribution">
          <dt>策略与风控版本</dt><dd>{{ order.attribution.strategy_version }} · {{ order.attribution.risk_policy_version }}</dd>
          <dt>首次可知</dt><dd>{{ formatBeijingInstant(order.attribution.signal_known_at, true) }} · {{ order.attribution.signal_id }}</dd>
          <dt v-if="order.attribution.risk_observed_at">风控读回</dt><dd v-if="order.attribution.risk_observed_at">{{ formatBeijingInstant(order.attribution.risk_observed_at, true) }}</dd>
          <dt>决策编号</dt><dd>{{ order.attribution.decision_id }}</dd>
          <dt>开仓委托</dt><dd>{{ order.attribution.opening_order ?? order.attribution.order_id }}</dd>
        </template>
        <dt>合约</dt><dd>{{ order.contract }}</dd>
        <dt>方向与开平</dt><dd>{{ direction(order.direction) }} · {{ actions[order.offset] ?? order.offset }}</dd>
        <dt>委托价</dt><dd>{{ order.price }}</dd><dt>成交 / 委托</dt><dd>{{ order.filled }} / {{ order.quantity }} 手</dd>
        <dt>状态</dt><dd>{{ orderStatuses[order.status] ?? order.status }}</dd>
        <dt>拒单原因</dt><dd>{{ order.rejection_reason ?? '未提供' }}</dd>
      </dl>

      <p v-if="archiveFill">所选成交 {{ archiveFill.id }} · {{ archiveFill.quantity }} 手 · {{ archiveFill.price }} · {{ formatBeijingInstant(archiveFill.occurred_at) }}</p>
      <p v-if="detailError" class="sim-warning" role="alert">同批成交明细未能核验。</p>
      <template v-else-if="orderFills">
        <h3>同批原生关联成交</h3>
        <p v-if="!orderFills.length">该委托在本次采样中无成交。</p>
        <ul v-else class="sim-list"><li v-for="row in orderFills" :key="row.id">
          {{ formatBeijingInstant(row.occurred_at) }} · {{ row.quantity }} 手 × {{ row.price }} · {{ row.id }}
        </li></ul>
      </template>
      <p v-else-if="detailLoading" role="status">正在核对同批原生采样…</p>
      <RouterLink v-if="orderIdentity?.at" :to="{ name: 'simulation-evidence', query: {
        source: 'simnow', account: orderIdentity.alias, at: orderIdentity.at,
      } }">查看该次完整采样</RouterLink>
    </dialog>
    </template>
  </main>
</template>
