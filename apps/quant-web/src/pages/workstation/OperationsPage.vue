<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, type RouteLocationRaw } from 'vue-router'
import UiIcon from '@/components/common/UiIcon.vue'
import { readWorkstationHealth } from '@/api/runtime'
import { readStrategies, readStrategyRuntime, type StrategyDomain } from '@/api/strategyCenter'
import { readSimulationWorkspace, simulationAccountLabel } from '@/api/simulationCenter'
import { readRuns } from '@/api/backtestCenter'
import { readResearchTasks } from '@/api/statisticsResearch'
import { useWorkstationRead } from '@/composables/useWorkstationRead'
import { useWorkstationAccounts } from '@/composables/useWorkstationAccounts'
import { componentRows, coverageWindowLink, healthLabel, liveCoverageBreakdown, liveCoverageIssue, liveCoverageLocation, needsAttention } from '@/utils/workstationHealth'
import { completedMinuteStrip, coverageProgress, instant, serviceProgress } from '@/utils/operationsProgress'
import { formatBeijingInstant as time } from '@/utils/marketDisplay'
import { monitorMoney } from '@/utils/simulationPresentation'
import { activityChartLink, workstationChartLink } from '@/utils/workstationRoutes'
import { physicalContract } from '@/utils/workstationAccounts'

const tabs = [
  ['', '运行概览'], ['strategy', '策略运行'], ['account', '账户概览'], ['tasks', '任务与异常'],
] as const
const route = useRoute()
const view = computed(() => tabs.find(([key]) => key === route.query.view)?.[0] ?? '')
const taskView = computed(() => view.value === 'tasks')
const showIssues = computed(() => route.query.section === 'exceptions')
const showActions = computed(() => route.query.section === 'actions')
const tab = (view?: string, section?: string) => ({ name: 'operations', query: { view: view || undefined, section } })
const healthRead = useWorkstationRead(readWorkstationHealth)
const directoryRead = useWorkstationRead(readStrategies)
const strategyRead = useWorkstationRead(readStrategyRuntime)
const simulation = useWorkstationRead(readSimulationWorkspace)
const backtests = useWorkstationRead(signal => readRuns({
  strategy_id: '', product: '', signal_frequency: '', start: '', end: '', status: '',
}, 0, 10, signal), taskView)
const research = useWorkstationRead(readResearchTasks, taskView)
const { subing, subingAccount, rows } = useWorkstationAccounts()
const health = healthRead.value
const model = subing.value
const live = computed(() => health.value?.components.live_market)
const archive = computed(() => health.value?.components.after_market)
const services = computed(() => serviceProgress(health.value))
const coverage = computed(() => coverageProgress(health.value))
const coverageIssues = computed(() => liveCoverageBreakdown(live.value?.coverage))
const coverageReadCurrent = computed(() => !!live.value?.coverage && !live.value.error_type
  && ['ok', 'degraded'].includes(live.value.status))
const marketRows = computed(() => {
  const priority: Record<string, number> = { lagging: 0, pending: 1, unverified: 2, ok: 3, not_due: 4 }
  return Object.entries(live.value?.coverage ?? {}).sort(([a, left], [b, right]) =>
    (priority[left.state] ?? 5) - (priority[right.state] ?? 5) || a.localeCompare(b))
    .map(([product, fact]) => {
      const minutes = completedMinuteStrip(fact)
      return { product, fact, minutes, to: coverageWindowLink(product, fact) ?? '/system#quality' }
    })
})
const marketPreview = computed(() => {
  const rows = marketRows.value
  const healthy = rows.find(row => row.fact.state === 'ok')
  return rows.length > 3 && healthy && !rows.slice(0, 3).includes(healthy)
    ? [...rows.slice(0, 2), healthy] : rows.slice(0, 3)
})
const hours = (at?: string | null) => time(at).split(' ')[1] ?? '—'
const minuteStamp = (at?: string | null) => time(at).replace(' 北京时间', '')
const knownDays = computed(() => [...new Set(marketRows.value.map(row => row.fact.trading_day).filter(Boolean))])

const labels: Record<string, string> = {
  AVAILABLE: '可用', UNKNOWN: '待核验', UNVERIFIED: '待核验', UNAVAILABLE: '来源不可用', STALE: '状态过期',
  BLOCKED: '运行受阻', DISABLED: '未启用', WAITING: '等待推进', RESEARCH_ONLY: '仅研究',
  RUNNING: '运行中', SESSION_BREAK: '时段间休市', SESSION_COMPLETE: '本交易日已处理完毕',
  SESSION_CLOSED: '休市等待', STALE_OR_STOPPED: '过期或已停止', INTERRUPTED: '观察中断',
  NOT_STARTED: '尚未启动', NOT_REGISTERED: '尚未登记', WAITING_OBSERVATIONS: '等待完整行情',
  WAITING_EXECUTION_FACTS: '等待执行事实', WAITING_MARKET_METADATA: '等待交易日历或主力合约',
  WARMING_UP: '模型准备中', waiting_archive: '等待盘后归档', calculating: '计算中',
  current: '参考计算已更新', not_due: '未到时点', ok: '已到齐', pending: '等待到齐',
  lagging: '行情落后', unverified: '待核验', QUEUED: '排队中', SUCCEEDED: '已完成',
  FAILED: '失败', CANCELED: '已取消', CANCELING: '取消中',
}
const label = (status?: string | null) => status ? labels[status] ?? healthLabel(status) : '待核验'
const problemStates = new Set(['BLOCKED', 'STALE', 'UNKNOWN', 'UNVERIFIED', 'UNAVAILABLE', 'FAILED',
  'STALE_OR_STOPPED', 'INTERRUPTED', 'WAITING_OBSERVATIONS', 'WAITING_EXECUTION_FACTS', 'WAITING_MARKET_METADATA'])
const tone = (status?: string | null) => {
  if (status === 'FAILED' || status === 'failed') return 'bad'
  if (status && (problemStates.has(status) || needsAttention(status))) return 'warn'
  if (status && ['AVAILABLE', 'RUNNING', 'SUCCEEDED', 'ok', 'current'].includes(status)) return 'ok'
  return 'muted'
}
const domainNames: Record<StrategyDomain, string> = { newow: '牛哇', subing: '苏冰', htdy: '火天大有', bd: '波段', luyao: '路遥' }
const paperVerified = computed(() => subing.status.value === 'ready' && subingAccount.value.verified)
const paperAt = computed(() => latest(model.value?.products.flatMap(product =>
  product.accounts.map(account => account.valuation_at)) ?? []))
function latest(values: (string | null | undefined)[]) {
  return values.filter((at): at is string => Number.isFinite(instant(at)))
    .reduce<string | undefined>((result, at) => !result || instant(at) > instant(result) ? at : result, undefined)
}
const paperStatus = computed(() => subing.status.value === 'error' ? '模型读取失败'
  : subing.status.value === 'loading' ? '正在读取' : label(model.value?.status))
const paperEvidence = computed<RouteLocationRaw>(() => model.value?.run_id && model.value.sequence != null
  ? { name: 'simulation-evidence', query: { source: 'paper', run: model.value.run_id, seq: String(model.value.sequence) } }
  : { name: 'subing-decision' })
const paperProgress = computed(() => {
  const journal = model.value?.sequence
  const waiting = model.value?.missing_observations?.length
  return [journal != null && `账本序号 ${journal}`, waiting && `${waiting} 条输入待到`].filter(Boolean).join(' · ') || '—'
})
const signals = computed(() => (model.value?.products ?? []).flatMap(product => product.accounts.flatMap(account => {
  const contract = physicalContract(product.product, account.contract)
  const at = latest((account.decisions_with_actions ?? []).filter(decision => decision.actions?.length).map(decision => decision.at))
  return contract && at ? [{ product: product.product, contract, at }] : []
})).sort((a, b) => instant(b.at) - instant(a.at)))
const latestDecision = computed(() => latest(model.value?.products.flatMap(product =>
  product.accounts.map(account => account.latest_decision?.at)) ?? []))

const strategyRows = computed(() => (Object.keys(domainNames) as StrategyDomain[]).map(domain => {
  const fact = strategyRead.value.value?.domains[domain]
  const definitions = directoryRead.value.value?.items.filter(item => item.domain === domain) ?? []
  const to: RouteLocationRaw = { name: 'strategies', params: { strategyId: definitions[0]?.strategy_id } }
  return { domain, fact, definitions, to, name: domainNames[domain],
    status: domain === 'subing' && model.value ? model.value.status
      : fact && problemStates.has(fact.status) ? fact.status : fact?.domain_status ?? fact?.status,
    at: domain === 'subing' ? latestDecision.value ?? model.value?.observed_at ?? fact?.source_as_of : fact?.source_as_of }
}))

const simNow = simulation.value
const simAccounts = computed(() => simNow.value?.accounts ?? [])
const simSnapshot = computed(() => simNow.value?.readback)
const selectedSim = computed(() => simAccounts.value.find(account => account.alias === simNow.value?.selected))
const simVerified = computed(() => selectedSim.value?.status === 'OBSERVING' && !!simSnapshot.value)
const simPositions = computed(() => (simSnapshot.value?.positions ?? []).filter(row => row.quantity > 0))
const simOrders = computed(() => (simSnapshot.value?.orders ?? []).filter(row => ['1', '3', 'a', 'b', 'c'].includes(row.status)))
const simOrderLabels: Record<string, string> = { '1': '部分成交 · 排队', '3': '未成交 · 排队', a: '状态未知', b: '尚未触发', c: '已触发' }
const paperRows = computed(() => rows.value.filter(row => showActions.value ? row.actions.length : row.positions.length))
const simLink = (account?: string) => ({ name: 'simulations', query: { view: 'accounts', account } })
function simEvidence(account: string) {
  const at = account === selectedSim.value?.alias ? simSnapshot.value?.observed_at : undefined
  return at ? { name: 'simulation-evidence', query: { source: 'simnow', account, at } } : simLink(account)
}
function contractChart(contract: string, frequency: '15m' | '30m', at?: string) {
  const product = contract.replace(/\d+$/, '')
  if (!physicalContract(product, contract)) return undefined
  return workstationChartLink({ view: 'free', symbol: product.toLowerCase(), contract: contract.toUpperCase(),
    seriesKind: 'contract', frequency, focusBarEnd: at })
}

interface Issue {
  id: string
  title: string
  detail: string
  to: RouteLocationRaw
  fields: [string, string][]
  gaps?: MarketGap[]
}

const marketGaps = computed(() => marketRows.value.filter(row => liveCoverageIssue(row.fact) === 'gap')
  .sort((left, right) => (instant(left.fact.first_missing_bar_end) || Infinity)
    - (instant(right.fact.first_missing_bar_end) || Infinity) || left.product.localeCompare(right.product))
  .map(({ product, fact, to }) => ({
    product,
    contract: fact.contract,
    firstMissing: fact.first_missing_bar_end,
    expected: fact.expected_bar_end,
    observed: fact.last_observed_bar_end,
    waitingInputs: (model.value?.missing_observations ?? [])
      .filter(([, symbol]) => symbol.toLowerCase() === product.toLowerCase()),
    to,
  })))
type MarketGap = (typeof marketGaps.value)[number]

const issues = computed<Issue[]>(() => {
  const result: Issue[] = []
  const gaps = marketGaps.value
  if (gaps.length) {
    const caughtUp = gaps.filter(row => instant(row.observed) >= instant(row.expected)).length
    const first = gaps.find(row => Number.isFinite(instant(row.firstMissing)))?.firstMissing
    result.push({
      id: 'market-coverage-gap',
      title: '行情完成分钟缺口',
      detail: `影响 ${gaps.length} 个品种${first ? ' · 最早首缺 ' + minuteStamp(first) : ''}`,
      to: liveCoverageLocation('gap'),
      fields: [
        ['行情心跳', time(live.value?.last_heartbeat_at)],
        ['最新端点已到', `${caughtUp} / ${gaps.length} 个受影响品种`],
      ],
      gaps,
    })
  }
  for (const row of componentRows(health.value).filter(row => needsAttention(row.status))) {
    if (row.key === 'live_market' && result.length && !row.diagnostic) continue
    const hash = row.key === 'after_market' ? '#maintenance' : row.key === 'weekly_audit' ? '#logs' : '#runtime'
    result.push({ id: row.key, title: row.title, detail: [healthLabel(row.status), row.diagnostic].filter(Boolean).join(' · '),
      to: { name: 'system', hash }, fields: [['健康快照', time(health.value?.generated_at)],
        ...(row.key === 'after_market' ? [['应归档交易日', archive.value?.expected_trading_day ?? '—'],
          ['最近成功交易日', archive.value?.last_successful_trading_day ?? '—'],
          ['最近更新', time(archive.value?.current_run?.updated_at ?? archive.value?.last_run?.finished_at)]] as [string, string][] : [])] })
  }
  const sources: [string, string, string, RouteLocationRaw][] = [
    ['health', '运行健康', healthRead.state.value, '/system#runtime'],
    ['strategy', '策略运行状态', strategyRead.state.value, '/strategies'],
    ['directory', '策略目录', directoryRead.state.value, '/strategies'],
    ['paper', '苏冰 Paper', subing.status.value, '/research/subing-decision'],
    ['sim', 'SimNow 柜台读回', simulation.state.value, '/simulations'],
  ]
  for (const [id, title, state, to] of sources) {
    if (state === 'error') result.push({ id, title, detail: '读取失败', to, fields: [] })
  }
  for (const account of simAccounts.value.filter(account => account.status !== 'OBSERVING')) {
    result.push({ id: 'sim-' + account.alias, title: `SimNow · ${account.alias}`,
      detail: simulationAccountLabel(account.status), to: simLink(account.alias), fields: [
        ['状态时间', time(account.status_at)], ['最近读回', time(account.alias === selectedSim.value?.alias ? simSnapshot.value?.observed_at : undefined)],
      ] })
  }
  for (const row of strategyRows.value) {
    if (!row.status || (!problemStates.has(row.status) && !problemStates.has(row.fact?.status ?? ''))) continue
    if (row.domain === 'subing' && subing.status.value === 'error') continue
    result.push({ id: 'strategy-' + row.domain, title: `${row.name}策略运行`, detail: label(row.status), to: row.to,
      fields: [['来源', row.fact?.source ?? '苏冰模型账本'], ['最近核验', time(row.at)], ['诊断', row.fact?.diagnostic ?? '—']] })
  }
  return result
})
const taskRows = computed(() => {
  const current = archive.value?.current_run
  const base = [
    { id: 'market', name: '行情更新', source: '盘中行情', status: live.value?.status, progress: coverage.value.due
      ? `${coverage.value.complete} / ${coverage.value.due} 品种` : coverage.value.notDue ? '未到时点' : '—',
    at: live.value?.last_bar_at, to: '/system#quality' },
    { id: 'archive', name: '盘后归档', source: archive.value?.expected_trading_day ?? '正式行情',
      status: current ? 'RUNNING' : archive.value?.run_state ?? archive.value?.status,
      progress: current?.current_symbol ?? archive.value?.last_successful_trading_day ?? '—',
      at: current?.updated_at ?? archive.value?.last_run?.finished_at, to: '/system#maintenance' },
  ]
  return [...base, ...strategyRows.value.filter(row => row.domain === 'newow' || row.domain === 'subing').map(row => ({
    id: row.domain, name: '策略计算', source: row.name, status: row.status,
    progress: row.domain === 'subing' ? paperProgress.value : label(row.fact?.domain_status),
    at: row.domain === 'subing' ? latestDecision.value : typeof row.fact?.watermark === 'string' ? row.fact.watermark : undefined,
    to: row.to,
  })), ...(backtests.value.value?.items ?? []).map(run => ({
    id: 'backtest-' + run.run_id, name: '回测运行', source: [run.config.product, run.config.contract === run.config.product ? null : run.config.contract].filter(Boolean).join(' · '),
    status: run.status, progress: run.phase ?? '—', at: run.updated_at,
    to: { name: 'backtests', params: { runId: run.run_id } },
  })), ...(research.value.value?.items ?? []).slice(0, 10).map(task => ({
    id: 'research-' + task.id, name: '研究任务', source: task.request.source.kind, status: task.status,
    progress: task.reason ?? '—', at: task.updated_at ?? task.finished_at ?? task.started_at,
    to: { name: 'statistics-research', params: { taskId: task.id } },
  }))]
})

const drawer = ref<HTMLDialogElement>()
const issue = ref<Issue>()
async function openIssue(row: Issue) {
  issue.value = row
  await nextTick()
  drawer.value?.showModal()
}
watch(() => route.fullPath, () => drawer.value?.close())
const readers = [healthRead, directoryRead, strategyRead, simulation]
const loading = computed(() => readers.some(read => read.state.value === 'loading') || subing.status.value === 'loading')
function refresh() {
  for (const reader of readers) void reader.refresh()
  void subing.refresh()
  if (taskView.value) {
    void backtests.refresh()
    void research.refresh()
  }
}
</script>

<template>
  <main class="operations">
    <header class="op-heading">
      <div>
        <h1>运行总览</h1>
        <p v-if="knownDays.length === 1">行情交易日 <span class="op-num">{{ knownDays[0] }}</span></p>
      </div>
      <div class="op-controls">
        <span v-if="health">健康快照 {{ time(health.generated_at) }}</span>
        <span v-else-if="healthRead.state.value === 'error'">运行健康读取失败</span>
        <button type="button" class="ws-button" :disabled="loading" @click="refresh">
          <UiIcon name="refresh" :size="15" />{{ loading ? '读取中' : '刷新' }}
        </button>
      </div>
    </header>
    <nav class="op-tabs" aria-label="运行总览子页面">
      <RouterLink v-for="[key, title] in tabs" :key="key" :to="tab(key)" :aria-current="view === key ? 'page' : undefined">
        {{ title }}
      </RouterLink>
    </nav>

    <template v-if="!view">
      <div class="op-metrics" aria-label="运行读回摘要">
        <div class="op-card op-metric"><span><UiIcon name="server" :size="16" /> 运行服务</span>
          <strong class="op-num">{{ services.known ? services.running : '—' }}<small v-if="services.known"> / {{ services.known }} 在线</small></strong>
          <small>{{ services.known ? '按已知进程状态统计' : '进程状态待核验' }}<template v-if="services.unknown"> · {{ services.unknown }} 项待核验</template></small>
        </div>
        <div class="op-card op-metric"><span><UiIcon name="chart" :size="16" /> 完成分钟覆盖</span>
          <strong class="op-num">{{ coverage.due ? coverage.complete : '—' }}<small v-if="coverage.due"> / {{ coverage.due }} 品种</small></strong>
          <small>{{ coverage.notDue ? '当前未到应收分钟' : coverage.due ? '按各品种应到端点核对' : '覆盖待核验' }}</small>
          <div v-if="coverageReadCurrent" class="op-toggle" aria-label="按问题筛选分钟覆盖">
            <RouterLink :to="liveCoverageLocation('gap')">{{ coverageIssues.gap }} 个分钟缺口</RouterLink>
            <RouterLink :to="liveCoverageLocation('unverified')">{{ coverageIssues.unverified }} 个覆盖待核验</RouterLink>
          </div>
        </div>
        <div class="op-card op-metric"><span><UiIcon name="history" :size="16" /> 最近成功归档</span>
          <strong class="op-num">{{ archive?.last_successful_trading_day ?? '—' }}</strong>
          <small>{{ archive?.current_run ? '归档中' : label(archive?.run_state ?? archive?.status) }}<template v-if="archive?.expected_trading_day"> · 应归档 {{ archive.expected_trading_day }}</template></small>
        </div>
        <div class="op-card op-metric"><span><UiIcon name="bell" :size="16" /> 需关注事项</span>
          <strong class="op-num" :class="{ warn: issues.length }">{{ loading && !issues.length ? '—' : issues.length }}<small> 项</small></strong>
          <RouterLink :to="tab('tasks', 'exceptions')">查看异常中心 ›</RouterLink>
        </div>
      </div>
      <section class="op-card">
        <header><h2>行情与策略推进</h2><RouterLink to="/system#quality">行情质量 ›</RouterLink></header>
        <div class="op-body">
          <p v-if="!marketPreview.length" class="op-empty">{{ healthRead.state.value === 'error' ? '行情健康读取失败' : '当前暂无品种分钟覆盖证据' }}</p>
          <template v-else>
            <p class="op-legend">近 12 个应到分钟　<span class="ok">实色 已到</span>　<span class="warn">斜纹 缺失</span>　空框 待核验</p>
            <div v-for="{ product, fact, minutes, to } in marketPreview" :key="product" class="op-track">
              <RouterLink :to="to">{{ fact.contract ?? product.toUpperCase() }}</RouterLink>
              <div v-if="minutes.length" class="op-strip" :aria-label="`${fact.contract ?? product} 逐分钟覆盖`">
                <span v-for="cell in minutes" :key="cell.at" :class="cell.state"
                  :title="`${time(cell.at)} · ${cell.state === 'arrived' ? '已到' : cell.state === 'missing' ? '缺失' : '待核验'}`" />
              </div>
              <small v-else>应到 {{ minuteStamp(fact.expected_bar_end) }} · 实际 {{ minuteStamp(fact.last_observed_bar_end) }} · 首缺 {{ minuteStamp(fact.first_missing_bar_end) }}</small>
              <small v-if="minutes.length" class="op-num">{{ hours(fact.last_observed_bar_end) }}</small>
              <span class="op-status" :class="tone(fact.state)">{{ fact.state === 'lagging' && instant(fact.last_observed_bar_end) >= instant(fact.expected_bar_end) ? '有历史缺口' : label(fact.state) }}</span>
            </div>
          </template>
          <div class="op-track op-paper-track">
            <RouterLink :to="tab('strategy')">苏冰策略计算</RouterLink>
            <small>{{ latestDecision ? `最近决策 ${time(latestDecision)}` : paperProgress }}</small>
            <span class="op-status" :class="tone(model?.status)">{{ paperStatus }}</span>
          </div>
        </div>
      </section>
    </template>

    <div v-if="!view || taskView && showIssues" :class="{ 'op-dual': !view }">
      <section class="op-card">
        <header><h2>{{ view ? '异常中心' : '需关注事项' }}</h2>
          <nav v-if="taskView" class="op-toggle" aria-label="任务分类">
            <RouterLink :to="tab('tasks')">任务监控</RouterLink>
            <RouterLink :to="tab('tasks', 'exceptions')" aria-current="page">异常中心 · {{ issues.length }}</RouterLink>
          </nav>
          <RouterLink v-else :to="tab('tasks', 'exceptions')">查看全部 ›</RouterLink>
        </header>
        <p v-if="!issues.length" class="op-empty">{{ loading ? '正在核对数据来源…' : '本次读回未报告异常' }}</p>
        <button v-for="row in view ? issues : issues.slice(0, 3)" :key="row.id" class="op-listrow" type="button" @click="openIssue(row)">
          <span class="op-alert-icon" aria-hidden="true"><UiIcon name="bell" :size="17" /></span>
          <span><strong>{{ row.title }}</strong><small>{{ row.detail }}</small></span><span aria-hidden="true">›</span>
        </button>
      </section>
      <section v-if="!view" class="op-card">
        <header><h2>策略运行</h2><RouterLink :to="tab('strategy')">查看策略 ›</RouterLink></header>
        <RouterLink v-for="row in strategyRows.filter(row => ['newow', 'subing'].includes(row.domain))" :key="row.domain" class="op-listrow" :to="row.to">
          <span><strong>{{ row.name }}</strong><small>{{ row.domain === 'subing' ? paperProgress : '策略域状态' }}</small></span>
          <span class="op-status" :class="tone(row.status)">{{ label(row.status) }}</span>
        </RouterLink>
      </section>
    </div>

    <template v-if="view === 'strategy'">
      <section class="op-card">
        <header><h2>策略运行概览</h2><RouterLink to="/strategies">策略中心 ›</RouterLink></header>
        <p v-if="strategyRead.state.value === 'error' || directoryRead.state.value === 'error'" class="op-empty">
          {{ strategyRead.state.value === 'error' ? '策略运行状态读取失败。' : '' }}{{ directoryRead.state.value === 'error' ? '策略目录读取失败。' : '' }}
        </p>
        <div class="op-scroll"><table aria-label="策略运行概览">
          <thead><tr><th>策略／来源</th><th>业务状态</th><th>计算进度</th><th>最近证据</th><th>待处理</th></tr></thead>
          <tbody><tr v-for="row in strategyRows" :key="row.domain">
            <th scope="row">
              <RouterLink :to="row.to">{{ row.name }}</RouterLink>
              <small>{{ row.domain === 'subing' ? '共享 Paper' : '策略域状态' }}</small>
              <small v-if="row.definitions.length > 1" class="op-definitions">
                <RouterLink v-for="definition in row.definitions" :key="definition.strategy_id" :to="{ name: 'strategies', params: { strategyId: definition.strategy_id } }">{{ definition.name }}</RouterLink>
              </small>
            </th>
            <td><span class="op-status" :class="tone(row.status)">{{ row.domain === 'subing' && model ? paperStatus : label(row.status) }}</span></td>
            <td>{{ row.domain === 'subing' ? paperProgress : label(row.fact?.domain_status) }}</td>
            <td>{{ time(row.at) }}</td>
            <td>{{ row.domain === 'subing' && paperVerified ? rows.flatMap(row => row.actions).length + ' 项模型动作' : row.fact?.diagnostic ?? '—' }}</td>
          </tr></tbody>
        </table></div>
      </section>
      <section class="op-card">
        <header><h2>最近信号</h2><RouterLink :to="strategyRows.find(row => row.domain === 'subing')?.to ?? '/strategies'">苏冰策略详情 ›</RouterLink></header>
        <div v-if="signals.length" class="op-scroll"><table aria-label="最近信号">
          <thead><tr><th>决策时间</th><th>策略／来源</th><th>物理合约</th><th>信号性质</th><th>行情</th></tr></thead>
          <tbody><tr v-for="signal in signals.slice(0, 10)" :key="signal.contract">
            <td>{{ time(signal.at) }}</td><td>苏冰共享 Paper<small v-if="!paperVerified">最近快照 · 待核验</small></td>
            <td>{{ signal.contract }}</td><td>模型决策</td>
            <td><RouterLink :to="contractChart(signal.contract, '30m', signal.at) ?? '/market'">看图 · 30m</RouterLink></td>
          </tr></tbody>
        </table></div>
        <p v-else class="op-empty">{{ subing.status.value === 'error' ? '苏冰决策读取失败' : '暂无可定位的苏冰决策记录' }}</p>
      </section>
    </template>

    <section v-if="!view || view === 'account'" class="op-card">
      <header><h2>{{ view ? '账户概览' : '账户快照' }}</h2><RouterLink v-if="!view" :to="tab('account')">查看持仓 ›</RouterLink></header>
      <div class="op-scroll"><table aria-label="账户快照">
        <thead><tr><th>账户来源</th><th>状态</th><th>估值／读回时间</th><th>权益（元）</th><th>日内净损益（元）</th><th>证据</th></tr></thead>
        <tbody>
          <tr>
            <th scope="row">苏冰共享 Paper</th><td><span class="op-status" :class="tone(model?.status)">{{ paperStatus }}</span><small v-if="model && !model.run_id">尚无运行记录</small></td>
            <td>{{ time(paperAt) }}<small>最近提交 {{ time(model?.observed_at) }}</small></td>
            <td class="op-num">{{ model?.account.valuation_unproven?.length ? '待核验' : monitorMoney(model?.account.equity) }}<small v-if="model?.account.equity && !paperVerified">最近可读权益</small></td>
            <td class="op-num">{{ model?.account.valuation_unproven?.length ? '待核验' : monitorMoney(model?.day_net) }}<small v-if="model?.day_net">{{ model.trading_day }}<template v-if="!paperVerified"> · 历史快照</template></small></td>
            <td><RouterLink :to="paperEvidence">账户证据</RouterLink></td>
          </tr>
          <tr v-for="account in simAccounts" :key="account.alias">
            <th scope="row">SimNow · {{ account.alias }}</th>
            <td><span class="op-status" :class="account.status === 'OBSERVING' && account.alias === selectedSim?.alias && simSnapshot ? 'ok' : 'muted'">{{ account.status === 'OBSERVING' && (account.alias !== selectedSim?.alias || !simSnapshot) ? '本页读回待核验' : simulationAccountLabel(account.status) }}</span></td>
            <td>{{ time(account.alias === selectedSim?.alias ? simSnapshot?.observed_at : undefined) }}</td>
            <td class="op-num">{{ account.alias === selectedSim?.alias && simSnapshot ? monitorMoney(simSnapshot.account.equity) : '待核验' }}<small v-if="account.alias === selectedSim?.alias && simSnapshot && !simVerified">最近快照</small></td>
            <td>—</td><td><RouterLink :to="simEvidence(account.alias)">账户证据</RouterLink></td>
          </tr>
          <tr v-if="!simAccounts.length">
            <th scope="row">SimNow</th><td colspan="4">{{ simulation.state.value === 'error' ? '账户读取失败' : simulation.state.value === 'loading' ? '正在读取' : simNow?.status === 'NOT_CONFIGURED' ? '读回未配置' : '暂无登记账户' }}</td>
            <td><RouterLink :to="simLink()">模拟交易</RouterLink></td>
          </tr>
          <tr v-if="view === 'account' && model?.predecessor">
            <th scope="row">苏冰已封存运行<small>{{ model.predecessor.run_id }}</small></th><td>已封存</td>
            <td>{{ time(model.predecessor.observed_at) }}</td><td class="op-num">{{ monitorMoney(model.predecessor.equity) }}</td>
            <td>—<small>封存段净损益 {{ monitorMoney(model.predecessor.net) }}</small></td>
            <td><RouterLink :to="{ name: 'simulation-evidence', query: { source: 'paper', run: model.predecessor.run_id, seq: String(model.predecessor.sequence) } }">账户证据</RouterLink></td>
          </tr>
        </tbody></table></div>
    </section>

    <section v-if="view === 'account'" class="op-card">
      <header><h2>持仓与待处理</h2><nav class="op-toggle" aria-label="账户活动">
        <RouterLink :to="tab('account')" :aria-current="!showActions ? 'page' : undefined">当前持仓</RouterLink>
        <RouterLink :to="tab('account', 'actions')" :aria-current="showActions ? 'page' : undefined">待处理动作</RouterLink>
      </nav></header>
      <div class="op-body op-notes">
        <p>苏冰 · {{ paperVerified ? '模型账户已读回' : '当前持仓与待处理动作待核验' }}</p>
        <p>SimNow · {{ simVerified ? '柜台已读回' : simSnapshot ? '最近快照 · 待核验' : '持仓与委托待核验' }}　<RouterLink :to="simLink(selectedSim?.alias)">查看 SimNow 原生持仓与委托</RouterLink></p>
      </div>
      <div class="op-scroll"><table aria-label="账户活动">
        <thead><tr><th>账户来源</th><th>物理合约</th><th>持仓</th><th v-if="showActions">待处理动作</th><th>更新时间</th><th>行情</th></tr></thead>
        <tbody>
          <tr v-for="row in paperRows" :key="row.contract">
            <td>{{ row.account }}<small v-if="!paperVerified">最近快照 · 待核验</small></td>
            <th scope="row">{{ row.contract }}</th>
            <td>{{ row.positions.join(' / ') || (paperVerified ? '空仓' : '待核验') }}</td>
            <td v-if="showActions"><div v-for="action in row.actions" :key="action.label">{{ action.label }}<small v-if="action.at">{{ time(action.at) }}</small></div></td>
            <td>{{ time(row.updatedAt) }}</td>
            <td><RouterLink :to="activityChartLink(row)" :aria-label="`看图 ${row.contract} ${row.account}`">看图</RouterLink></td>
          </tr>
          <tr v-for="row in showActions ? simOrders : simPositions" :key="row.id">
            <td>SimNow · {{ selectedSim?.alias }}<small v-if="!simVerified">最近快照 · 待核验</small></td>
            <th scope="row">{{ row.contract }}</th>
            <td>{{ 'status' in row ? '—' : `${row.direction === 'LONG' ? '多' : row.direction === 'SHORT' ? '空' : row.direction} ${row.quantity} 手` }}</td>
            <td v-if="showActions">{{ 'status' in row ? `${simOrderLabels[row.status]} · ${row.filled}/${row.quantity} 手` : '—' }}</td>
            <td>{{ time(simSnapshot?.observed_at) }}</td>
            <td><RouterLink v-if="contractChart(row.contract, '30m')" :to="contractChart(row.contract, '30m')!">看图</RouterLink><span v-else>—</span></td>
          </tr>
          <tr v-if="!paperRows.length && !(showActions ? simOrders : simPositions).length">
            <td :colspan="showActions ? 6 : 5">{{ paperVerified || simVerified ? (showActions ? '已核验账户暂无待处理动作' : '已核验账户暂无持仓') : '暂无可核验明细' }}</td>
          </tr>
        </tbody>
      </table></div>
      <details v-if="paperVerified && !showActions && subingAccount.idleRows.length" class="op-body">
        <summary>苏冰已核验空仓且无待处理动作（{{ subingAccount.idleRows.length }}）</summary>
        <ul><li v-for="row in subingAccount.idleRows" :key="row.contract">{{ row.contract }} · {{ time(row.updatedAt) }}
          <RouterLink :to="activityChartLink(row)" :aria-label="`看图 ${row.contract} ${row.account}`">看图</RouterLink>
        </li></ul>
      </details>
    </section>

    <section v-if="taskView && !showIssues" class="op-card">
      <header><h2>任务监控</h2><nav class="op-toggle" aria-label="任务分类">
        <RouterLink :to="tab('tasks')" aria-current="page">任务监控</RouterLink>
        <RouterLink :to="tab('tasks', 'exceptions')">异常中心 · {{ issues.length }}</RouterLink>
      </nav></header>
      <div class="op-scroll"><table aria-label="任务监控">
        <thead><tr><th>任务</th><th>来源／对象</th><th>业务进度</th><th>最近推进</th><th>状态</th><th>来源详情</th></tr></thead>
        <tbody><tr v-for="row in taskRows" :key="row.id">
          <th scope="row">{{ row.name }}</th><td>{{ row.source }}</td><td>{{ row.progress }}</td><td>{{ time(row.at) }}</td>
          <td><span class="op-status" :class="tone(row.status)">{{ label(row.status) }}</span></td>
          <td><RouterLink :to="row.to">查看详情</RouterLink></td>
        </tr>
        <tr v-if="backtests.state.value !== 'ready' || !backtests.value.value?.items.length"><th scope="row">回测运行</th><td colspan="5">{{ backtests.state.value === 'error' ? '读取失败' : backtests.state.value === 'loading' ? '正在读取' : '暂无回测运行' }}</td></tr>
        <tr v-if="research.state.value !== 'ready' || !research.value.value?.items.length"><th scope="row">研究任务</th><td colspan="5">{{ research.state.value === 'error' ? '读取失败' : research.state.value === 'loading' ? '正在读取' : '暂无研究任务' }}</td></tr>
        </tbody>
      </table></div>
    </section>

    <dialog ref="drawer" class="op-drawer" :class="{ 'has-market-gaps': issue?.gaps }" aria-labelledby="operation-issue-title"
      @click.self="event => { if (event.clientX < (event.currentTarget as HTMLDialogElement).getBoundingClientRect().left) drawer?.close() }">
      <template v-if="issue">
        <header><h2 id="operation-issue-title">{{ issue.title }}</h2><button class="ws-button" type="button" autofocus @click="drawer?.close()">关闭</button></header>
        <div class="op-body">
          <p>{{ issue.detail }}</p>
          <dl v-if="issue.fields.length">
            <div v-for="[field, value] in issue.fields" :key="field"><dt>{{ field }}</dt><dd>{{ value }}</dd></div>
          </dl>
          <section v-if="issue.gaps" aria-labelledby="market-gap-detail">
            <h3 id="market-gap-detail">受影响品种（{{ issue.gaps.length }}）</h3>
            <article v-for="gap in issue.gaps" :key="gap.product" class="op-gap-detail">
              <div class="op-gap-heading">
                <h4>{{ gap.product.toUpperCase() }}<small v-if="gap.contract">{{ gap.contract }}</small></h4>
                <RouterLink :to="gap.to" :aria-label="`诊断 ${gap.contract ?? gap.product.toUpperCase()}`">行情质量 ›</RouterLink>
              </div>
              <dl>
                <div><dt>首个缺失分钟</dt><dd>{{ time(gap.firstMissing) }}</dd></div>
                <div><dt>应到端点</dt><dd>{{ time(gap.expected) }}</dd></div>
                <div><dt>实际端点</dt><dd>{{ time(gap.observed) }}</dd></div>
                <div v-if="gap.waitingInputs.length"><dt>苏冰同品种待输入</dt>
                  <dd v-for="[at, , frequency] in gap.waitingInputs" :key="at + frequency">{{ time(at) }} · {{ frequency }}</dd>
                </div>
              </dl>
            </article>
          </section>
          <RouterLink class="op-destination" :to="issue.to">查看原始诊断 ›</RouterLink>
        </div>
      </template>
    </dialog>
  </main>
</template>

<style scoped>
.operations {
  max-width: 1600px;
  min-width: 0;
  margin: 0 auto;
  padding: 24px clamp(14px, 2.1vw, 36px) 40px;
  color: var(--gy-text-primary);
}
h1, h2, p { margin: 0; }
h1 { font-size: var(--gy-font-size-2xl); }
h2 { font-size: var(--gy-font-size-lg); }
small, .op-heading p, .op-controls, .op-legend, .op-notes { color: var(--gy-text-muted); font-size: var(--gy-font-size-sm); }
.op-num { font-family: var(--gy-font-mono); font-variant-numeric: tabular-nums; }
.op-heading, .op-card > header, .op-drawer > header, .op-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.op-controls .ws-button { display: inline-flex; align-items: center; gap: 6px; }
.op-heading p { margin-top: 4px; }
.op-tabs { display: flex; gap: 22px; overflow-x: auto; margin: 16px 0 20px; border-bottom: 1px solid var(--gy-border); }
.op-tabs a { flex: none; padding: 9px 3px 12px; border-bottom: 2px solid transparent; color: var(--gy-text-secondary); }
.op-tabs a[aria-current] { color: var(--gy-link); border-color: var(--gy-accent); font-weight: 650; }
.op-card { min-width: 0; overflow: hidden; margin-bottom: 14px; background: var(--gy-bg-panel); border: 1px solid var(--gy-border); border-radius: var(--gy-radius-md); }
.op-card > header, .op-drawer > header { padding: 12px 16px; min-height: 52px; border-bottom: 1px solid var(--gy-border-subtle); }
.op-card > header > a, .op-metric > a { font-size: var(--gy-font-size-sm); }
.op-body, .op-empty { padding: 14px 16px; }
.op-body .op-empty { padding: 0; }
.op-empty { color: var(--gy-text-secondary); }
.op-metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.op-metric { padding: 13px 14px; }
.op-metric > span { display: flex; align-items: center; gap: 7px; color: var(--gy-text-secondary); }
.op-metric strong { display: block; margin: 6px 0 4px; font-size: clamp(20px, 2vw, 29px); font-weight: 650; overflow-wrap: anywhere; }
.op-metric strong small { color: var(--gy-text-secondary); font-size: var(--gy-font-size-sm); }
.op-dual { display: grid; grid-template-columns: minmax(0, 1.34fr) minmax(0, 1fr); gap: 14px; align-items: start; }
.op-listrow {
  display: flex;
  align-items: center;
  gap: 11px;
  width: 100%;
  padding: 13px 16px;
  border: 0;
  background: transparent;
  color: var(--gy-text-primary);
  text-align: left;
  font: inherit;
  cursor: pointer;
}
.op-listrow + .op-listrow { border-top: 1px solid var(--gy-border-subtle); }
.op-listrow:hover { background: var(--gy-bg-hover); }
.op-listrow:focus-visible, .op-tabs a:focus-visible { outline-offset: -2px; }
.op-listrow > :last-child { margin-left: auto; }
.op-alert-icon { display: grid; place-items: center; width: 32px; height: 32px; flex: none; border-radius: var(--gy-radius-sm); color: var(--gy-status-warning); background: var(--gy-status-warning-soft); }
.op-status { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; font-size: var(--gy-font-size-sm); }
.op-status::before { content: ''; width: 7px; height: 7px; border-radius: var(--gy-radius-pill); background: currentColor; flex: none; }
.ok { color: var(--gy-status-ok); }
.warn { color: var(--gy-status-warning); }
.bad { color: var(--gy-status-error); }
.muted { color: var(--gy-text-secondary); }
.op-track { display: grid; grid-template-columns: 112px minmax(0, 1fr) auto 88px; gap: 10px; align-items: center; min-height: 36px; }
.op-track > :last-child { grid-column: 4; }
.op-paper-track { border-top: 1px solid var(--gy-border-subtle); margin-top: 7px; padding-top: 6px; }
.op-legend { margin-bottom: 6px; }
.op-strip { display: flex; gap: 4px; }
.op-strip > span { flex: 1; height: 13px; border: 1px solid var(--gy-border-strong); border-radius: 2px; }
.op-strip > .arrived { background: #508f7f; border-color: #508f7f; }
.op-strip > .missing { border-color: var(--gy-status-warning); background: repeating-linear-gradient(125deg, #8b704b 0 3px, var(--gy-status-warning-soft) 3px 6px); }
.op-toggle { display: flex; gap: 4px; border: 1px solid var(--gy-border); background: var(--gy-bg-app); border-radius: var(--gy-radius-sm); padding: 3px; }
.op-toggle a { padding: 4px 9px; color: var(--gy-text-secondary); border-radius: var(--gy-radius-sm); white-space: nowrap; }
.op-toggle a[aria-current] { background: var(--gy-bg-selected); color: var(--gy-link); }
.op-scroll { overflow: auto; }
table { width: 100%; border-collapse: collapse; text-align: left; }
th, td { padding: 11px 15px; border-bottom: 1px solid var(--gy-border-subtle); white-space: nowrap; text-align: left; }
tr:last-child td, tbody tr:last-child th { border-bottom: 0; }
thead { background: var(--gy-bg-canvas); color: var(--gy-text-secondary); font-size: var(--gy-font-size-sm); }
small { display: block; }
.op-metric strong small { display: inline; }
.op-definitions { display: flex; flex-wrap: wrap; gap: 4px 10px; max-width: 300px; font-weight: normal; }
.op-notes { border-bottom: 1px solid var(--gy-border-subtle); }
.op-notes p + p { margin-top: 3px; }
.op-drawer {
  width: min(450px, 100%);
  max-width: 100%;
  height: 100dvh;
  max-height: 100dvh;
  margin: 0 0 0 auto;
  padding: 0;
  background: var(--gy-bg-overlay);
  color: var(--gy-text-primary);
  border: 0;
  border-left: 1px solid var(--gy-border-strong);
  box-shadow: -12px 0 40px #0005;
}
.op-drawer.has-market-gaps { width: min(580px, 100%); }
.op-drawer > header { position: sticky; top: 0; background: var(--gy-bg-overlay); }
.op-drawer h3 { font-size: var(--gy-font-size-md); margin: 18px 0 8px; }
.op-gap-detail { padding: 10px 12px; margin-bottom: 8px; background: var(--gy-bg-panel); border: 1px solid var(--gy-border); border-radius: var(--gy-radius-sm); }
.op-gap-heading { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.op-gap-heading h4 { margin: 0; }
.op-gap-heading small { display: inline; margin-left: 8px; }
.op-gap-detail dl { margin: 4px 0 0; }
.op-drawer .op-gap-detail dl > div { padding: 4px 0; border: 0; }
.op-gap-detail dd { grid-column: 2; }
.op-drawer::backdrop { background: #050a11a8; }
.op-drawer .op-body { padding: 18px; }
.op-drawer dl > div { display: grid; grid-template-columns: 108px 1fr; gap: 10px; padding: 10px 0; border-bottom: 1px solid var(--gy-border); }
.op-drawer dt { color: var(--gy-text-secondary); }
.op-drawer dd { margin: 0; overflow-wrap: anywhere; }
.op-destination { display: block; margin-top: 16px; padding: 11px 12px; border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-sm); background: var(--gy-bg-panel); }
@media (max-width: 870px) {
  .op-dual { grid-template-columns: minmax(0, 1fr); gap: 0; }
  .op-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 550px) {
  .op-heading { align-items: flex-start; flex-direction: column; gap: 8px; }
  .op-tabs { gap: 14px; }
  .op-card > header { flex-wrap: wrap; }
  .op-track { grid-template-columns: 85px minmax(0, 1fr) auto; gap: 5px; }
  .op-track > :last-child { grid-column: 3; }
  .op-track > .op-num { display: none; }
  .op-strip { gap: 2px; }
}
</style>
