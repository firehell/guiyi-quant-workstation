<script lang="ts">
import type { LocationQueryRaw as JournalPeriodQuery } from 'vue-router'

const journalScrollPositions = new Map<string, number>()
const periodQueries = new Map<string, JournalPeriodQuery>()
</script>

<script setup lang="ts">
import { traceLabel } from '@/utils/simulationAttribution'
import { fillActions, isCalendarSource, isJournalDay, journalAccounts } from '@/utils/journalRoutes'
import { computed, nextTick, onMounted, onScopeDispose, reactive, ref, shallowRef, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter, type LocationQueryRaw } from 'vue-router'
import {
  readCalendar, readCase, readEvidence, readJournal, readLibrary, readPlanRevisions, writeJournal,
  type ArchiveTarget, type AssessmentKey, type Detail, type Direction, type EvidenceList, type FilterSource,
  type Period, type Plan, type PlanFields, type Rating, type Source, type SummaryFields,
  type TimelineRow, type Workspace, type CalendarSource, type JournalCalendar, type JournalLibrary as JournalLibraryData,
} from '@/api/tradeJournal'
import LinkedObservationNotes from './LinkedObservationNotes.vue'
import JournalObservations from './JournalObservations.vue'
import JournalCaseReplay from './JournalCaseReplay.vue'
import JournalLibrary from './JournalLibrary.vue'
import JournalFillInbox from './JournalFillInbox.vue'
import JournalPending from './JournalPending.vue'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const sources: Record<FilterSource, string> = {
  MANUAL: '人工记录', ...journalAccounts,
  TQKQ_HISTORY: '快期 TQKQ 历史', NEWOW_REFERENCE: '牛哇参考交易', RQALPHA_BACKTEST: 'RQAlpha Plus 回测',
}
const evidenceSources = (Object.keys(sources) as FilterSource[]).filter((key): key is Source => key !== 'MANUAL' && key !== 'NEWOW_REFERENCE')
const sourceStatuses: Record<string, string> = {
  AVAILABLE: '证据可读', NOT_CONFIGURED: '来源未配置', VERIFIED_EMPTY: '已核验无记录',
  NO_EVIDENCE: '该交易日缺少可核验证据', UNAVAILABLE: '来源读取失败',
  SCOPE_REQUIRED: '请选择来源身份后查询', CONTRACT_REQUIRED: '需要物理合约',
}
const actions: Record<string, string> = {
  ...fillActions, NOTE: '备注', CLOSED: '已结束', ROLLOVER_INTERRUPTED: '换月中断', DATA_CONFLICT: '数据冲突',
}
const dimensions: [AssessmentKey, string][] = [
  ['market', '行情判断'], ['entry', '入场质量'], ['management', '持仓管理'], ['exit', '止盈止损'], ['execution', '执行与心理'],
]
const ratings: Record<Rating, string> = {
  UNASSESSED: '未评估', MET: '符合计划', PARTLY_MET: '部分符合', MISSED: '偏离计划', NOT_APPLICABLE: '不适用',
}
const planFields = [
  ['market', '行情判断'], ['entry', '入场条件'], ['stop', '失效与止损'],
  ['target', '目标'], ['sizing', '仓位与加减仓'], ['scenarios', '情景预案'],
] as const
const summaryFields = computed(() => period.value === 'month' ? ([
  ['environment', '月度绩效与覆盖'], ['observations', '交易习惯'], ['missed', '错过的机会'],
  ['execution', '风险与执行'], ['next_action', '阶段总结与下月行动'],
] as const) : [
  ['environment', '市场环境'], ['observations', '观察与做得好的事'], ['missed', '错过的机会'],
  ['execution', '执行偏差与反复问题'], ['next_action', '下一步行动'],
] as const)
const frequencies = ['1m', '5m', '15m', '30m', '60m', '1d', '1w']
const route = useRoute()
const router = useRouter()
const journalRoot = ref<HTMLElement>()
const today = new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 10)
const caseId = computed(() => typeof route.params.caseId === 'string' ? route.params.caseId : undefined)
const tabs = [['pending', '待复盘'], ['cases', '交易案例'], ['reviews', '复盘总结']] as const
type Tab = typeof tabs[number][0] | 'overview' | 'plans' | 'observations' | 'library'
const tab = computed<Tab>(() => {
  if (caseId.value) return 'cases'
  if (route.query.observation) return 'observations'
  const value = route.query.tab
  if (value === 'overview' || value === 'plans' || value === 'observations' || value === 'library') return value
  // Original dated calendar and SimNow account links do not have a tab parameter.
  if (value === undefined && (route.query.day || route.query.source || route.query.scope)) return 'overview'
  return tabs.find(([key]) => value === key)?.[0] ?? 'pending'
})
const mainTab = computed(() => ['overview', 'library', 'reviews'].includes(tab.value) ? 'reviews'
  : tab.value === 'pending' ? 'pending' : 'cases')
function selectTab(value: Tab) {
  if (value === 'pending') {
    void router.push({ name: 'trade-journal' })
    return
  }
  const { observation, caseMode, fillSource, fillScope, fillId, product, pendingSource, ...query } = periodQuery(selectedDay.value)
  void router.push({ name: 'trade-journal', query: { ...query, tab: value, caseOffset: undefined } })
}
const detailTabs = [
  ['plan', '事前计划'], ['replay', '行情回放'], ['timeline', '执行时间线'],
  ['fills', '成交记录'], ['research', '研究对照'], ['review', '五维复盘'],
] as const
type DetailTab = typeof detailTabs[number][0]
const detailTab = computed<DetailTab>(() => detailTabs.find(([key]) => route.query.caseView === key)?.[0] ?? 'replay')
function selectDetailTab(value: DetailTab) {
  return router.push({ name: 'trade-journal', params: { caseId: caseId.value },
    query: { ...route.query, caseView: value === 'replay' ? undefined : value } })
}
const replayMode = ref<'entry' | 'latest'>('latest')
const scopedReplay = computed(() => detailTab.value === 'replay' && replayMode.value === 'entry')
const reviewLabels = { day: '日', week: '周', month: '月' }
const selectedDay = computed({
  get() {
    const day = route.query.day
    if (day === '') return ''
    return isJournalDay(day) ? day : today
  },
  set(day: string) { void router.push({ name: 'trade-journal', query: { ...periodQuery(day), caseOffset: undefined, fillId: undefined } }) },
})
const period = computed<Period>({
  get: () => route.query.period === 'month' ? 'month' : route.query.period === 'week' ? 'week' : 'day',
  set(value) {
    if (value === period.value) return
    const query = periodQueries.get(`${tab.value}/${value}`)
      ?? { ...periodQuery(selectedDay.value, value), caseOffset: undefined }
    void router.push({ name: 'trade-journal', query })
  },
})
function periodQuery(day: string, value: Period = period.value): LocationQueryRaw {
  const { compose: _compose, frequency: _frequency, fromCase: _fromCase, fromObservation: _fromObservation,
    caseView: _caseView, ...query } = route.query
  return { ...query, day, period: value === 'day' ? undefined : value }
}
const anchor = computed(() => {
  if (!selectedDay.value || period.value === 'day') return selectedDay.value
  if (period.value === 'month') return selectedDay.value.slice(0, 7) + '-01'
  const day = new Date(selectedDay.value + 'T00:00:00Z')
  day.setUTCDate(day.getUTCDate() - (day.getUTCDay() + 6) % 7)
  return day.toISOString().slice(0, 10)
})
const version = ref('')
const caseListMode = computed(() => route.query.caseMode === 'fills' ? 'fills' : 'cases')
const fillBrowser = computed(() => tab.value === 'cases' && !caseId.value && caseListMode.value === 'fills')
const focusedFill = computed(() => fillBrowser.value && route.query.fillId !== undefined)
const backToList = computed(() => {
  const query = periodQuery(selectedDay.value)
  if (query.tab === 'pending' && !route.query.day) query.day = undefined
  return { name: 'trade-journal', query }
})
const product = ref('')
const tag = ref('')
const filterDirection = ref<Direction | ''>('')
const tagPreferences = shallowRef<JournalLibraryData['tags']>([])
watch([tab, fillBrowser], async ([value, browser], _, cleanup) => {
  if (value !== 'cases' || browser) return
  const abort = new AbortController()
  cleanup(() => abort.abort())
  try {
    const result = await readLibrary(abort.signal)
    if (!abort.signal.aborted) tagPreferences.value = result.tags
  } catch {
    // Saved tags can still be shown by their original names.
  }
}, { immediate: true })
function tagLabel(key: string) {
  return tagPreferences.value.find(item => item.tag === key)?.label ?? key
}
const filterStrategy = ref('')
const filterPnl = ref('')
const revisions = shallowRef<Plan[]>([])
const revisionOwner = ref('')
const revisionError = ref('')
const filterSource = ref<FilterSource | ''>('')
const calendarSource = computed(() => route.query.source === undefined ? 'SUBING_PAPER'
  : isCalendarSource(route.query.source) ? route.query.source : undefined)
const calendarScope = computed(() => typeof route.query.scope === 'string' ? route.query.scope : '')
const calendar = shallowRef<JournalCalendar>()
const calendarError = ref('')
const calendarLoading = ref(false)
const calendarRetry = ref(0)
const month = computed(() => (selectedDay.value || today).slice(0, 7) + '-01')
const calendarDates = computed(() => {
  const first = new Date(month.value + 'T00:00:00Z')
  const start = (first.getUTCDay() + 6) % 7
  const dates: (string | null)[] = Array.from({ length: start }, () => null)
  for (const date = new Date(first); date.getUTCMonth() === first.getUTCMonth(); date.setUTCDate(date.getUTCDate() + 1)) {
    dates.push(date.toISOString().slice(0, 10))
  }
  return dates
})
const accountDay = computed(() => calendar.value?.days[selectedDay.value])
const accountCases = computed(() => calendar.value?.cases.filter(row => row.day === selectedDay.value) ?? [])
const overviewCases = computed(() => workspace.value?.cases ?? [])
const pendingCases = computed(() => calendar.value?.scope
  ? accountCases.value.filter(row => row.closed && !row.reviewed).length : null)
function moveMonth(delta: number) {
  const date = new Date(month.value + 'T00:00:00Z')
  date.setUTCMonth(date.getUTCMonth() + delta)
  selectedDay.value = date.toISOString().slice(0, 10)
}
function selectAccount(source: CalendarSource, scope?: string) {
  void router.push({ query: { ...periodQuery(selectedDay.value), source, scope, caseOffset: undefined } })
}
function pnl(value: string | null | undefined) {
  if (value == null) return '—'
  return Number(value) > 0 ? '+' + value : value
}
function pnlColor(value: string | null | undefined) {
  return Number(value) > 0 ? 'gain' : Number(value) < 0 ? 'loss' : ''
}
watch([month, calendarSource, calendarScope, calendarRetry, tab], async (_, __, cleanup) => {
  if (tab.value !== 'overview') return
  const abort = new AbortController()
  cleanup(() => abort.abort())
  calendar.value = undefined
  if (!calendarSource.value) {
    calendarLoading.value = false
    calendarError.value = '交易日历来源无效，请重新选择。'
    return
  }
  calendarLoading.value = true
  calendarError.value = ''
  try {
    const result = await readCalendar(month.value, calendarSource.value, calendarScope.value, abort.signal)
    if (abort.signal.aborted) return
    if (calendarScope.value && result.scope !== calendarScope.value) {
      calendarError.value = '交易日历账户与指定账户不一致。'
      return
    }
    calendar.value = result
    if (!route.query.day && result.latest_day && result.latest_day !== selectedDay.value) {
      void router.replace({ query: periodQuery(result.latest_day) })
    }
  } catch {
    if (!abort.signal.aborted) calendarError.value = '交易日历读取失败。'
  } finally {
    if (!abort.signal.aborted) calendarLoading.value = false
  }
}, { immediate: true })

const workspace = shallowRef<Workspace>()
const detail = shallowRef<Detail>()
const offset = computed(() => {
  const raw = route.query.caseOffset
  if (!['cases', 'overview'].includes(tab.value) || typeof raw !== 'string' || !/^\d+$/.test(raw)) return 0
  const value = Number(raw)
  return Number.isSafeInteger(value) && value % 50 === 0 ? value : 0
})
const loading = ref(false)
const detailLoading = ref(false)
const saving = ref(false)
const pendingRevision = ref(0)
const overviewError = ref('')
const detailError = ref('')
const formError = ref('')
const notification = ref('')
let listRequest: AbortController | undefined
let caseRequest: AbortController | undefined
let sourceRequest: AbortController | undefined

const planEditor = ref<{ id: string; version: number; day: string; product: string; content: PlanFields; chartContext?: string }>()
const sourceChart = ref('')
const archiveTarget = shallowRef<ArchiveTarget>()
const caseEditor = ref<{ id: string; day: string; title: string; contract: string; direction: Direction; plan: string; strategy: string }>()
const summary = reactive<SummaryFields>({ environment: '', observations: '', missed: '', execution: '', next_action: '', case_ids: [] })
const summaryVersion = ref(0)
const caseForm = reactive({ title: '', strategy: '', closed: false, takeaway: '', next_action: '' })
const assessments = reactive(Object.fromEntries(dimensions.map(([key]) => [key, {
  rating: 'UNASSESSED' as Rating, tags: '', note: '',
}])) as Record<AssessmentKey, { rating: Rating; tags: string; note: string }>)
const manual = reactive({ kind: 'NOTE', day: today, at: '', note: '', price: '', quantity: '', fee: '' })
const manualId = ref('')
const removal = ref<{ row: TimelineRow; reason: string }>()
const correctedEvent = shallowRef<{ caseId: string; row: TimelineRow }>()
const history = ref(false)
const manualDialog = ref<HTMLDialogElement>()
function selectCaseListMode(value: 'cases' | 'fills') {
  void router.push({ query: { ...route.query, caseMode: value === 'fills' ? value : undefined, fillId: undefined } })
}
const evidenceSearch = reactive({ source: 'SIMNOW' as Source, scope: '', day: today, nativeId: '', manualId: '' })
const evidence = shallowRef<EvidenceList>()
const sourceQueryIdentity = ref('')
const evidenceError = ref('')
const evidenceLoading = ref(false)
const selectedEvidence = ref<string[]>([])
const operationKeys = new Map<string, string>()
const evidenceEvents = new Map<string, string>()

const timeline = computed(() => detail.value?.timeline.filter(row => row.kind !== 'COMPARISON' && (history.value || !row.removed_at)) ?? [])
const activeOperations = computed(() => timeline.value.filter(row => !row.removed_at &&
  (row.kind === 'FILL' || (row.kind !== 'NOTE' && !timeline.value.some(link => !link.removed_at && link.replaces_manual === row.id)))))
const entryEvent = computed(() => activeOperations.value.find(row => ['OPEN', 'ADD', 'ENTER'].includes(row.evidence?.action ?? row.kind)))
const lastOperation = computed(() => activeOperations.value.at(-1))
const replayAt = computed(() => (replayMode.value === 'entry' ? entryEvent.value : lastOperation.value)?.occurred_at ?? '')
const replayTimeline = computed(() => {
  const cutoff = Date.parse(replayAt.value)
  if (!Number.isFinite(cutoff)) return []
  const available = (detail.value?.timeline ?? []).filter(row => {
    const occurred = Date.parse(row.occurred_at)
    if (row.kind === 'COMPARISON' || occurred > cutoff) return false
    if (scopedReplay.value && occurred === cutoff && row.id !== entryEvent.value?.id) return false
    if (row.source) return !row.removed_at && !!row.evidence
    if (!scopedReplay.value) return !row.removed_at && row.kind !== 'NOTE'
    return Date.parse(row.recorded_at) <= cutoff && (!row.removed_at || Date.parse(row.removed_at) > cutoff)
  })
  const replaced = new Set(available.filter(row => row.replaces_manual &&
    (!scopedReplay.value || Date.parse(row.recorded_at) <= cutoff)).map(row => row.replaces_manual))
  return available.filter(row => !replaced.has(row.id))
})
const positionAfter = computed(() => {
  const result = new Map<string, number>()
  let holdings = 0
  for (const row of activeOperations.value) {
    const evidence = row.evidence
    if (!evidence?.quantity) break
    if (['OPEN', 'ADD', 'ENTER'].includes(evidence.action)) holdings += evidence.quantity
    else if (['REDUCE', 'CLOSE', 'STOP', 'TAKE_PROFIT', 'CLOSETODAY', 'CLOSEYESTERDAY', 'CLOSE_TODAY', 'CLOSE_YESTERDAY', 'EXIT'].includes(evidence.action)) holdings -= evidence.quantity
    else break
    if (holdings < 0) break
    result.set(row.id, holdings)
  }
  return result
})
const displayedTimeline = computed(() => detailTab.value === 'replay' ? replayTimeline.value : timeline.value)
const comparisons = computed(() => detail.value?.timeline.filter(row => row.kind === 'COMPARISON' && (history.value || !row.removed_at)) ?? [])
const manualCandidates = computed(() => timeline.value.filter(row => row.manual && row.kind !== 'NOTE' &&
  !row.removed_at && row.trading_day === evidenceSearch.day && !timeline.value.some(link => !link.removed_at && link.replaces_manual === row.id)))
const isExecutionSource = computed(() => evidenceSearch.source !== 'RQALPHA_BACKTEST')
const casePlans = computed(() => workspace.value?.plans.filter(plan => plan.trading_day === caseEditor.value?.day &&
  (!archiveTarget.value || !plan.product || archiveTarget.value.fill.contract.replace(/\d+$/, '') === plan.product)) ?? [])
const caseNames = reactive<Record<string, string>>({})

function message(error: unknown) {
  const detail = (error as { response?: { data?: { detail?: { code?: string; msg?: string } | { msg?: string }[] } } })
    ?.response?.data?.detail
  const code = Array.isArray(detail) ? detail[0]?.msg : detail?.code
  const messages: Record<string, string> = {
    JOURNAL_CASE_VERSION_CONFLICT: '案例已在其他窗口更新，请重新打开后再保存。',
    JOURNAL_PLAN_VERSION_CONFLICT: '计划已在其他窗口更新，请重新打开后再保存。',
    JOURNAL_SUMMARY_VERSION_CONFLICT: '复盘已在其他窗口更新，请刷新后再保存。',
    JOURNAL_FILL_SCOPE_CONFLICT: '成交的合约、方向或交易日与案例不一致。',
    JOURNAL_FILL_ACCOUNT_CONFLICT: '一个案例只能关联同一来源和账户的执行成交。',
    JOURNAL_EVIDENCE_ALREADY_LINKED: '这条证据已有有效关联。',
    JOURNAL_SOURCE_UNAVAILABLE: '来源暂时不可读，稍后可重试。',
    JOURNAL_EVIDENCE_NOT_FOUND: '找不到这条来源证据。',
    JOURNAL_STORAGE_UNAVAILABLE: '交易复盘存储暂时不可用，请检查应用迁移和数据库连接。',
    JOURNAL_PLAN_SCOPE_CONFLICT: '计划日期或品种与案例不一致。',
    JOURNAL_SUMMARY_CASE_OUTSIDE_PERIOD: '引用案例须在当前复盘周期内。',
    JOURNAL_EVENT_BEFORE_CASE: '事件交易日早于案例起始交易日。',
    JOURNAL_MANUAL_LINK_CONFLICT: '人工操作与成交的交易日或开平类别不一致。',
    JOURNAL_MANUAL_HAS_EVIDENCE: '请先撤销这条人工记录对应的来源关联。',
  }
  return code ? (messages[code] ?? code) : '保存或读取失败，请重试。'
}

function resetSummary(value?: Workspace['summary']) {
  summaryVersion.value = value?.version ?? 0
  Object.assign(summary, value?.content ?? { environment: '', observations: '', missed: '', execution: '', next_action: '', case_ids: [] })
}

async function loadWorkspace(preserve = false) {
  listRequest?.abort()
  overviewError.value = ''
  if (tab.value === 'pending' || (tab.value === 'overview' && !calendar.value?.scope)) {
    workspace.value = undefined
    loading.value = false
    return
  }
  if (!anchor.value) { workspace.value = undefined; loading.value = false; return }
  const controller = new AbortController()
  listRequest = controller
  loading.value = true
  try {
    const response = await readJournal({
      anchor: tab.value === 'overview' ? selectedDay.value : anchor.value,
      period: tab.value === 'overview' ? 'day' : period.value,
      product: tab.value === 'cases' ? String(route.query.caseProduct ?? '') || undefined : undefined,
      tag: tab.value === 'cases' ? String(route.query.caseTag ?? '') || undefined : undefined,
      source: tab.value === 'overview' ? calendarSource.value :
        tab.value === 'cases' ? String(route.query.caseSource ?? '') || undefined : undefined,
      scope: tab.value === 'overview' ? calendar.value?.scope ?? undefined : undefined,
      direction: tab.value === 'cases' ? String(route.query.caseDirection ?? '') || undefined : undefined,
      strategy: tab.value === 'cases' ? String(route.query.caseStrategy ?? '') || undefined : undefined,
      pnl: tab.value === 'cases' ? String(route.query.casePnl ?? '') || undefined : undefined,
      include_amounts: (tab.value === 'cases' && caseListMode.value === 'cases') || tab.value === 'overview' ? 'true' : undefined,
      offset: offset.value,
    }, controller.signal)
    if (controller.signal.aborted) return
    workspace.value = response
    version.value = response.component_version
    for (const row of response.cases) caseNames[row.id] = row.title
    if (!preserve) resetSummary(response.summary)
  } catch (error) {
    if (!controller.signal.aborted) overviewError.value = message(error)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}

function resetCaseForm(value: Detail) {
  caseForm.title = value.case.title
  caseForm.strategy = value.case.strategy ?? ''
  caseForm.closed = value.case.closed
  caseForm.takeaway = value.case.review?.takeaway ?? ''
  caseForm.next_action = value.case.review?.next_action ?? ''
  for (const [key] of dimensions) {
    const existing = value.case.review?.dimensions[key]
    assessments[key] = { rating: existing?.rating ?? 'UNASSESSED', tags: existing?.tags.join('、') ?? '', note: existing?.note ?? '' }
  }
}

async function loadDetail(preserve = false) {
  caseRequest?.abort()
  const id = caseId.value
  if (!id) return
  const controller = new AbortController()
  caseRequest = controller
  detailLoading.value = true
  detailError.value = ''
  try {
    const response = await readCase(id, controller.signal)
    if (controller.signal.aborted) return
    if (response.case.id !== id) {
      detailError.value = '案例身份不一致，无法核对。'
      return
    }
    if (preserve && detail.value?.case.version !== response.case.version) {
      detailError.value = '案例已在其他窗口更新，请重新打开后再编辑。'
      return
    }
    detail.value = response
    version.value = response.component_version
    if (!preserve) {
      resetCaseForm(response)
      manual.day = response.case.trading_day
      const execution = response.timeline.find(row => row.kind === 'FILL' && !row.removed_at)
      evidenceSearch.source = execution?.source ?? 'SIMNOW'
      evidenceSearch.scope = execution?.scope ?? ''
      evidenceSearch.day = isJournalDay(route.query.day) ? route.query.day : response.case.trading_day
    }
  } catch (error) {
    if (!controller.signal.aborted) detailError.value = message(error)
  } finally {
    if (!controller.signal.aborted) detailLoading.value = false
  }
}

watch([selectedDay, period, tab, caseListMode, offset, () => calendar.value?.scope, () => route.query.caseProduct, () => route.query.caseTag,
  () => route.query.caseSource, () => route.query.caseDirection, () => route.query.caseStrategy, () => route.query.casePnl], () => {
  product.value = String(route.query.caseProduct ?? '')
  tag.value = String(route.query.caseTag ?? '')
  filterSource.value = (route.query.caseSource ?? '') as FilterSource | ''
  filterDirection.value = (route.query.caseDirection ?? '') as Direction | ''
  filterStrategy.value = String(route.query.caseStrategy ?? '')
  filterPnl.value = String(route.query.casePnl ?? '')
  workspace.value = undefined
  if (planEditor.value?.day !== selectedDay.value) planEditor.value = undefined
  if (caseEditor.value?.day !== selectedDay.value) caseEditor.value = undefined
  void loadWorkspace()
}, { immediate: true })
watch(caseId, () => {
  detail.value = undefined
  replayMode.value = 'latest'
  detailError.value = formError.value = notification.value = ''
  history.value = false
  manualId.value = ''
  Object.assign(manual, { kind: 'NOTE', day: today, at: '', note: '', price: '', quantity: '', fee: '' })
  evidence.value = removal.value = undefined
  correctedEvent.value = undefined
  evidenceSearch.scope = evidenceSearch.nativeId = evidenceSearch.manualId = ''
  selectedEvidence.value = []
  sourceRequest?.abort()
  sourceQueryIdentity.value = ''
  void loadDetail()
}, { immediate: true })

function filters() {
  void router.push({ query: { ...periodQuery(selectedDay.value),
    caseOffset: undefined,
    caseProduct: product.value.trim().toUpperCase() || undefined, caseTag: tag.value.trim() || undefined,
    caseSource: filterSource.value || undefined, caseDirection: filterDirection.value || undefined,
    caseStrategy: filterStrategy.value.trim() || undefined, casePnl: filterPnl.value || undefined,
  } })
}

function pageBy(delta: number) {
  const next = Math.max(0, offset.value + delta)
  void router.push({ query: { ...periodQuery(selectedDay.value), caseOffset: next || undefined } })
}

async function commit(path: string, body: object) {
  const command = JSON.stringify([path, body])
  const key = operationKeys.get(command) ?? crypto.randomUUID()
  operationKeys.set(command, key)
  const result = await writeJournal(path, body, key)
  operationKeys.delete(command)
  // The user can return to the queue while a write is in flight.
  if (tab.value === 'pending') pendingRevision.value++
  return result
}

async function save(work: () => Promise<void>, done: string, destinationCase?: string) {
  const origin = route.fullPath
  if (saving.value) return
  saving.value = true
  formError.value = notification.value = ''
  correctedEvent.value = undefined
  try {
    await work()
    if (!formError.value && (route.fullPath === origin || (destinationCase && caseId.value === destinationCase))) {
      notification.value = done
    }
  } catch (error) {
    if (route.fullPath === origin) formError.value = message(error)
  } finally {
    saving.value = false
  }
}

function editPlan(plan?: Plan) {
  caseEditor.value = undefined
  planEditor.value = {
    id: plan?.id ?? crypto.randomUUID(), version: plan?.version ?? 0, day: plan?.trading_day ?? selectedDay.value,
    product: plan?.product ?? '', content: plan ? { ...plan.content, frequencies: [...plan.content.frequencies] } : {
      title: '', direction: 'WATCH', frequencies: [], market: '', entry: '', stop: '', target: '', sizing: '', scenarios: '',
    },
  }
}

watch(() => route.fullPath, () => {
  const { compose, product, frequency, day } = route.query
  if (caseId.value || compose !== 'plan' || typeof product !== 'string' || !/^[A-Za-z]{1,3}$/.test(product)
    || typeof frequency !== 'string' || !frequencies.includes(frequency) || typeof day !== 'string'
    || !/^\d{4}-\d{2}-\d{2}$/.test(day) || !Number.isFinite(Date.parse(day))) return
  if (day !== selectedDay.value) return
  editPlan()
  planEditor.value!.product = product.toUpperCase()
  planEditor.value!.content.frequencies = [frequency]
  planEditor.value!.content.title = product.toUpperCase() + ' · ' + frequency + ' 观察计划'
  const origin = window.history.state?.sourceChart
  if (typeof origin === 'string' && origin.startsWith('/market/chart?')) {
    sourceChart.value = origin
    const { sourceProductName, sourceContract } = window.history.state
    const name = typeof sourceProductName === 'string' && sourceProductName.trim() ? sourceProductName : product.toUpperCase()
    planEditor.value!.chartContext = [name, sourceContract, frequency, day].filter(Boolean).join(' · ')
  }
  void router.replace({ name: 'trade-journal', query: { day, tab: 'plans' } })
}, { immediate: true })

function savePlan() {
  const plan = planEditor.value
  if (!plan) return
  void save(async () => {
    await commit('/plans/' + plan.id, {
      expected_version: plan.version, trading_day: plan.day, product: plan.product.trim().toUpperCase() || null, ...plan.content,
    })
    planEditor.value = undefined
    await loadWorkspace(true)
  }, '计划已保存')
}

function createCase(plan?: Plan) {
  planEditor.value = undefined
  archiveTarget.value = undefined
  caseEditor.value = {
    id: crypto.randomUUID(), day: plan?.trading_day ?? selectedDay.value, title: '', contract: '', strategy: '',
    direction: plan?.content.direction === 'SHORT' ? 'SHORT' : 'LONG', plan: plan ? plan.id + ':' + plan.version : '',
  }
}

function beginArchive(target: ArchiveTarget) {
  createCase()
  if (!caseEditor.value) return
  archiveTarget.value = target
  const { contract, direction, trading_day } = target.fill
  Object.assign(caseEditor.value, { day: trading_day, contract, direction, title: contract + (direction === 'LONG' ? ' 多头' : ' 空头') })
  void nextTick(() => journalRoot.value?.querySelector<HTMLInputElement>('#case-title')?.select())
}
function cancelCreateCase() {
  caseEditor.value = undefined
  archiveTarget.value = undefined
}
watch(() => route.fullPath, () => {
  if (archiveTarget.value) cancelCreateCase()
})

async function archiveFill(id: string, target: ArchiveTarget) {
  const { source, scope, fill } = target
  const link = { source, scope, native_id: fill.native_id, trading_day: fill.trading_day }
  const identity = JSON.stringify([id, link])
  const linkId = evidenceEvents.get(identity) ?? crypto.randomUUID()
  evidenceEvents.set(identity, linkId)
  await commit('/cases/' + id + '/links/' + linkId, link)
  evidenceEvents.delete(identity)
}

function linkExisting(target: ArchiveTarget, id: string) {
  const origin = route.fullPath
  void save(async () => {
    await archiveFill(id, target)
    if (origin === route.fullPath) await router.push({ name: 'trade-journal', params: { caseId: id }, query: route.query })
  }, '成交已归入案例', id)
}

function saveCase() {
  const row = caseEditor.value
  if (!row) return
  const [plan, planVersion] = row.plan.split(':')
  const contract = row.contract.trim().toUpperCase()
  const target = archiveTarget.value
  const origin = route.fullPath
  void save(async () => {
    await commit('/cases/' + row.id + '/create', {
      trading_day: row.day, title: row.title, contract, product: contract.replace(/[0-9]+$/, ''),
      direction: row.direction, strategy: row.strategy.trim() || null, plan_id: plan || null, plan_version: planVersion ? Number(planVersion) : null,
    })
    if (target) {
      try {
        await archiveFill(row.id, target)
      } catch {
        if (origin === route.fullPath) await router.push({ name: 'trade-journal', params: { caseId: row.id }, query: route.query })
        if (caseId.value === row.id || origin === route.fullPath) formError.value = '案例已建立，成交关联未完成。可在成交记录中重试。'
        return
      }
    }
    if (origin !== route.fullPath) return
    cancelCreateCase()
    await loadWorkspace(true)
    if (origin === route.fullPath) await router.push({ name: 'trade-journal', params: { caseId: row.id }, query: route.query })
  }, target ? '案例已建立，成交已归案' : '案例已建立', row.id)
}

function saveCaseReview() {
  const row = detail.value?.case
  if (!row) return
  const evaluated = Object.fromEntries(dimensions.map(([key]) => [key, {
    rating: assessments[key].rating,
    tags: [...new Set(assessments[key].tags.split(/[、，,]/).map(value => value.trim()).filter(Boolean))],
    note: assessments[key].note,
  }]))
  void save(async () => {
    await commit('/cases/' + row.id, {
      expected_version: row.version, title: caseForm.title, strategy: caseForm.strategy.trim() || null, closed: caseForm.closed, review: {
        dimensions: evaluated, takeaway: caseForm.takeaway, next_action: caseForm.next_action,
      },
    })
    await Promise.all([loadDetail(), loadWorkspace(true)])
    calendarRetry.value++
  }, '案例复盘已保存')
}

function saveManual() {
  if (!caseId.value) return
  manualId.value ||= crypto.randomUUID()
  const id = caseId.value
  void save(async () => {
    await commit('/cases/' + id + '/events/' + manualId.value, {
      kind: manual.kind, trading_day: manual.day, occurred_at: manual.at + ':00+08:00', note: manual.note,
      price: manual.kind !== 'NOTE' && manual.price ? String(manual.price) : null,
      quantity: manual.kind !== 'NOTE' && manual.quantity ? Number(manual.quantity) : null,
      fee: manual.kind !== 'NOTE' && manual.fee !== '' ? String(manual.fee) : null,
    })
    manualId.value = ''
    manual.note = manual.price = manual.quantity = manual.fee = ''
    manualDialog.value?.close()
    await loadDetail(true)
  }, '时间线已更新')
}

const currentSourceQuery = computed(() => JSON.stringify([caseId.value, evidenceSearch.source, evidenceSearch.scope,
  evidenceSearch.day, evidenceSearch.nativeId]))
const visibleEvidence = computed(() => sourceQueryIdentity.value === currentSourceQuery.value ? evidence.value : undefined)
const eligibleEvidence = computed(() => visibleEvidence.value?.items.filter(row => !isExecutionSource.value ||
  detail.value?.case.contract === row.contract && detail.value.case.direction === row.direction) ?? [])

async function searchEvidence() {
  sourceRequest?.abort()
  const controller = new AbortController()
  sourceRequest = controller
  const query = currentSourceQuery.value
  evidenceLoading.value = true
  evidenceError.value = ''
  sourceQueryIdentity.value = ''
  selectedEvidence.value = []
  try {
    const found = await readEvidence({
      source: evidenceSearch.source, trading_day: evidenceSearch.day, scope: evidenceSearch.scope.trim() || undefined,
      contract: detail.value?.case.contract, native_id: evidenceSearch.nativeId.trim() || undefined,
    }, controller.signal)
    if (controller.signal.aborted || query !== currentSourceQuery.value) return
    if (found.status === 'AVAILABLE' && (!found.scope ||
      (evidenceSearch.scope.trim() && found.scope !== evidenceSearch.scope.trim()))) {
      evidenceError.value = '证据与指定账户不一致，无法关联。'
      return
    }
    evidence.value = found
    if (found.scope && !evidenceSearch.scope) evidenceSearch.scope = found.scope
    sourceQueryIdentity.value = currentSourceQuery.value
  } catch (error) {
    if (!controller.signal.aborted) evidenceError.value = message(error)
  } finally {
    if (!controller.signal.aborted) evidenceLoading.value = false
  }
}

function linkEvidence() {
  const id = caseId.value
  const result = visibleEvidence.value
  if (!id || !result?.scope) return
  const sourcesToAdd = [...selectedEvidence.value]
  const scope = result.scope
  const source = evidenceSearch.source
  const day = evidenceSearch.day
  const manualRef = isExecutionSource.value && sourcesToAdd.length === 1 ? evidenceSearch.manualId || null : null
  void save(async () => {
    try {
      for (const nativeId of sourcesToAdd) {
        const identity = JSON.stringify([id, source, scope, day, nativeId, manualRef])
        const linkId = evidenceEvents.get(identity) ?? crypto.randomUUID()
        evidenceEvents.set(identity, linkId)
        await commit('/cases/' + id + '/links/' + linkId, {
          source, scope, native_id: nativeId, trading_day: day, replaces_manual: manualRef,
        })
        evidenceEvents.delete(identity)
        selectedEvidence.value = selectedEvidence.value.filter(value => value !== nativeId)
      }
      evidenceSearch.manualId = ''
    } finally {
      await Promise.all([loadDetail(true), loadWorkspace(true)])
    }
  }, '来源证据已关联')
}

function removeEvent() {
  const item = removal.value
  const id = caseId.value
  if (!id || !item) return
  void save(async () => {
    await commit('/cases/' + id + '/events/' + item.row.id + '/removal', { reason: item.reason })
    if (caseId.value !== id) return
    removal.value = undefined
    await Promise.all([loadDetail(true), loadWorkspace(true)])
    if (caseId.value === id) correctedEvent.value = { caseId: id, row: item.row }
  }, '已撤销关联或记录')
}

function correctionId(row: TimelineRow) {
  return 'journal-event-' + row.id
}

async function showCorrection() {
  const event = correctedEvent.value
  if (!event || event.caseId !== caseId.value) return
  history.value = true
  await selectDetailTab(event.row.kind === 'COMPARISON' ? 'research' : 'timeline')
  const readCorrection = () => caseId.value === event.caseId
    && detail.value?.timeline.some(row => row.id === event.row.id && row.removed_at)
  if (!readCorrection()) await loadDetail(true)
  if (!readCorrection()) return
  await nextTick()
  const row = document.getElementById(correctionId(event.row))
  row?.focus({ preventScroll: true })
  row?.scrollIntoView({ block: 'nearest' })
}

function saveSummary() {
  void save(async () => {
    const body = { ...summary, expected_version: summaryVersion.value }
    const saved = await commit('/summaries/' + period.value + '/' + anchor.value, body)
    summaryVersion.value = saved.version ?? summaryVersion.value
    await loadWorkspace(true)
  }, '周期复盘已保存')
}

watch(revisionOwner, async (id, _, cleanup) => {
  const abort = new AbortController()
  cleanup(() => abort.abort())
  revisions.value = []
  revisionError.value = ''
  if (!id) return
  try {
    const response = await readPlanRevisions(id, abort.signal)
    if (!abort.signal.aborted) revisions.value = response.items
  } catch {
    if (!abort.signal.aborted) revisionError.value = '无法读取计划版本。'
  }
})

function openDailyReview() {
  void router.push({ name: 'trade-journal', query: { ...periodQuery(selectedDay.value, 'day'), tab: 'reviews' } })
}

function setSummaryCase(id: string, checked: boolean) {
  summary.case_ids = checked ? [...new Set([...summary.case_ids, id])] : summary.case_ids.filter(value => value !== id)
}

function replacement(row: TimelineRow) {
  return timeline.value.find(link => !link.removed_at && link.replaces_manual === row.id)
}

const journalViewKey = computed(() => {
  const { day: _day, period: _period, tab: _tab, ...query } = route.query
  return JSON.stringify([caseId.value ?? '', selectedDay.value, period.value, _tab ?? tab.value,
    Object.entries(query).sort(([left], [right]) => left.localeCompare(right))])
})
let scrollObserver: ResizeObserver | undefined
function rememberJournalView() {
  if (!caseId.value) periodQueries.set(`${tab.value}/${period.value}`, periodQuery(selectedDay.value))
  const viewport = journalRoot.value?.closest('.ws-content')
  if (!viewport) return
  const key = journalViewKey.value
  journalScrollPositions.delete(key)
  journalScrollPositions.set(key, viewport.scrollTop)
  if (journalScrollPositions.size > 48) {
    const oldest = journalScrollPositions.keys().next().value
    if (oldest !== undefined) journalScrollPositions.delete(oldest)
  }
}
function restoreJournalScroll() {
  scrollObserver?.disconnect()
  const root = journalRoot.value
  const viewport = root?.closest('.ws-content')
  if (!root || !viewport) return
  const top = journalScrollPositions.get(journalViewKey.value) ?? 0
  viewport.scrollTop = top
  // A view can mount before its workspace, case, or source evidence arrives.
  if (viewport.scrollTop + 1 < top) {
    const observer = new ResizeObserver(() => {
      viewport.scrollTop = top
      if (viewport.scrollTop + 1 >= top) observer.disconnect()
    })
    scrollObserver = observer
    observer.observe(root)
  }
}
onBeforeRouteUpdate(rememberJournalView)
onBeforeRouteLeave(rememberJournalView)
onMounted(restoreJournalScroll)
watch(journalViewKey, restoreJournalScroll, { flush: 'post' })

onScopeDispose(() => {
  listRequest?.abort()
  caseRequest?.abort()
  sourceRequest?.abort()
  scrollObserver?.disconnect()
})
</script>

<template>
  <main ref="journalRoot" class="journal">
    <header class="heading">
      <div>
        <RouterLink v-if="caseId" class="back" :to="backToList">← 交易复盘</RouterLink>
        <h1>交易复盘</h1>
        <RouterLink v-if="sourceChart" class="back" :to="sourceChart">返回原看盘视窗</RouterLink>
        <div v-if="detail" class="case-meta">
          <strong>{{ detail.case.title }}</strong>
          <span v-if="detail.case.strategy">{{ detail.case.strategy }}</span>
          <span>{{ detail.case.contract }}</span><span>{{ detail.case.direction === 'LONG' ? '多头' : '空头' }}</span>
          <RouterLink :to="{ name: 'statistics-research', query: { mode: 'case', case: detail.case.id } }">案例统计与研究</RouterLink>
          <span>{{ detail.case.trading_day }}</span><span v-if="!scopedReplay">{{ detail.case.closed ? '已结案' : '进行中' }}</span>
        </div>
      </div>
      <small v-if="version" class="version">v{{ version }}</small>
    </header>

    <div class="workspace-links">
      <nav class="main-tabs" aria-label="交易复盘栏目">
        <button v-for="[key, label] in tabs" :key="key" type="button" :aria-pressed="mainTab === key" @click="selectTab(key)">{{ label }}</button>
      </nav>
      <div v-if="mainTab === 'reviews'" class="buttons">
        <button type="button" :aria-pressed="tab === 'overview'" @click="selectTab('overview')">交易日历</button>
        <button type="button" :aria-pressed="tab === 'library'" @click="selectTab('library')">经验库</button>
      </div>
      <div v-else class="buttons">
        <button type="button" :aria-pressed="tab === 'plans'" @click="selectTab('plans')">交易计划</button>
        <button type="button" :aria-pressed="tab === 'observations'" @click="selectTab('observations')">观察笔记</button>
      </div>
    </div>

    <div v-if="notification" class="buttons">
      <p class="notice" role="status">{{ notification }}</p>
      <button v-if="correctedEvent && correctedEvent.caseId === caseId" type="button" @click="showCorrection">查看更正记录</button>
    </div>
    <p v-if="formError" class="error" role="alert">{{ formError }}</p>

    <JournalPending v-if="tab === 'pending'" :key="pendingRevision" @version="version = $event" />
    <template v-else-if="!caseId">
      <section v-if="tab !== 'library' && !focusedFill" class="toolbar" aria-label="复盘周期">
        <div v-if="tab !== 'overview' && !fillBrowser" class="segments">
          <button type="button" :aria-pressed="period === 'day'" @click="period = 'day'">交易日</button>
          <button type="button" :aria-pressed="period === 'week'" @click="period = 'week'">交易周</button>
          <button type="button" :aria-pressed="period === 'month'" @click="period = 'month'">交易月</button>
        </div>
        <label class="inline">选择日期<input v-model="selectedDay" type="date"></label>
        <span v-if="period === 'week' && anchor && !fillBrowser" class="quiet">周起始 {{ anchor }}</span>
        <div v-if="tab === 'plans' || (tab === 'cases' && !fillBrowser)" class="toolbar-actions">
          <button v-if="tab === 'plans'" type="button" :disabled="!selectedDay || saving" @click="editPlan()">新建计划</button>
          <button v-if="tab === 'cases' && caseListMode === 'cases'" type="button" class="primary" :disabled="!selectedDay || saving" @click="createCase()">新建案例</button>
        </div>
      </section>

      <JournalObservations v-if="tab === 'observations'" :anchor="anchor" :period="period" />
      <JournalLibrary v-if="tab === 'library'" />

      <template v-if="tab === 'overview'">
        <div class="section-heading overview-heading">
          <h2>账户日历</h2>
          <div class="buttons">
            <label class="inline">成交来源
              <select :value="calendarSource" @change="selectAccount(($event.target as HTMLSelectElement).value as CalendarSource)">
                <option v-if="!calendarSource" disabled value="">请选择来源</option>
                <option v-for="(label, key) in journalAccounts" :key="key" :value="key">{{ label }}</option>
              </select>
            </label>
            <label v-if="calendarSource && calendar?.scopes.length" class="inline">账户
              <select :value="calendar.scope ?? ''" @change="selectAccount(calendarSource, ($event.target as HTMLSelectElement).value || undefined)">
                <option v-if="!calendar.scope" value="">选择账户</option>
                <option v-for="scope in calendar.scopes" :key="scope" :value="scope">{{ scope }}</option>
              </select>
            </label>
            <button v-if="calendar?.latest_day && selectedDay !== calendar.latest_day" type="button" @click="selectedDay = calendar.latest_day">本月最近记录</button>
          </div>
        </div>
        <p v-if="calendarError" class="error" role="alert">{{ calendarError }} <button type="button" @click="calendarRetry++">重试</button></p>
        <p v-else-if="calendarLoading" class="quiet" role="status">正在读取账户交易日历…</p>
        <div class="summary-strip panel">
          <div><span>当日已实现净盈亏</span><strong :class="pnlColor(accountDay?.net)">{{ pnl(accountDay?.net) }} <small>元</small></strong><small>{{ accountDay?.net == null ? '盈亏证据未提供' : calendarSource === 'HTDY_LOCAL_PAPER' ? '已扣手续费及独立滑点' : '按已归集成交计算，已扣手续费' }}</small></div>
          <div><span>成交笔数</span><strong>{{ accountDay?.fills ?? '—' }}</strong><small>含尚未归案的原生成交</small></div>
          <div><span>交易案例</span><strong>{{ calendar?.scope ? accountCases.length : workspace?.next_offset === null ? overviewCases.length : '—' }}</strong><small>{{ calendar?.scope ? '所选账户' : '全部日志案例' }}</small></div>
          <div><span>待复盘案例</span><strong class="pending">{{ pendingCases ?? '—' }}</strong><small>已结案且五维评价未完成</small></div>
        </div>
        <div class="overview calendar-layout">
          <section class="panel">
            <div class="section-heading"><h2>交易日历</h2><div class="buttons"><button type="button" aria-label="上个月" @click="moveMonth(-1)">‹</button><span>{{ month.slice(0, 7) }}</span><button type="button" aria-label="下个月" @click="moveMonth(1)">›</button></div></div>
            <div class="calendar-grid">
              <span v-for="day in ['一', '二', '三', '四', '五', '六', '日']" :key="day" class="weekday">周{{ day }}</span>
              <template v-for="(date, index) in calendarDates" :key="date ?? index">
                <button v-if="date" type="button" class="calendar-day" :aria-pressed="date === selectedDay" :aria-label="date" @click="selectedDay = date">
                  <strong>{{ date.slice(-2) }}</strong>
                  <small :class="pnlColor(calendar?.days[date]?.net)">
                    {{ calendar?.days[date]?.status === 'OBSERVED_EMPTY' ? '已采样 · 无成交' : calendar?.days[date]?.net != null
                      ? pnl(calendar.days[date].net) : calendar?.days[date]?.fills != null ? '盈亏缺项' : '未提供' }}
                  </small>
                </button>
                <span v-else class="calendar-day"></span>
              </template>
            </div>
            <p class="quiet">金额单位为元，夜盘按来源交易日归属。{{ calendar && calendar.status !== 'AVAILABLE' ? sourceStatuses[calendar.status] : '' }}</p>
          </section>
          <div>
            <section class="panel">
              <div class="section-heading"><h2>当日案例</h2><small>{{ selectedDay }}</small></div>
              <p v-if="loading || calendarLoading" class="quiet">正在读取案例…</p>
              <p v-else-if="!calendar?.scope || overviewError" class="quiet">所选账户的案例待核验。</p>
              <p v-else-if="!overviewCases.length" class="quiet">暂无归档案例。</p>
              <article v-for="row in overviewCases" :key="row.id" class="plan-row">
                <RouterLink :to="{ name: 'trade-journal', params: { caseId: row.id }, query: periodQuery(selectedDay) }">{{ row.title }}</RouterLink>
                <p v-if="row.net != null" :class="pnlColor(row.net)">{{ pnl(row.net) }} 元 · 关联成交净额</p>
                <p class="quiet">{{ row.contract }} · {{ row.direction === 'LONG' ? '多' : '空' }} · {{ row.reviewed ? '已复盘' : row.closed ? '待复盘' : '进行中' }}</p>
              </article>
              <div v-if="offset || workspace?.next_offset != null" class="buttons">
                <button type="button" :disabled="!offset || loading" @click="pageBy(-50)">上一页</button>
                <button type="button" :disabled="workspace?.next_offset == null || loading" @click="pageBy(50)">下一页</button>
              </div>
            </section>
            <section class="panel">
              <h2>盘后待办</h2>
              <p v-if="pendingCases" class="pending">{{ pendingCases }} 个案例待完成五维复盘</p>
              <p class="quiet">{{ workspace?.summary ? '已保存当日复盘' : '可记录当日判断、错过机会和下一步行动' }}</p>
              <button type="button" class="primary" @click="openDailyReview">{{ workspace?.summary ? '查看当日复盘' : '写当日复盘' }}</button>
            </section>
          </div>
        </div>
      </template>

      <p v-if="overviewError" class="error" role="alert">{{ overviewError }} <button type="button" @click="loadWorkspace()">重试</button></p>
      <p v-if="loading && !workspace" class="quiet" role="status">正在读取交易复盘…</p>

      <form v-if="planEditor && tab === 'plans'" class="panel editor" @submit.prevent="savePlan">
        <h2>{{ planEditor.version ? '修订交易计划' : planEditor.chartContext ? '新建品种观察计划' : '新建交易计划' }}</h2>
        <p v-if="planEditor.chartContext" class="quiet">看盘来源 · {{ planEditor.chartContext }}</p>
        <div class="grid compact">
          <label>计划标题<input v-model="planEditor.content.title" required maxlength="160"></label>
          <label>交易日<input v-model="planEditor.day" type="date" required :disabled="!!planEditor.version"></label>
          <label>品种<input v-model="planEditor.product" placeholder="留空为每日总计划" pattern="[a-zA-Z]{1,3}" :disabled="!!planEditor.version"></label>
          <label>方向<select v-model="planEditor.content.direction"><option value="WATCH">观望</option><option value="LONG">看多</option><option value="SHORT">看空</option></select></label>
        </div>
        <fieldset class="checks"><legend>观察周期</legend>
          <label v-for="freq in frequencies" :key="freq"><input v-model="planEditor.content.frequencies" type="checkbox" :value="freq">{{ freq }}</label>
        </fieldset>
        <div class="grid">
          <label v-for="[key, label] in planFields" :key="key">{{ label }}<textarea v-model="planEditor.content[key]" maxlength="8000" rows="2" /></label>
        </div>
        <div class="buttons"><button type="submit" class="primary" :disabled="saving">保存计划</button><button type="button" @click="planEditor = undefined">取消</button></div>
      </form>

      <form v-if="caseEditor && (tab === 'cases' || tab === 'plans')" class="panel editor" @submit.prevent="saveCase">
        <h2>新建交易案例</h2>
        <p v-if="archiveTarget" class="quiet">将归入 {{ sources[archiveTarget.source] }} · {{ archiveTarget.scope }} · 成交 {{ archiveTarget.fill.native_id }}</p>
        <div class="grid compact">
          <label>案例标题<input id="case-title" v-model="caseEditor.title" maxlength="160" required></label>
          <label>策略<input v-model="caseEditor.strategy" maxlength="40" placeholder="可选"></label>
          <label>交易日<input v-model="caseEditor.day" type="date" required :disabled="!!archiveTarget"></label>
          <label>物理合约<input v-model="caseEditor.contract" required pattern="[a-zA-Z]{1,3}[0-9]{1,2}(0[1-9]|1[0-2])" placeholder="如 RB2701" :disabled="!!archiveTarget"></label>
          <label>持仓方向<select v-model="caseEditor.direction" :disabled="!!archiveTarget"><option value="LONG">多头</option><option value="SHORT">空头</option></select></label>
          <label>关联计划<select v-model="caseEditor.plan"><option value="">计划外交易</option><option v-for="plan in casePlans" :key="plan.id" :value="plan.id + ':' + plan.version">{{ plan.content.title }} · 第 {{ plan.version }} 版</option></select></label>
        </div>
        <div class="buttons"><button type="submit" class="primary" :disabled="saving">{{ archiveTarget ? '确认建立案例并归案' : '建立案例' }}</button><button type="button" :disabled="saving" @click="cancelCreateCase">取消</button></div>
      </form>

      <div>
        <section v-if="workspace && tab === 'plans'" class="panel">
          <h2>交易计划</h2>
          <p v-if="!workspace.plans.length" class="quiet">该周期还没有交易计划。</p>
          <article v-for="plan in workspace.plans" :key="plan.id" class="plan-row">
            <div class="quiet">{{ plan.trading_day }} · {{ plan.product ?? '每日总计划' }} · 第 {{ plan.version }} 版</div>
            <h3>{{ plan.content.title }}</h3>
            <LinkedObservationNotes kind="plan" :target-id="plan.id" :version="plan.version" />
            <p v-if="plan.content.entry">{{ plan.content.entry }}</p>
            <div class="buttons"><button type="button" @click="editPlan(plan)">查看或编辑</button><button type="button" @click="createCase(plan)">从计划建案例</button>
              <button type="button" :aria-expanded="revisionOwner === plan.id" @click="revisionOwner = revisionOwner === plan.id ? '' : plan.id">历史版本</button>
            </div>
            <div v-if="revisionOwner === plan.id">
              <p v-if="revisionError" class="error">{{ revisionError }}</p>
              <details v-for="revision in revisions" :key="revision.version">
                <summary>第 {{ revision.version }} 版 · {{ revision.recorded_at ? formatBeijingInstant(revision.recorded_at) : '时间未提供' }}</summary>
                <dl><template v-for="[key, label] in planFields" :key="key"><dt>{{ label }}</dt><dd>{{ revision.content[key] || '—' }}</dd></template></dl>
              </details>
            </div>
          </article>
        </section>
        <section v-if="tab === 'cases'" class="panel">
          <div v-if="!focusedFill" class="buttons case-modes">
            <button type="button" :aria-pressed="caseListMode === 'cases'" @click="selectCaseListMode('cases')">已归档案例</button>
            <button type="button" :aria-pressed="caseListMode === 'fills'" @click="selectCaseListMode('fills')">成交归集</button>
          </div>
          <JournalFillInbox v-if="caseListMode === 'fills'" :day="selectedDay" :busy="saving || !!archiveTarget"
            @create="beginArchive" @link="linkExisting" />
          <template v-else-if="workspace">
          <form class="filter" @submit.prevent="filters">
            <label>品种<input v-model="product" placeholder="全部" pattern="[a-zA-Z]{1,3}"></label>
            <label>来源<select v-model="filterSource"><option value="">全部</option><option v-for="(label, key) in sources" :key="key" :value="key">{{ label }}</option></select></label>
            <label>方向<select v-model="filterDirection"><option value="">全部</option><option value="LONG">多头</option><option value="SHORT">空头</option></select></label>
            <label>标签<input v-model="tag" maxlength="40" placeholder="全部" list="case-search-tags"></label>
            <datalist id="case-search-tags"><option v-for="item in tagPreferences" :key="item.tag" :value="item.tag" :label="item.label" /></datalist>
            <label>策略<input v-model="filterStrategy" maxlength="40" placeholder="全部"></label>
            <label>关联成交净额<select v-model="filterPnl"><option value="">全部</option><option value="profit">盈利</option><option value="loss">亏损</option><option value="zero">持平</option><option value="unknown">未提供</option></select></label>
            <button type="submit">筛选</button>
          </form>
          <p v-if="!workspace.cases.length" class="quiet">没有符合条件的案例。</p>
          <table v-else>
            <thead><tr><th>案例</th><th>合约</th><th>进度</th><th>关联成交净额（元）</th><th>标签</th></tr></thead>
            <tbody><tr v-for="row in workspace.cases" :key="row.id">
              <td><RouterLink :to="{ name: 'trade-journal', params: { caseId: row.id }, query: periodQuery(selectedDay) }">{{ row.title }}</RouterLink><small>{{ row.trading_day }}{{ row.strategy ? ' · ' + row.strategy : '' }}</small></td>
              <td>{{ row.contract }} {{ row.direction === 'LONG' ? '多' : '空' }}</td>
              <td>
                <RouterLink v-if="row.closed && !row.reviewed" :to="{ name: 'trade-journal', params: { caseId: row.id }, query: { ...periodQuery(selectedDay), caseView: 'review' } }">已结案待评价</RouterLink>
                <template v-else>{{ row.reviewed ? '已复盘' : '进行中' }}</template>
              </td>
              <td :class="pnlColor(row.net)">{{ pnl(row.net) }}</td>
              <td>{{ row.tags.map(tagLabel).join('、') || '—' }}</td>
            </tr></tbody>
          </table>
          <div v-if="offset || workspace.next_offset !== null" class="buttons">
            <button type="button" :disabled="!offset || loading" @click="pageBy(-50)">上一页</button>
            <button type="button" :disabled="workspace.next_offset === null || loading" @click="pageBy(50)">下一页</button>
          </div>
          </template>
        </section>
      </div>

      <form v-if="workspace && tab === 'reviews'" class="panel editor" @submit.prevent="saveSummary">
        <h2>{{ reviewLabels[period] + '复盘' }}</h2>
        <div class="grid"><label v-for="[key, label] in summaryFields" :key="key">{{ label }}<textarea v-model="summary[key]" maxlength="8000" rows="2" /></label></div>
        <fieldset v-if="workspace.cases.length || summary.case_ids.length" class="checks"><legend>引用案例</legend>
          <label v-for="row in workspace.cases" :key="row.id">
            <input type="checkbox" :checked="summary.case_ids.includes(row.id)" @change="setSummaryCase(row.id, ($event.target as HTMLInputElement).checked)">
            {{ row.title }}
          </label>
          <span v-for="id in summary.case_ids.filter(id => !workspace?.cases.some(row => row.id === id))" :key="id" class="reference">
            <RouterLink :to="{ name: 'trade-journal', params: { caseId: id }, query: periodQuery(selectedDay) }">{{ caseNames[id] ?? '查看已关联案例' }}</RouterLink>
            <button type="button" @click="setSummaryCase(id, false)">取消引用</button>
          </span>
        </fieldset>
        <button type="submit" class="primary" :disabled="saving || loading || !!overviewError">保存{{ reviewLabels[period] }}复盘</button>
      </form>
    </template>

    <template v-else>
      <p v-if="detailError" class="error" role="alert">{{ detailError }} <button type="button" @click="loadDetail()">重新读取</button></p>
      <p v-if="detailLoading && !detail" class="quiet" role="status">正在读取案例…</p>
      <template v-if="detail">
        <div v-if="!scopedReplay" class="panel case-result">
          <span>关联成交净额 <strong :class="pnlColor(detail.linked_net)">{{ pnl(detail.linked_net) }} 元</strong></span>
          <span>开仓 {{ entryEvent ? formatBeijingInstant(entryEvent.occurred_at) : '未记录' }}</span>
          <span>最近操作 {{ lastOperation ? formatBeijingInstant(lastOperation.occurred_at) : '未记录' }}</span>
        </div>
        <nav class="segments detail-tabs" aria-label="案例详情">
          <button v-for="[key, label] in detailTabs" :key="key" type="button" :aria-pressed="detailTab === key" @click="selectDetailTab(key)">{{ label }}</button>
        </nav>
        <div :class="{ overview: detailTab === 'replay', 'calendar-layout': detailTab === 'replay' }">
          <section v-if="detailTab === 'replay'" class="panel">
            <div class="section-heading"><h2>行情回放</h2></div>
            <JournalCaseReplay :contract="detail.case.contract" :plan="detail.plan" :at="replayAt" :events="replayTimeline" />
            <div class="segments">
              <button type="button" :disabled="!entryEvent" :aria-pressed="replayMode === 'entry'" @click="replayMode = 'entry'">开仓时</button>
              <button type="button" :disabled="!lastOperation" :aria-pressed="replayMode === 'latest'" @click="replayMode = 'latest'">{{ lastOperation && positionAfter.get(lastOperation.id) === 0 ? '平仓时' : '最近操作' }}</button>
            </div>
          </section>
          <section v-if="detailTab === 'plan'" class="panel">
            <h2>事前计划</h2>
            <template v-if="detail.plan">
              <h3>{{ detail.plan.content.title }}</h3>
              <LinkedObservationNotes kind="plan" :target-id="detail.plan.id" :version="detail.plan.version" />
              <p class="quiet">第 {{ detail.plan.version }} 版 · {{ detail.plan.content.frequencies.join(' / ') || '未填写观察周期' }}</p>
              <dl><template v-for="[key, label] in planFields" :key="key">
                <template v-if="detail.plan.content[key]"><dt>{{ label }}</dt><dd>{{ detail.plan.content[key] }}</dd></template>
              </template></dl>
            </template>
            <p v-else class="quiet">计划外交易。</p>
          </section>

          <section v-if="detailTab === 'timeline' || detailTab === 'replay'" class="panel">
            <div class="section-heading"><h2>执行时间线</h2><label v-if="detailTab === 'timeline'" class="inline"><input v-model="history" type="checkbox">显示更正记录</label></div>
            <p v-if="!displayedTimeline.length" class="quiet">此处暂无操作记录。</p>
            <ol v-else class="timeline">
              <li v-for="row in displayedTimeline" :id="correctionId(row)" :key="row.id" :class="{ revoked: row.removed_at }" tabindex="-1">
                <div class="section-heading">
                  <strong>{{ (row.evidence && (actions[row.evidence.action] ?? row.evidence.action)) || (actions[row.kind] ?? '关联成交') }}</strong>
                  <span class="quiet">{{ row.source ? sources[row.source] : sources.MANUAL }}</span>
                </div>
                <p class="quiet">{{ formatBeijingInstant(row.occurred_at) }} · 交易日 {{ row.trading_day }}<br>录入 {{ formatBeijingInstant(row.recorded_at) }}</p>
                <p v-if="row.manual?.note && (!scopedReplay || Date.parse(row.recorded_at) <= Date.parse(replayAt))">{{ row.manual.note }}</p>
                <p v-if="detailTab === 'timeline' && replacement(row)" class="quiet">成交见关联的来源记录。</p>
                <p v-else-if="row.manual && (row.manual.price || row.manual.quantity)">记录价 {{ row.manual.price ?? '未填写' }} · {{ row.manual.quantity ?? '—' }} 手</p>
                <p v-if="row.source === 'SIMNOW' && row.evidence">{{ traceLabel(row.evidence.attribution) }}
                  <small v-if="row.evidence.attribution">{{ row.evidence.attribution.strategy_version }} · {{ row.evidence.attribution.decision_id }} · 信号首次可知 {{ formatBeijingInstant(row.evidence.attribution.signal_known_at) }}</small>
                </p>
                <RouterLink v-if="row.source === 'SIMNOW' && row.scope && row.evidence && !scopedReplay"
                  :to="{ name: 'simulation-evidence', query: { source: 'simnow', account: row.scope, fill: row.native_id } }">核对该笔柜台成交</RouterLink>
                <p v-if="row.evidence" class="quiet">{{ row.scope }} · {{ row.native_id }}</p>
                <p v-if="row.evidence?.decision_id">决策 {{ row.evidence.decision_id }}</p>
                <p v-if="row.evidence?.signal">信号 {{ row.evidence.signal }} {{ row.evidence.role }}</p>
                <p v-if="row.evidence">成交价 {{ row.evidence.price ?? '未提供' }} · {{ row.evidence.quantity ?? '—' }} 手 · {{ row.source === 'HTDY_LOCAL_PAPER' ? '成交费用（含独立滑点）' : '手续费' }} {{ row.evidence.fee ?? '未提供' }}<template v-if="!scopedReplay && row.evidence.gross_realized != null"> · 毛实现盈亏 {{ row.evidence.gross_realized }}</template></p>
                <p v-else-if="row.evidence_status" class="quiet">{{ sourceStatuses[row.evidence_status] ?? row.evidence_status }} · {{ row.native_id }}</p>
                <p v-if="row.removed_at" class="quiet">已撤销 {{ formatBeijingInstant(row.removed_at) }} · {{ row.removal_reason }}</p>
                <button v-else-if="detailTab === 'timeline' && !replacement(row)" class="quiet-button" type="button" @click="removal = { row, reason: '' }">撤销记录</button>
              </li>
            </ol>
          </section>
        </div>

        <section v-if="detailTab === 'fills'" class="panel">
          <div class="section-heading"><h2>成交记录</h2><button type="button" @click="manualDialog?.showModal()">添加人工记录</button></div>
          <p v-if="!activeOperations.length" class="quiet">暂无成交或人工操作。</p>
          <div v-else class="table-scroll"><table>
            <thead><tr><th>发生时间</th><th>来源</th><th>操作</th><th>手数</th><th>价格</th><th>成交费用（元）</th><th>案例内持仓（手）</th></tr></thead>
            <tbody><tr v-for="row in activeOperations" :key="row.id">
              <td>{{ formatBeijingInstant(row.occurred_at) }}</td><td>{{ row.source ? sources[row.source] : sources.MANUAL }}</td>
              <td>{{ actions[row.evidence?.action ?? row.kind] ?? row.evidence?.action ?? row.kind }}</td>
              <td>{{ row.evidence?.quantity ?? row.manual?.quantity ?? '—' }}</td><td>{{ row.evidence?.price ?? row.manual?.price ?? '—' }}</td>
              <td>{{ row.evidence?.fee ?? row.manual?.fee ?? '未提供' }}<small v-if="row.source === 'HTDY_LOCAL_PAPER'">含独立滑点</small></td>
              <td>{{ positionAfter.get(row.id) ?? '—' }}</td>
            </tr></tbody>
          </table></div>
        </section>

        <section v-if="detailTab === 'research'" class="panel">
          <div class="section-heading"><h2>研究对照</h2><label class="inline"><input v-model="history" type="checkbox">显示更正记录</label></div>
          <p v-if="!comparisons.length" class="quiet">暂无关联的页面参考交易或因果回测。</p>
          <article v-for="row in comparisons" :id="correctionId(row)" :key="row.id" class="plan-row" :class="{ revoked: row.removed_at }" tabindex="-1">
            <strong>{{ row.source ? sources[row.source] : '' }}</strong>
            <p class="quiet">{{ row.scope }} · {{ row.native_id }}</p>
            <p v-if="row.source === 'RQALPHA_BACKTEST' && row.evidence && row.scope && !row.removed_at">
              <RouterLink :to="{ name: 'backtests', params: { runId: row.scope }, query: { trade: row.native_id } }">回看原始交易</RouterLink> ·
              <RouterLink :to="{ name: 'statistics-research', query: { view: 'backtest', archive: row.scope } }">成交与结算研究</RouterLink>
            </p>
            <p v-if="row.evidence">{{ row.evidence.contract }} · 入场价 {{ row.evidence.price ?? '未提供' }} · 退出价 {{ row.evidence.exit_price ?? '未提供' }}
              <template v-if="row.source === 'NEWOW_REFERENCE'"> · 页面参考收益 {{ row.evidence.reference_return ?? '未提供' }}</template>
              <template v-else> · 回测净盈亏 {{ row.evidence.net_pnl ?? '未提供' }}</template>
            </p>
            <p v-else-if="!row.removed_at" class="quiet">{{ sourceStatuses[row.evidence_status ?? 'NO_EVIDENCE'] }}</p>
            <p v-if="row.removed_at" class="quiet">已撤销 {{ formatBeijingInstant(row.removed_at) }} · {{ row.removal_reason }}</p>
            <button v-else type="button" @click="removal = { row, reason: '' }">撤销关联</button>
          </article>
        </section>

        <form v-if="removal" class="panel editor" @submit.prevent="removeEvent">
          <h2>撤销记录或关联</h2>
          <label>更正原因<input v-model="removal.reason" required maxlength="160"></label>
          <div class="buttons"><button type="submit" :disabled="saving">确认撤销</button><button type="button" @click="removal = undefined">取消</button></div>
        </form>

        <dialog ref="manualDialog" class="manual-dialog">
          <form class="editor" @submit.prevent="saveManual">
            <h2>添加人工记录</h2>
            <div class="grid compact">
              <label>操作<select v-model="manual.kind"><option v-for="key in ['NOTE', 'OPEN', 'ADD', 'REDUCE', 'STOP', 'TAKE_PROFIT', 'CLOSE']" :key="key" :value="key">{{ actions[key] }}</option></select></label>
              <label>交易日<input v-model="manual.day" type="date" required></label>
              <label>发生时间（北京时间）<input v-model="manual.at" type="datetime-local" required></label>
              <template v-if="manual.kind !== 'NOTE'">
                <label>记录价<input v-model="manual.price" inputmode="decimal" pattern="[0-9]+([.][0-9]{1,8})?"></label>
                <label>手数<input v-model="manual.quantity" type="number" min="1" max="1000000"></label>
                <label>手续费（元）<input v-model="manual.fee" inputmode="decimal" pattern="[0-9]+([.][0-9]{1,8})?"></label>
              </template>
            </div>
            <label>备注<textarea v-model="manual.note" maxlength="8000" rows="2" :required="manual.kind === 'NOTE'" /></label>
            <p v-if="formError" class="error" role="alert">{{ formError }}</p>
            <div class="buttons"><button type="submit" class="primary" :disabled="saving">添加到时间线</button><button type="button" @click="manualDialog?.close()">取消</button></div>
          </form>
        </dialog>

          <section v-if="detailTab === 'fills' || detailTab === 'research'" class="panel">
            <h2>关联来源证据</h2>
            <form class="editor" @submit.prevent="searchEvidence">
              <div class="grid compact">
                <label>证据来源<select v-model="evidenceSearch.source" @change="evidenceSearch.scope = evidenceSearch.nativeId = evidenceSearch.manualId = ''">
                  <option v-for="key in evidenceSources" :key="key" :value="key">{{ sources[key] }}</option>
                </select></label>
                <label>证据交易日<input v-model="evidenceSearch.day" type="date" required></label>
                <label v-if="evidenceSearch.source !== 'TQKQ_HISTORY'">
                  {{ evidenceSearch.source === 'SIMNOW' ? '账户' : 'Run ID' }}
                  <input v-model="evidenceSearch.scope" maxlength="256" list="journal-source-scopes"
                    :placeholder="['SUBING_PAPER','HTDY_LOCAL_PAPER'].includes(evidenceSearch.source) ? '留空查当前持续 Paper' : '留空查询可选来源'">
                  <datalist id="journal-source-scopes"><option v-for="scope in evidence?.scopes ?? []" :key="scope" :value="scope" :label="evidence?.scope_labels[scope]" /></datalist>
                </label>
                <label>{{ isExecutionSource ? '成交 ID' : '回测交易 ID' }}<input v-model="evidenceSearch.nativeId" maxlength="256" placeholder="可选"></label>
              </div>
              <button type="submit" :disabled="evidenceLoading || saving">查询证据</button>
            </form>
            <p v-if="evidenceError" class="error" role="alert">{{ evidenceError }}</p>
            <p v-if="visibleEvidence && visibleEvidence.status !== 'AVAILABLE'" class="quiet">{{ sourceStatuses[visibleEvidence.status] }}</p>
            <div v-if="visibleEvidence?.scope == null && visibleEvidence?.scopes.length" class="buttons">
              <button v-for="scope in visibleEvidence.scopes.slice(0, 8)" :key="scope" type="button" :title="scope" @click="evidenceSearch.scope = scope; searchEvidence()">{{ visibleEvidence.scope_labels[scope] ?? scope }}</button>
            </div>
            <p v-if="visibleEvidence?.status === 'AVAILABLE' && !eligibleEvidence.length" class="quiet">没有与本案例合约及方向匹配的成交。</p>
            <div v-if="eligibleEvidence.length" class="evidence-list">
              <label v-for="row in eligibleEvidence" :key="row.native_id" class="evidence-choice">
                <input v-model="selectedEvidence" type="checkbox" :value="row.native_id"
                  :disabled="saving || detail.timeline.some(event => !event.removed_at && event.source === evidenceSearch.source && event.scope === visibleEvidence?.scope && event.native_id === row.native_id)">
                <span>{{ row.contract }} · {{ formatBeijingInstant(row.occurred_at) }} · {{ actions[row.action] ?? row.action }} · {{ row.price ?? '未提供' }}<small>{{ sources[evidenceSearch.source] }} · {{ visibleEvidence?.scope }} · {{ isExecutionSource ? '成交 ID' : '回测交易 ID' }} {{ row.native_id }}</small></span>
              </label>
              <p v-if="visibleEvidence?.has_more" class="quiet">结果已达上限，可按精确 ID 查询。</p>
              <label v-if="selectedEvidence.length === 1 && isExecutionSource && manualCandidates.length">对应人工操作
                <select v-model="evidenceSearch.manualId">
                  <option value="">独立添加</option><option v-for="row in manualCandidates" :key="row.id" :value="row.id">{{ actions[row.kind] }} · {{ formatBeijingInstant(row.occurred_at) }}</option>
                </select>
              </label>
              <button type="button" class="primary" :disabled="!selectedEvidence.length || saving" @click="linkEvidence">关联选中证据</button>
            </div>
          </section>

        <LinkedObservationNotes v-if="detailTab === 'plan' || detailTab === 'review'" kind="case" :target-id="detail.case.id" />
        <form v-if="detailTab === 'review'" class="panel editor" @submit.prevent="saveCaseReview">
          <div class="section-heading"><h2>案例复盘</h2>
            <RouterLink :to="{ name: 'trade-journal', query: { ...periodQuery(selectedDay), tab: 'library', fromCase: detail.case.id } }">摘录到经验库</RouterLink>
          </div>
          <div class="grid compact">
            <label>案例标题<input v-model="caseForm.title" required maxlength="160"></label>
            <label>策略<input v-model="caseForm.strategy" maxlength="40"></label>
            <label class="inline finish"><input v-model="caseForm.closed" type="checkbox">标记为已结案</label>
          </div>
          <datalist id="active-review-tags"><option v-for="item in tagPreferences.filter(row => !row.disabled)" :key="item.tag" :value="item.tag" :label="item.label" /></datalist>
          <div class="review-grid">
            <fieldset v-for="[key, label] in dimensions" :key="key">
              <legend>{{ label }}</legend>
              <label>自评<select v-model="assessments[key].rating"><option v-for="(text, value) in ratings" :key="value" :value="value">{{ text }}</option></select></label>
              <label>标签<input v-model="assessments[key].tags" maxlength="480" placeholder="多个标签用逗号分隔" list="active-review-tags"></label>
              <label>观察与反思<textarea v-model="assessments[key].note" maxlength="8000" rows="2" /></label>
            </fieldset>
          </div>
          <div class="grid">
            <label>案例结论<textarea v-model="caseForm.takeaway" maxlength="8000" rows="2" /></label>
            <label>下次可执行的改进<textarea v-model="caseForm.next_action" maxlength="8000" rows="2" /></label>
          </div>
          <button type="submit" class="primary" :disabled="saving || detailLoading">保存案例复盘</button>
        </form>
      </template>
    </template>
  </main>
</template>

<style scoped>
.journal { --ink: var(--gy-text-primary); --subtle: var(--gy-text-secondary); --line: var(--gy-border); --accent: var(--gy-link); min-height: 100%; background: var(--gy-bg-app); color: var(--ink); padding: 0 32px 40px; font-family: Inter, "PingFang SC", "Microsoft YaHei", sans-serif; }
.heading { display: flex; justify-content: space-between; align-items: flex-end; padding: 27px 0 18px; border-bottom: 1px solid var(--line); margin-bottom: 18px; }
h1 { font-size: var(--gy-font-size-xl); letter-spacing: -0.025em; line-height: 1.25; margin: 0; }
h2 { font-size: 17px; margin: 0 0 12px; }
h3 { font-size: 15px; margin: 6px 0; }
p { margin: 7px 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.version, .case-meta, .quiet { font-size: 13px; color: var(--subtle); }
.case-meta { display: flex; gap: 14px; margin-top: 8px; }
.back { display: block; padding-bottom: 8px; font-size: 13px; }
a { color: var(--accent); text-decoration: underline; text-underline-offset: 3px; }
.toolbar, .buttons, .section-heading, .inline, .checks, .reference { display: flex; align-items: center; gap: 9px; }
.toolbar { gap: 16px; margin: 0 0 18px; flex-wrap: wrap; }
.toolbar-actions { display: flex; gap: 8px; margin-left: auto; }
.section-heading { justify-content: space-between; gap: 14px; }
.section-heading h2 { margin: 0; }
.segments { display: flex; gap: 3px; padding: 3px; border: 1px solid var(--line); border-radius: 7px; background: var(--gy-bg-panel); }
.segments button { border-color: transparent; }
.segments [aria-pressed="true"] { color: var(--accent); background: var(--gy-detail-accent-soft); }
.overview { display: grid; grid-template-columns: minmax(260px, 0.86fr) minmax(440px, 1.4fr); gap: 16px; }
.panel { margin: 0 0 16px; min-width: 0; padding: 19px; border: 1px solid var(--line); border-radius: var(--gy-radius-md); background: var(--gy-bg-panel); }
.plan-row { border-top: 1px solid var(--line); padding: 10px 0; }
.plan-row:last-child { padding-bottom: 0; }
.plan-row p { margin-bottom: 9px; }
.filter, .grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.filter { grid-template-columns: repeat(auto-fit, minmax(106px, 1fr)); align-items: end; margin-bottom: 14px; }
.compact { grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); }
.editor { display: grid; gap: 13px; }
.editor h2 { margin-bottom: 0; }
.editor > button { justify-self: start; }
label { display: grid; gap: 5px; font-size: 13px; color: var(--subtle); min-width: 0; }
label.inline { display: flex; white-space: nowrap; max-width: 100%; }
label.inline select, label.inline input[type=date] { width: auto; min-width: 0; }
label.finish { align-self: end; margin-bottom: 8px; }
input, textarea, select, button { font: inherit; color: inherit; }
input:not([type="checkbox"]), textarea, select { width: 100%; box-sizing: border-box; min-height: 34px; background: var(--gy-bg-panel); border: 1px solid var(--gy-border-strong); border-radius: 5px; padding: 6px 8px; color: var(--ink); }
textarea { resize: vertical; }
input:focus-visible, textarea:focus-visible, select:focus-visible, button:focus-visible, a:focus-visible { outline: 2px solid var(--gy-border-focus); outline-offset: 2px; }
button { width: fit-content; padding: 6px 11px; min-height: 33px; border: 1px solid var(--gy-border-strong); border-radius: 5px; background: var(--gy-bg-panel); cursor: pointer; color: var(--ink); }
button:hover:not(:disabled) { background: var(--gy-bg-hover); }
button:disabled { cursor: default; opacity: 0.5; }
button.primary { border-color: var(--accent); background: var(--accent); color: var(--gy-bg-app); }
button.primary:hover:not(:disabled) { background: var(--gy-accent); }
.quiet-button { color: var(--subtle); background: transparent; }
.notice, .error { padding: 8px 12px; border-radius: 5px; }
.notice { background: var(--gy-bg-elevated); color: var(--gy-status-ok); }
.error { background: var(--gy-bg-elevated); color: var(--gy-status-error); }
.checks { flex-wrap: wrap; padding: 6px 9px 8px; }
.checks label, .evidence-choice { display: flex; gap: 6px; align-items: center; }
fieldset { margin: 0; min-width: 0; border: 1px solid var(--line); border-radius: 6px; }
legend { padding: 0 4px; font-size: 13px; color: var(--ink); }
table { width: 100%; text-align: left; border-collapse: collapse; font-size: 13px; }
th, td { padding: 8px 6px; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
th { color: var(--subtle); font-weight: 500; }
td small, .evidence-choice small { display: block; color: var(--subtle); overflow-wrap: anywhere; }
dl { margin: 0; }
dt { margin-top: 9px; font-size: 13px; color: var(--subtle); }
dd { margin: 3px 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.timeline { list-style: none; padding: 0; margin: 12px 0 0; }
.timeline li { border-left: 2px solid var(--gy-accent); padding: 6px 0 9px 13px; margin: 0 0 8px; }
.revoked { opacity: 0.7; }
.review-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 8px; }
.review-grid fieldset { display: grid; gap: 8px; padding: 9px; }
.evidence-list { display: grid; gap: 8px; margin-top: 12px; }
.evidence-choice { align-items: flex-start; padding: 6px 0; border-bottom: 1px solid var(--line); }
.heading { border-bottom: 0; padding-bottom: 0; margin-bottom: 12px; }
.workspace-links { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; border-bottom: 1px solid var(--line); margin-bottom: 18px; }
.workspace-links .buttons button { border: none; background: transparent; color: var(--subtle); font-size: 13px; padding-inline: 6px; }
.workspace-links .buttons button:hover, .workspace-links .buttons button[aria-pressed=true] { background: var(--gy-bg-selected); color: var(--accent); }
.main-tabs { display: flex; gap: 18px; overflow: auto; }
.main-tabs button { border: 0; background: none; white-space: nowrap; border-radius: 0; border-bottom: 2px solid transparent; padding: 6px 0 9px; color: var(--subtle); }
.main-tabs [aria-pressed=true] { color: var(--accent); border-bottom-color: var(--gy-accent); }
.summary-strip { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); padding: 14px 0; }
.summary-strip div { padding: 0 16px; border-right: 1px solid var(--line); min-width: 0; }
.summary-strip div:last-child { border: 0; }
.summary-strip strong, .summary-strip small { display: block; }
.summary-strip strong { font: 600 24px/1.45 var(--gy-font-mono); overflow-wrap: anywhere; }
.summary-strip strong small { display: inline; }
.summary-strip small, .calendar-grid small { color: var(--gy-text-muted); font: var(--gy-font-size-xs) var(--gy-font-sans); }
.calendar-layout { grid-template-columns: minmax(0, 1.6fr) minmax(280px, 1fr); }
.calendar-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); margin-top: 10px; border-left: 1px solid var(--line); }
.weekday { text-align: center; padding: 6px; color: var(--subtle); font-size: 12px; }
.calendar-day { display: grid; align-content: start; text-align: left; width: 100%; min-height: 56px; padding: 6px; border-radius: 0; border: 0; border-top: 1px solid var(--line); border-right: 1px solid var(--line); background: var(--gy-bg-canvas); }
.calendar-day[aria-pressed=true] { box-shadow: inset 0 0 0 2px var(--gy-accent); background: var(--gy-bg-selected); }
.calendar-day strong { font: 13px/1.8 var(--gy-font-mono); }
.calendar-day small { overflow-wrap: anywhere; }
.gain, .calendar-grid .gain { color: var(--gy-up); }
.loss, .calendar-grid .loss { color: var(--gy-down); }
.pending { color: var(--gy-status-warning); }
.case-meta, .overview-heading, .buttons, .detail-tabs { flex-wrap: wrap; }
.overview-heading { margin: 0 0 12px; }
.detail-tabs { width: fit-content; margin-bottom: 12px; }
.table-scroll { overflow: auto; }
.case-result { display: flex; flex-wrap: wrap; gap: 16px; color: var(--subtle); padding: 12px 16px; }
.case-modes { margin-bottom: 12px; }
.case-modes [aria-pressed=true] { background: var(--gy-bg-selected); color: var(--gy-link); }
.manual-dialog { width: min(560px, calc(100% - 24px)); padding: 20px; border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-md); background: var(--gy-bg-overlay); color: var(--ink); }
.manual-dialog::backdrop { background: #030810ab; }
@media(max-width: 1060px) { .calendar-layout { grid-template-columns: minmax(0, 1fr); } }
@media(max-width: 640px) { .journal { padding-inline: 12px; } .summary-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); row-gap: 8px; } .calendar-day { padding: 3px; } .weekday { padding: 3px; } .panel { padding: 12px; } .workspace-links { padding-bottom: 8px; } .toolbar { gap: 8px; } }
</style>
