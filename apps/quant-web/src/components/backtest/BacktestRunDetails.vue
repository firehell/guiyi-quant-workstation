<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  backtestDiagnostic, cancelRun, diagnosticCode, extendRun, readBacktestPreflight, readEquity, readHoldoutPreflight,
  readReport, readRun, readRunEvents, readTrades, rerun, runInProgress,
  type BacktestPreflight, type BacktestReport, type Equity, type Run, type RunEvent, type RunRows, type Trade,
} from '@/api/backtestCenter'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import BacktestSettlementDay from './BacktestSettlementDay.vue'
import BacktestChart from './BacktestChart.vue'
import BacktestTradeReplay from './BacktestTradeReplay.vue'
import LuyaoSpaceReview from './LuyaoSpaceReview.vue'
import { pendingRunRequest } from './backtestSubmission'
import { isArchivedStrategy, previewOnly, diagnosticLabel, displayValue, formatBacktestDiagnostic, formatCny, metricLabels, metricValue, runSampleLabel, statusLabel } from './backtestDisplay'

const props = defineProps<{ runId: string }>()
const router = useRouter()
const route = useRoute()
const run = shallowRef<Run>()
const update = ref(0)
const error = ref('')
const actionError = ref('')
const busy = ref(false)
const rerunInputChanged = ref(false)
const checkingRerun = ref(false)
const rerunCheck = shallowRef<BacktestPreflight>()
const rerunCheckError = ref('')
const extensionOpen = ref(false)
const extensionEnd = ref('')
const archived = computed(() => isArchivedStrategy(run.value?.config.strategy_id))
const fusionStudy = computed(() => run.value?.config.strategy_id === 'bd_luyao' && run.value.config.sample_type === 'experiment')
const readOnlyRun = computed(() => archived.value || fusionStudy.value)
const canExtend = computed(() => !readOnlyRun.value && run.value?.status === 'SUCCEEDED' && run.value.can_extend === true)
const sourceRunId = computed(() => run.value?.incremental?.source_run_id ?? run.value?.source_run_id)
const rolloverInterruption = computed(() => {
  const current = run.value
  const mark = current?.interruption
  if (current?.status === 'FAILED' && current.diagnostic === 'ROLLOVER_INTERRUPTED'
    && mark?.status === 'ROLLOVER_INTERRUPTED' && mark.contract === current.config.contract) return mark
})
const loading = ref(false)
const tab = ref('overview')
const resultTabs = [['overview', '概览'], ['equity', '资金曲线与结算'], ['risk', '风险分析']] as const
const showingResult = computed(() => resultTabs.some(([key]) => tab.value === key))
const hasSpaceReview = computed(() => run.value?.status === 'SUCCEEDED' && run.value.config.strategy_id === 'luyao_mechanical')
const showingEvidence = computed(() => run.value?.status !== 'SUCCEEDED' || tab.value === 'report')
const selectionProof = computed(() => run.value?.submission_identity?.selection_proof)
const inputChanged = 'BACKTEST_PREFLIGHT_INPUT_CHANGED'
const showRerunCheck = computed(() => rerunInputChanged.value || run.value?.diagnostic === inputChanged)
const contractPath = computed(() => (run.value?.snapshot?.contract_segments ?? selectionProof.value?.segments)
  ?.map(segment => segment.contract).join(' → ') || run.value?.config.contract)
const rollovers = computed(() => run.value?.summary?.rollovers ?? [])
const crossedMainContracts = computed(() => (run.value?.snapshot?.physical_contracts?.length ?? 0) > 1)
const simplifiedTrend = computed(() => run.value?.config.strategy_id === 'newow_trend'
  && run.value.config.signal_frequency === '5m' && run.value.config.product.toLowerCase() === 'fu')
const guidedRun = computed(() => Boolean(selectionProof.value) || simplifiedTrend.value)
const historicalTrend = computed(() => run.value?.status === 'SUCCEEDED' && simplifiedTrend.value && !crossedMainContracts.value
  && (!run.value.config.sample_type || run.value.config.sample_type === 'historical'))
const pageSize = 50
const overviewEquity = shallowRef<Equity[]>()
const equityPage = shallowRef<RunRows<Equity>>()
const settlementDay = ref('')
const tradePage = shallowRef<RunRows<Trade>>()
const offset = ref(0)
watch(offset, () => { settlementDay.value = '' })
watch(settlementDay, () => { replayTrade.value = undefined })
const artifactLoading = ref(false)
const artifactError = ref('')
const report = shallowRef<BacktestReport>()
const publishedEvaluation = computed(() =>
  ['1d', '1w'].includes(run.value?.config.signal_frequency ?? '') ? report.value?.first_evaluation_state : null)
const signalStateLabels: Record<string, string> = { BUILD: '建仓', HOLD: '持有', CLEAR: '清仓', FLAT: '空仓' }
const replayTrade = shallowRef<Trade>()
const events = shallowRef<RunEvent[]>([])
const eventsError = ref('')
const alive = new AbortController()

const overviewMetrics = ['net_return', 'max_drawdown', 'win_rate', 'profit_loss_ratio', 'profit_factor', 'trade_count']
const riskMetrics = ['max_drawdown', 'volatility', 'sharpe']
const metrics = computed(() => run.value?.summary?.metrics ?? {})
const requiredMetrics = computed(() => {
  const selected = tab.value === 'risk' ? riskMetrics : overviewMetrics
  const keys = tab.value === 'risk' ? selected : [...new Set([...selected, ...Object.keys(metrics.value)])]
  return keys.map(key => {
    const value = metrics.value[key]
    return { key, label: metricLabels[key] ?? key, value: metricValue(key, value), definition: value?.definition, source: value?.source, reason: value?.reason ?? (value?.value == null ? '本 Run 未提供可用指标' : null) }
  })
})
const resultTotal = computed(() => tab.value === 'equity' ? equityPage.value?.total ?? 0 : tradePage.value?.total ?? 0)
const eventCode = (value: string) => /^[A-Z0-9_]{1,100}$/.test(value) ? diagnosticLabel(value) : '无法显示'
const evidenceLabels: Record<string, string> = {
  source: '指标来源', sample_type: '样本类型', cost_basis: '成本口径', pairing_basis: '配对口径',
  benchmark: '基准', engine_version: '引擎版本', data_revision: '数据修订',
  rollovers: '主力换月记录',
}

watch(update, async (_, __, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  error.value = ''
  eventsError.value = ''
  loading.value = true
  const details = readRun(props.runId, controller.signal).then(value => {
    if (controller.signal.aborted) return
    if (value.run_id !== props.runId) error.value = 'Run 详情身份不一致。'
    else run.value = value
  }, reason => {
    if (!controller.signal.aborted) error.value = diagnosticCode(reason) ?? 'Run 读取失败'
  }).finally(() => {
    if (!controller.signal.aborted) loading.value = false
  })
  const history = readRunEvents(props.runId, controller.signal).then(value => {
    if (controller.signal.aborted) return
    if (value.run_id !== props.runId) eventsError.value = '任务日志的 Run 身份不一致。'
    else if (!Array.isArray(value.items)) eventsError.value = '任务日志格式无效。'
    else events.value = value.items.slice(-32)
  }, reason => {
    if (!controller.signal.aborted) eventsError.value = diagnosticCode(reason) ?? '任务日志读取失败'
  })
  await Promise.all([details, history])
}, { immediate: true })

async function loadOverviewEquity(signal: AbortSignal) {
  const config = run.value?.config
  const calendarDays = config ? (Date.parse(config.end) - Date.parse(config.start)) / 86_400_000 + 1 : 0
  const limit = 200
  const first = await readEquity(props.runId, 0, limit, signal)
  const total = first.total
  if (first.run_id !== props.runId || !Number.isInteger(total) || total < 0
    || !Number.isInteger(calendarDays) || calendarDays < 1 || total > calendarDays) {
    throw new Error('权益曲线的 Run 或估值点数不一致。')
  }
  const pages = await Promise.all(Array.from({ length: Math.max(0, Math.ceil(total / limit) - 1) }, (_, index) =>
    readEquity(props.runId, (index + 1) * limit, limit, signal)))
  if (signal.aborted) return
  if ([first, ...pages].some((page, index) => page.run_id !== props.runId || page.total !== total
    || page.items.length !== Math.min(limit, total - index * limit))) {
    throw new Error('权益曲线的 Run 或估值点数不一致。')
  }
  overviewEquity.value = [first, ...pages].flatMap(page => page.items)
}

watch([tab, offset, () => run.value?.status, update], async ([section, start, status], _, onCleanup) => {
  if (status !== 'SUCCEEDED') return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  artifactError.value = ''
  if (section === 'equity') equityPage.value = undefined
  if (section === 'trades') tradePage.value = undefined
  artifactLoading.value = section === 'equity' || section === 'trades' || section === 'report'
    || (section === 'overview' && !overviewEquity.value)
  try {
    if (section === 'overview' && !overviewEquity.value) {
      await loadOverviewEquity(controller.signal)
    } else if (section === 'equity') {
      const value = await readEquity(props.runId, start, pageSize, controller.signal)
      if (controller.signal.aborted) return
      if (value.run_id !== props.runId) artifactError.value = '权益页的 Run 身份不一致。'
      else equityPage.value = value
    } else if (section === 'trades') {
      const value = await readTrades(props.runId, start, pageSize, controller.signal)
      if (controller.signal.aborted) return
      if (value.run_id !== props.runId) artifactError.value = '交易页的 Run 身份不一致。'
      else tradePage.value = value
    } else if (section === 'report') {
      const value = await readReport(props.runId, controller.signal)
      if (!controller.signal.aborted) report.value = value
    }
  } catch (reason) {
    if (!controller.signal.aborted) artifactError.value = diagnosticCode(reason) ?? '结果读取失败'
  } finally {
    if (!controller.signal.aborted) artifactLoading.value = false
  }
}, { immediate: true })

function change(tabId: string) {
  offset.value = 0
  settlementDay.value = ''
  tab.value = tabId
  replayTrade.value = undefined
}

function openRolloverSettlement(day: string) {
  change('equity')
  settlementDay.value = day
}

async function act(action: 'cancel' | 'rerun') {
  if (busy.value) return
  busy.value = true
  actionError.value = ''
  try {
    if (action === 'cancel') {
      await cancelRun(props.runId)
      if (!alive.signal.aborted) update.value += 1
    } else {
      const pending = await pendingRunRequest('rerun', { source_run_id: props.runId })
      const result = await rerun(props.runId, pending.key)
      pending.accepted()
      if (!alive.signal.aborted) await router.push({ name: 'backtests', params: { runId: result.run_id } })
    }
  } catch (reason) {
    if (!alive.signal.aborted) {
      const code = diagnosticCode(reason)
      if (action === 'rerun' && code === inputChanged) rerunInputChanged.value = true
      else actionError.value = code ?? (action === 'rerun' ? '重跑提交未确认。再次点击将沿用原请求。' : '取消结果未确认，正在读取任务状态。')
      update.value += 1
    }
  } finally {
    busy.value = false
  }
}

async function recheckRerun() {
  const proof = selectionProof.value
  if (!proof?.selection || checkingRerun.value || busy.value) return
  const { selection, holdout } = proof
  checkingRerun.value = true
  rerunCheck.value = undefined
  rerunCheckError.value = ''
  try {
    const result = holdout
      ? await readHoldoutPreflight(holdout.source_run_id, selection.start, selection.end, alive.signal)
      : await readBacktestPreflight(selection, alive.signal)
    if (!alive.signal.aborted) rerunCheck.value = result
  } catch (reason) {
    if (!alive.signal.aborted) {
      const diagnostic = backtestDiagnostic(reason)
      rerunCheckError.value = diagnostic ? formatBacktestDiagnostic(diagnostic) : '资格读取失败，请重试。'
    }
  } finally {
    checkingRerun.value = false
  }
}

async function requestExtension() {
  const source = run.value
  if (busy.value || !source || !canExtend.value) return
  const end = extensionEnd.value
  actionError.value = ''
  if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(end) || end <= source.config.end) {
    actionError.value = '新的评价结束日须晚于来源 Run 的评价结束日。'
    return
  }
  busy.value = true
  try {
    const pending = await pendingRunRequest('extend', { source_run_id: source.run_id, end })
    const child = await extendRun(source.run_id, end, pending.key)
    const parent = child.incremental?.source_run_id ?? child.source_run_id
    if (child.run_id === source.run_id || (parent && parent !== source.run_id)) {
      throw new Error('BACKTEST_SUBMISSION_UNCONFIRMED')
    }
    pending.accepted()
    if (!alive.signal.aborted) await router.push({ name: 'backtests', params: { runId: child.run_id } })
  } catch (reason) {
    if (!alive.signal.aborted) {
      const diagnostic = backtestDiagnostic(reason)
      actionError.value = diagnostic ? formatBacktestDiagnostic(diagnostic) : '延长提交未确认。再次提交相同结束日将沿用原请求。'
    }
  } finally {
    busy.value = false
  }
}

let timer: number | undefined
onMounted(() => {
  timer = window.setInterval(() => {
    if (runInProgress(run.value?.status) && !busy.value && !loading.value) update.value += 1
  }, 4000)
})
onScopeDispose(() => {
  alive.abort()
  window.clearInterval(timer)
})
</script>

<template>
  <section v-if="run" aria-labelledby="bt-run-heading">
    <div class="bt-panel-header">
      <div>
        <h2 id="bt-run-heading">{{ run.config.strategy_id }} · {{ contractPath }} · {{ run.config.signal_frequency }}</h2>
        <p class="bt-id">Run {{ run.run_id }}</p>
      </div>
      <div class="bt-actions">
        <button class="bt-button" @click="update += 1">刷新状态</button>
        <button v-if="canExtend" class="bt-button" type="button" :disabled="previewOnly || busy" :aria-expanded="extensionOpen"
          @click="extensionOpen = !extensionOpen; actionError = ''">延长回测</button>
        <button v-if="run.status === 'QUEUED' || run.status === 'RUNNING'" class="bt-button" :disabled="previewOnly || busy" @click="act('cancel')">取消任务</button>
        <button v-if="!readOnlyRun && !run.incremental && !runInProgress(run.status) && !showRerunCheck" class="bt-button" :disabled="previewOnly || busy" @click="act('rerun')">按原配置重跑</button>
      </div>
    </div>
    <div class="bt-run-meta">
      <span class="bt-status" :data-status="run.status">{{ statusLabel(run.status) }}</span>
      <span>研究资格 {{ statusLabel(run.qualification) }}</span>
      <span>{{ run.config.start }} 至 {{ run.config.end }}</span>
      <span v-if="run.phase">阶段 {{ run.phase }}</span>
      <time>{{ formatBeijingInstant(run.updated_at) }}</time>
      <span v-if="fusionStudy">分步研究对照 · {{ run.config.profile_id }} · 仅供复盘</span>
      <span v-else-if="archived">原策略历史归档 · 仅供复盘</span>
      <RouterLink v-else :to="{ name: 'strategies', params: { strategyId: run.config.strategy_id } }">查看策略定义</RouterLink>
      <RouterLink v-if="run.status === 'SUCCEEDED' && !crossedMainContracts && !run.snapshot?.rollover_policy" :to="{ name: 'statistics-research', query: { mode: 'backtest', run: run.run_id } }">以此 Run 研究统计</RouterLink>
      <RouterLink v-if="run.status === 'SUCCEEDED'" :to="{ name: 'statistics-research', query: { view: 'backtest', archive: run.run_id, digest: run.result_digest ?? undefined } }">按实月研究成交与结算</RouterLink>
      <RouterLink v-if="!readOnlyRun && guidedRun" :to="{ name: 'backtests', query: { view: 'new', source_run: run.run_id } }">用此范围新建</RouterLink>
      <RouterLink v-else-if="!readOnlyRun && run.config.strategy_id !== 'bd_luyao'" :to="{ name: 'backtests', query: { view: 'config', strategy: run.config.strategy_id } }">高级回测配置</RouterLink>
      <RouterLink v-if="historicalTrend" :to="{ name: 'backtests', query: { view: 'validation', source_run: run.run_id } }">样本外验证</RouterLink>
      <RouterLink v-if="historicalTrend" :to="{ name: 'backtests', query: { view: 'experiments', source_run: run.run_id } }">以此 Run 对比</RouterLink>
      <RouterLink v-if="sourceRunId" :to="{ name: 'backtests', params: { runId: sourceRunId } }">来源 Run {{ sourceRunId }}</RouterLink>
    </div>
    <p v-if="selectionProof?.holdout" class="bt-note">
      {{ selectionProof.holdout.previously_reviewed ? '回顾性样本外 · 提交时注明该区间已查看或用于调参。'
        : selectionProof.holdout.prior_run_overlap ? '回顾性样本外 · 工作站已有同策略同品种的重叠 Run。'
        : '固定配置样本外 · 工作站无重叠 Run 记录，窗口独立性待确认。' }}
    </p>
    <form v-if="canExtend && extensionOpen" class="bt-actions bt-extension" aria-label="延长回测" novalidate @submit.prevent="requestExtension">
      <p class="bt-note">来源 Run 评价结束日 <time :datetime="run.config.end">{{ run.config.end }}</time></p>
      <label>新的评价结束日 <input v-model="extensionEnd" type="date" required :disabled="busy" /></label>
      <button class="bt-button bt-primary" type="submit" :disabled="busy">{{ busy ? '正在提交' : '提交延长' }}</button>
    </form>
    <div v-if="run.incremental" role="region" aria-label="延长范围">
      <dl class="bt-facts">
        <dt>继承边界</dt><dd><time :datetime="run.incremental.through">{{ run.incremental.through }}</time></dd>
        <dt>评价结束日</dt><dd><time :datetime="run.config.end">{{ run.config.end }}</time></dd>
        <template v-if="run.incremental.appended_trading_days?.length">
          <dt>实际追加交易日</dt><dd>{{ run.incremental.appended_trading_days.join('、') }}</dd>
        </template>
        <template v-if="run.incremental.executed_minutes != null">
          <dt>追加执行分钟</dt><dd>{{ run.incremental.executed_minutes }} 合约分钟</dd>
        </template>
      </dl>
    </div>
    <p v-if="run.diagnostic && run.diagnostic !== inputChanged" class="bt-alert" role="status">{{ diagnosticLabel(run.diagnostic) }}</p>
    <section v-if="!readOnlyRun && showRerunCheck" class="bt-evidence" aria-labelledby="bt-rerun-preflight-heading">
      <h3 id="bt-rerun-preflight-heading">重跑资格</h3>
      <p class="bt-alert" role="alert">{{ diagnosticLabel(inputChanged) }}</p>
      <template v-if="selectionProof?.selection">
        <dl class="bt-facts">
          <dt>原始范围</dt><dd>{{ selectionProof.selection.product.toUpperCase() }} · {{ selectionProof.selection.strategy_id }} · {{ selectionProof.selection.signal_frequency }}</dd>
          <dt>原始起止日</dt><dd>{{ selectionProof.selection.start }} 至 {{ selectionProof.selection.end }}</dd>
          <template v-if="selectionProof.holdout">
            <dt>样本外来源 Run</dt><dd>{{ selectionProof.holdout.source_run_id }}</dd>
          </template>
        </dl>
        <button class="bt-button bt-primary" type="button" :disabled="busy || checkingRerun" @click="recheckRerun">
          {{ checkingRerun ? '正在核对' : '按原参数重新核对资格' }}
        </button>
        <div aria-live="polite" :aria-busy="checkingRerun">
          <p v-if="rerunCheckError" class="bt-alert">{{ rerunCheckError }}</p>
          <template v-else-if="rerunCheck?.status === 'READY'">
            <p class="bt-note">原范围的当前数据资格已通过。原 Run 仍绑定归档时的资格证据。</p>
            <dl class="bt-facts">
              <dt>当前合约</dt><dd>{{ rerunCheck.segments.map(segment => segment.contract).join(' → ') }}</dd>
              <dt>当前预热起点</dt><dd>{{ rerunCheck.warmup_start }}</dd>
              <dt>当前数据修订</dt><dd class="bt-id">{{ rerunCheck.data_revision }}</dd>
            </dl>
          </template>
          <template v-else-if="rerunCheck?.status === 'BLOCKED'">
            <p class="bt-alert">{{ formatBacktestDiagnostic(rerunCheck.diagnostic) }}</p>
            <details v-if="(rerunCheck.diagnostic.missing_rank1?.length ?? 0) > 1" class="bt-evidence">
              <summary>查看全部 {{ rerunCheck.diagnostic.missing_rank1?.length }} 个缺证交易日</summary>
              <ul class="bt-note">
                <li v-for="day in rerunCheck.diagnostic.missing_rank1" :key="day.trading_day">
                  <time :datetime="day.trading_day">{{ day.trading_day }}</time> · {{ day.contract }}
                </li>
              </ul>
            </details>
          </template>
        </div>
      </template>
      <p v-else class="bt-note">此 Run 缺少原始资格参数，无法按原参数核对。</p>
    </section>
    <section v-if="rolloverInterruption" aria-labelledby="bt-rollover-heading">
      <h3 id="bt-rollover-heading">换月中断估值</h3>
      <dl class="bt-facts">
        <dt>原物理合约</dt><dd>{{ rolloverInterruption.contract }}</dd>
        <dt>中断交易日</dt><dd><time :datetime="rolloverInterruption.trading_day">{{ rolloverInterruption.trading_day }}</time></dd>
        <dt>未平仓仓位</dt><dd>多头 {{ rolloverInterruption.quantity }} 手</dd>
        <dt>原仓位进场</dt><dd><time :datetime="rolloverInterruption.entry_at">{{ rolloverInterruption.entry_at }}</time> · {{ rolloverInterruption.entry_price }}</dd>
        <dt>中断估值时点</dt><dd><time :datetime="rolloverInterruption.marked_at">{{ rolloverInterruption.marked_at }}</time></dd>
        <dt>原合约估值价</dt><dd>{{ rolloverInterruption.mark_price }}</dd>
        <dt>未实现盈亏</dt><dd>{{ rolloverInterruption.unrealized_pnl }}</dd>
      </dl>
    </section>
    <p v-if="error || actionError" class="bt-alert" role="alert">{{ diagnosticLabel(actionError || error) }}</p>
    <nav class="bt-tabs bt-result-tabs" aria-label="Run 页面">
      <button v-if="run.status === 'SUCCEEDED'" type="button" :aria-pressed="showingResult" @click="change('overview')">结果</button>
      <button v-if="run.status === 'SUCCEEDED'" type="button" :aria-pressed="tab === 'trades'" @click="change('trades')">交易与回放</button>
      <button v-if="hasSpaceReview" type="button" :aria-pressed="tab === 'space'" @click="change('space')">空间复盘</button>
      <button type="button" :aria-pressed="showingEvidence" @click="change('report')">运行与证据</button>
    </nav>
    <nav v-if="run.status === 'SUCCEEDED' && showingResult" class="bt-tabs bt-result-tabs" aria-label="结果明细">
      <button v-for="[key, label] in resultTabs" :key="key" type="button" :aria-pressed="tab === key" @click="change(key)">{{ label }}</button>
    </nav>
    <LuyaoSpaceReview v-if="hasSpaceReview && tab === 'space'" :run="run" />
    <template v-if="showingEvidence">
      <details v-if="selectionProof" class="bt-evidence">
        <summary>历史主力与数据修订</summary>
        <dl class="bt-facts">
          <dt>数据修订</dt><dd class="bt-id">{{ selectionProof.data_revision }}</dd>
          <dt>物理合约</dt><dd v-for="segment in selectionProof.segments" :key="segment.start">{{ segment.contract }} · {{ segment.start }} 至 {{ segment.end }}</dd>
        </dl>
        <div v-if="selectionProof.rank1_proof?.length" class="bt-table-scroll">
          <table class="bt-table" aria-label="逐日盘前主力证据">
            <thead><tr><th>交易日</th><th>物理合约</th><th>证据</th><th>盘前依据时间</th><th>首场开盘</th><th>证据摘要</th></tr></thead>
            <tbody><tr v-for="fact in selectionProof.rank1_proof" :key="fact.trading_day">
              <td>{{ fact.trading_day }}</td><td>{{ fact.contract }}</td>
              <td>{{ 'replay_policy' in fact ? '盘前复算' : '盘前归档' }}</td>
              <td>{{ formatBeijingInstant('replay_policy' in fact ? fact.source_available_at ?? fact.source_closed_at : fact.readback_by) }}</td>
              <td>{{ formatBeijingInstant(fact.first_session_open) }}</td>
              <td v-if="'replay_policy' in fact" class="bt-id" :title="fact.evidence_sha256">{{ fact.evidence_sha256.slice(0, 12) }}</td>
              <td v-else class="bt-id" :title="fact.archive_sha256">{{ fact.archive_sha256.slice(0, 12) }}</td>
            </tr></tbody>
          </table>
        </div>
      </details>
      <details class="bt-evidence">
        <summary>提交时冻结的配置请求</summary>
        <pre>{{ JSON.stringify(run.config, null, 2) }}</pre>
      </details>
      <details v-if="run.snapshot" class="bt-evidence">
        <summary>引擎准入快照</summary>
        <pre>{{ JSON.stringify(run.snapshot, null, 2) }}</pre>
      </details>
    </template>
    <details v-if="showingEvidence && (events.length || eventsError)" class="bt-evidence">
      <summary>任务日志 <span v-if="events.length">（最近 {{ events.length }} 条）</span></summary>
      <p v-if="eventsError" class="bt-note">{{ diagnosticLabel(eventsError) }}</p>
      <ol v-if="events.length" class="bt-list" aria-label="任务状态事件">
        <li v-for="(event, index) in events" :key="[event.at, event.phase, index].join('/')">
          <span><time :datetime="event.at">{{ formatBeijingInstant(event.at) }}</time> · {{ statusLabel(event.status) }} · {{ eventCode(event.phase) }}</span>
          <small v-if="event.diagnostic">{{ eventCode(event.diagnostic) }}</small>
        </li>
      </ol>
    </details>
    <BacktestTradeReplay v-if="run.status === 'SUCCEEDED' && typeof route.query.trade === 'string'"
      :run="run" :trade-id="route.query.trade" @close="router.replace({ query: { ...route.query, trade: undefined } })" />
    <p v-if="artifactError" class="bt-alert" role="alert">{{ artifactError }}</p>
    <p v-else-if="artifactLoading" class="bt-note" role="status">正在读取已归档结果</p>

    <template v-if="tab === 'overview' || tab === 'risk'">
      <dl v-if="run.status === 'SUCCEEDED'" class="bt-metrics">
        <div v-for="item in requiredMetrics" :key="item.key">
          <dt>{{ item.label }}</dt><dd>{{ item.value }}</dd>
          <dd v-if="item.reason || item.definition || item.source" class="bt-metric-definition">{{ [item.source, item.definition, item.reason ? diagnosticLabel(item.reason) : null].filter(Boolean).join(' · ') }}</dd>
        </div>
      </dl>
      <template v-if="tab === 'overview' && overviewEquity">
        <BacktestChart v-if="overviewEquity.length" :series="{ kind: 'equity', rows: overviewEquity }" />
        <p v-else class="bt-note">本 Run 没有归档的估值点。</p>
      </template>
      <section v-if="tab === 'overview' && rollovers.length" aria-labelledby="bt-rollovers-heading">
        <h3 id="bt-rollovers-heading">主力换月记录</h3>
        <div class="bt-table-scroll">
          <table class="bt-table">
            <thead><tr><th>切换交易日 / 时点</th><th>物理合约</th><th>旧合约平仓</th><th>新合约建仓</th><th>原生证据</th></tr></thead>
            <tbody>
              <tr v-for="event in rollovers" :key="event.trading_day">
                <td class="bt-nowrap">{{ event.trading_day }} · {{ formatBeijingInstant(event.switch_at) }}</td>
                <td class="bt-nowrap">{{ event.old_contract }} → {{ event.new_contract }}</td>
                <td v-if="event.close_fill_id">{{ formatBeijingInstant(event.close_at) }}<span v-if="event.close_price != null"> · {{ event.close_price }} · 费用 {{ event.close_fee }}</span></td>
                <td v-else>切换时已空仓</td>
                <td v-if="event.open_fill_id">{{ formatBeijingInstant(event.open_at) }}<span v-if="event.open_price != null"> · {{ event.open_price }} · 费用 {{ event.open_fee }}</span></td>
                <td v-else>新合约未建仓</td>
                <td><button type="button" class="bt-link" @click="openRolloverSettlement(event.trading_day)">查看切换日结算</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <dl v-if="run.status === 'SUCCEEDED' && run.summary" class="bt-facts">
        <template v-for="(label, key) in evidenceLabels" :key="key">
          <dt>{{ label }}</dt><dd>{{ key === 'sample_type' ? runSampleLabel(run) : displayValue(run.summary[key] ?? run.snapshot?.[key] ?? run.config[key] ?? (key === 'pairing_basis' ? metrics.trade_count?.definition : null)) }}</dd>
        </template>
        <dt>回测初始本金</dt><dd>{{ formatCny(run.config.initial_capital) }}</dd>
        <dt>手续费倍率 / 滑点</dt><dd>{{ run.config.commission_multiplier ?? '—' }} / {{ run.config.slippage_ticks ?? '—' }} 跳</dd>
        <dt>执行延迟</dt><dd>{{ run.config.parameters?.execution_delay_minutes ?? 0 }} 分钟</dd>
      </dl>
    </template>

    <template v-if="tab === 'equity' && equityPage">
      <BacktestChart v-if="equityPage.items.length" :series="{ kind: 'equity', rows: equityPage.items }" />
      <p v-else class="bt-note">本 Run 没有归档的估值点。</p>
      <div v-if="equityPage.items.length" class="bt-table-scroll">
        <table class="bt-table"><thead><tr><th>估值时点</th><th>结算权益</th><th>回撤</th><th>原生证据</th></tr></thead>
          <tbody><tr v-for="row in equityPage.items" :key="row.at"><td>{{ formatBeijingInstant(row.at) }}</td>
            <td>{{ row.equity }}</td><td>{{ metricValue('max_drawdown', row.drawdown) }}</td>
            <td><button v-if="row.trading_day" type="button" class="bt-link" @click="settlementDay = row.trading_day">查看结算</button><span v-else>交易日未归档</span></td></tr></tbody>
        </table>
      </div>
      <BacktestSettlementDay v-if="settlementDay" :run-id="runId" :contract="run.config.contract"
        :contracts="run.snapshot?.physical_contracts" :day="settlementDay" @replay="replayTrade = $event" />
    </template>

    <template v-if="tab === 'trades' && tradePage">
      <div v-if="tradePage.items.length" class="bt-table-scroll">
        <table class="bt-table">
          <thead><tr><th>交易</th><th>物理合约 / 方向</th><th>状态</th><th>手数</th><th>建模进场</th><th>建模出场</th><th>费用</th><th>净盈亏</th><th>未实现盈亏</th></tr></thead>
          <tbody><tr v-for="row in tradePage.items" :key="row.trade_id">
            <td><button type="button" class="bt-link bt-id" :aria-pressed="replayTrade?.trade_id === row.trade_id" @click="replayTrade = row">{{ row.trade_id }}</button></td>
            <td>{{ row.contract }} / {{ row.direction }}
              <small v-if="row.sleeve === 'core' || row.sleeve === 'tactical'"> · {{ row.sleeve === 'core' ? '核心仓' : '机动仓' }}</small>
            </td><td>{{ statusLabel(row.status) }}</td><td>{{ row.quantity }}</td>
            <td class="bt-nowrap">{{ formatBeijingInstant(row.entry_at) }} · {{ row.entry_price ?? '—' }}</td>
            <td class="bt-nowrap">{{ formatBeijingInstant(row.exit_at) }} · {{ row.exit_price ?? '—' }}</td>
            <td>{{ row.fees ?? '—' }}</td><td>{{ row.net_pnl ?? '—' }}</td><td>{{ row.unrealized_pnl ?? '—' }}</td>
          </tr></tbody>
        </table>
      </div>
      <p v-else class="bt-note">本 Run 没有可读的研究交易。</p>
    </template>

    <div v-if="(tab === 'trades' || tab === 'equity') && resultTotal > pageSize" class="bt-pager">
      <button class="bt-button" :disabled="offset === 0 || artifactLoading" @click="offset -= pageSize">上一页</button>
      <span>第 {{ Math.floor(offset / pageSize) + 1 }} 页 · {{ resultTotal }} 项</span>
      <button class="bt-button" :disabled="offset + pageSize >= resultTotal || artifactLoading" @click="offset += pageSize">下一页</button>
    </div>

    <BacktestTradeReplay v-if="(tab === 'trades' || tab === 'equity') && replayTrade"
      :key="replayTrade.trade_id" :run="run" :trade="replayTrade" @close="replayTrade = undefined" />

    <template v-if="tab === 'report' && report">
      <template v-for="(fact, key) in report" :key="key">
        <details v-if="key === 'first_evaluation_state' && publishedEvaluation" class="bt-evidence" open>
          <summary>首次策略评估</summary>
          <dl class="bt-facts">
            <dt>物理合约</dt><dd>{{ publishedEvaluation.contract }}</dd>
            <dt>K 线收盘</dt><dd><time :datetime="publishedEvaluation.completed_at" :title="publishedEvaluation.completed_at">{{ formatBeijingInstant(publishedEvaluation.completed_at, true) }}</time></dd>
            <dt>评估可用</dt><dd><time :datetime="publishedEvaluation.signal_available_at" :title="publishedEvaluation.signal_available_at">{{ formatBeijingInstant(publishedEvaluation.signal_available_at, true) }}</time></dd>
            <dt>策略状态</dt><dd>{{ signalStateLabels[publishedEvaluation.state] ?? statusLabel(publishedEvaluation.state) }}</dd>
          </dl>
        </details>
        <details v-else class="bt-evidence" :open="['summary', 'metrics'].includes(key)">
          <summary>{{ key === 'strategy_hints' ? '策略提示' : evidenceLabels[key] ?? key }}</summary>
          <pre>{{ JSON.stringify(fact, null, 2) }}</pre>
        </details>
      </template>
    </template>
  </section>
  <section v-else>
    <p v-if="error" class="bt-alert" role="alert">{{ diagnosticLabel(error) }} <button class="bt-button" @click="update += 1">重读 Run</button></p>
    <p v-else class="bt-note" role="status">正在读取 Run {{ runId }}</p>
  </section>
</template>
