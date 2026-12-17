<script setup lang="ts">
import { isRetiredStrategy } from '@/utils/retiredStrategies'
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import request from '@/api/request'
import type { FactorDistribution, ResearchDefinitions, ResearchSourceStatus, ResearchTaskSummary } from '@/api/statisticsResearch'
import { readExperiment, type Experiment, type FoldConfig } from '@/api/backtestCenter'
import ResearchDialog from '@/components/research/ResearchDialog.vue'
import ResearchExperimentPlan, { type ResearchExecution } from '@/components/research/ResearchExperimentPlan.vue'
import ResearchEvidenceSummary from '@/components/research/ResearchEvidenceSummary.vue'
import ResearchQuantileChart from '@/components/research/ResearchQuantileChart.vue'
import ResearchTaskTable from '@/components/research/ResearchTaskTable.vue'
import { researchKindLabels, researchStatus, type ResearchKind as Kind } from '@/utils/researchNavigation'
import { researchAmount, researchReason, researchSampleDisplay } from '@/utils/researchPresentation'

type Run = { run_id: string; rollover?: boolean; product: string; contract: string; strategy_id: string; frequency: string;
  qualification: string; formula_version: string; start: string; end: string }
type Task = ResearchTaskSummary & { request: { source: { kind: Kind; grouping?: string; quantiles?: 4 | 5; hac_lag?: number; folds?: FoldConfig[] }; followup?: Followup }; result?: Analysis;
  rerun_of?: string; input_digest?: string; result_digest?: string }
type Analysis = {
  source: Record<string, string>
  question?: string
  policy: Record<string, unknown>
  coverage: Record<string, unknown>
  sample_annotations_available?: boolean
  performance?: { cumulative: number; annualized: number; max_drawdown: number; daily_win_rate: number;
    sessions: number; sharpe: number | null; sortino: number | null; calmar: number | null;
    monthly: Record<string, number>; drawdown_span: { trading_days: number; ongoing: boolean } }
  native?: Record<string, string>
  native_scope?: string
  trades?: Record<string, unknown>
  groups?: Array<{ group: string; closed: number; win_rate: string | null; net_closed_pnl: string }>
  alignment?: { method: string; closed: number; used: number; excluded: number; reasons: Record<string, number>;
    groups: Record<string, {closed: number; net_closed_pnl: string}>; aligned_losses: string[] }
  factor_groups?: Record<string, { n: number; mean_label: number | null }>
  environment?: { method: string; closed: number; used: number; excluded: number; reasons: Record<string, number>;
    groups: EnvironmentGroup[]; session_groups: EnvironmentGroup[]; scope: Record<string, string>; knowledge_clock: string;
    cost_revision?: string; qualification?: string; session_policy?: string; classification_policy?: Record<string, unknown>;
    session_used?: number; session_reasons?: Record<string, number>; evidence_gaps?: Record<string, unknown>; cost_basis?: string }
  trade_path?: Record<string, unknown>
  review?: { recorded: boolean; tags: string[] }
  factor?: { n: number; spearman?: number | null; mean_label?: number | null; distribution?: FactorDistribution }
  event?: Record<string, { n: number; mean_label: number | null }>
  event_paths?: Record<string, Array<{ bars: number; n: number; mean_label: number | null }>>
  event_coverage?: Record<string, unknown>
  unavailable?: Record<string, string>
  correlation?: { factors: Array<{ task_id: string; feature: string }>; matrix: Array<Array<{ rho: number | null; n: number }>> }
  advanced?: Stability & { estimand: string; hac_lag: number;
    eligible_cross_sections?: number; excluded?: unknown; missing_member_counts?: unknown;
    accepted_events?: number; purged_overlapping_events?: number; excluded_unpaired_days?: number;
    quantiles?: Record<string, { mean_label: number | null; member_observations: number; trading_days: number; cross_sections?: number }>;
    pearson?: Stability; spearman?: Stability; coverage?: Record<string, unknown>;
    matrix?: Record<string, { eligible_cross_sections: number; expected_trading_days: number; pearson: Estimate; spearman: Estimate }>;
    pairs?: Record<string, unknown>[]; exclusions?: Record<string, unknown>[]; holdout_spread?: Stability & {
      coverage?: { paired_cross_sections: number; unpaired_cross_sections: number; paired_trading_days: number } } }
  experiment_plan?: { delays: number[]; scored: boolean }
  execution?: ResearchExecution
  assistant?: { summary: string; hypothesis: string; limitations: string; evidence_refs: string[];
    next_analysis: string; hypothesis_status: string }
  model?: { model_sha256: string; runner_sha256: string }
  alignment_origin?: { task_id: string; experiment_id: string; fold: number }
  assistant_origin?: { task_id: string; evidence_task_id: string }
}
type EnvironmentGroup = { group: string; regime?: string; session?: string; sample_count: number; closed: number; wins: number; win_rate: string | number | null;
  net_closed_pnl: string | null; fees?: string | null }
type AssistantReference = { task_id: string; refs: string[]; result_digest: string;
  kind: Kind; run_id?: string; member_id?: string; member_ids?: string[]; quantiles?: 4 | 5; hac_lag?: number; policy_version?: string; holdout_of?: string }
type Followup = { assistant_id: string; evidence_task_id: string }
type Estimate = { n: number; mean: number | null; interval: number[] | null; p: number | null; p_bh?: number; reason?: string }
type Stability = { estimate: Estimate; months: Record<string, Estimate> }
const foldFields = [
  ['train_warmup_start', '训练预热起点'], ['train_start', '训练起点'], ['train_end', '训练终点'],
  ['test_warmup_start', '测试预热起点'], ['test_start', '测试起点'], ['test_end', '测试终点'],
] as const
type Fold = Record<typeof foldFields[number][0], string>
function newFold(): Fold { return Object.fromEntries(foldFields.map(([key]) => [key, ''])) as Fold }
const root = '/statistics-research'
const route = useRoute()
const router = useRouter()
const props = defineProps<{ view: string; title: string; kind: Kind; definitions?: ResearchDefinitions; definitionsError?: string;
  sources: ResearchSourceStatus[]; worker: boolean; recent: ResearchTaskSummary[]; nextOffset: number | null;
  loadingTasks: boolean; listError?: string; initialQuestion?: string }>()
const emit = defineEmits<{ 'task-kind': [kind: Kind, view?: string]; 'refresh-tasks': []; 'more-tasks': [] }>()
const mode = ref<Kind>(props.kind)
const runError = ref('')
const taskError = ref('')
const runs = ref<Run[]>([])
const runTotal = ref(0)
const runOffset = ref(0)
const productFilter = ref('')
const strategyFilter = ref('')
const frequencyFilter = ref('')
const compareLeft = ref('')
const compareRight = ref('')
const comparisonError = ref('')
const comparison = ref<{ members: Array<Pick<Analysis, 'source' | 'coverage' | 'trades' | 'performance'> & { id: string }>;
  comparable: boolean; different_or_missing: string[] }>()
const comparableTasks = computed(() => props.recent.filter(task => task.status === 'SUCCEEDED' && task.request.source.kind === 'backtest'))
async function compare() {
  comparisonError.value = ''
  comparison.value = undefined
  try {
    comparison.value = await request.get<unknown, NonNullable<typeof comparison.value>>(root + '/comparison',
      { params: { left: compareLeft.value, right: compareRight.value } })
  } catch (error) { comparisonError.value = message(error) }
}
const active = ref<Task>()
const taskLoading = ref(false)
const month = ref('')
const tradeGroup = ref('')
const reasonFilter = ref('')
const evidenceOpen = ref(false)
const evidenceView = ref<'samples' | 'coverage' | 'native' | 'handoff' | 'row' | 'pairs'>('samples')
const pickedRow = ref<Record<string, unknown>>()
const sampleOffset = ref(0)
const sampleTotal = ref(0)
const sampleRows = ref<Record<string, unknown>[]>([])
const pending = ref('')
const runId = ref('')
const caseId = ref('')
const book = ref('SIMNOW')
const scope = ref('')
const evidenceDay = ref('')
const panelMembers = ref<string[]>([])
const correlationMembers = ref<string[]>([])
const panelQuantiles = ref(true)
const eventMember = ref('')
const hacLag = ref(2)
const delayChoices = ref([0, 1, 2, 3])
const oosEvidence = ref('')
const budget = ref(3)
const seed = ref(13)
const question = ref(props.initialQuestion ?? '')
watch(() => props.initialQuestion, value => { if (value) question.value = value })
const assistantEvidence = ref<string[]>([])
const assistantSources = computed(() => props.recent.filter(item =>
  item.status === 'SUCCEEDED' && ['backtest', 'factor', 'event', 'panel', 'event_test'].includes(item.request.source.kind)))
const publishedFactors = computed(() => props.recent.filter(item => item.status === 'SUCCEEDED' && item.request.source.kind === 'factor'))
const panelHoldout = ref('')
const holdoutOrigin = ref<{ members: Array<{ product: string; through?: string }>; hacLag: number }>()
const holdoutLoading = ref(false)
const holdoutError = ref('')
const publishedPanels = computed(() => props.recent.filter(item => item.status === 'SUCCEEDED' && item.request.source.kind === 'panel'
  && item.request.source.quantiles === 5 && !item.request.source.holdout_of))
const publishedOosEvidence = computed(() => props.recent.filter(item => item.status === 'SUCCEEDED' && ['factor', 'panel', 'correlation', 'event', 'event_test'].includes(item.request.source.kind)))
const reports = computed(() => props.recent.filter(item => item.request.source.kind === 'assistant'))
const assistantAvailable = computed(() => props.sources.some(item => item.kind === 'assistant' && item.status === 'AVAILABLE'))
const assistantReferences = computed(() => result.value?.assistant
  ? ((result.value.source.evidence as unknown as AssistantReference[] | undefined) ?? []).filter(origin =>
      origin.refs.some(ref => result.value?.assistant?.evidence_refs.includes(ref))) : [])
const followup = ref<Followup>()
const followupLoading = ref('')
const followupError = ref('')
const followupChoices = computed(() => assistantReferences.value.filter(origin =>
  (origin.kind === 'backtest' ? !!origin.run_id : ['event', 'event_test', 'panel'].includes(origin.kind)) &&
  origin.refs.every(ref => result.value?.assistant?.evidence_refs.includes(ref))))
const followupTitle: Partial<Record<Kind, string>> = { backtest: '配置样本外验证', event: '配置事件稳健检验',
  event_test: '复查事件稳健性', panel: '复查横截面稳健性' }
async function startFollowup(origin: AssistantReference) {
  if (!active.value || followupLoading.value) return
  const assistantId = active.value.id
  followupLoading.value = origin.task_id
  followupError.value = ''
  let bands = origin.quantiles
  let lag = origin.hac_lag ?? (origin.kind === 'event' ? 2 : undefined)
  try {
    if ((origin.kind === 'panel' && (bands === undefined || lag === undefined)) || (origin.kind === 'event_test' && lag === undefined)) {
      const cited = await request.get<unknown, Task>(root + '/tasks/' + encodeURIComponent(origin.task_id))
      if (active.value?.id !== assistantId) return
      if (cited.status !== 'SUCCEEDED' || cited.result_digest !== origin.result_digest) throw new Error('证据摘要不匹配')
      const policy = cited.result?.policy
      if (origin.kind === 'panel') bands = policy?.version === 'synchronized_ic_quintiles_v2' ? 5
        : policy?.version === 'synchronized_rank_ic_v1' ? 4 : undefined
      lag = typeof policy?.hac_lag === 'number' ? policy.hac_lag : undefined
    }
    if ((origin.kind === 'panel' && (bands === undefined || lag === undefined || !origin.member_ids?.length))
      || (origin.kind === 'event_test' && lag === undefined)) throw new Error('证据配置缺失')
  } catch {
    if (active.value?.id === assistantId) followupError.value = '无法核验引用证据的成员和分析口径，请先打开原始研究。'
    return
  } finally { followupLoading.value = '' }
  followup.value = { assistant_id: assistantId, evidence_task_id: origin.task_id }
  if (origin.kind === 'backtest') {
    mode.value = 'search'
    runId.value = origin.run_id ?? ''
    oosEvidence.value = ''
    folds.value = [newFold()]
  } else if (origin.kind === 'panel') {
    mode.value = 'panel'
    panelMembers.value = origin.member_ids ?? []
    panelQuantiles.value = bands === 5
    panelHoldout.value = origin.holdout_of ?? ''
  } else {
    mode.value = 'event_test'
    eventMember.value = origin.member_id ?? origin.task_id
  }
  if (lag !== undefined) hacLag.value = lag
  void nextTick(() => document.getElementById('statistics-analysis-form')?.scrollIntoView({ block: 'start' }))
}
const folds = ref<Fold[]>([newFold()])
const experimentId = ref<string>()
const experiment = ref<Experiment>()
const alignBuild = ref(false)
const holdoutStart = ref('')
const holdoutEnd = ref('')
const groupNames: Record<string, string> = { alignment_long: '日周均持多', alignment_other: '其余可分类', alignment_excluded: '排除样本' }
const regimeNames: Record<string, string> = { TREND: '趋势', RANGE: '震荡', HIGH_VOLATILITY: '高波动过渡', UNKNOWN: '未知' }
const sessionNames: Record<string, string> = { DAY: '日盘', NIGHT: '夜盘', UNKNOWN: '时段未知' }
const bookNames: Record<string, string> = { SIMNOW: 'SimNow', SUBING_PAPER: '苏冰共享 Paper', NEWOW_REFERENCE: '牛哇页面参考' }
const experimentError = ref('')
const experimentRefresh = ref(0)
watch([experimentId, experimentRefresh], async ([id], _, cleanup) => {
  experiment.value = undefined
  experimentError.value = ''
  if (!id) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const value = await readExperiment(id, controller.signal)
    if (!controller.signal.aborted && value.experiment_id === id) experiment.value = value
  } catch (error) { if (!controller.signal.aborted) experimentError.value = message(error) }
})
const submittingExperiment = ref(false)
const handoffError = ref('')
async function submitExperiment() {
  const id = active.value?.id
  if (!id || experimentId.value || submittingExperiment.value) return
  submittingExperiment.value = true
  handoffError.value = ''
  try {
    const result = await request.post<unknown, { experiment_id: string }>(root + '/tasks/' + id + '/submit-experiment')
    if (active.value?.id === id) experimentId.value = result.experiment_id
  } catch (error) { if (active.value?.id === id) handoffError.value = message(error) }
  finally { submittingExperiment.value = false }
}
async function confirmAlignment() {
  const id = active.value?.id
  if (!id || submittingExperiment.value) return
  submittingExperiment.value = true
  try {
    const response = await request.post<unknown, { experiment_id: string }>(root + '/tasks/' + id + '/alignment-experiment',
      { test_start: holdoutStart.value, test_end: holdoutEnd.value })
    if (active.value?.id === id) experimentId.value = response.experiment_id
  } catch (error) { if (active.value?.id === id) taskError.value = message(error) }
  finally { submittingExperiment.value = false }
}
async function analyzeAlignmentMember(runId: string) {
  const parent = active.value?.id
  if (!parent || pending.value) return
  const id = crypto.randomUUID()
  pending.value = id
  try {
    await request.post(root + '/tasks', { id, source: { kind: 'backtest', grouping: 'build_day_week',
      run_id: runId, alignment_origin: parent } })
    if (active.value?.id === parent) await router.push({ name: 'statistics-research', params: { taskId: id } })
  } catch (error) { if (active.value?.id === parent) taskError.value = message(error) }
  finally { pending.value = '' }
}
const contract = ref('')
const product = ref('')
const since = ref('')
const through = ref('')
const frequency = ref('60m')
const feature = ref('open_interest_change')
const secondFeature = ref('')
const threshold = ref<number | ''>('')
const factorDesign = ref<'single' | 'combined' | 'threshold'>('single')
const eventDefinition = ref('range_breakout')
const factorDefinitions = computed(() => props.definitions?.factors ?? [])
const eventDefinitions = computed(() => props.definitions?.events ?? [])
const selectedEvent = computed(() => eventDefinitions.value.find(item => item.id === eventDefinition.value))
const needsTaskSelection = computed(() => ['assistant', 'panel', 'correlation', 'event_test', 'search'].includes(mode.value))
watch(eventDefinitions, definitions => {
  if (definitions[0] && !selectedEvent.value) eventDefinition.value = definitions[0].id
})
watch([() => route.query.factor, factorDefinitions], ([value, definitions]) => {
  if (typeof value === 'string' && definitions.some(item => item.id === value)) feature.value = value
  else if (!definitions.some(item => item.id === feature.value) && definitions[0]) feature.value = definitions[0].id
}, { immediate: true })
const result = computed(() => active.value?.result)
const groupingAvailable = computed(() => result.value?.sample_annotations_available === true)
const reportMembers = computed(() => (result.value?.source.members as unknown as Array<{ task_id: string; product: string; contract?: string }> | undefined) ?? [])
const resultEvidence = computed(() => result.value?.source.research_evidence as unknown as { task_id: string; through: string } | undefined)
const resultHoldout = computed(() => result.value?.source.holdout_origin as unknown as { task_id: string; through?: string } | undefined)
const planFolds = computed(() => (result.value?.policy.folds as FoldConfig[] | undefined) ?? active.value?.request.source.folds ?? [])
const canFreezePanel = computed(() => result.value?.policy.version === 'synchronized_ic_quintiles_v2' && !resultHoldout.value && !!result.value?.advanced?.quantiles)
const observedMemberCounts = computed(() => {
  const advanced = result.value?.advanced
  const members = reportMembers.value.length || Number(result.value?.coverage.members)
  return Number.isInteger(members) && members > 0 && advanced?.eligible_cross_sections !== undefined
    ? { members, observations: members * advanced.eligible_cross_sections } : undefined
})
const matchingDescription = computed(() => {
  const policy = result.value?.policy
  if (policy?.version === 'paired_prior_session_event_v3') return `在同一物理合约段、同类时段开盘时刻和方向中，寻找标签在确认组事件触发前已可知的历史对照。向前最多 ${show(policy.control_max_age_calendar_days)} 个自然日，每条对照仅使用一次。`
  if (policy?.version === 'paired_daily_purged_event_v2') return '同一物理合约段、同一交易日、同一交易时段和同一方向的事件按时序一对一配对。'
  if (policy?.version === 'paired_daily_purged_event_v1') return '旧版按交易日汇总确认组与对照组，再比较当日价格标签。'
  return '该结果未记录可识别的事件配对口径。'
})
const citedSamples = computed(() => sampleRows.value.filter(row =>
  result.value?.assistant?.evidence_refs.includes(String(row.ref))))
const factLabels: Record<string, string> = {
  sample_qualification: 'Run 资格', trading_days: '结算交易日', closed_trades: '闭合交易',
  cumulative: '累计净收益', max_drawdown: '回撤幅度', daily_win_rate: '日胜率',
  searched_trading_days: '核查交易日', losing_trading_days: '净亏交易日',
  searched_closed_trades: '核查闭合交易', losing_closed_trades: '亏损闭合交易',
  sample_count: '标签样本', n: '有效样本', spearman: 'Spearman 相关', mean_label: '标签均值',
  confirmed: '确认组', control: '对照组', research_only: '仅用于研究',
  searched_observations: '核查观察数', negative_labels: '负向价格标签',
  estimand: '估计目标', days: '有效交易日', day_estimate: '交易日均值', interval: 'HAC 95% 区间',
  inference_reason: '推断缺项原因', searched_days: '核查有效交易日', adverse_days: '估计值为负的交易日',
  zero_days: '估计值为零的交易日', eligible_cross_sections: '有效截面',
  excluded: '排除原因', accepted_events: '保留事件', purged_overlapping_events: '剔除重叠事件',
  excluded_unpaired_days: '剔除未配对交易日',
}
function showFact(key: string, value: unknown): string {
  if (key === 'estimand') return value === 'daily_mean_of_complete_cross_section_rank_ic'
    ? '完整截面 Rank IC 日均值' : '确认组减对照组的日内价格标签差'
  if (['cumulative', 'max_drawdown', 'daily_win_rate'].includes(key) && typeof value === 'number') return percent(value)
  if (typeof value === 'boolean') return value ? '是' : '否'
  return show(value)
}
const performance = computed(() => result.value?.performance)
const summary = computed(() => performance.value ? [
  ['累计净收益', percent(performance.value.cumulative)],
  ['复合年化', percent(performance.value.annualized)],
  ['最大回撤幅度', percent(performance.value.max_drawdown)],
  ['日胜率', percent(performance.value.daily_win_rate)],
  ['Sharpe', format(performance.value.sharpe)],
  ['Sortino', format(performance.value.sortino)],
  ['Calmar', format(performance.value.calmar)],
  ['回撤持续期', performance.value.drawdown_span.trading_days + ' 个交易日' + (performance.value.drawdown_span.ongoing ? '，未恢复' : '')],
] : [])
const evidenceColumns: Record<Kind, Array<[string, string]>> = {
  backtest: [['trading_day', '交易日'], ['at', '结算时刻'], ['equity', '已对账权益'], ['native_equity', '原生权益'], ['settlement_price', '结算价']],
  fills: [['trading_day', '交易日'], ['occurred_at', '时刻'], ['native_id', '来源 ID'], ['action', '动作'],
    ['price', '价格'], ['quantity', '数量'], ['fee', '费用']],
  panel: [['physical_contract', '物理合约'], ['available_at', '同步时点'], ['quantile', '分位'], ['feature', '特征'],
    ['label', '观察标签'], ['label_available_at', '标签结束'], ['panel_reason', '排除原因'], ['member', '源研究 ID']],
  event_test: [['physical_contract', '物理合约'], ['at', '触发 Bar'], ['available_at', '确认检查时点'], ['confirmed', '是否确认'], ['label_available_at', '标签结束'], ['label', '观察标签'], ['event_reason', '配对排除原因']],
  search: [],
  correlation: [['trading_day', '交易日'], ['available_at', '共同观察时点'], ['segment_id', '主力段'], ['feature_values', '因子值'] ],
  assistant: [['ref', '引用'], ['tool', '研究工具'], ['facts', '核验结果']],
  case: [['trading_day', '交易日'], ['at', '执行时刻'], ['action', '动作'], ['native_id', '原生 ID'], ['price', '成交价'],
    ['quantity', '数量'], ['remaining', '剩余'], ['fees_to_date', '累计费用']],
  factor: [['physical_contract', '物理合约'], ['at', '特征 Bar'], ['feature', '特征值'], ['label', '观察标签'],
    ['label_available_at', '标签结束'], ['reason', '排除原因']],
  event: [['physical_contract', '物理合约'], ['at', '触发 Bar'], ['direction', '方向'], ['available_at', '确认检查时点'], ['confirmed', '是否确认'],
    ['label', '价格标签'], ['label_available_at', '标签结束'], ['event_reason', '排除原因']],
}
const columns = computed(() => result.value?.source.kind === 'backtest' && tradeGroup.value.startsWith('environment_') ? [
  ['trade_id', '原交易'], ['signal_at', '入场信号'], ['regime', '事前环境'], ['session', '入场时段'],
  ['reasons', '分类缺项'], ['net_pnl', '净盈亏'], ['fees', '费用'],
] : result.value?.source.kind === 'backtest' && tradeGroup.value.startsWith('alignment_') ? [
  ['trade_id', '原交易'], ['build_at', 'BUILD 可用时刻'], ['features', '归档日周特征与修订'],
  ['reasons', '排除原因'], ['net_pnl', '净盈亏'], ['fees', '费用'],
] : result.value?.source.kind === 'backtest' && tradeGroup.value ? [
  ['trade_id', '原交易'], ['entry_at', '入场'], ['exit_at', '离场'], ['quantity', '手数'],
  ['net_pnl', '净盈亏'], ['fees', '费用'],
] : evidenceColumns[(result.value?.source.kind ?? 'backtest') as Kind] ?? [])
function percent(value?: number | null) { return typeof value === 'number' && Number.isFinite(value) ? (value * 100).toFixed(4) + '%' : '缺项' }
function format(value?: number | null) { return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(4) : '缺项' }
function message(error: unknown) {
  const detail = (error as { response?: { data?: { detail?: { code?: string } | Array<{ msg?: string }> } } })?.response?.data?.detail
  const cause = Array.isArray(detail) ? detail[0]?.msg : detail?.code
  const code = cause?.match(/\b(?:RESEARCH|EXPERIMENT)_[A-Z0-9_]+\b/)?.[0] ?? cause
  return code ? researchReason(code) : '请求失败，请检查服务状态后重试。'
}
function show(value: unknown): string {
  return value === null || value === undefined ? '—' : typeof value === 'object' ? JSON.stringify(value) : String(value)
}
function showEvidence(view: typeof evidenceView.value) {
  evidenceView.value = view
  evidenceOpen.value = true
}
function showRow(row: Record<string, unknown>) {
  pickedRow.value = row
  showEvidence('row')
}
const evidenceTitle = computed(() => ({ samples: '样本与排除原因', coverage: '样本覆盖与计算口径', native: 'Plus 原生摘要',
  row: ['event', 'event_test'].includes(String(result.value?.source.kind)) ? '事件时间线' : '样本原始记录',
  handoff: '回测交接预览', pairs: '事件配对证据' })[evidenceView.value])
const reasonOptions = computed(() => [...new Set([
  ...Object.keys((result.value?.advanced?.excluded ?? {}) as Record<string, unknown>),
  ...Object.keys((result.value?.event_coverage?.excluded ?? {}) as Record<string, unknown>),
  ...Object.keys((result.value?.coverage.excluded ?? {}) as Record<string, unknown>),
])].filter(code => groupingAvailable.value || !Object.hasOwn((result.value?.advanced?.excluded ?? {}) as object, code)))
const sampleHeading = computed(() => result.value?.source.kind === 'backtest'
  ? tradeGroup.value.startsWith('environment_') ? '市场环境逐笔证据' : tradeGroup.value ? '闭合交易证据' : '日结算证据' : '样本证据')
const factorChart = computed(() => {
  const groups = result.value?.factor_groups
  return groups && Object.keys(groups).every(key => /^\d+$/.test(key)) ? groups : undefined
})
const retrospectiveOwnership = computed(() => result.value?.policy.ownership === 'retrospective_rank1'
  || (result.value?.source.member_policy as unknown as { ownership?: string } | undefined)?.ownership === 'retrospective_rank1')
const eventPathRows = computed(() => (result.value?.event_paths?.confirmed ?? []).map(point => ({
  bars: point.bars, confirmed: point, control: result.value?.event_paths?.control?.find(other => other.bars === point.bars),
})))
const monthlyStability = computed(() => {
  const advanced = result.value?.advanced
  if (!advanced) return []
  if (advanced.matrix) return Object.entries(advanced.matrix).map(([month, row]) => ({ month, spearman: row.spearman,
    pearson: row.pearson, eligible: row.eligible_cross_sections, expectedDays: row.expected_trading_days }))
  return Object.entries(advanced.months).map(([month, spearman]) => ({ month, spearman,
    pearson: advanced.pearson?.months[month], eligible: undefined, expectedDays: undefined }))
})
const eventLabels: Record<string, string> = { ma_breakout: '均线突破', golden_cross: '金叉', volume_spike: '放量',
  open_interest_increase: '增仓', pullback: '回踩', range_breakout: '区间突破' }
function factorLabel(id: string) { return factorDefinitions.value.find(item => item.id === id)?.label ?? id }
function sampleValue(row: Record<string, unknown>, key: string) {
  const value = key === 'available_at' ? row.available_at ?? row.anchor_at : key === 'event_reason' ? row.event_reason ?? row.reason
    : key === 'direction' ? row.direction ?? row.event : row[key]
  if (key === 'regime') return regimeNames[String(value)] ?? show(value)
  if (key === 'session') return sessionNames[String(value)] ?? show(value)
  if (key === 'reasons' && Array.isArray(value)) return value.map(researchReason).join('、') || '—'
  return researchSampleDisplay(key, value) ?? show(value)
}
function selectPanelHoldout(value: string) {
  panelHoldout.value = value
  if (value) panelQuantiles.value = true
}
watch(panelHoldout, async (id, _, cleanup) => {
  holdoutOrigin.value = undefined
  holdoutError.value = ''
  holdoutLoading.value = Boolean(id)
  if (!id) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const origin = await request.get<unknown, Task>(root + '/tasks/' + encodeURIComponent(id), { signal: controller.signal })
    if (controller.signal.aborted) return
    const policy = origin.result?.policy
    const members = origin.result?.source.members as unknown as Array<{ product: string; through?: string }> | undefined
    if (origin.status !== 'SUCCEEDED' || policy?.version !== 'synchronized_ic_quintiles_v2' || typeof policy.hac_lag !== 'number'
      || !members?.length || origin.result?.source.holdout_origin) throw new Error('缺少原研究配置')
    holdoutOrigin.value = { members, hacLag: policy.hac_lag }
    hacLag.value = policy.hac_lag
  } catch {
    if (!controller.signal.aborted) holdoutError.value = '无法核验原研究的五分位规则和冻结成员，请回查该研究。'
  } finally { if (!controller.signal.aborted) holdoutLoading.value = false }
})
const searchConfigError = computed(() => {
  if (mode.value !== 'search') return ''
  const baseEnd = runs.value.find(run => run.run_id === runId.value)?.end
  if (budget.value > delayChoices.value.length || delayChoices.value.length < 2) return '至少选择两种延迟，候选数不能超过已选延迟数。'
  for (const [index, fold] of folds.value.entries()) {
    if (foldFields.some(([field]) => !fold[field])) continue
    if (!(fold.train_warmup_start < fold.train_start && fold.train_start <= fold.train_end && fold.train_end < fold.test_start
      && fold.test_warmup_start < fold.test_start && fold.test_start <= fold.test_end)) return `第 ${index + 1} 折的预热须早于各自的评价起点，训练须在测试开始前结束。`
    if (baseEnd && fold.test_start <= baseEnd) return `第 ${index + 1} 折的测试窗口须晚于基础 Run 的结束日期 ${baseEnd}。`
    const previous = folds.value[index - 1]
    if (previous && (previous.test_end >= fold.test_start || previous.train_end >= fold.train_end)) return '各折的测试窗口须按时间排列且互不重叠，训练截止日须依次递增。'
  }
  return ''
})
const canSubmit = computed(() => {
  if (pending.value || (!props.worker && !['case', 'fills'].includes(mode.value))) return false
  if (mode.value === 'panel') return panelHoldout.value ? holdoutOrigin.value?.members.length === panelMembers.value.length
    : panelMembers.value.length >= (panelQuantiles.value ? 5 : 3) && panelMembers.value.length <= (panelQuantiles.value ? 12 : 8)
  if (mode.value === 'correlation') return correlationMembers.value.length >= 2 && correlationMembers.value.length <= 8
  if (mode.value === 'assistant') return assistantAvailable.value && assistantEvidence.value.length >= 1 && assistantEvidence.value.length <= 3
  if (mode.value === 'factor') return Boolean(factorDefinitions.value.length) && (factorDesign.value !== 'combined' || Boolean(secondFeature.value && secondFeature.value !== feature.value))
  if (mode.value === 'event') return Boolean(selectedEvent.value)
  if (mode.value === 'search') return !searchConfigError.value
  return true
})
let runSequence = 0
async function loadRuns(offset = 0) {
  const sequence = ++runSequence
  runError.value = ''
  try {
    const data = await request.get<unknown, { items: Run[]; total: number }>(root + '/backtests', { params: { offset, limit: 20, product: productFilter.value || undefined, strategy_id: strategyFilter.value || undefined,
      frequency: frequencyFilter.value || undefined } })
    if (sequence !== runSequence) return
    if (data.items.some(item => isRetiredStrategy(item.strategy_id))) throw Error()
    runs.value = data.items
    runTotal.value = data.total
    runOffset.value = offset
  } catch (error) {
    if (sequence !== runSequence) return
    runs.value = []
    runOffset.value = 0
    runTotal.value = 0
    const code = message(error)
    runError.value = code === 'BACKTEST_STORE_NOT_CONFIGURED' ? '尚未找到已发布的回测结果库。' : code
  }
}
let sampleSequence = 0
const sampleLoading = ref(false)
const sampleError = ref('')
async function loadSamples(task: Task, offset = 0) {
  const sequence = ++sampleSequence
  sampleLoading.value = true
  sampleError.value = ''
  try {
    const data = await request.get<unknown, { items: Record<string, unknown>[]; total: number }>(root + '/tasks/' + task.id + '/samples',
      { params: { offset, limit: 20, month: month.value || undefined, group: tradeGroup.value || undefined, reason: reasonFilter.value || undefined } })
    if (sequence !== sampleSequence) return
    sampleRows.value = data.items
    sampleTotal.value = data.total
    sampleOffset.value = offset
  } catch (error) { if (sequence === sampleSequence) sampleError.value = message(error) }
  finally { if (sequence === sampleSequence) sampleLoading.value = false }
}
async function chooseMonth(selected: string) {
  tradeGroup.value = ''
  reasonFilter.value = ''
  month.value = selected
  sampleRows.value = []
  showEvidence('samples')
  if (active.value?.status === 'SUCCEEDED') await loadSamples(active.value)
}
async function chooseGroup(group: string) {
  month.value = ''
  reasonFilter.value = ''
  tradeGroup.value = group
  sampleRows.value = []
  showEvidence('samples')
  if (active.value?.status === 'SUCCEEDED') await loadSamples(active.value)
}
async function chooseReason(event: Event) {
  reasonFilter.value = (event.target as HTMLSelectElement).value
  tradeGroup.value = ''
  month.value = ''
  sampleRows.value = []
  if (active.value?.status === 'SUCCEEDED') await loadSamples(active.value)
}
watch([() => props.kind, () => route.query.simnow, () => route.query.contract, () => route.query.day],
  ([kind, alias, instrument, day]) => {
    if (kind !== 'fills' || route.params.taskId || typeof alias !== 'string') return
    book.value = 'SIMNOW'
    scope.value = alias
    contract.value = typeof instrument === 'string' ? instrument : ''
    evidenceDay.value = typeof day === 'string' ? day : ''
  }, { immediate: true })
watch([() => props.kind, () => props.view, () => route.query.run, () => route.query.case, () => route.query.evidence, () => route.query.holdout], ([kind, , run, caseKey, evidence, holdout]) => {
  mode.value = kind
  followup.value = undefined
  if (mode.value === 'backtest' || mode.value === 'search') runId.value = typeof run === 'string' ? run : ''
  alignBuild.value = false
  if (mode.value === 'case') caseId.value = typeof caseKey === 'string' ? caseKey : ''
  if (mode.value === 'search') oosEvidence.value = typeof evidence === 'string' ? evidence : ''
  if (mode.value === 'panel') selectPanelHoldout(typeof holdout === 'string' ? holdout : '')
}, { immediate: true })
watch(() => route.params.taskId, async (value, _, cleanup) => {
  const id = typeof value === 'string' ? value : ''
  const controller = new AbortController()
  cleanup(() => controller.abort())
  active.value = undefined
  followup.value = undefined
  followupError.value = ''
  handoffError.value = ''
  experimentId.value = undefined
  holdoutStart.value = ''
  holdoutEnd.value = ''
  sampleSequence++
  sampleRows.value = []
  month.value = ''
  tradeGroup.value = ''
  reasonFilter.value = ''
  evidenceOpen.value = false
  sampleTotal.value = 0
  sampleLoading.value = false
  sampleError.value = ''
  taskError.value = ''
  taskLoading.value = Boolean(id)
  if (!id) return
  try {
    const data = await request.get<unknown, Task>(root + '/tasks/' + encodeURIComponent(id), { signal: controller.signal })
    if (controller.signal.aborted) return
    if (isRetiredStrategy(data.result?.environment?.scope.strategy_id) || isRetiredStrategy(data.result?.source.strategy_id)) {
      taskError.value = '该策略研究记录已不可用。'
      return
    }
    active.value = data
    emit('task-kind', data.request.source.kind, data.request.source.grouping === 'market_environment' || data.result?.environment ? 'environment' : undefined)
    if (data.status === 'SUCCEEDED' && data.request.source.kind !== 'search') void loadSamples(data)
    if (data.result?.experiment_plan || (data.result?.alignment && data.result.source.run_binding)) {
      const linked = await request.get<unknown, { experiment_id: string | null }>(root + '/tasks/' + id + '/experiment', { signal: controller.signal })
      if (!controller.signal.aborted) experimentId.value = linked.experiment_id ?? undefined
    }
  } catch (error) { if (!controller.signal.aborted) taskError.value = message(error) }
  finally { if (!controller.signal.aborted) taskLoading.value = false }
}, { immediate: true })
watch(() => !route.params.taskId && (mode.value === 'backtest' || mode.value === 'search'), needsRuns => {
  runSequence++
  if (needsRuns) void loadRuns()
}, { immediate: true })
async function submit(rerun = false) {
  if (pending.value || (!rerun && !canSubmit.value)) return
  pending.value = crypto.randomUUID()
  const id = pending.value
  const previous = active.value
  const originPath = route.fullPath
  taskError.value = ''
  const source = rerun && previous ? previous.request.source : mode.value === 'backtest'
    ? { kind: 'backtest', run_id: runId.value, grouping: props.view === 'environment' ? 'market_environment' : alignBuild.value ? 'build_day_week' : undefined }
    : mode.value === 'case' ? { kind: 'case', case_id: caseId.value }
    : mode.value === 'assistant' ? { kind: 'assistant', question: question.value, evidence: assistantEvidence.value }
    : mode.value === 'panel' ? { kind: 'panel', members: panelMembers.value, hac_lag: hacLag.value, quantiles: panelQuantiles.value ? 5 : followup.value ? 4 : undefined,
        holdout_of: panelHoldout.value || undefined }
    : mode.value === 'correlation' ? { kind: 'correlation', members: correlationMembers.value }
    : mode.value === 'event_test' ? { kind: 'event_test', member: eventMember.value, hac_lag: hacLag.value }
    : mode.value === 'search' ? { kind: 'search', base_run_id: runId.value, choices: delayChoices.value, budget: budget.value, seed: seed.value,
        folds: folds.value, evidence_task_id: oosEvidence.value || undefined }
    : mode.value === 'fills' ? { kind: 'fills', book: book.value, day: evidenceDay.value, scope: scope.value, contract: contract.value }
      : { kind: mode.value, product: product.value.trim(), contract: contract.value.trim() || undefined, since: since.value,
          through: through.value, frequency: frequency.value, ...(mode.value === 'event' ? { event: eventDefinition.value } : {
            feature: feature.value, label_policy: 'future_close_5_v1',
            secondary_feature: factorDesign.value === 'combined' ? secondFeature.value : undefined,
            threshold: factorDesign.value === 'threshold' ? threshold.value : undefined,
          }) }
  try {
    await request.post(root + '/tasks', { id, source, rerun_of: rerun ? previous?.id : undefined,
      followup: rerun ? previous?.request.followup : followup.value }, { timeout: 48000 })
    followup.value = undefined
    if (route.fullPath === originPath) await router.push({ name: 'statistics-research', params: { taskId: id },
      query: { view: source.kind === props.kind ? props.view : undefined } })
    emit('refresh-tasks')
  } catch (error) { taskError.value = message(error) }
  finally { pending.value = '' }
}
async function cancel() {
  if (!pending.value) return
  try { await request.post(root + '/tasks/' + pending.value + '/cancel'); emit('refresh-tasks') }
  catch (error) { taskError.value = message(error) }
}
</script>

<template>
  <div class="research-analysis">
      <section v-if="view === 'report' && !followup && !active && !taskLoading" class="research-card">
        <header class="research-card-header"><h2>研究报告</h2><RouterLink :to="{ name: 'research', query: { view: 'assistant' } }">配置研究助手 →</RouterLink></header>
        <ResearchTaskTable :tasks="reports" :error="listError" :loading="loadingTasks" />
        <div v-if="nextOffset !== null" class="research-card-body">
          <button type="button" :disabled="loadingTasks" @click="$emit('more-tasks')">加载较早任务</button>
        </div>
      </section>
      <section v-if="(!active && !taskLoading && view !== 'report') || followup" class="research-card">
        <header class="research-card-header"><h2>{{ followup ? '配置后续研究' : title }}</h2></header>
        <div class="research-card-body">
        <p v-if="view === 'attribution'" class="research-muted">选择已发布 Run，查看按多空方向与北京时间交易时段归组的净盈亏，并可回查逐笔。</p>
        <p v-if="view === 'environment'" class="research-muted">选择已发布 Run，查看入场信号前可核验的趋势、震荡与高波动环境，以及原生成交所在的日盘或夜盘。证据不足的交易计入未知。</p>
        <p v-if="mode === 'case'" class="research-muted">从 <RouterLink :to="{ name: 'trade-journal' }">交易复盘</RouterLink> 选择案例或输入原始案例 ID。</p>
        <p v-if="mode === 'fills'" class="research-muted">按账户或参考来源分别核对指定交易日的记录。账户结算证据缺失时显示缺项。</p>
        <p v-if="mode === 'panel'" class="research-muted">选同一特征、同一周期和窗口的已发布研究。五分位需要每个共同决策时点至少五个有效成员。</p>
        <p v-if="mode === 'correlation'" class="research-muted">选择同品种、合约或主力段、周期、窗口与标签口径的不同因子研究。只在共同有效样本上计算 Spearman 相关。</p>
        <p v-if="mode === 'event_test'" class="research-muted">以已发布事件研究为输入，沿用其配对口径，核对重叠剔除及稳健区间。</p>
        <p v-if="mode === 'search'" class="research-muted">先配置训练、测试窗口和延迟候选预算，再预览方案并确认交给回测中心。测试应晚于所有用于提出假设或挑选候选的数据，包括已看过的基础 Run 和上游证据。多折测试窗口互不重叠。</p>
        <form v-if="mode === 'backtest' || mode === 'search'" class="controls" @submit.prevent="loadRuns()">
          <label>品种 <input v-model="productFilter" placeholder="全部品种"></label>
          <label>策略 ID <input v-model="strategyFilter" placeholder="全部策略"></label>
          <label>周期 <select v-model="frequencyFilter"><option value="">全部</option><option v-for="f in ['5m', '15m', '30m', '60m', '1d', '1w']" :key="f">{{ f }}</option></select></label>
          <button>筛选</button>
        </form>
        <div v-if="mode === 'backtest' || mode === 'search'" class="scroll">
          <p v-if="runError" role="status">{{ runError }}</p>
          <p v-else-if="!runs.length && !followup" class="research-muted">当前筛选下暂无已发布 Run。</p>
          <table v-if="runs.length && !followup">
            <thead><tr><th>合约</th><th>策略 / 周期</th><th>窗口</th><th>资格</th><th>原始 Run</th><th>选择</th></tr></thead>
            <tbody><tr v-for="run in runs" :key="run.run_id">
              <td>{{ run.contract }}</td><td>{{ run.strategy_id }} · {{ run.frequency }}<br><small>{{ run.formula_version }}</small></td><td>{{ run.start }} 至 {{ run.end }}</td>
              <td>{{ run.qualification }}</td><td><RouterLink :to="{ name: 'backtests', params: { runId: run.run_id } }">查看 Run</RouterLink> ·
                <RouterLink :to="{ name: 'statistics-research', query: { view: 'backtest', archive: run.run_id } }">成交与结算</RouterLink></td>
              <td><span v-if="run.rollover && mode === 'backtest'">换月归档</span><button v-else :aria-pressed="runId === run.run_id" @click="runId = run.run_id">选取</button></td>
            </tr></tbody>
          </table>
          <div v-if="runTotal > 20" class="controls">
            <button :disabled="runOffset === 0" @click="loadRuns(runOffset - 20)">上一页</button><span>共 {{ runTotal }} 个 Run</span>
            <button :disabled="runOffset + 20 >= runTotal" @click="loadRuns(runOffset + 20)">下一页</button>
          </div>
        </div>
        <p v-if="followup">本次分析关联 AI 假设草稿 {{ followup.assistant_id }}</p>
        <form id="statistics-analysis-form" class="controls" @submit.prevent="submit()">
          <template v-if="mode === 'backtest'">
            <label>已发布 Run <input v-model="runId" required></label>
            <label v-if="view !== 'environment'"><input v-model="alignBuild" type="checkbox">按牛哇 BUILD 时已完成的日周趋势分组</label>
          </template>
          <label v-else-if="mode === 'case'">案例 ID <input v-model="caseId" required></label>
          <template v-else-if="mode === 'assistant'">
            <label class="research-full">研究问题 <textarea v-model="question" maxlength="480" rows="3" required /></label>
            <label class="research-full">已发布证据（最多三项）
              <select v-model="assistantEvidence" multiple required>
                <option v-for="item in assistantSources" :key="item.id" :value="item.id">
                  {{ researchKindLabels[item.request.source.kind as Kind] }} · {{ item.id }}
                </option>
              </select>
            </label>
            <small v-if="!assistantAvailable">待配置本地模型</small>
          </template>
          <template v-else-if="mode === 'panel' || mode === 'event_test'">
            <p v-if="followup" class="research-full">沿用报告引用的已发布证据<span v-if="mode === 'panel'"> · {{ panelMembers.length }} 个成员 · {{ panelQuantiles ? '五分位及 Pearson IC' : '四分位' }}</span></p>
            <label v-else-if="mode === 'panel'" class="research-full">已发布因子研究（{{ panelQuantiles ? '5 至 12 项' : '3 至 8 项' }}）
              <select v-model="panelMembers" required multiple>
                <option v-for="item in publishedFactors" :key="item.id" :value="item.id">
                  {{ item.request.source.contract || item.request.source.product }} · {{ item.request.source.feature }} · {{ item.id }}
                </option>
              </select>
            </label>
            <label v-else>已发布事件研究
              <select v-model="eventMember" required><option value="">请选择</option>
                <option v-for="item in recent.filter(row => row.status === 'SUCCEEDED' && row.request.source.kind === 'event')" :key="item.id" :value="item.id">
                  {{ eventLabels[item.request.source.event ?? 'range_breakout'] ?? item.request.source.event }} · {{ item.request.source.contract || item.request.source.product }} · {{ item.id }}
                </option>
              </select>
            </label>
            <label v-if="mode === 'panel' && !followup" class="research-full">冻结样本外假设（可选）
              <select :value="panelHoldout" @change="selectPanelHoldout(($event.target as HTMLSelectElement).value)">
                <option value="">不关联既有横截面研究</option>
                <option v-if="panelHoldout && !publishedPanels.some(task => task.id === panelHoldout)" :value="panelHoldout">{{ panelHoldout }}</option>
                <option v-for="task in publishedPanels" :key="task.id" :value="task.id">{{ task.id }}</option>
              </select>
            </label>
            <template v-if="panelHoldout && mode === 'panel' && !followup">
              <p class="research-full research-muted">复查原研究最高分位与最低分位的标签差及跨月稳定性。测试须使用相同品种集合、因子版本、周期、标签和 HAC 滞后，所选窗口须晚于原研究。请选择该窗口的各品种因子结果。</p>
              <p v-if="holdoutLoading" class="research-full" role="status">正在核对原研究配置…</p>
              <p v-if="holdoutOrigin" class="research-full">冻结品种 {{ holdoutOrigin.members.map(member => member.product).join('、') }} · 原窗口截至 {{ holdoutOrigin.members[0]?.through ?? '待核对' }}</p>
              <p v-if="holdoutError" class="research-full" role="alert">{{ holdoutError }}</p>
            </template>
            <label>HAC 滞后 <input v-model.number="hacLag" type="number" min="0" max="8" :readonly="!!followup || (mode === 'panel' && !!panelHoldout)" required></label>
            <label v-if="mode === 'panel' && !followup"><input v-model="panelQuantiles" type="checkbox" :disabled="!!panelHoldout">计算五分位及 Pearson IC</label>
          </template>
          <label v-else-if="mode === 'correlation'" class="research-full">已发布因子研究（2 至 8 项）
            <select v-model="correlationMembers" required multiple>
              <option v-for="item in publishedFactors" :key="item.id" :value="item.id">
                {{ item.request.source.feature }} · {{ item.request.source.contract || item.request.source.product }} · {{ item.id }}
              </option>
            </select>
          </label>
          <template v-else-if="mode === 'search'">
            <label>基础已发布 Run <input v-model="runId" :readonly="!!followup" required></label>
            <label v-if="!followup" class="research-full">上游研究证据（可选）
              <select v-model="oosEvidence"><option value="">不关联上游研究</option>
                <option v-if="oosEvidence && !publishedOosEvidence.some(task => task.id === oosEvidence)" :value="oosEvidence">{{ oosEvidence }}</option>
                <option v-for="item in publishedOosEvidence" :key="item.id" :value="item.id">
                  {{ researchKindLabels[item.request.source.kind as Kind] }} · {{ item.request.source.contract || item.request.source.product || '' }} {{ item.id }}
                </option>
              </select>
            </label>
            <p v-if="oosEvidence" class="research-full research-muted">上游证据用于记录假设来源。这项回测实验只比较基础策略的执行延迟。要验证因子分位差，请在同步横截面的原研究中配置独立窗口。</p>
            <label v-for="delay in [0, 1, 2, 3]" :key="delay"><input v-model="delayChoices" type="checkbox" :value="delay">延迟 {{ delay }} 分钟</label>
            <label>候选数 <input v-model.number="budget" type="number" min="2" max="4" required></label>
            <label>随机种子 <input v-model.number="seed" type="number" min="0" max="4294967295" required></label>
            <fieldset v-for="(fold, index) in folds" :key="index">
              <legend>训练 / 测试折 {{ index + 1 }}</legend>
              <label v-for="[field, title] in foldFields" :key="field">{{ title }} <input v-model="fold[field]" type="date" required></label>
              <button v-if="index > 0" type="button" @click="folds.splice(index, 1)">移除该折</button>
            </fieldset>
            <button v-if="folds.length < 8" type="button" @click="folds.push(newFold())">添加一折</button>
            <p v-if="searchConfigError" class="research-full" role="status">{{ searchConfigError }}</p>
          </template>
          <template v-else-if="mode === 'fills'">
            <label>来源 <select v-model="book"><option value="SIMNOW">SimNow</option><option value="SUBING_PAPER">苏冰共享 Paper</option><option value="NEWOW_REFERENCE">牛哇页面参考</option></select></label>
            <label>来源范围 <input v-model="scope" required></label>
            <label>物理合约 <input v-model="contract" required></label>
            <label>交易日 <input v-model="evidenceDay" type="date" required></label>
          </template>
          <template v-else>
            <label>品种 <input v-model="product" required pattern="[a-z]{1,8}" placeholder="例如 rb"></label>
            <label>物理合约 <input v-model="contract" pattern="[A-Z]{1,8}[0-9]{3,4}" placeholder="留空采用 rank1 分段"></label>
            <label>周期 <select v-model="frequency"><option v-for="f in ['5m', '15m', '30m', '60m']" :key="f">{{ f }}</option></select></label>
            <label>起始交易日 <input v-model="since" type="date" required></label>
            <label>结束交易日 <input v-model="through" type="date" :min="since" required></label>
            <template v-if="mode === 'factor'">
              <label>实验设计 <select v-model="factorDesign"><option value="single">单因子</option><option value="combined">两因子等权组合</option><option value="threshold">固定阈值</option></select></label>
              <label>特征 <select v-model="feature" required>
                <option v-for="definition in factorDefinitions" :key="definition.id" :value="definition.id">{{ definition.label }}</option>
              </select></label>
              <label v-if="factorDesign === 'combined'">第二特征 <select v-model="secondFeature" required>
                <option value="">请选择</option><option v-for="definition in factorDefinitions.filter(item => item.id !== feature)" :key="definition.id" :value="definition.id">{{ definition.label }}</option>
              </select></label>
              <label v-if="factorDesign === 'threshold'">事前阈值 <input v-model.number="threshold" type="number" step="any" required></label>
              <small class="research-full">价格标签固定为同一物理合约段未来 5 根收盘价变化。</small>
            </template>
            <template v-else>
              <label>事件定义 <select v-model="eventDefinition" required>
                <option v-for="definition in eventDefinitions" :key="definition.id" :value="definition.id">{{ definition.label ?? eventLabels[definition.id] ?? definition.id }}</option>
              </select></label>
              <p v-if="selectedEvent" class="research-full research-muted">{{ selectedEvent.description ?? selectedEvent.formula }} {{ selectedEvent.confirmation }} <small>{{ selectedEvent.formula_version }}</small></p>
            </template>
            <p v-if="definitionsError" class="research-full" role="status">读取研究定义失败 · {{ definitionsError }}</p>
          </template>
          <div class="research-controls research-full">
            <button class="research-primary" :disabled="!canSubmit">{{ pending ? '计算中' : '运行分析' }}</button>
            <button v-if="pending" type="button" @click="cancel">取消任务</button>
            <button v-if="needsTaskSelection && nextOffset !== null" type="button" :disabled="loadingTasks" @click="$emit('more-tasks')">加载较早研究</button>
            <small v-if="!worker && mode !== 'case' && mode !== 'fills'">研究计算服务未就绪。</small>
          </div>
        </form>
        </div>
      </section>
      <p v-if="taskLoading" class="research-empty" role="status">正在读取研究任务…</p>
      <p v-if="taskError" class="research-empty" role="alert">{{ taskError }}</p>
      <section v-if="active" class="research-card">
        <header class="research-card-header"><h2>{{ result?.assistant ? 'AI 研究报告' : title + '结果' }}</h2>
          <span class="research-status" :data-status="active.status">{{ researchStatus(active.status) }}</span></header>
        <div class="research-card-body">
        <p v-if="active.status !== 'SUCCEEDED'" role="status">{{ researchStatus(active.status) }}<template v-if="active.reason"> · {{ researchReason(active.reason) }}</template></p>
        <template v-if="result">
          <div class="controls">
            <span v-if="result.source.contract || result.source.qualification || result.source.frequency">{{ result.source.contract }} {{ result.source.qualification }} {{ result.source.frequency }}</span>
            <RouterLink v-if="result.source.run_id" :to="{ name: 'backtests', params: { runId: result.source.run_id } }">原始 Run 与逐笔回放</RouterLink>
            <RouterLink v-if="result.source.kind === 'backtest' && result.source.run_id && result.source.digest" :to="{ name: 'statistics-research', query: { view: 'backtest', archive: result.source.run_id, digest: result.source.digest } }">按实月查看成交与结算</RouterLink>
            <RouterLink v-if="result.source.case_id" :to="{ name: 'trade-journal', params: { caseId: result.source.case_id } }">原始案例、计划版本与成交</RouterLink>
            <RouterLink v-if="['factor', 'panel', 'correlation', 'event', 'event_test'].includes(result.source.kind)"
              :to="{ name: 'research', query: { view: 'oos', evidence: active.id } }">以此证据配置 OOS →</RouterLink>
            <RouterLink v-if="canFreezePanel" :to="{ name: 'research', query: { view: 'panel', holdout: active.id } }">配置分位差样本外验证 →</RouterLink>
            <button :disabled="!!pending" @click="submit(true)">按同一配置重跑</button>
          </div>
          <p v-if="performance" class="research-muted">共 {{ performance.sessions }} 个评价交易日 · 年化周期 252 · 无风险利率 0</p>
          <div v-if="summary.length" class="metrics"><div v-for="[label, value] in summary" :key="label"><small>{{ label }}</small><strong>{{ value }}</strong></div></div>
          <div v-if="performance" class="controls">
            <button :aria-pressed="month === ''" @click="chooseMonth('')">全部结算</button>
            <button v-for="[key, value] in Object.entries(performance.monthly)" :key="key" :aria-pressed="month === key" @click="chooseMonth(key)">
              {{ key }} · {{ percent(value) }}
            </button>
          </div>
          <p v-if="result.trades">已平 {{ result.trades.closed }} 笔 · 盈利 {{ result.trades.wins }} 笔 · 净平仓盈亏 {{ result.trades.net_closed_pnl }} {{ result.source.currency }}</p>
          <div v-if="result.groups?.length" class="scroll">
            <h3>策略交易矩阵</h3>
            <p class="research-muted">按方向和北京时间时段归组 · 已平样本 · {{ result.source.cost_basis }}</p>
            <table><thead><tr><th>方向 / 时段</th><th>样本</th><th>胜率</th><th>净盈亏</th></tr></thead>
              <tbody><tr v-for="group in result.groups" :key="group.group">
                <td><button :aria-pressed="tradeGroup === group.group" @click="chooseGroup(group.group)">{{ group.group }}</button></td>
                <td>{{ group.closed }}</td><td>{{ percent(group.win_rate === null ? null : Number(group.win_rate)) }}</td><td>{{ group.net_closed_pnl }}</td>
              </tr></tbody>
            </table>
          </div>
          <section v-if="result.environment">
            <h3>入场前市场环境与成交时段</h3>
            <p>{{ result.environment.scope.contract }} · {{ result.environment.scope.frequency }} · {{ result.environment.scope.start }} 至 {{ result.environment.scope.end }}</p>
            <p>分类采用严格早于入场信号的已完成行情和有效归档修订。成交时段按成交时刻匹配交易所有效时段。分类口径 {{ result.environment.method }}。</p>
            <p>已平 {{ result.environment.closed }} 笔 · 已分类 {{ result.environment.used }} 笔 · 环境未知 {{ result.environment.excluded }} 笔</p>
            <div class="scroll"><table aria-label="事前市场环境分组">
              <thead><tr><th>市场环境</th><th>已平样本</th><th>费用已核</th><th>盈利</th><th>胜率</th><th>净盈亏</th><th>费用</th></tr></thead>
              <tbody><tr v-for="row in result.environment.groups" :key="row.group">
                <th><button v-if="row.sample_count" type="button" @click="chooseGroup(row.group)">{{ regimeNames[row.regime ?? 'UNKNOWN'] }}</button><span v-else>{{ regimeNames[row.regime ?? 'UNKNOWN'] }}</span></th>
                <td>{{ row.sample_count }}</td><td>{{ row.closed }}</td><td>{{ row.closed ? row.wins : '—' }}</td><td>{{ percent(row.win_rate === null ? null : Number(row.win_rate)) }}</td>
                <td>{{ researchAmount(row.net_closed_pnl, 2) }}</td><td>{{ researchAmount(row.fees, 2) }}</td>
              </tr></tbody>
            </table></div>
            <p v-if="result.environment.session_used !== undefined">成交时段已核验 {{ result.environment.session_used }} / {{ result.environment.closed }} 笔。</p>
            <div class="scroll"><table aria-label="入场成交时段分组">
              <thead><tr><th>成交时段</th><th>已平样本</th><th>费用已核</th><th>盈利</th><th>胜率</th><th>净盈亏</th><th>费用</th></tr></thead>
              <tbody><tr v-for="row in result.environment.session_groups" :key="row.group">
                <th><button v-if="row.sample_count" type="button" @click="chooseGroup(row.group)">{{ sessionNames[row.session ?? 'UNKNOWN'] }}</button><span v-else>{{ sessionNames[row.session ?? 'UNKNOWN'] }}</span></th>
                <td>{{ row.sample_count }}</td><td>{{ row.closed }}</td><td>{{ row.closed ? row.wins : '—' }}</td><td>{{ percent(row.win_rate === null ? null : Number(row.win_rate)) }}</td>
                <td>{{ researchAmount(row.net_closed_pnl, 2) }}</td><td>{{ researchAmount(row.fees, 2) }}</td>
              </tr></tbody>
            </table></div>
            <ul v-if="Object.keys(result.environment.reasons).length">
              <li v-for="(count, reason) in result.environment.reasons" :key="reason">{{ researchReason(reason) }} · {{ count }} 笔</li>
            </ul>
            <ul v-if="Object.keys(result.environment.session_reasons ?? {}).length">
              <li v-for="[reason, count] in Object.entries(result.environment.session_reasons ?? {})" :key="reason">{{ researchReason(reason) }} · {{ count }} 笔</li>
            </ul>
            <details>
              <summary>分类规则与来源身份</summary>
              <p v-if="result.environment.classification_policy">日线、周线趋势均处于建仓或持有时归为趋势。两者未同时活跃，且日线震荡已建仓或持有时归为震荡。可核验的同合约段近 {{ show(result.environment.classification_policy.volatility_period) }} 个日线真实波幅均值除以收盘价，达到 {{ percent(Number(result.environment.classification_policy.high_volatility_at_or_above)) }} 时优先归为高波动过渡。</p>
              <dl>
                <dt>策略与公式</dt><dd>{{ result.environment.scope.strategy_id }} · {{ result.environment.scope.formula_version }}</dd>
                <dt>参数配置</dt><dd>{{ result.environment.scope.profile_id || '缺项' }}</dd>
                <dt>结果资格</dt><dd>{{ result.environment.qualification ?? '缺项' }}</dd>
                <dt>费用证据版本</dt><dd>{{ result.environment.cost_revision ?? '缺项' }}</dd>
                <dt>费用口径</dt><dd>{{ result.environment.cost_basis ?? '缺项' }}</dd>
              </dl>
            </details>
          </section>
          <p v-else-if="view === 'environment' && result.source.kind === 'backtest'" role="status">该已保存结果缺少市场环境分类。请选择原始 Run 重新研究。</p>
          <section v-if="result.alignment">
            <h3>BUILD 时的日周趋势</h3>
            <p v-if="result.alignment_origin">样本外第 {{ result.alignment_origin.fold }} 折 ·
              <RouterLink :to="{ name: 'statistics-research', params: {taskId: result.alignment_origin.task_id} }">回查原分组研究</RouterLink>
              · <RouterLink :to="{name: 'backtests', query: { view: 'validation', experiment: result.alignment_origin.experiment_id }}">回查实验切分与成员</RouterLink></p>
            <p>历史描述统计按交易时段收盘和固定的归档修订重建；每笔样本保留特征可用时刻与归档发布时间的读回凭据。</p>
            <p>已平交易 {{ result.alignment.closed }} 笔，可分类 {{ result.alignment.used }} 笔，排除 {{ result.alignment.excluded }} 笔。</p>
            <p v-for="(group, key) in result.alignment.groups" :key="key">
              <button @click="chooseGroup(String(key))">{{ groupNames[key] }}</button> · {{ group.closed }} 笔 · 净盈亏 {{ group.net_closed_pnl }} 元
            </p>
            <button v-if="result.alignment.excluded" @click="chooseGroup('alignment_excluded')">查看排除样本</button>
            <p v-for="(count, code) in result.alignment.reasons" :key="code">{{ code }} · {{ count }} 笔</p>
            <p>同向组亏损 {{ result.alignment.aligned_losses.length }} 笔
              <RouterLink v-if="result.alignment.aligned_losses.length" :to="{ name: 'backtests', params: { runId: result.source.run_id }, query: { trade: result.alignment.aligned_losses[0] } }">打开首笔亏损的原始交易</RouterLink></p>
          </section>
          <template v-if="result.trade_path">
            <dl>
              <dt>案例版本</dt><dd>{{ result.source.case_version }}</dd>
              <dt>事前计划版本</dt><dd>{{ result.source.plan_version ?? '缺项' }}</dd>
              <dt>已核对归案成交</dt><dd>{{ result.coverage.reconciled_fills }} / {{ result.coverage.linked_fills }} 笔</dd>
              <dt>闭合状态</dt><dd>{{ result.trade_path.closed === true ? '已核验闭合' : result.trade_path.closed === false ? '未闭合' : '证据缺项' }}</dd>
              <dt>执行日期</dt><dd>{{ show(result.trade_path.open_trading_day) }} 至 {{ show(result.trade_path.close_trading_day) }}</dd>
              <dt>方向符合事前计划</dt><dd>{{ result.trade_path.plan_direction_matches === true ? '是' : result.trade_path.plan_direction_matches === false ? '否' : '证据缺项' }}</dd>
              <dt>复盘记录</dt><dd>{{ result.review?.recorded === true ? '已记录' : result.review?.recorded === false ? '未复盘' : '证据缺项' }}</dd>
              <template v-if="result.review?.tags?.length"><dt>案例标签</dt><dd>{{ result.review.tags.join('、') }}</dd></template>
            </dl>
            <details><summary>持仓窗口的价格路径与缺项</summary>
              <dl><template v-for="[key, value] in Object.entries(result.trade_path.price_excursion ?? {})" :key="key"><dt>{{ ({ mfe: '最大有利变动', mae: '最大不利变动', used_bars: '有效 Bar', frequency: '行情周期' } as Record<string, string>)[key] ?? key }}</dt><dd>{{ key === 'mfe' || key === 'mae' ? researchAmount(value) + ' 点·手' : show(value) }}</dd></template></dl>
              <p v-for="[key, value] in Object.entries(result.trade_path.unavailable ?? {})" :key="key">{{ researchReason(value) }}</p>
            </details>
          </template>
          <dl v-if="result.source.kind === 'fills'">
            <dt>指定来源</dt><dd>{{ bookNames[result.source.book] ?? result.source.book }} · {{ result.source.fact_kind === 'PAGE_REFERENCE' ? '页面参考' : '模拟成交' }}</dd>
            <dt>范围</dt><dd>{{ result.source.scope }} · {{ result.source.contract }} · {{ result.source.day }}</dd>
            <dt>已读取记录</dt><dd>{{ show(result.coverage.page_rows) }} 条 · {{ result.coverage.complete === true ? '所选范围完整' : '覆盖待核验' }}</dd>
            <dt>账户结算与收益</dt><dd>{{ result.source.fact_kind === 'PAGE_REFERENCE' ? '页面参考来源无账户结算口径。' : researchReason(result.policy.account_return) }}</dd>
          </dl>
          <p v-if="result.factor">样本 {{ result.factor.n }} · 时序 Spearman {{ format(result.factor.spearman) }} · 平均观察收益 {{ percent(result.factor.mean_label) }}</p>
          <p v-if="result.factor?.distribution">因子值分布 · P10 {{ format(result.factor.distribution.p10) }} · 中位数 {{ format(result.factor.distribution.median) }} · P90 {{ format(result.factor.distribution.p90) }}</p>
          <ResearchQuantileChart v-if="factorChart" :quantiles="factorChart" />
          <div v-if="result.factor_groups" class="controls">
            <template v-for="[group, stats] in Object.entries(result.factor_groups)" :key="group">
              <button v-if="groupingAvailable" type="button" @click="chooseGroup(group)">{{ /^\d+$/.test(group) ? 'Q' + group : group }} · {{ stats.n }} 条 · {{ percent(stats.mean_label) }}</button>
              <span v-else>{{ /^\d+$/.test(group) ? 'Q' + group : group }} · {{ stats.n }} 条 · {{ percent(stats.mean_label) }}</span>
            </template>
            <p v-if="!groupingAvailable" role="status">该已保存结果没有分组样本标记，只能查看原始样本。</p>
          </div>
          <div v-if="result.correlation" class="scroll">
            <h3>共同样本 Spearman 相关矩阵</h3>
            <p>有效共同样本 {{ show(result.coverage.common_samples) }} 条 · 每格显示相关系数与样本数。</p>
            <table>
              <thead><tr><th>因子</th><th v-for="factor in result.correlation.factors" :key="factor.task_id">{{ factorLabel(factor.feature) }}</th></tr></thead>
              <tbody><tr v-for="(factor, index) in result.correlation.factors" :key="factor.task_id">
                <th><RouterLink :to="{ name: 'statistics-research', params: { taskId: factor.task_id } }">{{ factorLabel(factor.feature) }}</RouterLink></th>
                <td v-for="(cell, column) in result.correlation.matrix[index]" :key="column">{{ cell.rho?.toFixed(4) ?? '—' }} · {{ cell.n }} 条</td>
              </tr></tbody>
            </table>
          </div>
          <template v-if="result.event">
            <p>确认组 {{ result.event.confirmed?.n }} · 对照组 {{ result.event.control?.n }} · 平均观察收益 {{ percent(result.event.confirmed?.mean_label ?? null) }} / {{ percent(result.event.control?.mean_label ?? null) }}</p>
            <div v-if="eventPathRows.length" class="scroll">
              <table><thead><tr><th>观察时点</th><th>确认组</th><th>对照组</th></tr></thead>
                <tbody><tr v-for="row in eventPathRows" :key="row.bars">
                  <td>窗口第 {{ row.bars }} 根</td><td>{{ percent(row.confirmed.mean_label) }} · {{ row.confirmed.n }} 条</td>
                  <td>{{ percent(row.control?.mean_label ?? null) }} · {{ row.control?.n ?? 0 }} 条</td>
                </tr></tbody>
              </table>
              <div v-if="groupingAvailable" class="controls"><button type="button" @click="chooseGroup('confirmed')">确认组证据</button><button type="button" @click="chooseGroup('control')">对照组证据</button></div>
              <p v-else role="status">该已保存结果没有分组样本标记，只能查看原始样本。</p>
            </div>
          </template>
          <p v-if="result.coverage.reason" role="status">证据缺项 · {{ researchReason(result.coverage.reason) }}</p>
          <ul v-if="Object.keys(result.unavailable ?? {}).length"><li v-for="[key, value] in Object.entries(result.unavailable ?? {})" :key="key">{{ researchReason(value) }}</li></ul>
          <section v-if="result.advanced">
            <h3>{{ result.source.kind === 'panel' ? '同步 Rank IC' : '去重后的事件差值' }}</h3>
            <div v-if="result.source.kind === 'panel'" class="research-kpis">
              <div><small>平均 Pearson IC</small><strong>{{ result.advanced.pearson?.estimate?.mean?.toFixed(4) ?? '—' }}</strong></div>
              <div><small>平均 Rank IC</small><strong>{{ result.advanced.estimate.mean?.toFixed(4) ?? '—' }}</strong></div>
              <div><small>有效截面</small><strong>{{ result.advanced.eligible_cross_sections ?? '—' }}</strong></div>
            </div>
            <p>有效交易日 {{ result.advanced.estimate.n }} · 均值 {{ format(result.advanced.estimate.mean) }} · HAC 95% 区间 {{ result.advanced.estimate.interval?.map(format).join(' 至 ') ?? '缺项' }}</p>
            <p v-if="result.advanced.estimate.reason">推断缺项 · {{ researchReason(result.advanced.estimate.reason) }}</p>
            <template v-if="result.source.kind === 'panel'">
              <p v-if="observedMemberCounts">每个有效截面均含 {{ observedMemberCounts.members }} 个成员，共 {{ observedMemberCounts.observations }} 条有效成员观测。</p>
              <p v-if="result.advanced.coverage?.complete_cross_sections !== undefined">完整截面 {{ result.advanced.coverage.complete_cross_sections }} / {{ result.advanced.coverage.observed_cross_sections }}，其中 {{ result.advanced.eligible_cross_sections }} 个满足统计条件。</p>
              <details v-if="reportMembers.length"><summary>查看 {{ reportMembers.length }} 个冻结成员</summary>
                <ul><li v-for="member in reportMembers" :key="member.task_id">
                  <RouterLink :to="{ name: 'statistics-research', params: { taskId: member.task_id } }">{{ member.product }}<span v-if="member.contract"> · {{ member.contract }}</span></RouterLink>
                  <template v-if="(result.advanced?.missing_member_counts as Record<string, number> | undefined)?.[member.task_id]"> · 缺席 {{ (result.advanced?.missing_member_counts as Record<string, number>)[member.task_id] }} 个截面</template>
                </li></ul>
              </details>
              <ul v-if="Object.keys(result.advanced.excluded ?? {}).length"><li v-for="[reason, count] in Object.entries(result.advanced.excluded ?? {})" :key="reason">{{ researchReason(reason) }} · {{ count }}</li></ul>
            </template>
            <template v-else-if="result.source.kind === 'event_test'">
              <p>{{ matchingDescription }}</p>
              <p>保留事件 {{ result.advanced.accepted_events }} · 重叠剔除 {{ result.advanced.purged_overlapping_events }} · 无配对交易日 {{ result.advanced.excluded_unpaired_days }}</p>
              <p v-if="result.source.member_id"><RouterLink :to="{ name: 'statistics-research', params: { taskId: result.source.member_id } }">查看原事件研究</RouterLink></p>
              <div v-if="groupingAvailable" class="controls"><button type="button" @click="chooseGroup('confirmed')">已配对确认组</button><button type="button" @click="chooseGroup('control')">已配对对照组</button></div>
            </template>
            <button v-if="result.advanced.pairs?.length" type="button" @click="showEvidence('pairs')">查看 {{ result.advanced.pairs.length }} 对事件证据</button>
            <ResearchQuantileChart v-if="result.advanced.quantiles" :quantiles="result.advanced.quantiles" />
            <div v-if="result.advanced.quantiles" class="scroll">
              <table aria-label="同步截面分位收益">
                <thead><tr><th>分位</th><th>成员观测</th><th>有效交易日</th><th>平均标签收益</th></tr></thead>
                <tbody><tr v-for="[bucket, value] in Object.entries(result.advanced.quantiles)" :key="bucket">
                  <td><button v-if="groupingAvailable" type="button" @click="chooseGroup(bucket)">Q{{ bucket }} 样本</button><span v-else>Q{{ bucket }}</span></td><td>{{ value.member_observations }}</td>
                  <td>{{ value.trading_days }}</td><td>{{ percent(value.mean_label) }}</td>
                </tr></tbody>
              </table>
              <p v-if="!groupingAvailable" role="status">该已保存结果没有分组样本标记，只能查看原始样本。</p>
            </div>
            <div v-if="result.advanced.holdout_spread" class="scroll">
              <h3>独立窗口的 Q5 减 Q1 标签差</h3>
              <p v-if="resultHoldout"><RouterLink :to="{ name: 'statistics-research', params: { taskId: resultHoldout.task_id } }">查看冻结假设的原研究</RouterLink></p>
              <p>有效交易日 {{ result.advanced.holdout_spread.estimate.n }} · 平均标签差 {{ percent(result.advanced.holdout_spread.estimate.mean) }} · HAC 95% 区间 {{ result.advanced.holdout_spread.estimate.interval?.map(percent).join(' 至 ') ?? '缺项' }}</p>
              <p v-if="result.advanced.holdout_spread.coverage">可比较截面 {{ result.advanced.holdout_spread.coverage.paired_cross_sections }} · 缺少最高或最低分位 {{ result.advanced.holdout_spread.coverage.unpaired_cross_sections }}</p>
              <p v-if="result.advanced.holdout_spread.estimate.reason">推断缺项 · {{ researchReason(result.advanced.holdout_spread.estimate.reason) }}</p>
              <table aria-label="样本外分位差跨月稳定性"><thead><tr><th>月份</th><th>有效交易日</th><th>平均标签差</th><th>HAC 区间</th></tr></thead>
                <tbody><tr v-for="[window, estimate] in Object.entries(result.advanced.holdout_spread.months)" :key="window">
                  <td><button type="button" @click="chooseMonth(window)">{{ window }}</button></td><td>{{ estimate.n }}</td><td>{{ percent(estimate.mean) }}</td><td>{{ estimate.interval?.map(percent).join(' 至 ') ?? '缺项' }}</td>
                </tr></tbody>
              </table>
            </div>
            <div v-if="monthlyStability.length" class="scroll">
              <h3>跨月稳定性</h3>
              <table>
                <thead><tr><th>月份</th><th>有效交易日</th><th v-if="result.advanced.matrix">有效截面</th><th>均值</th><th v-if="result.advanced.pearson">Pearson IC 均值</th><th>HAC 区间</th><th>BH 调整 p 值</th></tr></thead>
                <tbody><tr v-for="row in monthlyStability" :key="row.month">
                  <td><button type="button" @click="chooseMonth(row.month)">{{ row.month }}</button></td><td>{{ row.spearman.n }}<template v-if="row.expectedDays !== undefined"> / {{ row.expectedDays }}</template></td>
                  <td v-if="result.advanced?.matrix">{{ row.eligible ?? '—' }}</td><td>{{ show(row.spearman.mean) }}</td>
                  <td v-if="result.advanced?.pearson">{{ show(row.pearson?.mean) }}</td><td>{{ show(row.spearman.interval) }}</td><td>{{ show(row.spearman.p_bh) }}</td>
                </tr></tbody>
              </table>
            </div>
          </section>
          <section v-if="result.assistant" aria-label="AI 研究报告">
            <p>模型解释与假设草稿未经逐句核验。下表为可复算事实。</p>
            <dl>
              <dt>研究问题</dt><dd>{{ result.question }}</dd>
              <dt>解释</dt><dd>{{ result.assistant.summary }}</dd>
              <dt>假设草稿</dt><dd>{{ result.assistant.hypothesis }}</dd>
              <dt>局限</dt><dd>{{ result.assistant.limitations }}</dd>
              <dt>后续研究</dt><dd>{{ ({ review_coverage: '核对覆盖', test_robustness: '验证稳健性', review_backtest: '复查样本外回测' } as Record<string, string>)[result.assistant.next_analysis] }}</dd>
              <dt>报告引用</dt><dd>{{ result.assistant.evidence_refs.join('、') }}</dd>
            </dl>
            <div class="controls">
              <RouterLink v-for="origin in assistantReferences" :key="origin.task_id"
                :to="{ name: 'statistics-research', params: { taskId: origin.task_id } }">回查 {{ origin.refs.filter(ref => result?.assistant?.evidence_refs.includes(ref)).join(' / ') }}</RouterLink>
              <button v-for="origin in followupChoices" :key="'followup-' + origin.task_id" type="button" :disabled="!!followupLoading"
                @click="startFollowup(origin)">{{ followupLoading === origin.task_id ? '正在核验引用…' : followupTitle[origin.kind] + ' · ' + origin.refs[0] }}</button>
            </div>
            <p v-if="!followupChoices.length">引用证据暂不支持已注册的后续分析。</p>
            <p v-if="followupError" role="alert">{{ followupError }}</p>
            <div v-if="citedSamples.length" class="scroll"><table>
              <thead><tr><th>引用</th><th>研究工具</th><th>核验结果</th></tr></thead>
              <tbody><tr v-for="row in citedSamples" :key="String(row.ref)">
                <td>{{ row.ref }}</td><td>{{ row.tool === 'read_statistics' ? '读取已发布统计' : '查找反例' }}</td>
                <td><dl><template v-for="[key, value] in Object.entries(row.facts ?? {})" :key="key">
                  <dt>{{ factLabels[key] ?? key }}</dt><dd>{{ showFact(key, value) }}</dd>
                </template></dl></td>
              </tr></tbody>
            </table></div>
            <details v-if="result.model"><summary>本地模型身份</summary><p>{{ result.model.model_sha256 }}</p></details>
          </section>
          <p v-if="result.assistant_origin">
            <RouterLink :to="{ name: 'statistics-research', params: { taskId: result.assistant_origin.task_id } }">回查起始 AI 假设草稿</RouterLink>
            · <RouterLink :to="{ name: 'statistics-research', params: { taskId: result.assistant_origin.evidence_task_id } }">回查引用证据</RouterLink>
          </p>
          <section v-if="result.experiment_plan || result.alignment">
            <h3>{{ experimentId ? 'OOS / Walk-forward 实验' : '待运行的 OOS / Walk-forward 方案' }}</h3>
            <p v-if="result.experiment_plan">候选延迟 {{ result.experiment_plan.delays.join('、') }} 分钟 · 评价 {{ planFolds.length }} 折 · 计划 Run 上限 {{ result.policy.total_native_run_limit }}</p>
            <template v-if="result.alignment">
              <p>训练窗口 {{ result.source.start }} 至 {{ result.source.end }}，沿用原策略、物理合约和费用。预算 2 个 Run（训练、测试各 1 个）。测试按 BUILD 当时日周均持多与其余可分类交易比较净盈亏。</p>
              <p v-if="!result.source.run_binding || result.alignment.method !== 'newow_build_completed_dw_long_v3'">
                旧报告缺少本轮实验所需的来源或时点依据。</p>
              <p v-else-if="!result.alignment.groups.alignment_long?.closed || !result.alignment.groups.alignment_other?.closed">
                可核验的对照组不足，保留方案说明。</p>
              <form v-else-if="!experimentId" @submit.prevent="confirmAlignment">
                <label>样本外起点 <input v-model="holdoutStart" type="date" required></label>
                <label>样本外终点 <input v-model="holdoutEnd" type="date" :min="holdoutStart" required></label>
                <button :disabled="submittingExperiment || holdoutStart <= result.source.end">确认对照条件、切分与预算，启动实验</button>
              </form>
            </template>
            <RouterLink v-if="experimentId" :to="{ name: 'backtests', query: { view: 'validation', experiment: experimentId } }">查看回测中心实验</RouterLink>
            <button v-if="result.experiment_plan" class="research-plan-action" :disabled="submittingExperiment" @click="showEvidence('handoff')">{{ experimentId ? '查看回测交接方案' : '预览回测交接单' }}</button>
            <button v-if="experimentId" @click="experimentRefresh++">刷新实验进度</button>
            <p v-if="experimentError" role="alert">回测实验已关联 · 进度读取失败 · {{ experimentError }}</p>
            <ul v-if="experiment"><li v-for="fold in experiment.folds" :key="fold.fold">第 {{ fold.fold }} 折 · {{ researchStatus(fold.status) }}<template v-if="fold.diagnostic"> · {{ researchReason(fold.diagnostic) }}</template></li>
              <li v-for="m in experiment.members" :key="m.member_id">第 {{ m.fold ?? '—' }} 折{{ m.phase === 'test' ? '测试' : m.phase === 'train' ? '训练' : m.phase }} · {{ researchStatus(m.status) }}<template v-if="m.diagnostic"> · {{ researchReason(m.diagnostic) }}</template>
                <RouterLink v-if="m.run_id" :to="{ name: 'backtests', params: {runId: m.run_id} }">原始 Run {{ m.run_id }}</RouterLink>
                <button v-if="result.alignment && m.phase === 'test' && m.run_id && experiment.folds?.some(f => f.test_member_id === m.member_id && f.status === 'SUCCEEDED')"
                  :disabled="!!pending" @click="analyzeAlignmentMember(m.run_id)">按原方法核对样本外两组</button>
              </li></ul>
          </section>
          <div class="controls">
            <button v-if="columns.length" type="button" @click="chooseGroup('')">{{ result.source.kind === 'backtest' ? '查看日结算证据' : '查看样本证据' }}</button>
            <button type="button" @click="showEvidence('coverage')">样本覆盖与计算口径</button>
            <button v-if="result.native" type="button" @click="showEvidence('native')">Plus 原生摘要</button>
          </div>
        </template>
        </div>
      </section>
      <ResearchEvidenceSummary v-if="view === 'cases' || view === 'accounts'" :key="view" :kind="view === 'cases' ? 'cases' : 'sources'"
        :recent="recent" :has-more="nextOffset !== null" :loading-tasks="loadingTasks" @more-tasks="$emit('more-tasks')" />
      <section v-if="mode === 'backtest' && comparableTasks.length >= 2" class="research-card">
        <header class="research-card-header"><h2>已发布 Run 对照</h2></header>
        <div class="research-card-body">
        <form class="controls" @submit.prevent="compare">
          <label>研究 A <select v-model="compareLeft" required><option value="">请选择</option>
            <option v-for="item in comparableTasks" :key="item.id" :value="item.id">{{ item.request.source.run_id?.slice(0, 8) }} · {{ item.started_at?.slice(0, 16).replace('T', ' ') }}</option></select></label>
          <label>研究 B <select v-model="compareRight" required><option value="">请选择</option>
            <option v-for="item in comparableTasks" :key="item.id" :value="item.id">{{ item.request.source.run_id?.slice(0, 8) }} · {{ item.started_at?.slice(0, 16).replace('T', ' ') }}</option></select></label>
          <button :disabled="compareLeft === compareRight">并列查看</button>
        </form>
        <p v-if="comparisonError" role="alert">{{ comparisonError }}</p>
        <div v-if="comparison" class="scroll">
          <p>{{ comparison.comparable ? '口径匹配' : '仅可并列查看 · 差异或缺项 ' + comparison.different_or_missing.join('、') }}</p>
          <table><thead><tr><th>研究</th><th>合约 / 周期</th><th>策略公式</th><th>资格</th><th>已平样本</th><th>净收益</th></tr></thead>
            <tbody><tr v-for="item in comparison.members" :key="item.id">
              <td><RouterLink :to="{ name: 'statistics-research', params: { taskId: item.id } }">查看证据</RouterLink></td>
              <td>{{ item.source.contract }} · {{ item.source.frequency }}</td><td>{{ item.source.formula_version }}</td>
              <td>{{ item.source.qualification }}</td><td>{{ item.trades?.closed }}</td><td>{{ percent(item.performance?.cumulative ?? null) }}</td>
            </tr></tbody>
          </table>
        </div>
        </div>
      </section>
      <ResearchDialog v-model="evidenceOpen" :title="evidenceTitle" :drawer="evidenceView !== 'handoff'">
        <template v-if="result && active">
          <template v-if="evidenceView === 'samples'">
            <h3>{{ sampleHeading }}</h3>
            <div class="controls">
              <button v-if="month || tradeGroup || reasonFilter" type="button" @click="chooseGroup('')">清除样本筛选</button>
              <label v-if="reasonOptions.length">排除原因 <select :value="reasonFilter" @change="chooseReason">
                <option value="">全部</option><option v-for="reason in reasonOptions" :key="reason" :value="reason">{{ researchReason(reason) }}</option>
              </select></label>
              <button type="button" @click="showEvidence('coverage')">查看覆盖明细</button>
            </div>
            <p v-if="sampleLoading" role="status">正在读取样本…</p>
            <p v-else-if="sampleError" role="alert">读取样本失败 · {{ sampleError }}</p>
            <p v-else>共 {{ sampleTotal }} 条<span v-if="month"> · {{ month }}</span><span v-if="tradeGroup"> · {{ groupNames[tradeGroup] ?? regimeNames[tradeGroup.replace('environment_', '')] ?? sessionNames[tradeGroup.replace('environment_session_', '')] ?? tradeGroup }}</span></p>
            <div v-if="!sampleLoading && !sampleError && sampleRows.length" class="scroll">
              <table>
                <thead><tr><th>原始记录</th><th v-for="[key, label] in columns" :key="key">{{ label }}</th></tr></thead>
                <tbody><tr v-for="(row, index) in sampleRows" :key="index"><td><button type="button" @click="showRow(row)">详情</button></td><td v-for="[key] in columns" :key="key">
                  <RouterLink v-if="key === 'trade_id' && typeof row.trade_id === 'string' && result.source.run_id"
                    :to="{ name: 'backtests', params: { runId: result.source.run_id }, query: { trade: row.trade_id } }">{{ row.trade_id }}</RouterLink>
                  <RouterLink v-else-if="key === 'native_id' && typeof row.native_id === 'string' && result.source.book === 'SIMNOW' && result.source.scope && result.source.day"
                    :to="{ name: 'trade-journal', query: { day: result.source.day, tab: 'cases', caseMode: 'fills',
                      fillSource: 'SIMNOW', fillScope: result.source.scope, fillId: row.native_id } }">{{ row.native_id }}</RouterLink>
                  <template v-else>{{ sampleValue(row, key) }}</template>
                </td></tr></tbody>
              </table>
            </div>
            <div v-if="sampleTotal > 20" class="controls">
              <button type="button" :disabled="sampleLoading || !sampleOffset" @click="loadSamples(active, sampleOffset - 20)">上一页证据</button>
              <button type="button" :disabled="sampleLoading || sampleOffset + 20 >= sampleTotal" @click="loadSamples(active, sampleOffset + 20)">下一页证据</button>
            </div>
          </template>
          <template v-else-if="evidenceView === 'coverage'">
            <p>任务 {{ active.id }}</p>
            <p v-if="retrospectiveOwnership">主力归属按本次研究固定的归档映射事后重建。该口径用于描述统计，实际决策时点的合约归属需另有凭证。</p>
            <dl>
              <dt>输入摘要</dt><dd>{{ active.input_digest ?? '—' }}</dd><dt>结果摘要</dt><dd>{{ active.result_digest ?? '—' }}</dd>
              <template v-if="result.environment"><dt>环境分类版本</dt><dd>{{ result.environment.method }}</dd><dt>知识时点合同</dt><dd>{{ result.environment.knowledge_clock }}</dd><dt>交易时段合同</dt><dd>{{ result.environment.session_policy }}</dd><dt>原分类规则</dt><dd>{{ show(result.environment.classification_policy) }}</dd><dt>特征证据缺项</dt><dd>{{ show(result.environment.evidence_gaps) }}</dd></template>
              <template v-for="[key, value] in Object.entries({ ...result.policy, ...result.coverage, ...result.source, ...result.event_coverage, ...result.advanced?.coverage })" :key="key"><dt>{{ factLabels[key] ?? key }}</dt><dd>{{ show(value) }}</dd></template>
            </dl>
            <RouterLink v-if="active.rerun_of || active.request.rerun_of" :to="{ name: 'statistics-research', params: { taskId: active.rerun_of ?? active.request.rerun_of! } }">查看原始任务 →</RouterLink>
          </template>
          <template v-else-if="evidenceView === 'native'">
            <p>{{ result.native_scope }}</p>
            <dl><template v-for="[key, value] in Object.entries(result.native ?? {})" :key="key"><dt>{{ key }}</dt><dd>{{ value }}</dd></template></dl>
          </template>
          <template v-else-if="evidenceView === 'row'">
            <button type="button" @click="showEvidence('samples')">返回样本列表</button>
            <dl><template v-for="key in Object.keys(pickedRow ?? {})" :key="key"><dt>{{ columns.find(column => column[0] === key)?.[1] ?? key }}</dt><dd>{{ sampleValue(pickedRow ?? {}, key) }}</dd></template></dl>
            <details><summary>查看原始字段和值</summary><pre class="research-raw-record">{{ JSON.stringify(pickedRow, null, 2) }}</pre></details>
          </template>
          <template v-else-if="evidenceView === 'pairs'">
            <p>已配对 {{ result.advanced?.pairs?.length }} 组</p>
            <p>{{ matchingDescription }}</p>
            <div class="scroll"><table>
              <thead><tr><th>交易日</th><th>配对</th><th>确认</th><th>对照</th><th>价格标签差</th></tr></thead>
              <tbody><tr v-for="pair in result.advanced?.pairs" :key="String(pair.pair_id)">
                <td>{{ pair.trading_day }}</td><td>{{ pair.pair_id }}</td>
                <td>{{ sampleValue(pair, 'confirmed_event_at') }} · {{ pair.confirmed_event_id }}<small v-if="pair.confirmed_available_at" class="research-subline">确认检查 {{ sampleValue(pair, 'confirmed_available_at') }}</small><small v-if="pair.confirmed_label_available_at" class="research-subline">标签可用 {{ sampleValue(pair, 'confirmed_label_available_at') }}</small></td>
                <td>{{ sampleValue(pair, 'control_event_at') }} · {{ pair.control_event_id }}<small v-if="pair.control_label_available_at" class="research-subline">标签可用 {{ sampleValue(pair, 'control_label_available_at') }}</small></td>
                <td>{{ sampleValue(pair, 'difference') }}</td>
              </tr></tbody>
            </table></div>
          </template>
          <template v-else>
            <ResearchExperimentPlan :task-id="active.id" :run-id="result.source.run_id" :folds="planFolds" :delays="result.experiment_plan?.delays ?? []"
              :budget="result.policy.budget" :seed="result.policy.seed" :run-limit="result.policy.total_native_run_limit" :origin="resultEvidence" :execution="result.execution" />
            <p v-if="experimentId" role="status">实验已提交 · <RouterLink :to="{ name: 'backtests', query: { view: 'validation', experiment: experimentId } }">打开回测中心实验</RouterLink></p>
            <button v-else class="research-primary" type="button" :disabled="submittingExperiment || !planFolds.length" @click="submitExperiment">{{ submittingExperiment ? '正在提交回测实验…' : '确认窗口与执行口径，提交到回测中心' }}</button>
            <p v-if="handoffError" role="alert">{{ handoffError }}</p>
          </template>
        </template>
      </ResearchDialog>
  </div>
</template>
