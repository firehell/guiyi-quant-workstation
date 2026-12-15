<script setup lang="ts">
import { readSimulationWorkspace, type SimulationWorkspace } from '@/api/simulationCenter'
import { pilotLabel } from '@/utils/simulationAttribution'
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import StrategyArchiveHistory from '@/components/workstation/strategy/StrategyArchiveHistory.vue'
import StrategyLogicEvidence from '@/components/workstation/strategy/StrategyLogicEvidence.vue'
import LuyaoResearchSamples from '@/components/workstation/strategy/LuyaoResearchSamples.vue'
import StrategyResearchRecords from '@/components/workstation/strategy/StrategyResearchRecords.vue'
import StrategyVersionHistory from '@/components/workstation/strategy/StrategyVersionHistory.vue'
import { NModal } from 'naive-ui'
import StrategyReferencePreview from '@/components/workstation/StrategyReferencePreview.vue'
import { NEWOW_FREQUENCIES, NEWOW_STRATEGIES } from '@/types/marketDetail'
import type { MarketAfterCloseFrame, MarketAfterCloseReference } from '@/types/referenceTrading'
import { lastWorkstationChartIdentity, workstationChartLink } from '@/utils/workstationRoutes'
import {
  readStrategies, readStrategyDetail, readStrategyProjection, readStrategyRuntime,
  type StrategyDefinition, type StrategyDetail, type StrategyDomain, type StrategyProjection, type VersionReference,
} from '@/api/strategyCenter'
import { isRecordingTradingDay } from '@/utils/newowRecording'
import { formatBeijingInstant, formatDecimalText } from '@/utils/marketDisplay'
import { isRetiredProduct } from '@/utils/retiredProducts'

const domains = [
  { id: 'newow', label: '牛哇', result: '主图观察与历史回测', scope: '按品种与周期' },
  { id: 'htdy', label: '火天大有', result: '重绘回看 · 禁用因果回测', scope: '60m' },
  { id: 'bd', label: 'BD', result: '限定合约回测', scope: 'RB / I / UR · 30m' },
  { id: 'subing', label: '苏冰', result: '共享 Paper', scope: '15 品种共享' },
  { id: 'luyao', label: '路遥', result: '盲标与配对回放', scope: '30m' },
] as const

const statuses: Record<string, string> = {
  OBSERVATION_ONLY: '仅历史观察', NOT_CONFIGURED: '未配置', RESEARCH_SAMPLE: '历史形态样本',
  RESEARCH_ONLY: '仅历史研究', AVAILABLE: '来源可读', BLOCKED: '受阻', DISABLED: '来源报告停用', UNKNOWN: '待核验',
  WAITING_SESSION: '休市等待', UNVERIFIED: '待核验', STALE: '状态过期', WAITING: '等待输入', UNAVAILABLE: '读取失败',
  REGISTERED: '已有登记', NOT_REGISTERED: '暂无登记', NOT_OBSERVED: '暂无观察',
  PUBLISHED: '已存档', HISTORICAL_RESULT: '历史审计结果', NOT_PUBLISHED: '暂无结果', REGISTERED_UNVERIFIED: '已登记 · 待核验',
  UNSUPPORTED: '范围不可用', SELECTION_REQUIRED: '请选择品种和周期',
}
const kinds: Record<string, string> = { BASE: '基础策略', COMPOSITE: '组合策略', DOMAIN_STRATEGY: '领域策略', PORTFOLIO: '投资组合' }
const versionKinds: Record<string, string> = {
  formula: '公式', profile: '参数 Profile', reference_model: '参考模型', fixed_one_lot_policy: '固定一手政策',
  account_policy: '账户政策', risk_policy: '风险政策', quote_policy: '报价政策', portfolio_policy: '组合政策',
  pattern_engine: '形态引擎', lecture_profile: '课程标注规则', flow_profile: '归一分时探针',
}
const recordKinds: Record<string, string> = { signal: '观察信号', risk: '风险记录', order: '模拟委托', fill: '模拟成交' }

type Facts = Record<string, unknown>

const route = useRoute()
const router = useRouter()
const tabs = { overview: '策略总览', detail: '策略详情', signals: '信号记录', trades: '参考交易', versions: '版本与验证' } as const
const sections = { summary: '策略概览', logic: '策略逻辑', scope: '品种与周期', runtime: '运行状态',
  signals: '信号记录', performance: '策略表现', versions: '版本与证据' } as const
type Tab = keyof typeof tabs
type Section = keyof typeof sections
const family = ref<StrategyDomain | ''>('')
const search = ref('')
const signalType = ref('')
const tradeStatus = ref('')
const versionTab = ref<'identity' | 'validation' | 'candidate'>('identity')
const activeTab = computed(() => Object.keys(tabs).find(key => key === route.query.tab) as Tab | undefined
  ?? (route.params.strategyId ? 'detail' : 'overview'))
const section = computed(() => Object.keys(sections).find(key => key === route.query.section) as Section | undefined ?? 'summary')
const view = computed(() => activeTab.value === 'detail' ? section.value : activeTab.value)
type TradeArchive = { since: string; through: string; snapshot: string; cursor?: string }
const activeDialog = shallowRef<{ kind: 'action' | 'hint' | 'trade' | 'simulation' | 'diagnostic'; record: Facts; archive?: TradeArchive }>()
const dialogOpen = computed({ get: () => !!activeDialog.value, set: (value: boolean) => { if (!value) activeDialog.value = undefined } })
function nameOf(item: StrategyDefinition) {
  if (item.domain === 'newow') return `牛哇${item.name}`
  if (item.domain === 'subing') return '苏冰独立量化'
  return item.name
}
const simAccounts = shallowRef<SimulationWorkspace['accounts']>()
const simUnavailable = ref(false)
function domainOf(item: StrategyDefinition) { return domains.find(domain => domain.id === item.domain)! }
function resultOf(item: StrategyDefinition) {
  return item.strategy_id === 'luyao_mechanical' ? '原生历史回测' : domainOf(item).result
}
function kindOf(item: StrategyDefinition) { return item.lifecycle === 'RESEARCH' ? '历史研究' : kinds[item.kind] ?? item.kind }

const items = shallowRef<StrategyDefinition[]>([])
const componentVersion = ref('')
const runtime = shallowRef<Partial<Record<StrategyDomain, StrategyProjection>>>({})
const error = ref(false)
const refreshing = ref(false)
const selectedId = computed(() => String(route.params.strategyId ?? ''))
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  return items.value.filter(item => (!family.value || item.domain === family.value)
    && [nameOf(item), item.strategy_id, domainOf(item).label].some(value => value.toLowerCase().includes(query)))
})
const selected = computed(() => {
  const explicit = items.value.find(item => item.strategy_id === selectedId.value)
  if (activeTab.value === 'overview' && (family.value || search.value.trim())) {
    return explicit && filtered.value.includes(explicit) ? explicit : filtered.value[0]
  }
  return selectedId.value ? explicit : items.value[0]
})
function locationFor(tab: Tab, item = selected.value, sub?: Section) {
  const keepSelection = item?.strategy_id === selected.value?.strategy_id && item?.domain === 'newow'
  return { name: 'strategies', params: { strategyId: item?.strategy_id ?? '' }, query: {
    tab, section: sub, product: keepSelection ? route.query.product : undefined,
    frequency: keepSelection ? route.query.frequency : undefined,
  } }
}
function changeStrategy(event: Event) {
  const item = items.value.find(value => value.strategy_id === (event.target as HTMLSelectElement).value)
  if (item) void router.push(locationFor(activeTab.value, item, section.value))
}
function changeScope(key: 'product' | 'frequency', event: Event) {
  const value = (event.target as HTMLSelectElement).value
  // Only a deliberate period change may reset an incompatible symbol. Invalid URLs stay unselected.
  const keep = detail.value?.capability?.[value]?.includes(product.value)
  void router.push({ query: { ...route.query, [key]: value, ...(key === 'frequency' ? { product: keep ? product.value : undefined } : {}) } })
}
const detail = shallowRef<StrategyDetail>()
const detailError = ref(false)
const bindings = shallowRef<StrategyProjection>()
const evidence = shallowRef<StrategyProjection>()
const frequencies = computed(() => Object.keys(detail.value?.capability ?? {}))
const frequency = computed(() => {
  const requested = route.query.frequency
  if (selected.value?.domain === 'newow' && requested !== undefined)
    return typeof requested === 'string' && frequencies.value.includes(requested) ? requested : ''
  return frequencies.value.includes('1d') ? '1d' : frequencies.value[0] ?? ''
})
const products = computed(() => (detail.value?.capability?.[frequency.value] ?? []).filter(symbol => !isRetiredProduct(symbol)))
const product = computed(() => {
  const requested = route.query.product
  if (selected.value?.domain === 'newow' && requested !== undefined)
    return typeof requested === 'string' && products.value.includes(requested) ? requested : ''
  return products.value.includes('jm') ? 'jm' : products.value[0] ?? ''
})
const currentRuntime = computed(() => selected.value && runtime.value[selected.value.domain])
const references = computed(() => [
  ...(detail.value?.references ?? []),
  ...(Array.isArray(bindings.value?.references) ? bindings.value.references as VersionReference[] : []),
])
const backtestQuery = computed(() => {
  function uniqueReference(kind: string) {
    const versions = new Set(references.value.filter(item => item.kind === kind).map(item => item.value))
    return versions.size === 1 ? versions.values().next().value : undefined
  }
  const item = selected.value
  if (item?.domain === 'newow' || item?.strategy_id === 'luyao_mechanical') {
    const mechanical = item.strategy_id === 'luyao_mechanical'
    return { view: 'new', strategy: item.strategy_id, product: mechanical ? 'jm' : product.value,
      frequency: mechanical ? '30m' : frequency.value,
      ...(mechanical ? { formula_version: uniqueReference('formula'), profile_id: uniqueReference('profile') } : {}) }
  }
  return {
    view: 'config', strategy: selected.value?.strategy_id,
    formula_version: uniqueReference('formula'), profile_id: uniqueReference('profile'),
  }
})
const selection = computed(() => selected.value?.domain === 'newow' && product.value && frequency.value
  ? { product: product.value, frequency: frequency.value } : undefined)
const htdyProduct = computed(() => {
  const symbol = lastWorkstationChartIdentity()?.symbol
  return symbol && !isRetiredProduct(symbol) ? symbol : 'jm'
})
const observationOnly = computed(() => detail.value?.capability_version === 'canonical_recompute')
const selectedChart = computed(() => {
  const item = selected.value
  if (item?.domain === 'htdy') return workstationChartLink({ view: 'htdy', symbol: htdyProduct.value,
    frequency: '60m', seriesKind: 'actual_dominant' })
  const period = NEWOW_FREQUENCIES.find(value => value === frequency.value)
  if (item?.domain !== 'newow' || !period || !product.value) return null
  const dual = item.owner_key === 'dual_fusion'
  const strategy = dual ? 'trend' : NEWOW_STRATEGIES.find(key => key === item.owner_key)
  if (!strategy) return null
  return workstationChartLink({ view: 'newow', seriesKind: 'actual_dominant', symbol: product.value, frequency: period,
    strategy, newowMode: dual ? 'dual' : undefined, newowSource: 'after-market' })
})
const lifecycleLabels: Record<string, string> = { ACTIVE: '已收录', RESEARCH: '研究策略' }
const lifecycle = computed(() => selected.value && (lifecycleLabels[selected.value.lifecycle] ?? selected.value.lifecycle))

const refreshEpoch = ref(0)
let directoryRequest: AbortController | undefined
async function refresh() {
  directoryRequest?.abort()
  const controller = new AbortController()
  directoryRequest = controller
  refreshing.value = true
  error.value = false
  runtime.value = {}
  refreshEpoch.value += 1
  const directory = readStrategies(controller.signal).then((value) => {
    if (controller.signal.aborted) return
    items.value = value.items
    componentVersion.value = value.version
  }, () => {
    if (!controller.signal.aborted) error.value = true
  })
  const sources = readStrategyRuntime(controller.signal).then((value) => {
    if (!controller.signal.aborted) runtime.value = value.domains
  }, () => {
    if (!controller.signal.aborted) runtime.value = Object.fromEntries(domains.map(domain => [domain.id, failed()]))
  })
  await Promise.all([directory, sources])
  if (!controller.signal.aborted) refreshing.value = false
}

watch([selected, refreshEpoch], async ([item], _, onCleanup) => {
  detail.value = undefined
  detailError.value = false
  if (!item) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const value = await readStrategyDetail(item.strategy_id, controller.signal)
    if (controller.signal.aborted) return
    detail.value = value
  } catch {
    if (!controller.signal.aborted) detailError.value = true
  }
}, { flush: 'sync' })

watch([() => detail.value?.strategy.strategy_id, product, frequency], ([id], _, onCleanup) => {
  bindings.value = undefined
  evidence.value = undefined
  signalType.value = ''
  tradeStatus.value = ''
  activeDialog.value = undefined
  if (!id || id !== selected.value?.strategy_id || !detail.value?.capability || (selected.value.domain === 'newow' && !selection.value)) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  const params = selection.value
  void (async () => {
    for (const resource of ['evidence', 'bindings'] as const) {
      if (controller.signal.aborted) return
      const value = await readWithBusyRetry(() => readStrategyProjection(id, resource, controller.signal, params), controller.signal)
      if (!controller.signal.aborted) (resource === 'bindings' ? bindings : evidence).value = value
    }
  })()
}, { flush: 'sync' })

watch(view, () => { activeDialog.value = undefined })
onScopeDispose(() => directoryRequest?.abort())
void refresh()

async function readWithBusyRetry(read: () => Promise<StrategyProjection>, signal: AbortSignal) {
  let value = await read().catch(failed)
  for (const delay of [120, 280, 600, 1000]) {
    if (signal.aborted || value.diagnostic !== 'SOURCE_BUSY') break
    await new Promise<void>(resolve => window.setTimeout(resolve, delay))
    if (signal.aborted) break
    value = await read().catch(failed)
  }
  return value
}
function failed(): StrategyProjection {
  return { source: '策略中心 API', status: 'UNAVAILABLE', diagnostic: 'READ_FAILED' }
}
function statusOf(value?: StrategyProjection) { return value ? statuses[value.status] ?? value.status : '读取中' }
function asFacts(value: unknown): Facts {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Facts : {}
}
function rows(value: unknown): Facts[] { return Array.isArray(value) ? value.map(asFacts) : [] }
function text(value: unknown): string {
  if (value === true) return '是'
  if (value === false) return '否'
  if (Array.isArray(value)) return value.map(text).join(' / ') || '—'
  return typeof value === 'number' || typeof value === 'string' ? String(value) : '—'
}
function at(value: unknown) { return formatBeijingInstant(typeof value === 'string' ? value : null) }

function tradeEndpointLink(record: Facts, leg: 'entry' | 'exit') {
  const source = asFacts(evidence.value?.result)
  const archive = activeDialog.value?.archive
  const snapshot = archive?.snapshot ?? evidence.value?.trade_snapshot
  const period = NEWOW_FREQUENCIES.find(value => value === frequency.value)
  const contract = record.physical_contract
  const end = record[leg + '_bar_end']
  const day = record[leg + '_trading_day']
  if (!['OPEN', 'CLOSED'].includes(String(record.status)) || !period || !product.value || typeof contract !== 'string' || typeof end !== 'string'
    || typeof day !== 'string' || !record[leg + '_action_id'] || (leg === 'exit' && record.status !== 'CLOSED')
    || typeof record.reference_trade_id !== 'string' || typeof source.stream_id !== 'string'
    || typeof source.cutoff !== 'string' || typeof source.through !== 'string'
    || typeof snapshot !== 'string') return undefined
  const chart = workstationChartLink({ view: 'free', seriesKind: 'contract', symbol: product.value,
    contract, frequency: period, focusBarEnd: end })
  return { ...chart, query: { ...chart.query, ref_stream: source.stream_id, ref_trade: record.reference_trade_id,
    ref_leg: leg, ref_through: archive?.through ?? source.through, ref_cutoff: source.cutoff, ref_snapshot: snapshot,
    ref_day: day, ref_since: archive?.since, ref_cursor: archive?.cursor } }
}

const runtimeFacts = computed(() => [
  ['领域状态', currentRuntime.value?.domain_status],
  ['部署版本', currentRuntime.value?.deployment],
  ['绑定授权', asFacts(currentRuntime.value?.authorization).status],
  ['独立副图归档', asFacts(currentRuntime.value?.diagnostics).indicator_archive],
  ['未归档窗口数', asFacts(currentRuntime.value?.diagnostics).indicator_archive_unavailable],
  ['Canonical 计算', asFacts(currentRuntime.value?.diagnostics).canonical_compute],
  ['心跳原始状态', currentRuntime.value?.heartbeat_status],
  ['最近心跳', currentRuntime.value?.heartbeat_at ? at(currentRuntime.value.heartbeat_at) : null],
  ['水位', typeof currentRuntime.value?.watermark === 'string' ? at(currentRuntime.value.watermark) : null],
  ['部署代次', currentRuntime.value?.generation],
  ['Run', currentRuntime.value?.run_id],
  ['Journal 序号', currentRuntime.value?.sequence],
  ['原生读回', currentRuntime.value?.readback_status],
  ['读回时间', currentRuntime.value?.readback_at ? at(currentRuntime.value.readback_at) : null],
].filter(([, value]) => value != null))
const sourceGaps = computed(() => rows(asFacts(currentRuntime.value?.diagnostics).missing_observations))
const trades = computed(() => rows(evidence.value?.reference_trades))
const tradeStates: Record<string, string> = { OPEN: '持有中', CLOSED: '已关闭', ROLLOVER_INTERRUPTED: '换月中断', DATA_INTERRUPTED: '数据中断', OBSERVATION_INTERRUPTED: '观察中断' }
const actionLabels: Record<string, string> = { BUILD: '建仓', HOLD: '持有', REDUCE: '减仓', CLEAR: '清仓', FLAT: '空仓' }
const signals = computed(() => [
  ...rows(evidence.value?.actions).map(record => ({ kind: 'action' as const, record, time: record.bar_end })),
  ...rows(evidence.value?.hints).map(record => ({ kind: 'hint' as const, record, time: record.bar_end })),
  ...rows(asFacts(evidence.value?.records).signal).map(record => ({ kind: 'simulation' as const, record, time: record.at })),
].sort((a, b) => Date.parse(text(b.time)) - Date.parse(text(a.time))))
const shownSignals = computed(() => signals.value.filter(item => !signalType.value || item.kind === signalType.value))
function signalName(record: Facts) {
  const key = text(record.action ?? record.kind ?? record.label ?? record.quantity_effect)
  return actionLabels[key] ?? key
}
function pairedTrades(point: Facts) {
  const key = point.signal_id ?? point.source_signal_id
  if (typeof key !== 'string' || !key) return []
  return trades.value.filter(trade => trade.physical_contract === point.physical_contract
    && trade.calculation_segment_id && trade.calculation_segment_id === point.calculation_segment_id
    && (trade.entry_signal_id === key || trade.exit_signal_id === key
      || trade.entry_action_id === key || trade.exit_action_id === key
      || trade.entry_action_id === `${key}:open` || trade.exit_action_id === `${key}:close`))
}
const returnFormatter = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2, signDisplay: 'exceptZero' })
function referenceReturn(value: unknown) {
  return (typeof value === 'string' && value.trim() || typeof value === 'number') && Number.isFinite(Number(value))
    ? returnFormatter.format(Number(value) / 100) : '—'
}
const evidenceTitle = computed(() => selected.value ? resultOf(selected.value) : '')
const resultSource = computed(() => asFacts(evidence.value?.result))
const historySource = computed(() => {
  const source = resultSource.value
  if (selected.value?.domain !== 'newow' || typeof source.stream_id !== 'string' ||
    typeof source.revision_id !== 'string' || typeof source.seq !== 'number' ||
    !isRecordingTradingDay(source.since) || !isRecordingTradingDay(source.through) ||
    typeof source.cutoff !== 'string' || !Number.isFinite(Date.parse(source.cutoff))) return
  return source as unknown as MarketAfterCloseReference
})
const graphSource = computed(() => {
  const { stream_id, cutoff, through } = resultSource.value
  const snapshot = evidence.value?.trade_snapshot
  const period = NEWOW_FREQUENCIES.find(value => value === frequency.value)
  const owner = selected.value?.owner_key
  if (!period || !owner || !product.value || evidence.value?.presentation_status !== 'saved' ||
      typeof stream_id !== 'string' || typeof snapshot !== 'string' || typeof through !== 'string' ||
      typeof cutoff !== 'string' || !Number.isFinite(Date.parse(cutoff))) return
  return { streamId: stream_id, cutoff, through, snapshot, product: product.value, frequency: period, owner,
    frames: Array.isArray(evidence.value.chart_frames) ? evidence.value.chart_frames as MarketAfterCloseFrame[] : undefined }
})
const paperPerformance = computed(() => asFacts(evidence.value?.performance))
function exactAmount(value: unknown) {
  return formatDecimalText(typeof value === 'string' ? value : null, { grouping: true, maximumFractionDigits: 2 })
}
const versionStream = computed(() => {
  const code = asFacts(bindings.value?.historical).strategy_code
  return typeof code === 'string' && product.value && frequency.value
    ? { code, product: product.value, frequency: frequency.value } : undefined
})
const dependencies = shallowRef<{ key: string; evidence?: StrategyProjection }[]>([])
watch([() => selected.value?.strategy_id, selection, view, refreshEpoch], ([id, params, panel], _, onCleanup) => {
  const keys = selected.value?.dependencies ?? []
  dependencies.value = []
  if (observationOnly.value || !id || detail.value?.strategy.strategy_id !== id || !keys.length || !params
      || !['summary', 'logic'].includes(panel)) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  dependencies.value = keys.map(key => ({ key }))
  void (async () => {
    for (const key of keys) {
      if (controller.signal.aborted) return
      const projection = await readWithBusyRetry(() => readStrategyProjection(key, 'evidence', controller.signal, params), controller.signal)
      if (controller.signal.aborted) return
      dependencies.value = dependencies.value.map(input => input.key === key ? { key, evidence: projection } : input)
    }
  })()
})
function dependencyName(key: string) {
  const item = items.value.find(value => value.strategy_id === key)
  return item ? nameOf(item) : key
}
function archiveFrames(value?: StrategyProjection) {
  return Array.isArray(value?.chart_frames) ? value.chart_frames as MarketAfterCloseFrame[] : undefined
}
const dependencyFrames = computed(() => dependencies.value.map(input => ({
  name: dependencyName(input.key), frames: archiveFrames(input.evidence),
})))
function latestAction(value?: StrategyProjection) {
  const action = rows(value?.actions).at(-1)
  return action ? `${signalName(action)} · ${at(action.bar_end)}` : value ? '该窗口无动作记录' : '正在读取'
}
watch(() => [selected.value?.strategy_id, view.value], async (_, __, cleanup) => {
  simAccounts.value = undefined
  simUnavailable.value = false
  if (view.value !== 'runtime' || !['htdy', 'subing'].includes(selected.value?.domain ?? '')) return
  const ctl = new AbortController()
  cleanup(() => ctl.abort())
  try {
    const info = await readSimulationWorkspace(ctl.signal)
    if (!ctl.signal.aborted) simAccounts.value = info.accounts
  } catch {
    if (!ctl.signal.aborted) simUnavailable.value = true
  }
}, { immediate: true })
</script>

<template>
  <div class="strategy-center">
    <main>
      <header class="heading">
        <div><h1>策略中心</h1><small v-if="componentVersion">v{{ componentVersion }}</small></div>
        <button type="button" :disabled="refreshing" @click="refresh">{{ refreshing ? '正在读取' : '刷新' }}</button>
      </header>
      <p v-if="error" role="alert">策略目录读取失败</p>
      <p v-if="detail?.capability && selected?.domain === 'newow' && !selection" role="alert">该品种与周期未开放观察，请重新选择。回测资格独立核验。</p>
      <nav class="center-tabs" aria-label="策略中心页面">
        <RouterLink v-for="(label, tab) in tabs" v-show="tab !== 'trades' || !observationOnly" :key="tab" :to="locationFor(tab)" :aria-current="activeTab === tab ? 'page' : undefined">{{ label }}</RouterLink>
      </nav>
      <div v-if="activeTab === 'overview'" class="overview">
        <section class="directory strategy-panel" aria-label="策略目录">
          <header class="panel-heading"><h2>策略目录 <small>{{ filtered.length }}</small></h2></header>
          <div class="directory-controls">
            <div class="segmented" aria-label="策略家族">
              <button type="button" :aria-pressed="!family" @click="family = ''">全部</button>
              <button v-for="domain in domains" :key="domain.id" type="button" :aria-pressed="family === domain.id" @click="family = domain.id">{{ domain.label }}</button>
            </div>
            <input v-model="search" type="search" aria-label="搜索策略" placeholder="搜索策略名或代码">
          </div>
          <div v-if="filtered.length" class="table-scroll">
            <table>
              <thead><tr><th scope="col">策略名称</th><th scope="col">适用范围</th><th scope="col">结果口径</th><th scope="col">运行读回</th></tr></thead>
              <tbody>
                <tr v-for="item in filtered" :key="item.strategy_id" :class="{ chosen: selected === item }">
                  <th scope="row"><RouterLink :to="locationFor('overview', item)" :aria-current="selected === item ? 'true' : undefined">{{ nameOf(item) }}</RouterLink><small>{{ kindOf(item) }}</small></th>
                  <td>{{ item.strategy_id === 'luyao_mechanical' ? 'JM · 30m' : domainOf(item).scope }}</td>
                  <td>{{ resultOf(item) }}</td>
                  <td><span class="status">{{ statusOf(runtime[item.domain]) }}</span><small v-if="runtime[item.domain]?.source_as_of">{{ at(runtime[item.domain]?.source_as_of) }}</small></td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="placeholder">{{ items.length ? '没有符合筛选条件的策略' : refreshing ? '正在读取策略目录' : '暂无策略目录' }}</p>
        </section>
        <section v-if="selected" class="strategy-panel summary" aria-label="当前策略">
          <header class="panel-heading">
            <div><small>当前策略</small><h2>{{ nameOf(selected) }}</h2><code>{{ selected.strategy_id }}</code></div>
            <span class="status">{{ kindOf(selected) }}</span>
          </header>
          <StrategyReferencePreview v-if="graphSource" :source="graphSource" @action="activeDialog = { kind: 'action', record: $event }" />
          <div class="summary-body">
            <p>{{ selected.description }}</p>
            <dl><dt>结果来源</dt><dd>{{ evidenceTitle }}</dd>
              <dt>适用范围</dt><dd>{{ frequencies.join(' / ') || (detailError ? '读取失败' : '待来源确认') }}</dd>
              <dt>{{ domainOf(selected).label }}运行读回</dt><dd>{{ statusOf(currentRuntime) }}</dd>
              <dt v-if="currentRuntime?.source_as_of">读回时间</dt><dd v-if="currentRuntime?.source_as_of">{{ at(currentRuntime.source_as_of) }}</dd>
              <dt>最近结果</dt><dd>{{ evidence ? statusOf(evidence) : detailError ? '详情读取失败' : selection || selected.domain !== 'newow' ? '读取中' : '请选择品种和周期' }} <code v-if="evidence?.diagnostic">{{ evidence.diagnostic }}</code></dd>
            </dl>
            <div v-if="selected.domain === 'newow' && frequencies.length" class="selection">
              <label>周期 <select :value="frequency" @change="changeScope('frequency', $event)"><option v-if="!frequency" value="" disabled>请选择周期</option><option v-for="period in frequencies" :key="period">{{ period }}</option></select></label>
              <label>品种 <select :value="product" @change="changeScope('product', $event)"><option v-if="!product" value="" disabled>请选择品种</option><option v-for="symbol in products" :key="symbol" :value="symbol">{{ symbol.toUpperCase() }}</option></select></label>
            </div>
            <RouterLink v-if="selectedChart" :to="selectedChart">打开观察主图</RouterLink>
            <RouterLink class="primary-link" :to="locationFor('detail')">查看策略详情 →</RouterLink>
          </div>
        </section>
        <section v-if="selected" class="strategy-panel recent">
          <template v-if="observationOnly">
            <h2>策略动作</h2>
            <p>按品种和周期打开主图查看复算标记。盘后仅归档独立指标。</p>
            <RouterLink v-if="selectedChart" :to="selectedChart">查看 {{ product.toUpperCase() }} · {{ frequency }} 历史观察</RouterLink>
          </template>
          <template v-else>
          <header class="panel-heading"><h2>最近信号</h2><RouterLink :to="locationFor('signals')">查看信号记录 →</RouterLink></header>
          <ul v-if="signals.length" class="event-list">
            <li v-for="(signal, index) in signals.slice(0, 2)" :key="index">
              <span>{{ at(signal.time) }}</span><span>{{ signalName(signal.record) }}</span>
              <button class="text-button" type="button" @click="activeDialog = signal">查看依据</button>
            </li>
          </ul>
          <p v-else class="placeholder">{{ evidence ? (evidence.presentation_status === 'saved' ? '当前窗口暂无信号' : statusOf(evidence)) : '暂无信号读回' }}</p>
          </template>
        </section>
      </div>
      <article v-else-if="selected" aria-label="策略详情">
        <div class="selection strategy-selection">
          <label>策略 <select :value="selected.strategy_id" @change="changeStrategy"><option v-for="item in items" :key="item.strategy_id" :value="item.strategy_id">{{ nameOf(item) }}</option></select></label>
          <template v-if="selected.domain === 'newow' && frequencies.length">
            <label>周期 <select :value="frequency" @change="changeScope('frequency', $event)"><option v-if="!frequency" value="" disabled>请选择周期</option><option v-for="period in frequencies" :key="period">{{ period }}</option></select></label>
            <label>品种 <select :value="product" @change="changeScope('product', $event)"><option v-if="!product" value="" disabled>请选择品种</option><option v-for="symbol in products" :key="symbol" :value="symbol">{{ symbol.toUpperCase() }}</option></select></label>
          </template>
        </div>
        <nav v-if="activeTab === 'detail'" class="detail-tabs segmented" aria-label="策略详情分区">
          <RouterLink v-for="(label, key) in sections" :key="key" :to="locationFor('detail', selected, key)" :aria-current="section === key ? 'page' : undefined">{{ label }}</RouterLink>
        </nav>
          <header v-if="view === 'summary'" class="detail-heading">
            <div><h2>{{ nameOf(selected) }}</h2><p>{{ selected.description }}</p><code>{{ selected.strategy_id }}</code></div>
            <div class="strategy-links">
              <span>{{ lifecycle }}</span>
              <RouterLink v-if="selectedChart" :to="selectedChart">查看 {{ (selected.domain === 'htdy' ? htdyProduct : product).toUpperCase() }} · {{ frequency }} 主图</RouterLink>
              <template v-if="selected.strategy_id === 'luyao_price_action'">
                <RouterLink :to="{ name: 'backtests', query: { view: 'luyao-blind' } }">路遥盲标回放</RouterLink>
                <RouterLink :to="{ name: 'backtests', query: { view: 'luyao-pair' } }">触发与收盘配对盲评</RouterLink>
                <RouterLink :to="locationFor('detail', selected, 'logic')">查看路遥研究规则</RouterLink>
              </template>
              <template v-else-if="selected.domain === 'subing'">
                <RouterLink to="/research/subing-decision?mode=history">独立历史回放</RouterLink>
                <RouterLink to="/research/subing-decision">共享 Paper</RouterLink>
              </template>
              <RouterLink v-else-if="selected.domain === 'htdy'" :to="locationFor('detail', selected, 'runtime')">查看模拟绑定证据</RouterLink>
              <RouterLink v-else-if="selected.domain !== 'newow' || selectedChart" :to="{ name: 'backtests', query: backtestQuery }">查看回测资格与配置</RouterLink>
            </div>
          </header>
          <p v-if="detailError" role="alert">策略详情读取失败</p>
          <p v-else-if="!detail" class="placeholder">正在读取策略详情</p>
          <section v-if="detail && (view === 'scope' || view === 'logic')">
            <h3>{{ view === 'scope' ? '支持范围' : '策略逻辑' }}</h3>
            <p>{{ selected.description }}</p>
            <p v-if="detail.input_requirements?.length">输入要求 · {{ detail.input_requirements.join(' / ') }}</p>
            <ul v-if="view === 'logic' && detail.research_notes?.length">
              <li v-for="note in detail.research_notes" :key="note">{{ note }}</li>
            </ul>
            <StrategyLogicEvidence v-if="view === 'logic' && selected.domain === 'newow' && !observationOnly" :frames="archiveFrames(evidence)"
              :inputs="dependencyFrames" @action="record => activeDialog = { kind: 'action', record }" />
            <p class="source">{{ detail.source }} <code v-if="detail.capability_version">{{ detail.capability_version }}</code></p>
            <p v-if="detail.status">{{ statusOf(detail as StrategyProjection) }} · {{ detail.diagnostic }}</p>
            <p v-else>{{ frequencies.join(' / ') }}</p>
            <p v-if="view === 'logic' && selected.dependencies.length && !observationOnly"><RouterLink :to="locationFor('trades')">查看融合参考交易</RouterLink></p>
            <p v-if="selected.domain === 'htdy'">原始公式有重绘风险。60m 主图仅供回看，模拟决策保留当时首次确认的信号。</p>
            <p v-if="selected.domain === 'bd' || selected.strategy_id === 'luyao_mechanical'">支持品种 · {{ detail.capability?.['30m']?.join(' / ').toUpperCase() }}</p>
            <p v-if="view === 'scope' && selected.strategy_id === 'luyao_price_action'">品种资格尚待逐项验证。</p>
            <p v-if="detail.policy">支持品种 · {{ text(detail.policy.products) }}</p>
            <p v-if="detail.policy">初始资金 {{ detail.policy.initial_cash }} · 每品种 {{ detail.policy.max_lots }} 手 · 单笔预算 {{ detail.policy.trade_loss_budget }} · 日亏预算 {{ detail.policy.daily_loss_budget }} · 保证金比例 {{ detail.policy.margin_fraction }}</p>
            <p v-if="selected.domain === 'newow' && products.length">当前周期支持 {{ products.length }} 个品种 · {{ products.map(value => value.toUpperCase()).join(' / ') }}</p>
          </section>

          <section v-if="detail && view === 'versions'">
            <h3>版本与验证</h3>
            <div class="segmented version-controls">
              <button type="button" :aria-pressed="versionTab === 'identity'" @click="versionTab = 'identity'">版本身份</button>
              <button type="button" :aria-pressed="versionTab === 'validation'" @click="versionTab = 'validation'">验证记录</button>
              <button type="button" :aria-pressed="versionTab === 'candidate'" @click="versionTab = 'candidate'">候选记录</button>
            </div>
            <template v-if="versionTab === 'identity'">
            <dl v-if="references.length">
              <template v-for="item in references" :key="item.kind + item.value + item.source">
                <dt>{{ versionKinds[item.kind] ?? item.kind }}</dt><dd><code>{{ item.value }}</code><small>{{ item.source }}</small></dd>
              </template>
            </dl>
              <p v-else>暂无可读的公式、参数或政策版本。</p>
              <StrategyVersionHistory :strategy="selected.strategy_id" :references="references"
                :kinds="versionKinds" :stream="versionStream" />
            </template>
            <template v-else>
              <StrategyResearchRecords :key="selected.strategy_id + versionTab" :strategy="selected.strategy_id" :view="versionTab" />
              <div v-if="versionTab === 'validation'">
                <h4>Paper 记录</h4>
                <p v-if="selected.domain === 'subing' && typeof evidence?.run_id === 'string'">
                  Paper Run <code>{{ evidence.run_id }}</code> · 序号 {{ text(evidence.sequence) }} · {{ at(evidence.source_as_of) }}
                  <RouterLink to="/research/subing-decision">查看共享模型运行</RouterLink>
                </p>
                <p v-else>当前来源暂无 Paper 验证记录。</p>
              </div>
            </template>
          </section>

          <section v-if="view === 'runtime'">
            <h3>运行与授权</h3>
            <p>{{ statusOf(currentRuntime) }} <code v-if="currentRuntime?.diagnostic">{{ currentRuntime.diagnostic }}</code></p>
            <p v-if="currentRuntime" class="source">{{ currentRuntime.source }} · {{ at(currentRuntime.source_as_of) }}</p>
            <dl>
              <template v-for="[label, value] in runtimeFacts" :key="String(label)"><dt>{{ label }}</dt><dd>{{ text(value) }}</dd></template>
              <template v-if="selected.domain === 'htdy'"><dt>开仓权限</dt><dd>{{ text(asFacts(currentRuntime?.authorization).opening_enabled) }}</dd></template>
              <template v-if="selected.domain === 'subing'"><dt>自动下单</dt><dd>{{ text(asFacts(currentRuntime?.authorization).auto_order) }}</dd></template>
            </dl>
            <ul v-if="sourceGaps.length">
              <li v-for="(gap, index) in sourceGaps" :key="index">{{ gap.product }} {{ gap.frequency }} · 缺 {{ gap.count }} 根 · {{ at(gap.first_missing_at) }}</li>
            </ul>
          </section>

          <section v-if="!observationOnly && detail?.capability && selected.lifecycle !== 'RESEARCH' && view === 'runtime'">
            <h3>已登记绑定</h3>
            <p>{{ statusOf(bindings) }} <code v-if="bindings?.diagnostic">{{ bindings.diagnostic }}</code></p>
            <p v-if="bindings" class="source">{{ bindings.source }} · {{ at(bindings.source_as_of ?? bindings.read_at) }}</p>
            <template v-if="selected.domain === 'newow'">
              <p v-for="stream in [...(bindings?.historical ? [asFacts(bindings.historical)] : []), ...rows(bindings?.forward)]" :key="String(stream.stream_id)">
                {{ stream.recording_mode }} · {{ stream.health }} · <code>{{ stream.stream_id }}</code>
              </p>
            </template>
            <template v-if="['htdy', 'subing'].includes(selected.domain)">
              <p v-if="simUnavailable">SimNow 执行证据暂不可用</p>
              <p v-else-if="simAccounts?.length === 0">尚无 SimNow 账户证据</p>
              <p v-for="account in simAccounts" :key="account.alias">
                <RouterLink :to="{ name: 'simulations', query: { view: 'deployments', account: account.alias } }">SimNow · {{ account.alias }}</RouterLink>
                · {{ pilotLabel(account.pilot?.strategies.includes(selected.strategy_id) ? account.pilot.status : account.status) }}
                <template v-if="account.pilot?.strategies.includes(selected.strategy_id)"> · {{ account.pilot.contract }} · {{ at(account.pilot.observed_at) }}</template>
              </p>
            </template>
            <p v-if="selected.domain === 'subing' && bindings?.run_id">共享成员 · {{ text(bindings.products) }}</p>
          </section>

          <section v-if="observationOnly && ['summary', 'signals', 'trades', 'performance'].includes(view)">
            <h3>历史观察</h3>
            <p>主图按已完成行情复算，原参考交易已停用。成交与收益请核对对应回测记录。</p>
            <RouterLink v-if="selectedChart" :to="selectedChart">查看 {{ product.toUpperCase() }} · {{ frequency }} 策略状态与动作</RouterLink>
          </section>
          <section v-else-if="detail && (view === 'summary' || view === 'signals' || view === 'trades' || view === 'performance')">
            <h3>{{ view === 'signals' ? '信号记录' : view === 'trades' ? '参考交易' : evidenceTitle }}</h3>
            <p>{{ statusOf(evidence) }} <code v-if="evidence?.diagnostic">{{ evidence.diagnostic }}</code></p>
            <p v-if="evidence" class="source">{{ evidence.source }} · {{ at(evidence.source_as_of) }}</p>
            <StrategyArchiveHistory v-if="historySource && (view === 'signals' || view === 'trades' || view === 'performance')"
              :source="historySource" :mode="view" :states="tradeStates"
              @signal="(kind, record) => activeDialog = { kind, record }"
              @trade="(record, archive) => activeDialog = { kind: 'trade', record, archive }" />
            <template v-if="view === 'signals'">
              <label v-if="selected.domain === 'newow'" class="selection">记录类别
                <select v-model="signalType"><option value="">全部</option><option value="action">策略动作</option><option value="hint">辅助提示</option></select>
              </label>
              <div v-if="shownSignals.length" class="table-scroll">
                <table><thead><tr><th scope="col">北京时间</th><th scope="col">物理合约</th><th scope="col">类别</th><th scope="col">记录</th><th scope="col">快照</th></tr></thead><tbody>
                  <tr v-for="(signal, index) in shownSignals" :key="index">
                    <td>{{ at(signal.time) }}</td><td>{{ text(signal.record.physical_contract ?? signal.record.contract) }}</td>
                    <td>{{ signal.kind === 'hint' ? '辅助提示' : signal.kind === 'simulation' ? '观察信号' : '策略动作' }}</td>
                    <td>{{ signalName(signal.record) }}</td><td><button type="button" class="text-button" @click="activeDialog = signal">查看依据</button></td>
                  </tr>
                </tbody></table>
              </div>
              <p v-else-if="evidence">{{ evidence.presentation_status === 'not_materialized' ? '该窗口缺少归档图表证据' : '当前筛选下无可展示的信号' }}</p>
              <p v-if="selected.domain === 'subing'" class="source">品种的最近决策可在策略表现中查看。</p>
            </template>
            <template v-else-if="view === 'trades' && selected.domain !== 'newow'">
              <p>此策略的结果来源为{{ evidenceTitle }}。<RouterLink :to="locationFor('detail', selected, 'performance')">查看策略表现</RouterLink></p>
            </template>
            <template v-else-if="selected.domain === 'newow'">
              <div v-if="view === 'summary' && selected.dependencies.length" class="result-grid">
                <div v-for="input in dependencies" :key="input.key"><h4>{{ dependencyName(input.key) }}</h4><p>{{ statusOf(input.evidence) }} · {{ latestAction(input.evidence) }}</p></div>
                <div><h4>融合结果</h4><p>{{ statusOf(evidence) }} · {{ latestAction(evidence) }}</p></div>
              </div>
              <StrategyReferencePreview v-if="view === 'summary' && graphSource" :source="graphSource" @action="activeDialog = { kind: 'action', record: $event }" />
              <p v-if="evidence?.current_publication === 'NOT_PUBLISHED'">当前盘后凭证尚无已发布结果</p>
              <p v-if="evidence?.current_publication === 'UNAVAILABLE'">当前盘后结果待核验 <code>{{ evidence.current_diagnostic }}</code></p>
              <template v-if="evidence && ['PUBLISHED', 'HISTORICAL_RESULT'].includes(evidence.status)">
                <p class="source">交易日 {{ text(evidence.action_trading_day) }} · 截至 {{ at(evidence.trade_cutoff) }} · 修订 <code>{{ resultSource.revision_id }}</code> · 序号 {{ resultSource.seq }}</p>
                <p v-if="resultSource.receipt" class="source">盘后凭证 <code>{{ resultSource.receipt }}</code></p>
                <p v-if="view === 'summary'"><RouterLink :to="locationFor('signals')">查看信号记录</RouterLink> · <RouterLink :to="locationFor('trades')">查看参考交易</RouterLink></p>
                <template v-else>
                  <label class="selection">交易状态
                    <select v-model="tradeStatus"><option value="">全部</option><option v-for="(label, state) in tradeStates" :key="state" :value="state">{{ label }}</option></select>
                  </label>
                  <div class="table-scroll">
                    <table><thead><tr><th scope="col">状态</th><th scope="col">物理合约</th><th scope="col">建仓</th><th scope="col">清仓</th><th scope="col">单笔参考收益</th><th scope="col">依据</th></tr></thead><tbody>
                      <tr v-for="record in trades.filter(value => !tradeStatus || value.status === tradeStatus)" :key="text(record.reference_trade_id)">
                        <td><span class="status">{{ tradeStates[text(record.status)] ?? text(record.status) }}</span></td>
                        <td>{{ text(record.physical_contract) }}</td><td>{{ text(record.entry_reference_price) }}<small>{{ at(record.entry_bar_end) }}</small></td>
                        <td>{{ text(record.exit_reference_price) }}<small>{{ at(record.exit_bar_end) }}</small></td>
                        <td>{{ referenceReturn(record.reference_return) }}</td>
                        <td><button type="button" class="text-button" @click="activeDialog = { kind: 'trade', record }">查看配对</button></td>
                      </tr>
                    </tbody></table>
                  </div>
                  <p v-if="!trades.some(value => !tradeStatus || value.status === tradeStatus)">当前筛选下无可展示的交易</p>
                  <small>页面参考收益 · 零手续费、零滑点 · 当前窗口返回 {{ trades.length }} 笔{{ evidence.more_trades ? '，来源还有更早记录' : '' }}</small>
                </template>
              </template>
              <p><RouterLink to="/research">牛哇盘后研究</RouterLink></p>
            </template>
            <template v-else-if="selected.domain === 'htdy'">
              <p v-if="evidence?.account">原生读回 {{ evidence.readback_status }} · 账户权益 {{ text(asFacts(evidence.metrics).equity) }} · 已用保证金 {{ text(asFacts(evidence.metrics).used_margin) }}</p>
              <div v-if="evidence?.records" class="result-grid">
                <div v-for="(label, kind) in recordKinds" :key="kind">
                  <h4>{{ label }}</h4>
                  <p v-if="!rows(asFacts(evidence.records)[kind]).length">快照暂无记录</p>
                  <p v-for="record in rows(asFacts(evidence.records)[kind])" :key="String(record.id)">
                    {{ record.contract }} · {{ record.label }} · {{ at(record.at) }}<br><code>{{ record.id }}</code>
                  </p>
                </div>
              </div>
              <template v-for="account in rows(evidence?.accounts)" :key="String(account.alias)">
                <RouterLink v-if="typeof account.alias === 'string' && typeof account.observed_at === 'string'"
                  :to="{ name: 'simulation-evidence', query: { source: 'simnow', account: account.alias, at: account.observed_at } }">
                  {{ account.alias }} · {{ at(account.observed_at) }} 完整采样
                </RouterLink>
              </template>
              <p>策略与柜台成交的归因须有原生关联记录。</p>
              <RouterLink to="/simulations">打开模拟交易中心</RouterLink>
            </template>
            <template v-else-if="selected.domain === 'bd' || selected.strategy_id === 'luyao_mechanical'">
              <RouterLink v-if="typeof evidence?.run_id === 'string'" :to="{ name: 'backtests', params: { runId: evidence.run_id } }">查看最近成功的历史回测</RouterLink>
              <RouterLink v-if="typeof evidence?.run_id === 'string'" :to="{ name: 'statistics-research', query: { view: 'backtest', archive: evidence.run_id } }">研究该 Run 的成交与结算</RouterLink>
              <StrategyResearchRecords v-if="view === 'performance'" :strategy="selected.strategy_id" view="performance" />
            </template>
            <template v-else-if="selected.domain === 'luyao'">
              <LuyaoResearchSamples v-if="evidence?.samples || evidence?.intraday_research" :samples="evidence.samples ?? []"
                :intraday="evidence.intraday_research" :archive="evidence.blind_archive" />
            </template>
            <template v-else>
              <template v-if="evidence?.run_id">
                <RouterLink v-if="typeof evidence.run_id === 'string' && Number.isInteger(evidence.sequence) && Number(evidence.sequence) > 0"
                  :to="{ name: 'simulation-evidence', query: { source: 'paper', run: evidence.run_id, seq: String(evidence.sequence) } }">核对账本序号 {{ evidence.sequence }}</RouterLink>
                <p>快照运行状态 {{ evidence.runtime_status }} · 组合权益 {{ text(asFacts(evidence.account).equity) }} · 保证金 {{ text(asFacts(evidence.account).margin) }} · 日内净损益 {{ text(evidence.day_net) }}</p>
                <p v-if="Array.isArray(asFacts(evidence.account).valuation_unproven) && (asFacts(evidence.account).valuation_unproven as unknown[]).length">估值待核验 · {{ text(asFacts(evidence.account).valuation_unproven) }}</p>
                <template v-if="view === 'performance'">
                  <h4>共享 Paper 组合表现</h4>
                  <p v-if="paperPerformance.status !== 'AVAILABLE'">组合统计暂不可用 <code>{{ text(paperPerformance.diagnostic) }}</code></p>
                  <template v-else>
                    <p>已保存估值 · {{ paperPerformance.since }} 至 {{ paperPerformance.through }} · {{ paperPerformance.valuation_days }} 个估值日</p>
                    <div class="result-grid">
                      <div><small>组合净权益</small><p>{{ exactAmount(paperPerformance.final_equity) }} 元</p></div>
                      <div><small>区间净损益</small><p>{{ exactAmount(paperPerformance.net_pnl) }} 元</p></div>
                      <div><small>按已保存日估值计算的最大回撤</small><p>{{ exactAmount(paperPerformance.max_drawdown_pct) }}%</p></div>
                    </div>
                    <details v-if="rows(paperPerformance.recent_equity).length">
                      <summary>最近估值明细</summary>
                      <table><thead><tr><th>交易日</th><th>组合权益（元）</th></tr></thead>
                        <tbody><tr v-for="point in rows(paperPerformance.recent_equity)" :key="text(point.day)"><td>{{ point.day }}</td><td>{{ exactAmount(point.equity) }}</td></tr></tbody>
                      </table>
                    </details>
                  </template>
                  <details v-if="rows(paperPerformance.contributions).length">
                    <summary>品种净损益贡献</summary>
                    <table><thead><tr><th>品种</th><th>模型净损益（元）</th></tr></thead>
                      <tbody><tr v-for="point in rows(paperPerformance.contributions)" :key="text(point.product)"><td>{{ text(point.product).toUpperCase() }}</td><td>{{ exactAmount(point.net_pnl) }}</td></tr></tbody>
                    </table>
                  </details>
                </template>
                <div class="table-scroll"><table>
                  <thead><tr><th scope="col">品种</th><th scope="col">合约与状态</th><th scope="col">最近决策</th><th scope="col">模型成交</th></tr></thead>
                  <tbody><tr v-for="row in rows(evidence.products)" :key="String(row.product)">
                    <th scope="row">{{ String(row.product).toUpperCase() }}</th>
                    <td><p v-for="contract in rows(row.contracts)" :key="String(contract.contract)">{{ contract.contract }} · {{ contract.status }} · {{ at(contract.valuation_at) }}</p><span v-if="!rows(row.contracts).length">暂无合约快照</span></td>
                    <td><p v-for="contract in rows(row.contracts)" :key="String(contract.contract)">{{ text(asFacts(contract.latest_decision).status ?? asFacts(contract.latest_decision).reason) }}</p></td>
                    <td><template v-for="contract in rows(row.contracts)" :key="String(contract.contract)"><p v-for="(fill, index) in rows(contract.fills)" :key="index">{{ contract.contract }} {{ fill.action }} · {{ fill.price }} · {{ at(fill.fill_at) }}</p></template></td>
                  </tr></tbody>
                </table></div>
              </template>
              <p v-if="evidence?.history">历史回放 · {{ statuses[String(asFacts(evidence.history).status)] ?? text(asFacts(evidence.history).status) }} <code v-if="asFacts(evidence.history).run_id">{{ asFacts(evidence.history).run_id }}</code></p>
              <div class="selection"><RouterLink to="/research/subing-decision">持续模型</RouterLink><RouterLink to="/research/subing-decision?mode=history">历史回放</RouterLink></div>
            </template>
          </section>
      </article>
      <p v-else class="placeholder">{{ refreshing ? '正在读取策略目录' : selectedId && items.length ? '策略不存在' : '暂无策略可选' }}</p>
    </main>
    <NModal v-model:show="dialogOpen" preset="card" :title="activeDialog?.kind === 'trade' ? '参考交易 · 入退场配对' : '信号快照'" class="strategy-dialog">
      <template v-if="activeDialog">
        <dl v-if="activeDialog.kind === 'trade'">
          <dt>参考交易</dt><dd><code>{{ text(activeDialog.record.public_reference_trade_id ?? activeDialog.record.reference_trade_id) }}</code></dd>
          <dt>物理合约</dt><dd>{{ text(activeDialog.record.physical_contract) }}</dd>
          <dt>状态</dt><dd>{{ tradeStates[text(activeDialog.record.status)] ?? text(activeDialog.record.status) }}</dd>
          <dt v-if="activeDialog.record.interruption_reason">中断原因</dt><dd v-if="activeDialog.record.interruption_reason">{{ text(activeDialog.record.interruption_reason) }}</dd>
          <template v-for="leg in (['entry', 'exit'] as const)" :key="leg">
            <dt>{{ leg === 'entry' ? '建仓' : '清仓' }}</dt>
            <dd>{{ at(activeDialog.record[leg + '_bar_end']) }} · {{ text(activeDialog.record[leg + '_reference_price']) }}
              <RouterLink v-if="tradeEndpointLink(activeDialog.record, leg)" :to="tradeEndpointLink(activeDialog.record, leg)!" @click="dialogOpen = false">
                {{ leg === 'entry' ? '查看建仓 K 线' : '查看清仓 K 线' }}
              </RouterLink>
            </dd>
          </template>
          <dt v-if="activeDialog.archive">归档窗口</dt><dd v-if="activeDialog.archive">{{ activeDialog.archive.since }} 至 {{ activeDialog.archive.through }}</dd>
          <dt>单笔参考收益</dt><dd>{{ referenceReturn(activeDialog.record.reference_return) }} · 零手续费、零滑点</dd>
        </dl>
        <template v-else>
          <dl>
            <dt>策略</dt><dd>{{ selected ? nameOf(selected) : '—' }} {{ frequency }}</dd>
            <dt>记录</dt><dd>{{ signalName(activeDialog.record) }}</dd>
            <dt>物理合约</dt><dd>{{ text(activeDialog.record.physical_contract ?? activeDialog.record.contract) }}</dd>
            <dt>记录时间</dt><dd>{{ at(activeDialog.record.bar_end ?? activeDialog.record.at) }}</dd>
            <dt>确认时间</dt><dd>{{ at(activeDialog.record.confirmed_at) }}</dd>
            <dt>触发依据</dt><dd>{{ text(activeDialog.record.reason ?? activeDialog.record.reason_code ?? activeDialog.record.trigger ?? activeDialog.record.source_marker_id) }}</dd>
            <template v-if="activeDialog.record.trade_eligibility">
              <dt>参考交易资格</dt><dd>{{ text(activeDialog.record.trade_eligibility) }}</dd>
            </template>
            <template v-if="activeDialog.record.reference_price">
              <dt>动作参考价</dt><dd>{{ text(activeDialog.record.reference_price) }}</dd>
            </template>
            <template v-if="activeDialog.record.related_build_id">
              <dt>关联建仓动作</dt><dd><code>{{ text(activeDialog.record.related_build_id) }}</code></dd>
            </template>
            <dt>记录身份</dt><dd><code>{{ text(activeDialog.record.signal_id ?? activeDialog.record.source_signal_id ?? activeDialog.record.hint_id ?? activeDialog.record.id) }}</code></dd>
            <dt v-if="activeDialog.record.formula_versions">公式版本</dt><dd v-if="activeDialog.record.formula_versions"><code>{{ text(activeDialog.record.formula_versions) }}</code></dd>
            <dt>修订</dt><dd><code>{{ text(resultSource.revision_id) }}</code></dd>
            <dt>来源</dt><dd>{{ evidence?.source }} · {{ at(evidence?.source_as_of) }}</dd>
          </dl>
          <p v-for="trade in pairedTrades(activeDialog.record)" :key="text(trade.reference_trade_id)">
            <button type="button" class="text-button" @click="activeDialog = { kind: 'trade', record: trade }">查看关联参考交易 · {{ text(trade.public_reference_trade_id) }}</button>
          </p>
        </template>
      </template>
    </NModal>
  </div>
</template>

<style scoped>
.strategy-center { min-height: 100%; background: var(--gy-bg-app); }
main { max-width: 1630px; margin: auto; padding: 20px var(--gy-content-padding) 32px; }
.heading, .detail-heading, .panel-heading { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
h1 { display: inline-block; margin: 0 12px 0 0; font-size: var(--gy-font-size-xl); }
h2, h3, h4 { margin: 0; }
h2, h3 { font-size: var(--gy-font-size-lg); }
h4 { font-size: var(--gy-font-size-md); }
p, ul { margin: 8px 0; }
small, .source, .placeholder { color: var(--gy-text-secondary); }
code { font-family: var(--gy-font-mono); overflow-wrap: anywhere; }
.center-tabs, .detail-tabs { display: flex; gap: 18px; overflow: auto; }
.center-tabs { margin: 10px 0 16px; border-bottom: 1px solid var(--gy-border); }
.center-tabs a { padding: 11px 1px; border-bottom: 2px solid transparent; color: var(--gy-text-secondary); white-space: nowrap; text-decoration: none; }
.center-tabs a[aria-current="page"] { border-color: var(--gy-accent); color: var(--gy-link); font-weight: 650; }
.overview { display: grid; grid-template-columns: minmax(0, 1.7fr) minmax(270px, .85fr); gap: 14px; align-items: start; }
.strategy-panel, article > section, .detail-heading { min-width: 0; background: var(--gy-bg-panel); border: 1px solid var(--gy-border); border-radius: var(--gy-radius-md); }
.panel-heading, .summary-body, article > section, .detail-heading, .placeholder { padding: 14px 16px; }
.summary { overflow: hidden; }
.summary h2 { font-size: 20px; }
.summary code { color: var(--gy-text-muted); font-size: 12px; }
.summary-body p { margin-top: 0; color: var(--gy-text-secondary); }
.summary-body dl { row-gap: 9px; }
.recent { grid-column: 1 / -1; }
.directory-controls, .selection { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.directory-controls { padding: 0 16px 14px; }
.segmented { display: flex; flex-wrap: wrap; gap: 2px; padding: 3px; border-radius: var(--gy-radius-sm); background: var(--gy-bg-canvas); }
.segmented button, .segmented a { min-height: 28px; padding: 4px 9px; border: 0; color: var(--gy-text-secondary); text-decoration: none; border-radius: var(--gy-radius-sm); }
.segmented button[aria-pressed="true"], .segmented a[aria-current="page"] { color: var(--gy-link); background: var(--gy-bg-selected); }
.version-controls { width: fit-content; margin: 10px 0; }
table { width: 100%; border-collapse: collapse; }
.table-scroll { overflow: auto; }
th, td { padding: 10px 12px; text-align: left; border-top: 1px solid var(--gy-border-subtle); }
thead th { font-size: 12px; font-weight: 500; color: var(--gy-text-secondary); background: var(--gy-table-header); white-space: nowrap; }
table small { display: block; margin-top: 2px; }
tr.chosen > * { background: var(--gy-bg-selected); }
tr.chosen th { box-shadow: inset 3px 0 var(--gy-accent); }
.status { display: inline-block; border-radius: var(--gy-radius-sm); background: var(--gy-bg-elevated); color: var(--gy-text-secondary); padding: 2px 7px; white-space: nowrap; font-size: 12px; }
article { min-width: 0; display: grid; gap: 12px; }
.strategy-links { display: flex; flex-wrap: wrap; gap: 8px 12px; }
button, select, input { min-height: var(--gy-control-height); padding: 4px 10px; border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-sm); background: var(--gy-bg-canvas); color: inherit; font: inherit; }
input { min-width: 0; max-width: 100%; }
input::placeholder { color: var(--gy-text-muted); }
button:not(:disabled), select { cursor: pointer; }
button:focus-visible, select:focus-visible, input:focus-visible, a:focus-visible { outline: 2px solid var(--gy-border-focus); outline-offset: -2px; }
a { color: var(--gy-link); }
.text-button { min-height: 28px; background: transparent; color: var(--gy-link); border: 0; padding: 0; text-align: left; }
.text-button:hover { text-decoration: underline; }
.primary-link { display: inline-flex; align-items: center; margin-top: 14px; padding: 6px 12px; min-height: var(--gy-control-height); border-radius: var(--gy-radius-sm); color: var(--gy-text-on-accent); background: var(--gy-control-active-bg); font-weight: 600; text-decoration: none; }
.primary-link:hover { background: var(--gy-control-hover-bg); }
.selection { margin: 8px 0; }
.strategy-selection { margin: 0; }
dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 8px 14px; margin: 10px 0 0; }
dt { color: var(--gy-text-secondary); }
dd { margin: 0; overflow-wrap: anywhere; }
dd small { display: block; }
.result-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(174px, 1fr)); gap: 12px; margin: 14px 0; }
.result-grid > div { padding: 10px; border: 1px solid var(--gy-border-subtle); border-radius: var(--gy-radius-sm); min-width: 0; }
.event-list { list-style: none; padding: 0; margin: 0; }
.event-list li { display: grid; grid-template-columns: 1fr 1fr auto; gap: 12px; align-items: center; border-top: 1px solid var(--gy-border-subtle); padding: 8px 16px; }
:global(.strategy-dialog) { width: min(560px, calc(100vw - 32px)); }
@media (max-width: 1000px) { .overview { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 650px) { main { padding-inline: 12px; } .detail-heading { align-items: flex-start; flex-direction: column; } }
</style>
