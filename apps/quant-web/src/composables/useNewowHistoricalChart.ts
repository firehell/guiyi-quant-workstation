import { computed, shallowRef, watch, type Ref } from 'vue'
import type { NewowDecisionV2 } from '../types/newowDecisionV2'
import { previewInstant } from '../utils/candidatePreviewInstant'
import { checkedAuxiliary, type AuxiliaryReference } from '../utils/newowAuxiliaryReference'
import { runParams, type NewowChartRun } from '../utils/newowBacktestFills'
import { checkedStudy, verifyDecision, type ChartStudy } from '../utils/newowChartStudy'
import { decisionContextIdentity } from '../utils/newowDecisionV2Presentation'
import request from '../api/request'
import { getMarketBarsPage } from '../api/market'
import type { MarketDetailIdentity } from '../types/marketDetail'
import type { MarketAfterCloseFrame } from '../types/referenceTrading'
import { NEWOW_PRODUCT_FREQUENCIES, type NewowProductSectionResponse } from '../types/newowProduct'
import { historicalDisplayBar } from '../utils/marketBarDisplay'
import { NEWOW_AUXILIARY_COMPONENTS } from '../utils/newowAdditionalPanes'
import { normalizeNewowProductResponse } from '../utils/newowProductTypes'
import { isRecordingTradingDay } from '../utils/newowRecording'
import { matchedArchiveChart } from '../utils/workstationChartPanes'
import { projectMarketReferenceChart } from '../utils/newowMarketReference'

type Component = typeof NEWOW_AUXILIARY_COMPONENTS[number]
type HistoricalResponse = {
  source: string; trading_day: string; cutoff: string; revision: string; chart: unknown
  auxiliary_reference?: AuxiliaryReference
  auxiliaries: Record<Component, unknown>; frames: MarketAfterCloseFrame[]
}

function apiErrorCode(error: unknown): string | undefined {
  return (error as { response?: { data?: { detail?: { code?: string } } } })?.response?.data?.detail?.code
}

async function readSection<T>(params: Record<string, string | undefined>, signal: AbortSignal): Promise<T> {
  // The historical endpoint shares one bounded calculation slot across chart and status reads.
  for (let attempt = 0; ; attempt++) {
    signal.throwIfAborted()
    try {
      return await request.get<never, T>('/market/newow/historical-chart', { params, signal, timeout: 120_000 })
    } catch (error) {
      if (apiErrorCode(error) !== 'NEWOW_RESOURCE_BUSY' || attempt >= 2) throw error
      await new Promise<void>((resolve, reject) => {
        const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve() }, 750 * (attempt + 1))
        function abort() { clearTimeout(timer); reject(signal.reason) }
        if (signal.aborted) abort()
        else signal.addEventListener('abort', abort, { once: true })
      })
    }
  }
}

async function readHistoricalChart(selected: MarketDetailIdentity, signal: AbortSignal) {
  const product = selected.symbol, strategy = selected.strategy ?? 'trend'
  const frequency = NEWOW_PRODUCT_FREQUENCIES.find(f => f === selected.frequency)
  if (selected.seriesKind !== 'actual_dominant' || !frequency)
    throw new Error('当前组合没有可核验的历史复算主体。')
  const identity = { product, strategy, frequency, seriesKind: 'actual_dominant' as const }
  const result = await readSection<HistoricalResponse>({ product, strategy, frequency, trading_day: selected.newowTradingDay }, signal)
  const { cutoff, revision, frames: rawFrames } = result
  const fail = () => new Error('牛哇复算与行情输入身份不一致。')
  if (result.source !== 'canonical_recompute' || !isRecordingTradingDay(result.trading_day)
    || (selected.newowTradingDay && result.trading_day !== selected.newowTradingDay)
    || !/^[0-9a-f]{64}$/.test(revision) || !Number.isFinite(Date.parse(cutoff)) || !Array.isArray(rawFrames)) throw fail()
  if (selected.newowRevision && selected.newowRevision !== revision) throw new Error('原观察的复算版本已改变，请回到复盘查看冻结原图。')
  const normalized = normalizeNewowProductResponse(result.chart, { identity, asOf: cutoff, section: 'chart' })
  if (normalized.section !== 'chart' || !normalized.meta.snapshot_token || revision !== normalized.meta.shared_input_proof?.market_input_sha256 || !normalized.value?.bars.length) throw fail()
  const rows = normalized.value.bars
  // Only use actions from the normalized chart, which proves frame IDs and ownership.
  const verified = normalized.value
  const byTime = new Map(rows.map((bar, i) => [Date.parse(bar.bar_end), i]))
  const actions = new Map(verified.actions.map(action => [action.signal_id, action]))
  const frames = rawFrames.map(frame => {
    const i = byTime.get(Date.parse(frame.bar_end))
    if (i === undefined) throw fail()
    const bar = rows[i]!, state = verified.frames[i]!
    if (bar.trading_day !== frame.trading_day || bar.physical_contract !== frame.physical_contract
      || bar.calculation_segment_id !== frame.calculation_segment_id || bar.segment_id !== frame.segment_id
      || state.main_state !== frame.main_state) throw fail()
    return { ...frame, actions: state.action_ids.map(id => actions.get(id)!) }
  })
  if (rows.at(-1)?.trading_day !== result.trading_day || Date.parse(rows.at(-1)!.bar_end) !== Date.parse(cutoff)) throw fail()
  const auxiliaries = {} as Record<Component, NewowProductSectionResponse<'auxiliary'>>
  for (const component of NEWOW_AUXILIARY_COMPONENTS) {
    const section = normalizeNewowProductResponse(result.auxiliaries[component], { identity, asOf: cutoff, section: 'auxiliary', component })
    if (section.section !== 'auxiliary' || section.meta.snapshot_token !== normalized.meta.snapshot_token
      || section.meta.input_content_sha256 !== normalized.meta.input_content_sha256
      || section.meta.data_revision_identity !== normalized.meta.data_revision_identity
      || !section.meta.shared_input_proof?.market_input_sha256
      || section.meta.shared_input_proof.market_input_sha256 !== normalized.meta.shared_input_proof?.market_input_sha256) throw fail()
    auxiliaries[component] = section
  }
  const query = { symbol: product, frequency, series_kind: 'actual_dominant' as const, limit: rows.length }
  const page = await getMarketBarsPage({ ...query, before: new Date(Date.parse(cutoff) + 1).toISOString() }, signal)
  if (page.request.symbol.toLowerCase() !== product || page.request.frequency !== frequency || page.request.series_kind !== 'actual_dominant') throw fail()
  const candidates = page.bars.map(bar => historicalDisplayBar(page, bar))
  const projection = projectMarketReferenceChart(frames, candidates, product, strategy, frequency, revision, false)
  const chart = matchedArchiveChart({ status: 'ready', chart: normalized }, projection.matched, candidates)
  const eligible = rows.filter(row => row.completed && row.observation_eligible)
  if (!chart || !eligible.length || chart.value.bars.length !== eligible.length || chart.value.bars.at(-1)?.trading_day !== result.trading_day) throw fail()
  const accepted = new Set(chart.value.bars.map(b => Date.parse(b.bar_end)))
  const bars = candidates.filter(b => accepted.has(Date.parse(b.time)))
  return { chart, auxiliaries, bars, reference: checkedAuxiliary(result.auxiliary_reference, rows, frequency),
    projection: projectMarketReferenceChart(frames, bars, product, strategy, frequency, revision, false),
    evidence: { kind: 'canonical_recompute' as const, trading_day: result.trading_day, cutoff, revision,
      market_input_sha256: normalized.meta.shared_input_proof!.market_input_sha256 } }
}

export function useNewowHistoricalChart(selected: Readonly<Ref<MarketDetailIdentity | null>>, refresh?: () => string | null) {
  const window = shallowRef<Awaited<ReturnType<typeof readHistoricalChart>> | null>(null)
  const error = shallowRef<string | null>(null)
  const loading = shallowRef(false)
  const enabled = computed(() => selected.value?.view === 'newow' && selected.value.newowSource === 'canonical-recompute')
  watch([() => enabled.value ? selected.value : null, () => enabled.value ? refresh?.() : null], async ([identity], _, cleanup) => {
    window.value = null
    loading.value = !!identity
    error.value = null
    if (!identity) return
    const abort = new AbortController()
    cleanup(() => abort.abort())
    try {
      const next = await readHistoricalChart(identity, abort.signal)
      if (!abort.signal.aborted) window.value = next
    } catch (err) {
      if (!abort.signal.aborted) {
        const code = apiErrorCode(err)
        error.value = code === 'NEWOW_RESOURCE_BUSY' ? '复算资源繁忙，可重新读取当前策略。' : err instanceof Error && /^[牛当原]/.test(err.message) ? err.message
          : '当前交易日或周期没有可核验的牛哇复算结果。' + (typeof code === 'string' && /^[A-Z_0-9]{1,80}$/.test(code) ? ' ' + code : '')
      }
    } finally {
      if (!abort.signal.aborted) loading.value = false
    }
  }, { immediate: true, flush: 'sync' })
  return { enabled, window, loading, error }
}

/** A missing or slow cross-period replay must leave the already verified chart usable. */
export function useHistoricalStatus(chart: () => NewowProductSectionResponse<'chart'> | null, fusion = () => false, latest = () => false, run: () => NewowChartRun | null = () => null) {
  const study = shallowRef<ChartStudy | null>(null)
  const decision = shallowRef<NewowDecisionV2 | null>(null)
  const loading = shallowRef(false)
  const retry = shallowRef(0)
  const unavailable = shallowRef(false)
  // Updating live bars can create a new chart object for the same verified snapshot.
  const snapshot = () => {
    const section = chart()
    return section ? JSON.stringify([fusion(), latest(), run(), section.meta.identity, section.meta.as_of, section.meta.snapshot_token,
      section.meta.shared_input_proof?.market_input_sha256]) : null
  }
  watch([snapshot, retry], async (_, _prior, cleanup) => {
    const selected = chart()
    unavailable.value = false
    decision.value = null
    study.value = null
    loading.value = false
    const bar = selected?.value?.bars.at(-1)
    const revision = selected?.meta.shared_input_proof?.market_input_sha256
    if (!selected || !bar || !revision) return
    const abort = new AbortController()
    cleanup(() => abort.abort())
    loading.value = true
    const { product, strategy, frequency } = selected.meta.identity
    const cutoff = selected.meta.as_of
    try {
      const result = await readSection<{ trading_day: string; cutoff: string; revision: string; study?: ChartStudy; explanation: unknown }>(
        { product, strategy, frequency, trading_day: latest() ? undefined : bar.trading_day, section: fusion() ? 'fusion_status' : 'status', ...runParams(run()) }, abort.signal)
      if (abort.signal.aborted) return
      if (result.revision !== revision || result.trading_day !== bar.trading_day ||
        previewInstant(result.cutoff) !== previewInstant(cutoff)) throw new Error('牛哇复算截止或行情版本不一致')
      if (result.study) study.value = checkedStudy(result.study, selected, fusion(), run())
      const section = normalizeNewowProductResponse(result.explanation, { identity: decisionContextIdentity(selected.meta.identity).identity,
        asOf: cutoff, section: 'explanation' })
      if (section.section !== 'explanation' || !section.value?.decision_v2) throw new Error('缺少三周期解释')
      decision.value = verifyDecision(selected, section.value.decision_v2, fusion(), study.value)
    } catch {
      if (!abort.signal.aborted) unavailable.value = true
    } finally {
      if (!abort.signal.aborted) loading.value = false
    }
  }, { immediate: true, flush: 'sync' })
  return { decision, study, loading, unavailable, refresh: () => retry.value++ }
}
