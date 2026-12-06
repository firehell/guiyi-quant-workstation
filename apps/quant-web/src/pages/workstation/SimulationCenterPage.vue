<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  readNativeFillSample, readNativeSample, readSimulationWorkspace,
  type Fill, type Order, type SimulationDays, type SimulationWorkspace,
} from '@/api/simulationCenter'
import { readSubingPortfolioStatus, type SubingPortfolioStatus } from '@/api/subingPortfolio'
import ReturnCurveSvg from '@/components/charts/ReturnCurveSvg.vue'
import { physicalContract } from '@/utils/workstationAccounts'
import { workstationChartLink } from '@/utils/workstationRoutes'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { returnCurveLayout } from '@/utils/returnCurveLayout'
import SimulationLivePreview from './SimulationLivePreview.vue'
import './simulationWorkspace.css'

const tabs = [
  ['overview', '账户概览'], ['accounts', '账户管理'], ['deployments', '策略运行'],
  ['positions', '持仓'], ['orders', '委托'], ['fills', '成交'], ['performance', '绩效'],
  ['risk', '风控'], ['evidence', '账户证据'],
] as const
const modes = [['simnow', 'SimNow 柜台'], ['paper', 'Paper 模型'], ['live', '实盘 · 规划']] as const
const statuses: Record<string, string> = {
  REGISTERED: '已登记', CONNECTING: '连接中', RECONCILING: '对账中', OBSERVING: '账户观察',
  DISCONNECTED: '连接中断', READBACK_FAILED: '对账失败', OBSERVER_FAILED: '进程故障', STOPPED: '已停止',
  STALE: '状态过期', STALE_OR_STOPPED: '心跳过期或已停止', NOT_STARTED: '尚无模型 Run',
  RUNNING: '模型运行中', SESSION_BREAK: '交易时段暂停', SESSION_COMPLETE: '交易时段处理完毕',
  SESSION_CLOSED: '休市', BLOCKED: '模型处理受阻', WARMING_UP: '模型准备中', WAITING_EXECUTION_FACTS: '等待执行数据',
}
const sections: Record<string, string> = { account: '资金', positions: '持仓', orders: '委托', fills: '成交' }
const orderStatuses: Record<string, string> = {
  '0': '全部成交', '1': '部分成交 · 排队', '2': '部分成交 · 已结束',
  '3': '未成交 · 排队', '4': '未成交 · 已结束', '5': '已撤销', a: '未知', b: '尚未触发', c: '已触发',
}
const actions: Record<string, string> = {
  OPEN: '开仓', CLOSE: '平仓', CLOSETODAY: '平今', CLOSEYESTERDAY: '平昨',
  ADD: '加仓', REDUCE: '减仓', CLEAR: '清仓', STOP: '止损', TAKE_PROFIT: '止盈',
}
const strategies: Record<string, string> = { htdy_60m: '火天大有 60m', subing_portfolio_16: '苏冰 16 品种组合' }

const route = useRoute()
const router = useRouter()
const mode = computed(() => modes.find(([key]) => key === route.query.source)?.[0] ?? 'simnow')
const isPaper = computed(() => mode.value === 'paper')
const view = computed(() => route.query.view === 'records' ? 'positions'
  : tabs.find(([key]) => key === route.query.view)?.[0] ?? 'overview')
const account = computed(() => typeof route.query.account === 'string' ? route.query.account : undefined)
const days = computed<SimulationDays>(() => route.query.days === '5' ? 5 : 20)
const refresh = ref(0)
const workspace = shallowRef<SimulationWorkspace>()
const knownAccounts = shallowRef<SimulationWorkspace['accounts']>([])
const paper = shallowRef<SubingPortfolioStatus>()
const fills = shallowRef<Fill[]>([])
const cursor = ref<string | null>()
const loading = ref(false)
const loadingPage = ref(false)
const error = ref(false)
const pageError = ref(false)
const workingOrdersOnly = ref(false)
const dialog = ref<HTMLDialogElement>()
let pageRequest: AbortController | undefined
const selected = computed(() => workspace.value?.accounts.find(row => row.alias === workspace.value?.selected))
const snapshot = computed(() => workspace.value?.readback)
const tradingDay = computed(() => isPaper.value ? paper.value?.trading_day : snapshot.value?.trading_day)
const observedAt = computed(() => {
  const value = isPaper.value ? paper.value?.observed_at : snapshot.value?.observed_at
  return value && Number.isFinite(Date.parse(value)) ? value : null
})
const title = computed(() => isPaper.value ? '苏冰共享 Paper' : selected.value?.alias ?? account.value ?? 'SimNow')
const projection = computed(() => paper.value?.simulation)
const snapshotStamp = computed(() => observedAt.value
  ? formatBeijingInstant(observedAt.value, true) : '')
const snapshotStatus = computed(() => {
  const hasSnapshot = !!observedAt.value
  if (error.value) return hasSnapshot ? '刷新失败，显示上次快照' : '账户快照读取失败'
  if (loading.value) return hasSnapshot ? '正在刷新，显示上次快照' : '正在读取账户快照'
  if (!hasSnapshot) return isPaper.value ? '尚无模型账本快照' : '尚无完整柜台读回'
  if (isPaper.value) {
    if (paper.value?.status === 'STALE_OR_STOPPED') return '心跳过期或已停止，显示最后提交的账本'
    if (paper.value?.status === 'BLOCKED') return '模型处理受阻，显示最后提交的账本'
    return '已提交模型账本快照'
  }
  if (selected.value?.status === 'STALE') return '读回已过期，显示最后完整读回'
  if (selected.value?.status !== 'OBSERVING') return '最新柜台状态待确认，显示最后完整读回'
  return '已取得完整柜台读回'
})
const latestPositionValuation = computed(() => {
  let latest: { at: string; time: number; contract: string } | null = null
  for (const row of projection.value?.positions ?? []) {
    if (row.mark == null || !row.valuation_at) continue
    const time = Date.parse(row.valuation_at)
    if (Number.isFinite(time) && (!latest || time > latest.time)) latest = { at: row.valuation_at, time, contract: row.contract }
  }
  return latest
})

watch([mode, account, days, refresh], async ([source, alias, window], previous, cleanup) => {
  const abort = new AbortController()
  cleanup(() => { abort.abort(); pageRequest?.abort() })
  pageRequest?.abort()
  loadingPage.value = pageError.value = error.value = false
  if (!previous || source !== previous[0] || (source === 'simnow' && alias !== previous[1])) {
    workspace.value = paper.value = undefined
    fills.value = []
    cursor.value = null
    workingOrdersOnly.value = false
    dialog.value?.close()
  }
  loading.value = source !== 'live'
  if (source === 'live') return
  try {
    if (source === 'paper') {
      const result = await readSubingPortfolioStatus(abort.signal, window)
      if (!abort.signal.aborted) paper.value = result
    } else {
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
    }
  } catch {
    if (!abort.signal.aborted) error.value = true
  } finally {
    if (!abort.signal.aborted) loading.value = false
  }
}, { immediate: true })

async function loadMore() {
  const owner = workspace.value?.selected
  const before = cursor.value
  if (!owner || !before || loading.value || loadingPage.value || mode.value !== 'simnow') return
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
const balance = computed(() => isPaper.value ? paper.value?.account : snapshot.value?.account)
const nativeAccount = computed(() => snapshot.value?.account)
const valuationUnproven = computed(() => isPaper.value && !!paper.value?.account.valuation_unproven?.length)
const portfolioEquity = computed(() => valuationUnproven.value ? null : balance.value?.equity)
const margin = computed(() => valuationUnproven.value ? null : balance.value?.margin)
const floating = computed(() => isPaper.value ? projection.value?.floating : workspace.value?.floating)
const metrics = computed(() => [
  ['账户权益', portfolioEquity.value, valuationUnproven.value ? '存在待核验估值' : (isPaper.value ? '模型权益' : '柜台权益')],
  ['可用资金', isPaper.value ? undefined : nativeAccount.value?.available, isPaper.value ? '模型可用资金未提供' : '柜台可用'],
  ['保证金占用', margin.value, isPaper.value ? '模型保留保证金' : '柜台占用'],
  ['浮动盈亏', floating.value, isPaper.value ? '模型持仓估值' : '已读回持仓'],
  ['已实现净盈亏', isPaper.value ? projection.value?.realized : undefined, isPaper.value ? '当日毛实现盈亏减当日成交费用' : '逐笔成本证据待核对'],
] as const)
const positions = computed(() => isPaper.value
  ? (projection.value?.positions ?? []).map(row => ({
    id: row.contract, contract: row.contract, exchange: undefined, direction: row.direction, quantity: row.quantity,
    average: row.average, today: row.today, yesterday: row.yesterday, frozen: undefined, available_to_close: undefined,
    pnl: row.floating, mark: row.mark,
  }))
  : (snapshot.value?.positions ?? []).filter(row => row.quantity > 0).map(row => ({ ...row, mark: undefined })))
const positionsKnown = computed(() => !!observedAt.value && (isPaper.value ? !!projection.value : !!snapshot.value))
const emptyPositionLabel = computed(() => positionsKnown.value
  ? isPaper.value ? '该账本快照为空仓。' : '最近完整读回为空仓。' : '持仓待提供。')
const workingOrders = computed(() => (snapshot.value?.orders ?? []).filter(row => ['1', '3'].includes(row.status)))
const orders = computed(() => workingOrdersOnly.value ? workingOrders.value : snapshot.value?.orders ?? [])
const points = computed(() => isPaper.value ? projection.value?.daily_equity ?? [] : workspace.value?.daily_equity ??
  (workspace.value?.equity ?? []).map(row => ({
    trading_day: formatBeijingInstant(row.observed_at).slice(0, 10), equity: row.equity, observed_at: row.observed_at,
  })))
const sampledDaily = computed(() => isPaper.value || workspace.value?.daily_equity !== undefined)
const coveredPoints = computed(() => points.value.filter(row => row.equity !== null).length)
const curve = computed(() => returnCurveLayout(points.value.map((row, index) => ({
  value: row.equity === null ? null : Number(row.equity), date: row.trading_day, position: row.observed_at ? Date.parse(row.observed_at) : index,
  segment: isPaper.value ? paper.value?.run_id ?? 'paper' : workspace.value?.selected ?? 'simnow',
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
  if (isPaper.value && paper.value?.run_id && paper.value.sequence) {
    return { name: 'simulation-evidence', query: { source: 'paper', run: paper.value.run_id, seq: String(paper.value.sequence) } }
  }
  if (!isPaper.value && snapshot.value && selected.value) {
    return { name: 'simulation-evidence', query: { source: 'simnow', account: selected.value.alias, at: snapshot.value.observed_at } }
  }
})
const review = computed(() => {
  const scope = isPaper.value ? paper.value?.run_id : workspace.value?.selected
  if (!scope || !tradingDay.value) return undefined
  return { name: 'trade-journal', query: { day: tradingDay.value, source: isPaper.value ? 'SUBING_PAPER' : 'SIMNOW', scope } }
})

const order = shallowRef<Order>()
const archiveFill = shallowRef<Fill>()
const orderIdentity = shallowRef<{ alias: string; id: string; at?: string; generation?: number }>()
const detailLoading = ref(false)
const orderFills = shallowRef<Fill[]>()
const detailError = ref(false)
let evidenceRequest: AbortController | undefined

async function showOrder(id: string, relatedFill?: Fill) {
  const owner = selected.value?.alias
  const at = snapshot.value?.observed_at
  if (mode.value !== 'simnow' || !owner || (!at && !relatedFill)) return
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
    order.value = sampleOrder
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
    <header class="sim-header">
      <h1>模拟交易中心</h1>
      <nav class="sim-segments" aria-label="模拟来源">
        <RouterLink v-for="[key, label] in modes" :key="key"
          :to="{ query: { ...route.query, source: key === 'simnow' ? undefined : key } }"
          :aria-current="mode === key ? 'page' : undefined">{{ label }}</RouterLink>
      </nav>
    </header>

    <SimulationLivePreview v-if="mode === 'live'" />
    <template v-else>
      <nav class="sim-tabs" aria-label="模拟交易中心导航">
        <RouterLink v-for="[key, label] in tabs" :key="key"
          :to="{ query: { ...route.query, view: key === 'overview' ? undefined : key } }"
          :aria-current="view === key ? 'page' : undefined">{{ label }}</RouterLink>
      </nav>
      <section class="sim-context" aria-label="账户来源与快照">
        <div class="sim-line">
          <label v-if="!isPaper && knownAccounts.length" class="sim-line">账户
            <select :value="account ?? workspace?.selected ?? ''" @change="setAccount">
              <option v-for="row in knownAccounts" :key="row.alias" :value="row.alias">{{ row.alias }}</option>
            </select>
          </label>
          <strong v-else>{{ title }}</strong>
          <span v-if="isPaper && paper" class="sim-badge">{{ statuses[paper.status] ?? paper.status }}</span>
          <span v-else-if="selected" class="sim-badge">{{ statuses[selected.status] ?? selected.status }}</span>
          <span class="sim-spacer"></span>
          <button type="button" :disabled="loading" @click="refresh++">刷新</button>
        </div>
        <dl class="sim-snapshot">
          <div><dt>账户来源</dt><dd>{{ isPaper ? '苏冰共享 Paper · 本地独立账本' : 'SimNow 柜台 · VeighNa CTP' }}</dd></div>
          <div v-if="isPaper && paper?.run_id"><dt>模型 Run</dt><dd>{{ paper.run_id }}</dd></div>
          <div><dt>{{ isPaper ? '最近账本提交' : '最近完整柜台读回' }}</dt>
            <dd v-if="observedAt"><time :datetime="observedAt">{{ snapshotStamp }}</time><small v-if="tradingDay"> · 交易日 {{ tradingDay }}</small></dd>
            <dd v-else>未提供</dd>
          </div>
          <div v-if="isPaper"><dt>最近持仓估值</dt>
            <dd v-if="latestPositionValuation"><time :datetime="latestPositionValuation.at">{{ formatBeijingInstant(latestPositionValuation.at, true) }}</time> · {{ latestPositionValuation.contract }}</dd>
            <dd v-else>{{ positionsKnown && !positions.length && !valuationUnproven ? '空仓快照' : '未提供已核验估值' }}</dd>
          </div>
          <div><dt>快照状态</dt><dd role="status">{{ snapshotStatus }}</dd></div>
        </dl>
      </section>
      <p v-if="error" class="sim-warning" role="alert">
        {{ isPaper ? '模型账本读取失败。' : '账户证据读取失败。' }}{{ workspace || paper ? ' 当前显示上次读取。' : '' }}
      </p>
      <p v-else-if="loading && !workspace && !paper" role="status">正在读取账户证据…</p>
      <p v-else-if="workspace?.status === 'NOT_CONFIGURED'" class="sim-warning" role="status">尚未配置 SimNow 账户读回。</p>
      <p v-else-if="workspace && !selected" class="sim-panel" role="status">暂无已登记的 SimNow 账户。</p>
      <p v-if="selected?.last_readback_failure" class="sim-warning" role="status">
        最近失败读回 {{ formatBeijingInstant(selected.last_readback_failure.failed_at) }}
        · 代次 {{ selected.last_readback_failure.generation }}
        <span v-if="selected.last_readback_failure.missing_sections.length">
          · 缺少成功终包 {{ selected.last_readback_failure.missing_sections.map(section => sections[section] ?? section).join('、') }}
        </span>
        · {{ selected.last_readback_failure.reason === 'SIMULATION_FILL_LINK_UNVERIFIED'
          ? '委托与成交关联未通过核对' : selected.last_readback_failure.reason }}
      </p>
      <p v-if="valuationUnproven" class="sim-warning" role="status">
        未完成估值核对的合约 {{ paper?.account.valuation_unproven?.join('、') }}
      </p>
      <template v-if="selected || paper">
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
              <h2>{{ isPaper ? '模型权益曲线' : '柜台权益曲线' }}</h2>
              <nav class="sim-segments" aria-label="权益区间">
                <RouterLink v-for="window in [5, 20]" :key="window" :to="{ query: { ...route.query, days: String(window) } }"
                  :aria-current="window === days ? 'page' : undefined">近 {{ window }} 个交易日</RouterLink>
              </nav>
            </div>
            <ReturnCurveSvg v-if="coveredPoints" :plot="curve" :label="isPaper ? 'Paper 模型权益' : 'SimNow 账户权益采样'" area />
            <p v-else>暂无权益采样。</p>
            <p v-if="isPaper && coveredPoints < points.length">缺少独立估值凭证的交易日留空。</p>
            <small v-if="coveredPoints">{{ sampledDaily ? '已覆盖 ' + coveredPoints + ' 个交易日 · 每日最近已保存权益' : '柜台原始权益采样 · 交易日区间未提供' }}</small>
          </section>

          <section v-if="view === 'overview'" class="sim-panel">
            <div class="sim-panel-head"><h2>{{ isPaper ? '模型账本核验' : '账户读回核验' }}</h2>
              <RouterLink v-if="evidence" :to="evidence">查看证据</RouterLink>
            </div>
            <p v-if="isPaper && paper?.run_id">账本序号 {{ paper.sequence ?? '未提供' }} · {{ paper.run_id }}</p>
            <p v-else-if="snapshot">最近完整读回 · 代次 {{ snapshot.generation ?? '未提供' }}</p>
            <p v-else>暂无可核验记录。</p>
            <dl v-if="snapshot" class="sim-kv">
              <dt>资金</dt><dd>已保存</dd><dt>持仓</dt><dd>{{ snapshot.positions.length }} 条</dd>
              <dt>委托</dt><dd>{{ snapshot.orders.length }} 条</dd><dt>成交</dt><dd>查看同批证据</dd>
            </dl>
          </section>

          <section v-else class="sim-panel">
            <h2>样本期表现</h2>
            <dl class="sim-kv">
              <template v-if="isPaper"><dt>当日权益变化</dt><dd :class="color(paper?.day_net)">{{ amount(valuationUnproven ? null : paper?.day_net) }}</dd></template>
              <dt>最近采样权益</dt><dd>{{ amount(portfolioEquity) }}</dd>
              <dt>{{ isPaper ? '已核验权益降幅' : '采样权益最大降幅（含出入金）' }}</dt><dd>{{ drawdown === null ? '未提供' : drawdown.toFixed(2) + '%' }}</dd>
              <template v-if="!isPaper">
                <dt>最近采样入金</dt><dd>{{ amount(nativeAccount?.deposits) }}</dd>
                <dt>最近采样出金</dt><dd>{{ amount(nativeAccount?.withdrawals) }}</dd>
              </template>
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
            <template v-if="!isPaper && snapshot">
              <p>{{ workingOrders.length ? workingOrders.length + ' 笔委托仍在排队' : '未发现明确仍在排队的原生委托。' }}
                <small v-if="snapshotStamp">快照 {{ snapshotStamp }}</small></p>
              <button v-if="workingOrders.length" type="button" @click="showOrder(workingOrders[0]!.id)">委托详情</button>
              <p v-if="fills.some(row => row.fee == null)">部分已读回成交的逐笔费用待核对。</p>
              <RouterLink v-if="fills.length" :to="{ query: { ...route.query, view: 'fills' } }">查看成交</RouterLink>
            </template>
            <p v-else-if="isPaper && projection && observedAt">{{ projection.intents.length }} 条待执行模型意图
              <small>快照 {{ snapshotStamp }}</small></p>
            <p v-else>暂无已核验的待处理事项。</p>
          </section>
        </div>

        <section v-if="view === 'accounts'" class="sim-panel">
          <h2>账户登记</h2>
          <dl v-if="isPaper" class="sim-kv">
            <dt>账户</dt><dd>苏冰共享 Paper</dd><dt>模型 Run</dt><dd>{{ paper?.run_id ?? '未提供' }}</dd>
            <dt>账本序号</dt><dd>{{ paper?.sequence ?? '未提供' }}</dd>
            <dt>模型现金</dt><dd>{{ amount(paper?.account.cash) }}</dd>
            <dt>进程水位</dt><dd>{{ paper?.worker_at ? formatBeijingInstant(paper.worker_at) : '未提供' }}</dd>
          </dl>
          <div v-else class="sim-table"><table>
            <thead><tr><th>账户别名</th><th>来源</th><th>运行状态</th><th>最近状态变更</th></tr></thead>
            <tbody><tr v-for="row in knownAccounts" :key="row.alias">
              <td><RouterLink :to="{ query: { ...route.query, account: row.alias } }">{{ row.alias }}</RouterLink></td>
              <td>SimNow CTP</td><td>{{ statuses[row.status] ?? row.status }}</td><td>{{ formatBeijingInstant(row.status_at) }}</td>
            </tr></tbody>
          </table></div>
        </section>

        <section v-if="view === 'deployments'" class="sim-panel">
          <h2>策略与账户绑定</h2>
          <template v-if="isPaper">
            <dl class="sim-kv">
              <dt>策略</dt><dd>苏冰共享组合</dd><dt>运行身份</dt><dd>{{ paper?.run_id ?? '未提供' }}</dd>
              <dt>组合政策</dt><dd>{{ paper?.account.policy?.version ?? '未提供' }}</dd>
              <dt>品种</dt><dd>{{ paper?.account.policy?.products?.join('、') || '未提供' }}</dd>
              <dt>运行状态</dt><dd>{{ paper ? statuses[paper.status] ?? paper.status : '未提供' }}</dd>
              <dt>最近进度</dt><dd>{{ observedAt ? formatBeijingInstant(observedAt, true) : '未提供' }}</dd>
            </dl>
            <RouterLink to="/research/subing-decision">打开共享组合工作台</RouterLink>
          </template>
          <dl v-else-if="selected?.deployment" class="sim-kv">
            <dt>策略</dt><dd><RouterLink :to="{ name: 'strategies', params: { strategyId: selected.deployment.strategy_id } }">
              {{ strategies[selected.deployment.strategy_id] ?? selected.deployment.strategy_id }}
            </RouterLink></dd>
            <dt>绑定账户</dt><dd>{{ selected.alias }}</dd>
            <dt>公式版本</dt><dd>{{ selected.deployment.formula_version }}</dd>
            <dt>参数 Profile</dt><dd>{{ selected.deployment.profile_id }}</dd>
            <dt>风险政策</dt><dd>{{ selected.deployment.risk_policy_version }}</dd>
            <dt>物理合约</dt><dd>{{ selected.deployment.instruments.join('、') }}</dd>
            <dt>执行证据</dt><dd><RouterLink v-if="evidence" :to="evidence">核对该账户原生读回</RouterLink><span v-else>待读回</span></dd>
          </dl>
          <p v-else>此账户暂无已登记的策略部署。</p>
        </section>

        <section v-if="view === 'positions'" class="sim-panel">
          <h2>持仓明细</h2>
          <p v-if="!positions.length">{{ emptyPositionLabel }} <small v-if="positionsKnown">快照 {{ snapshotStamp }}</small></p>
          <div v-else class="sim-table" tabindex="0" role="region" aria-label="持仓数据表"><table>
            <thead><tr><th>物理合约</th><th>多空</th><th>手数</th><th>均价</th><th>今仓</th><th>昨仓</th><th>冻结</th><th>可平</th><th>估值价</th><th>浮动盈亏</th></tr></thead>
            <tbody><tr v-for="row in positions" :key="row.id">
              <td><RouterLink v-if="chartLink(row.contract)" :to="chartLink(row.contract)!">{{ row.contract }}</RouterLink><span v-else>{{ row.contract }}</span><small v-if="row.exchange"> · {{ row.exchange }}</small></td>
              <td>{{ direction(row.direction) }}</td><td>{{ row.quantity }}</td><td>{{ row.average ?? '未提供' }}</td>
              <td>{{ row.today ?? '—' }}</td><td>{{ row.yesterday ?? '—' }}</td><td>{{ row.frozen ?? '—' }}</td>
              <td>{{ row.available_to_close ?? '未提供' }}</td><td>{{ row.mark ?? '未提供' }}</td><td :class="color(row.pnl)">{{ amount(row.pnl) }}</td>
            </tr></tbody>
          </table></div>
        </section>

        <section v-if="view === 'orders'" class="sim-panel">
          <div class="sim-panel-head"><h2>{{ isPaper ? '待执行模型意图' : '当日委托' }}</h2>
            <label v-if="!isPaper && snapshot" class="sim-line"><input type="checkbox" v-model="workingOrdersOnly">仅明确在排队</label>
          </div>
          <template v-if="isPaper">
            <p v-if="!projection?.intents.length">{{ projection && observedAt ? '该账本快照无待执行模型意图。' : '模型意图待提供。' }}
              <small v-if="projection && observedAt">快照 {{ snapshotStamp }}</small></p>
            <div v-else class="sim-table" tabindex="0" role="region" aria-label="委托数据表"><table><thead><tr><th>物理合约</th><th>意图</th><th>方向</th><th>时间</th><th>状态</th></tr></thead>
              <tbody><tr v-for="row in projection.intents" :key="row.contract"><td>{{ row.contract }}</td><td>{{ actions[row.kind ?? ''] ?? row.kind ?? '—' }}</td><td>{{ direction(row.side) }}</td>
                <td>{{ row.at ? formatBeijingInstant(row.at) : '未提供' }}</td><td>{{ row.cancel_requested === true ? '取消待处理' : '待模型处理' }}</td></tr></tbody>
            </table></div>
          </template>
          <template v-else>
            <p v-if="!orders.length">{{ observedAt ? (workingOrdersOnly ? '该读回无明确仍在排队的委托。' : '该交易日截至读回无柜台委托。') : '委托待提供。' }}
              <small v-if="observedAt">快照 {{ snapshotStamp }}</small></p>
            <div v-else class="sim-table" tabindex="0" role="region" aria-label="委托数据表"><table>
              <thead><tr><th>原生委托</th><th>合约</th><th>方向 · 开平</th><th>委托价</th><th>成交 / 委托</th><th>未成交</th><th>状态</th><th>报单时间</th></tr></thead>
              <tbody><tr v-for="row in orders" :key="row.id"><td><button class="sim-link" type="button" @click="showOrder(row.id)">{{ row.id }}</button></td>
                <td>{{ row.contract }}</td><td>{{ direction(row.direction) }} · {{ actions[row.offset] ?? row.offset }}</td><td>{{ row.price }}</td>
                <td>{{ row.filled }} / {{ row.quantity }} 手</td><td>{{ row.quantity - row.filled }} 手</td>
                <td><span class="sim-badge">{{ orderStatuses[row.status] ?? row.status }}</span></td><td>{{ row.occurred_at ? formatBeijingInstant(row.occurred_at) : '未提供' }}</td>
              </tr></tbody>
            </table></div>
          </template>
        </section>

        <section v-if="view === 'fills'" class="sim-panel">
          <div class="sim-panel-head"><h2>{{ isPaper ? '模拟成交' : '柜台成交' }}</h2>
            <RouterLink v-if="review" :to="review">复盘此交易日</RouterLink>
          </div>
          <template v-if="isPaper">
            <p v-if="!projection?.fills.length">{{ projection ? '暂无已提交的模型成交。' : '模型成交待提供。' }}</p>
            <div v-else class="sim-table" tabindex="0" role="region" aria-label="成交数据表"><table><thead><tr><th>模型成交身份</th><th>合约</th><th>方向 · 操作</th><th>价</th><th>手数</th><th>模型时点</th><th>费用</th></tr></thead>
              <tbody><tr v-for="row in projection.fills" :key="row.contract + row.fill_id"><td>{{ row.fill_id }}</td><td>{{ row.contract }}</td>
                <td>{{ direction(row.order_side) }} · {{ actions[row.action] ?? row.action }}</td><td>{{ row.price }}</td><td>{{ row.quantity }}</td>
                <td>{{ formatBeijingInstant(row.fill_at) }}</td><td>{{ row.fee ?? '未提供' }}</td>
              </tr></tbody></table><small>当前 Run 最近最多 100 笔已提交模型成交。</small>
            </div>
          </template>
          <template v-else>
            <p v-if="!fills.length">{{ snapshot ? '暂无已归档柜台成交。' : '成交待提供。' }}</p>
            <div v-else class="sim-table" tabindex="0" role="region" aria-label="成交数据表"><table>
              <thead><tr><th>原生成交</th><th>委托</th><th>合约</th><th>方向 · 开平</th><th>价</th><th>手数</th><th>柜台时间</th><th>手续费</th></tr></thead>
              <tbody><tr v-for="row in fills" :key="row.id"><td>{{ row.id }}</td>
                <td><button class="sim-link" type="button" @click="showOrder(row.order_id, row)">{{ row.order_id }}</button></td>
                <td>{{ row.contract }}</td><td>{{ direction(row.direction) }} · {{ actions[row.offset] ?? row.offset }}</td><td>{{ row.price }}</td><td>{{ row.quantity }}</td>
                <td>{{ formatBeijingInstant(row.occurred_at) }}</td><td>{{ row.fee ?? '未提供' }}</td>
              </tr></tbody>
            </table></div>
            <p v-if="pageError" class="sim-warning" role="alert">更早成交读取失败。</p>
            <button v-if="cursor" type="button" :disabled="loading || loadingPage" @click="loadMore">加载更早成交</button>
          </template>
        </section>

        <div v-if="view === 'risk'" class="sim-columns">
          <section class="sim-panel">
            <h2>账户风险</h2>
            <dl class="sim-kv">
              <dt>保证金占用</dt><dd>{{ amount(margin) }}</dd>
              <dt>保证金占权益</dt><dd>{{ marginRatio === null ? '未提供' : marginRatio.toFixed(2) + '%' }}</dd>
              <dt>可用资金</dt><dd>{{ amount(nativeAccount?.available) }}</dd>
              <dt>单品种保证金集中度</dt><dd>未提供</dd>
              <dt>风险政策</dt><dd>{{ isPaper ? paper?.account.policy?.version ?? '未提供' : selected?.deployment?.risk_policy_version ?? '未提供' }}</dd>
            </dl>
          </section>
          <section class="sim-panel">
            <h2>风控记录</h2>
            <p v-if="!isPaper">当前未提供独立风险记录。柜台委托状态可在「委托」页核查。</p>
            <p v-else-if="!projection?.risk_records.length">{{ projection ? '该 Run 暂无已提交的风险记录。' : '风险记录待提供。' }}</p>
            <ul v-else class="sim-list"><li v-for="(row,index) in projection.risk_records" :key="index">
              <strong>{{ row.contract ?? '组合' }}</strong> · {{ row.reason }} <small>{{ row.at ? formatBeijingInstant(row.at) : '时间未提供' }}</small>
            </li></ul>
          </section>
        </div>

        <section v-if="view === 'evidence'" class="sim-panel">
          <h2>{{ isPaper ? '模型提交证据' : '柜台四段原生读回' }}</h2>
          <dl v-if="isPaper && paper?.run_id" class="sim-kv">
            <dt>Run</dt><dd>{{ paper.run_id }}</dd><dt>账本序号</dt><dd>{{ paper.sequence ?? '未提供' }}</dd>
            <dt>交易日</dt><dd>{{ tradingDay ?? '未提供' }}</dd>
          </dl>
          <dl v-else-if="snapshot" class="sim-kv">
            <dt>账户</dt><dd>{{ selected?.alias }}</dd><dt>交易日</dt><dd>{{ snapshot.trading_day }}</dd>
            <dt>采样时间</dt><dd>{{ formatBeijingInstant(snapshot.observed_at) }}</dd>
            <dt>采样代次</dt><dd>{{ snapshot.generation ?? '未提供' }}</dd>
          </dl>
          <RouterLink v-if="evidence" :to="evidence">{{ isPaper ? '核对账本原件' : '查看完整采样与原生关联' }}</RouterLink>
          <p v-else>暂无可核验记录。</p>
        </section>
      </template>
    </template>

    <dialog ref="dialog" class="sim-dialog" aria-labelledby="simulation-order-title" @close="closeDetail">
      <div class="sim-panel-head"><h2 id="simulation-order-title">委托详情</h2><button type="button" autofocus @click="dialog?.close()">关闭</button></div>
      <p>{{ orderIdentity?.alias }} · {{ orderIdentity?.id }}</p>
      <p v-if="orderIdentity?.at">
        {{ archiveFill ? '首次留存此成交的完整采样' : '完整采样' }}
        · 代次 {{ orderIdentity.generation }} · {{ formatBeijingInstant(orderIdentity.at, true) }}
      </p>
      <dl v-if="order" class="sim-kv">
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
  </main>
</template>
