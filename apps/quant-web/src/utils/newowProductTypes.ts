import { comparePositiveDecimalText } from './marketDisplay.ts'
import {normalizeBreakoutEvents} from './newowBreakoutEvents.ts'
import {normalizeDisplayEvents} from './newowDisplayEvents.ts'
import { normalizeCautionDisplay } from './newowCautionDisplay.ts'
import { previewInstant } from './candidatePreviewInstant.ts'
import { normalizePagePerformance } from './newowPagePerformance.ts'
import {
  NEWOW_MACD_DISPLAY_ADAPTER_VERSION,
  NEWOW_MACD_FORMULA_VERSION,
  NEWOW_PRODUCT_FREQUENCIES,
  NEWOW_PRODUCT_STRATEGIES,
} from '../types/newowProduct.ts'
import type {
  NewowAuxiliaryValue,
  NewowLegacyAuxiliaryValue,
  NewowMacdValue,
  NewowMacdPoint,
  NewowChartValue,
  NewowComparatorDisplay,
  NewowComparatorProductValue,
  NewowComparatorResult,
  NewowComparatorSegment,
  NewowComparatorSourceBars,
  NewowComparatorTrade,
  NewowComparatorValue,
  NewowCompositeDecision,
  NewowCompositeDirection,
  NewowCompositeInputFact,
  NewowCompositeResult,
  NewowCompositeValue,
  NewowCompositeVolatility,
  NewowContextSlot,
  NewowContextSnapshot,
  NewowCupPivotValue,
  NewowCupWitness,
  NewowCertaintyBreakdown,
  NewowEvidenceStatus,
  NewowExplanationValue,
  NewowFeatureStatus,
  NewowFirstAction,
  NewowMainForceControlData,
  NewowPageFact,
  NewowProductAction,
  NewowProductBar,
  NewowProductFrame,
  NewowProductHint,
  NewowProductIdentity,
  NewowProductMeta,
  NewowProductRequest,
  NewowProductSection,
  NewowProductSectionResponse,
  NewowProductStrategy,
  NewowReferenceSummary,
  NewowReferenceTrade,
  NewowReferenceValue,
  NewowRuntimeStatus,
  NewowSourceBars,
  NewowSourceFact,
  NewowSubfeature,
  NewowTargetAbsorbResult,
  NewowTargetAbsorbValue,
  NewowTargetDisplayPrice,
  NewowUpDownEnergyData,
  NewowWeekDayMatrix,
  NewowWindowComparison,
  NewowZhaoyaoMirrorData,
} from '../types/newowProduct.ts'

const SECTIONS = ['chart', 'auxiliary', 'reference', 'explanation', 'comparator'] as const
const STRATEGIES = NEWOW_PRODUCT_STRATEGIES
const FREQUENCIES = NEWOW_PRODUCT_FREQUENCIES
const RUNTIME_STATUSES = ['ready', 'warming', 'unavailable', 'not_applicable', 'evidence_required'] as const
const EVIDENCE_STATUSES = ['ACTIVE_CODE_VERIFIED', 'RESEARCH_EVIDENCE_ONLY', 'EVIDENCE_REQUIRED', 'OUT_OF_SCOPE'] as const
const GAP_FILL_FORMULA = 'newow_gap_fill_price_v1'

export function newowReferenceModelVersion(identity: NewowProductMeta['identity']): NewowProductMeta['reference_model_version'] {
  if (identity.formula_versions.includes(GAP_FILL_FORMULA)) return 'newow_gap_fill_reference_zero_cost_v1'
  return identity.strategy === 'oscillation' ? 'newow_trueup_reference_zero_cost_v1' : 'newow_marker_reference_zero_cost_v4'
}

const EXPECTED_FORMULAS: Record<NewowProductStrategy, readonly string[]> = {
  trend: ['newow_escape_d123_page_v2', 'newow_trend_band_page_v3', 'newow_trend_marker_initial_clear_v2'],
  oscillation: ['newow_hhv_llv_channel_page_v1', 'newow_oscillation_trueup_kernel111_v1'],
  main_rise: ['newow_buy_d456_page_v1', 'newow_escape_d123_page_v2', 'newow_magic11_page_v1', 'newow_main_rise_j_reduce_page_v1', 'newow_main_rise_ma35_ma45_page_v1'],
}
function expectedProductFormulas(strategy: NewowProductStrategy, gapFill: boolean): readonly string[] {
  return gapFill ? [...EXPECTED_FORMULAS[strategy], GAP_FILL_FORMULA].sort() : EXPECTED_FORMULAS[strategy]
}
const DECIMAL = /^[+-]?(?:(?:0|[1-9]\d*)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/
const HASH = /^[0-9a-f]{64}$/

type FlatExpected = NewowProductIdentity & { readonly section: NewowProductSection; readonly asOf: string }
type NormalizedExpected = FlatExpected & {
  readonly component?: NewowAuxiliaryValue['component']
  readonly performanceSince?: string
  readonly performanceThrough?: string
}

export function normalizeNewowProductResponse(
  payload: unknown,
  expectedRequest: NewowProductRequest | FlatExpected,
): NewowProductSectionResponse {
  let expected = normalizeExpected(expectedRequest)
  const input = record(payload, 'Newow product response')
  const top = exactRecord(payload, 'Newow product response', ['meta', 'section', 'chart', 'auxiliary', 'reference', 'explanation', 'comparator', ...('snapshot_context' in input ? ['snapshot_context'] : [])])
  let snapshotContext: NewowProductSectionResponse['snapshotContext']
  if ('identity' in expectedRequest && expectedRequest.section === 'chart' && expectedRequest.resolveCurrent && ['5m', '15m', '30m', '60m', '1d', '1w'].includes(expected.frequency)) {
    const context = record(top.snapshot_context, 'snapshot_context')
    requireExact(context.frequency, expected.frequency, 'snapshot_context.frequency')
    const asOf = instant(context.as_of, 'snapshot_context.as_of')
    instant(context.requested_at, 'snapshot_context.requested_at')
    literal(context.freshness, ['current', 'pending_update'], 'snapshot_context.freshness')
    if (context.frequency !== '1w') {
      day(context.expected_trading_day, 'expected_trading_day')
      day(context.available_trading_day, 'available_trading_day')
    } else {
      instant(context.expected_period_end, 'expected_period_end')
      instant(context.available_period_end, 'available_period_end')
      record(context.current_context, 'current_context')
    }
    snapshotContext = { ...context, product: expected.product, strategy: expected.strategy, series_kind: 'actual_dominant', schema_version: context.frequency === '1d' ? 'newow_daily_snapshot_v1' : context.frequency === '1w' ? 'newow_weekly_snapshot_v1' : 'newow_intraday_snapshot_v1' } as unknown as NonNullable<typeof snapshotContext>
    expected = { ...expected, asOf }
  } else if (top.snapshot_context != null) throw new Error('unexpected current snapshot context')
  const section = literal(top.section, SECTIONS, 'section')
  if (section !== expected.section) throw new Error('section disagrees with the requested section')
  const meta = normalizeMeta(top.meta, expected)
  let requestedStatus: NewowFeatureStatus | null = null
  let requestedValue: unknown = null
  for (const candidate of SECTIONS) {
    const delivery = exactRecord(top[candidate], candidate, ['delivery', 'status', 'value'])
    if (candidate !== section) {
      if (delivery.delivery !== 'not_requested' || delivery.status !== null || delivery.value !== null) {
        throw new Error(`${candidate} not_requested wrapper must have null status and value`)
      }
      continue
    }
    if (delivery.delivery !== 'delivered') throw new Error(`${candidate} must be delivered`)
    requestedStatus = normalizeStatus(delivery.status, `${candidate}.status`)
    requestedValue = delivery.value
  }
  if (requestedStatus === null) throw new Error('requested section status is missing')
  if (requestedStatus.status === 'ready' && requestedValue === null) throw new Error('ready requested section must have a value')

  const value = requestedValue === null ? null : normalizeSectionValue(section, requestedValue, meta, expected)
  return deepFreeze({ meta, section, status: requestedStatus, value, ...(snapshotContext ? { snapshotContext } : {}) } as NewowProductSectionResponse)
}

export function chartCoordinate(value: string): number {
  decimal(value, 'chart coordinate')
  const coordinate = Number(value)
  if (!Number.isFinite(coordinate)) throw new Error('Decimal is outside the finite chart coordinate range')
  return coordinate
}

export function sharedChartBarsAgree(
  left: NewowProductSectionResponse,
  right: NewowProductSectionResponse,
): boolean {
  if (left.section !== 'chart' || right.section !== 'chart' || left.value === null || right.value === null) return true
  const leftBars = new Map(left.value.bars.map((bar) => [bar.bar_end, bar]))
  for (const bar of right.value.bars) {
    const other = leftBars.get(bar.bar_end)
    if (other !== undefined && chartBarFingerprint(other) !== chartBarFingerprint(bar)) return false
  }
  return true
}

function chartBarFingerprint(bar: NewowProductBar): string {
  return JSON.stringify([
    bar.bar_end, bar.trading_day, bar.open, bar.high, bar.low, bar.close, bar.volume,
    bar.open_interest, bar.physical_contract, bar.segment_id, bar.source_identity,
    bar.observation_eligible, bar.completed,
  ])
}

function normalizeExpected(request: NewowProductRequest | FlatExpected): NormalizedExpected {
  if ('identity' in request) {
    const common = { ...request.identity, section: request.section, asOf: request.asOf }
    if (request.section === 'auxiliary') return { ...common, component: request.component }
    if (request.section === 'reference') return { ...common, performanceSince: request.performanceSince, performanceThrough: request.performanceThrough }
    return common
  }
  return request
}

function normalizeMeta(payload: unknown, expected: FlatExpected): NewowProductMeta {
  const raw = record(payload, 'meta')
  const value = exactRecord(payload, 'meta', [
    'schema_version', 'identity', 'as_of', 'read_at', 'input_content_sha256', 'data_revision_identity',
    'snapshot_token', 'reference_model_version', 'futures_adaptation_version',
    ...('shared_input_proof' in raw ? ['shared_input_proof'] : []),
  ])
  requireExact(value.schema_version, 'newow_product_detail_v4', 'meta.schema_version')
  const normalizedIdentity = normalizeWireIdentity(value.identity, 'meta.identity', expected)
  requireExact(expected.seriesKind, 'actual_dominant', 'expected.seriesKind')
  const asOf = instant(value.as_of, 'meta.as_of')
  if (previewInstant(asOf) !== previewInstant(instant(expected.asOf, 'expected.asOf'))) throw new Error('meta.as_of disagrees with the fixed generation as_of')
  const readAt = instant(value.read_at, 'meta.read_at')
  const inputHash = sha256(value.input_content_sha256, 'meta.input_content_sha256')
  const revision = nullableText(value.data_revision_identity, 'meta.data_revision_identity')
  const token = nullableText(value.snapshot_token, 'meta.snapshot_token')
  const referenceModel = newowReferenceModelVersion(normalizedIdentity)
  requireExact(value.reference_model_version, referenceModel, 'meta.reference_model_version')
  const adaptationVersion = normalizedIdentity.frequency === '1w'
    ? (
      normalizedIdentity.input_quality_policy === 'newow_weekly_input_quality_v2'
        ? 'newow_futures_weekly_quality_segment_v2'
        : 'newow_futures_weekly_quality_segment_v1'
    )
    : normalizedIdentity.frequency === '1d' && normalizedIdentity.input_quality_policy === 'newow_daily_input_quality_v2'
      ? 'newow_futures_daily_quality_segment_v4'
      : 'newow_futures_quality_segment_v3'
  requireExact(value.futures_adaptation_version, adaptationVersion, 'meta.futures_adaptation_version')
  let sharedInputProof: NewowProductMeta['shared_input_proof']
  if ('shared_input_proof' in value) {
    const proof = exactRecord(value.shared_input_proof, 'meta.shared_input_proof', ['schema_version', 'market_input_sha256', 'auxiliary_input_sha256'])
    requireExact(proof.schema_version, 'newow_shared_input_proof_v1', 'meta.shared_input_proof.schema_version')
    sharedInputProof = {
      schema_version: 'newow_shared_input_proof_v1',
      market_input_sha256: sha256(proof.market_input_sha256, 'meta.shared_input_proof.market_input_sha256'),
      auxiliary_input_sha256: proof.auxiliary_input_sha256 === null ? null : sha256(proof.auxiliary_input_sha256, 'meta.shared_input_proof.auxiliary_input_sha256'),
    }
  }
  return {
    schema_version: 'newow_product_detail_v4',
    identity: normalizedIdentity,
    as_of: asOf, read_at: readAt, input_content_sha256: inputHash, data_revision_identity: revision,
    snapshot_token: token, reference_model_version: referenceModel,
    futures_adaptation_version: adaptationVersion,
    ...(sharedInputProof ? { shared_input_proof: sharedInputProof } : {}),
  }
}

function normalizeWireIdentity(
  payload: unknown,
  field: string,
  expected: Pick<NewowProductIdentity, 'product' | 'strategy' | 'frequency'>,
): NewowProductMeta['identity'] {
  const raw = record(payload, field)
  const keys = Object.prototype.hasOwnProperty.call(raw, 'input_quality_policy')
    ? ['product', 'strategy', 'frequency', 'series_kind', 'profile_id', 'formula_versions', 'input_quality_policy'] as const
    : ['product', 'strategy', 'frequency', 'series_kind', 'profile_id', 'formula_versions'] as const
  const value = exactRecord(payload, field, keys)
  const product = productCode(value.product, `${field}.product`)
  const strategy = literal(value.strategy, STRATEGIES, `${field}.strategy`)
  const frequency = literal(value.frequency, FREQUENCIES, `${field}.frequency`)
  requireExact(product, expected.product, `${field}.product`)
  requireExact(strategy, expected.strategy, `${field}.strategy`)
  requireExact(frequency, expected.frequency, `${field}.frequency`)
  requireExact(value.series_kind, 'actual_dominant', `${field}.series_kind`)
  const profileId = text(value.profile_id, `${field}.profile_id`)
  const formulaVersions = stringArray(value.formula_versions, `${field}.formula_versions`)
  const gapFill = strategy !== 'oscillation' && formulaVersions.includes(GAP_FILL_FORMULA)
  const expectedFormulas = expectedProductFormulas(strategy, gapFill)
  requireExact(profileId, `newow_product_${strategy}_${frequency}_${strategy === 'oscillation' || gapFill ? 'v2' : 'v1'}`, `${field}.profile_id`)
  if (!sameStrings(formulaVersions, expectedFormulas)) throw new Error(`${field}.formula_versions is invalid or out of order`)
  const policy = Object.prototype.hasOwnProperty.call(value, 'input_quality_policy')
    ? literal(value.input_quality_policy, ['newow_input_quality_v1', 'newow_daily_input_quality_v2', 'newow_weekly_input_quality_v2'] as const, `${field}.input_quality_policy`)
    : undefined
  if ((policy === 'newow_weekly_input_quality_v2' && frequency !== '1w') ||
      (policy === 'newow_daily_input_quality_v2' && frequency !== '1d')) throw new Error(`${field}.input_quality_policy frequency mismatch`)
  return {
    product, strategy, frequency, series_kind: 'actual_dominant', profile_id: profileId, formula_versions: formulaVersions,
    ...(policy === undefined ? {} : { input_quality_policy: policy }),
  }
}

function normalizeStatus(payload: unknown, field: string): NewowFeatureStatus {
  const value = exactRecord(payload, field, ['status', 'evidence_status', 'reason_code'])
  const status = literal(value.status, RUNTIME_STATUSES, `${field}.status`) as NewowRuntimeStatus
  const evidence = literal(value.evidence_status, EVIDENCE_STATUSES, `${field}.evidence_status`) as NewowEvidenceStatus
  const reason = nullableText(value.reason_code, `${field}.reason_code`)
  if ((status === 'ready') === (reason !== null)) throw new Error(`${field}.reason_code contradicts status`)
  return { status, evidence_status: evidence, reason_code: reason }
}

function normalizeSectionValue(section: NewowProductSection, payload: unknown, meta: NewowProductMeta, expected: NormalizedExpected) {
  if (section === 'chart') return normalizeChart(payload, meta)
  if (section === 'reference') return normalizeReference(payload, meta, expected)
  if (section === 'auxiliary') return normalizeAuxiliary(payload, meta, expected.component)
  if (section === 'explanation') return normalizeExplanation(payload, meta)
  return normalizeComparator(payload, meta)
}

function normalizeChart(payload: unknown, meta: NewowProductMeta): NewowChartValue {
  const source = record(payload, 'chart.value')
  const value = exactRecord({ next_older_window: null, price_reference: null, reduce_ends: [], caution_events: [], display_events: [], breakout_events: [], ...source }, 'chart.value', [
    'chart_from', 'chart_through', 'page_identity', 'price_unavailable_days', 'reduce_ends', 'breakout_events', 'display_events', 'caution_events', 'bars', 'frames', 'actions', 'hints',
    'trend_channel', 'price_reference', 'diagnostics', 'next_before', 'next_older_window', 'repainting', 'formal_signal_eligible', 'allowed_uses',
  ])
  const chartFrom = day(value.chart_from, 'chart_from')
  const chartThrough = day(value.chart_through, 'chart_through')
  if (chartFrom > chartThrough) throw new Error('chart window is invalid')
  const bars = array(value.bars, 'bars').map((bar, index) => normalizeBar(bar, index, meta.as_of))
  const priceUnavailableDays = array(value.price_unavailable_days, 'chart.price_unavailable_days').map((item, index) => {
    const field = `chart.price_unavailable_days[${index}]`
    const gap = exactRecord(item, field, ['trading_day', 'physical_contract', 'segment_id'])
    return {
      trading_day: day(gap.trading_day, `${field}.trading_day`),
      physical_contract: contract(gap.physical_contract, `${field}.physical_contract`),
      segment_id: text(gap.segment_id, `${field}.segment_id`),
    }
  })
  requireOrderedUnique(priceUnavailableDays, (gap) => gap.trading_day, 'chart.price_unavailable_days')
  if (priceUnavailableDays.some((gap) => gap.trading_day < chartFrom || gap.trading_day > chartThrough || bars.some((bar) => bar.trading_day === gap.trading_day))) throw new Error('chart price-unavailable day conflicts with Bar or window')
  requireOrderedUnique(bars, (bar) => bar.bar_end, 'bars')
  const barEnds = new Set(bars.map((bar) => bar.bar_end))
  const frames = array(value.frames, 'frames').map((frame, index) => normalizeFrame(frame, index, barEnds, meta.as_of))
  requireOrderedUnique(frames, (frame) => frame.bar_end, 'frames')
  const actions = array(value.actions, 'actions').map((action, index) => normalizeAction(action, index, barEnds, meta.as_of, meta.identity.strategy))
  requireSequenceOrder(actions, 'actions')
  const hints = array(value.hints, 'hints').map((hint, index) => normalizeHint(hint, index, barEnds, meta.as_of))
  requireTimelineOrder(hints, 'hints')
  validateChartRelationships(bars, frames, actions, hints, meta.identity.strategy)
  const trendChannel = normalizeTrendChannel(value.trend_channel, bars, meta)
  const priceReference = normalizeChartPriceReference(value.price_reference, bars, meta)
  requireExact(value.repainting, false, 'chart.repainting')
  requireExact(value.formal_signal_eligible, true, 'chart.formal_signal_eligible')
  const allowed = exactStringArray(value.allowed_uses, ['product_chart', 'reference_input'] as const, 'chart.allowed_uses')
  const older = nullableText(value.next_older_window, 'chart.next_older_window')
  if (older !== null && (older.length > 256 || meta.snapshot_token === null || value.next_before !== null)) throw new Error('older window requires an exhausted snapshot window')
    const cautionEvents = array(value.caution_events ?? [], 'chart.caution_events').map(raw => {
    const e=normalizeCautionDisplay(raw); const at=instant(e.bar_end,'caution.bar_end')
    if (e.frequency!==meta.identity.frequency) throw new Error('caution frequency conflict')
    const bar=bars.find(b=>Date.parse(b.bar_end)===Date.parse(at))
    if (!bar || (e.physical_contract!==bar.physical_contract || e.segment_id!==bar.segment_id || e.calculation_segment_id!==bar.calculation_segment_id)) throw new Error('caution owner conflict')
    requireNotAfter(at,meta.as_of,'caution.bar_end','as_of'); requireNotAfter(instant(e.as_of,'caution.as_of'),meta.as_of,'caution.as_of','as_of')
    if (e.confirmed_at!==null) {const confirmed=instant(e.confirmed_at,'caution.confirmed_at');requireNotAfter(at,confirmed,'peak','confirmation');requireNotAfter(confirmed,String(e.as_of),'confirmation','event.as_of')}
    requireNotAfter(at,String(e.as_of),'peak','event.as_of'); day(e.peak_day,'peak_day');text(e.formula_version,'caution.formula_version')
    boolean(e.tentative,'caution.tentative'); requireExact(e.repainting,true,'caution.repainting'); requireExact(e.executable,false,'caution.executable')
    return {...e,bar_end:bar!.bar_end} as unknown as import('../types/newowProduct').NewowCautionEvent
  })
  return {
    reduce_ends: uniqueStrings(value.reduce_ends, 'chart.reduce_ends').map(raw => {
      const end = instant(raw, 'chart.reduce_end')
      const bar = bars.find(b => previewInstant(b.bar_end) === previewInstant(end))
      if (!bar?.observation_eligible) throw new Error('unowned main-rise reduction')
      return bar.bar_end
    }),
    breakout_events: normalizeBreakoutEvents(value.breakout_events, bars, meta.identity.frequency, meta.as_of, meta.identity.product),
    display_events: normalizeDisplayEvents(value.display_events, bars, meta.identity.frequency, meta.as_of),
    caution_events: cautionEvents,
    chart_from: chartFrom, chart_through: chartThrough, page_identity: sha256(value.page_identity, 'chart.page_identity'), price_unavailable_days: priceUnavailableDays,
    bars, frames, trend_channel: trendChannel, price_reference: priceReference, actions, hints, diagnostics: stringArray(value.diagnostics, 'chart.diagnostics'),
    next_before: nullableText(value.next_before, 'chart.next_before'), repainting: false,
    next_older_window: older,
    formal_signal_eligible: true, allowed_uses: allowed,
  }
}

function normalizeTrendChannel(
  payload: unknown,
  bars: readonly NewowProductBar[],
  meta: NewowProductMeta,
): NewowChartValue['trend_channel'] {
  if (payload === null) {
    if (meta.identity.strategy === 'trend') throw new Error('trend_channel is required for trend strategy')
    return null
  }
  if (meta.identity.strategy !== 'trend') throw new Error('trend_channel is only valid for trend strategy')
  const value = exactRecord(payload, 'trend_channel', ['kind', 'period', 'formula_version', 'points'])
  requireExact(value.kind, 'trend_channel', 'trend_channel.kind')
  requireExact(value.period, 10, 'trend_channel.period')
  requireExact(value.formula_version, 'newow_hhv_llv_channel_page_v1', 'trend_channel.formula_version')
  const points = array(value.points, 'trend_channel.points').map((payloadPoint, index) => {
    const field = `trend_channel.points[${index}]`
    const point = exactRecord({ calculation_segment_id: bars[index]?.calculation_segment_id, ...record(payloadPoint, field) }, field, [
      'bar_end', 'upper', 'lower', 'formula_version', 'status',
      'physical_contract', 'segment_id', 'source_identity', 'calculation_segment_id',
    ])
    const barEnd = instant(point.bar_end, `${field}.bar_end`)
    requireNotAfter(barEnd, meta.as_of, `${field}.bar_end`, 'meta.as_of')
    requireExact(point.formula_version, 'newow_hhv_llv_channel_page_v1', `${field}.formula_version`)
    const status = normalizeStatus(point.status, `${field}.status`)
    if (status.status !== 'ready' && status.status !== 'unavailable') throw new Error(`${field}.status must be ready or unavailable`)
    requireExact(status.evidence_status, 'ACTIVE_CODE_VERIFIED', `${field}.status.evidence_status`)
    const upper = point.upper === null ? null : decimal(point.upper, `${field}.upper`)
    const lower = point.lower === null ? null : decimal(point.lower, `${field}.lower`)
    if (status.status === 'ready' && (upper === null || lower === null)) throw new Error(`${field} ready point requires both values`)
    if (status.status === 'unavailable' && (upper !== null || lower !== null)) throw new Error(`${field} unavailable point must not contain values`)
    if ((upper !== null && compareDecimal(upper, '0') <= 0) || (lower !== null && compareDecimal(lower, '0') <= 0)) throw new Error(`${field} requires positive prices`)
    if (upper !== null && lower !== null && compareDecimal(upper, lower) < 0) throw new Error(`${field} upper is below lower`)
    return {
      bar_end: barEnd,
      upper,
      lower,
      formula_version: 'newow_hhv_llv_channel_page_v1' as const,
      status,
      physical_contract: contract(point.physical_contract, `${field}.physical_contract`),
      segment_id: text(point.segment_id, `${field}.segment_id`),
      source_identity: text(point.source_identity, `${field}.source_identity`),
      calculation_segment_id: text(point.calculation_segment_id, `${field}.calculation_segment_id`),
    }
  })
  if (points.length !== bars.length) throw new Error('trend_channel points must align exactly with bars')
  for (let index = 0; index < bars.length; index++) {
    const point = points[index]!
    const bar = bars[index]!
    if (point.bar_end !== bar.bar_end) throw new Error('trend_channel points must align exactly with bars')
    if (point.physical_contract !== bar.physical_contract || point.segment_id !== bar.segment_id || point.source_identity !== bar.source_identity || point.calculation_segment_id !== bar.calculation_segment_id) throw new Error('trend_channel point owner conflicts with its Bar')
  }
  return {
    kind: 'trend_channel',
    period: 10,
    formula_version: 'newow_hhv_llv_channel_page_v1',
    points,
  }
}

function normalizeChartPriceReference(payload: unknown, bars: readonly NewowProductBar[], meta: NewowProductMeta): NewowChartValue['price_reference'] {
  if (payload === null) return null
  const value = exactRecord(payload, 'chart.price_reference', ['surface', 'frequency', 'as_of', 'anchor_bar_end', 'physical_contract', 'segment_id', 'calculation_segment_id', 'input_sha256', 'formula_version', 'adapter_version', 'target', 'absorb'])
  requireExact(value.surface, 'chart_legend', 'chart.price_reference.surface')
  requireExact(value.frequency, meta.identity.frequency, 'chart.price_reference.frequency')
  sameInstant(value.as_of, meta.as_of, 'chart.price_reference.as_of')
  requireExact(value.formula_version, 'newow_chart_legend_hhv_llv10_page_v1', 'chart.price_reference.formula_version')
  requireExact(value.adapter_version, 'newow_chart_price_projection_v1', 'chart.price_reference.adapter_version')
  const anchor = bars.find(bar => bar.bar_end === instant(value.anchor_bar_end, 'chart.price_reference.anchor_bar_end'))
  if (!anchor || anchor.physical_contract !== contract(value.physical_contract, 'chart.price_reference.physical_contract') || anchor.segment_id !== text(value.segment_id, 'chart.price_reference.segment_id') || anchor.calculation_segment_id !== text(value.calculation_segment_id, 'chart.price_reference.calculation_segment_id')) throw new Error('chart.price_reference anchor conflicts with Bar')
  const price = (item: unknown, field: string) => { const point = exactRecord(item, field, ['raw', 'display', 'status']); const status = normalizeStatus(point.status, `${field}.status`); const raw = point.raw === null ? null : decimal(point.raw, `${field}.raw`); const display = point.display === null ? null : decimal(point.display, `${field}.display`); if ((status.status === 'ready') !== (raw !== null && display !== null)) throw new Error(`${field} status conflicts with values`); return { raw, display, status } }
  return { surface: 'chart_legend', frequency: meta.identity.frequency, as_of: meta.as_of, anchor_bar_end: anchor.bar_end, physical_contract: anchor.physical_contract, segment_id: anchor.segment_id, calculation_segment_id: anchor.calculation_segment_id, input_sha256: sha256(value.input_sha256, 'chart.price_reference.input_sha256'), formula_version: 'newow_chart_legend_hhv_llv10_page_v1', adapter_version: 'newow_chart_price_projection_v1', target: price(value.target, 'chart.price_reference.target'), absorb: price(value.absorb, 'chart.price_reference.absorb') }
}

function validateChartRelationships(
  bars: readonly NewowProductBar[],
  frames: readonly NewowProductFrame[],
  actions: readonly NewowProductAction[],
  hints: readonly NewowProductHint[],
  strategy: NewowProductMeta['identity']['strategy'],
): void {
  const barByEnd = new Map(bars.map((bar) => [bar.bar_end, bar]))
  for (const action of actions) {
    const bar = barByEnd.get(action.bar_end)!
    if (action.physical_contract !== bar.physical_contract || action.segment_id !== bar.segment_id || action.calculation_segment_id !== bar.calculation_segment_id) throw new Error('actions owner conflicts with its Bar')
    if (action.trading_day !== bar.trading_day) throw new Error('actions trading_day conflicts with its Bar')
  }
  for (const hint of hints) {
    const bar = barByEnd.get(hint.bar_end)!
    if (hint.physical_contract !== bar.physical_contract || hint.segment_id !== bar.segment_id || hint.calculation_segment_id !== bar.calculation_segment_id) throw new Error('hints owner conflicts with its Bar')
  }
  if (frames.length !== bars.length || frames.some((frame, index) => frame.bar_end !== bars[index]!.bar_end)) throw new Error('frames must align exactly with bars')
  for (const frame of frames) {
    const expectedActions = actions.filter((action) => action.bar_end === frame.bar_end).map((action) => action.signal_id)
    const expectedHints = hints.filter((hint) => hint.bar_end === frame.bar_end).map((hint) => hint.hint_id)
    if (!sameStrings(frame.action_ids, expectedActions)) throw new Error('frame.action_ids conflict with chart actions')
    if (!sameStrings(frame.hint_ids, expectedHints)) throw new Error('frame.hint_ids conflict with chart hints')
    const initialClears = actions.filter((action) => action.bar_end === frame.bar_end && action.trade_eligibility === 'INITIAL_CLEAR_NO_ENTRY')
    if (initialClears.length > 0 && (!['main_rise', 'trend'].includes(strategy) || frame.main_state !== 'CLEAR' || expectedActions.length !== 1 || !barByEnd.get(frame.bar_end)!.observation_eligible)) {
      throw new Error('INITIAL_CLEAR_NO_ENTRY conflicts with its initial CLEAR frame')
    }
  }
}

function normalizeBar(payload: unknown, index: number, asOf: string): NewowProductBar {
  const field = `bars[${index}]`
  const value = exactRecord(payload, field, [
    'bar_end', 'trading_day', 'open', 'high', 'low', 'close', 'volume', 'open_interest',
    'physical_contract', 'segment_id', 'calculation_segment_id', 'source_identity', 'observation_eligible', 'completed',
  ])
  const open = decimal(value.open, `${field}.open`)
  const high = decimal(value.high, `${field}.high`)
  const low = decimal(value.low, `${field}.low`)
  const close = decimal(value.close, `${field}.close`)
  if (compareDecimal(low, high) > 0 || compareDecimal(open, low) < 0 || compareDecimal(open, high) > 0 || compareDecimal(close, low) < 0 || compareDecimal(close, high) > 0) {
    throw new Error(`${field} has invalid OHLC order`)
  }
  requireExact(value.completed, true, `${field}.completed`)
  const barEnd = instant(value.bar_end, `${field}.bar_end`)
  requireNotAfter(barEnd, asOf, `${field}.bar_end`, 'meta.as_of')
  return {
    bar_end: barEnd, trading_day: day(value.trading_day, `${field}.trading_day`),
    open, high, low, close, volume: count(value.volume, `${field}.volume`),
    open_interest: value.open_interest === null ? null : count(value.open_interest, `${field}.open_interest`),
    physical_contract: contract(value.physical_contract, `${field}.physical_contract`),
    segment_id: text(value.segment_id, `${field}.segment_id`), calculation_segment_id: text(value.calculation_segment_id, `${field}.calculation_segment_id`), source_identity: text(value.source_identity, `${field}.source_identity`),
    observation_eligible: boolean(value.observation_eligible, `${field}.observation_eligible`), completed: true,
  }
}

function normalizeFrame(payload: unknown, index: number, barEnds: Set<string>, asOf: string): NewowProductFrame {
  const field = `frames[${index}]`
  const value = exactRecord(payload, field, ['bar_end', 'main_state', 'main_values', 'status', 'action_ids', 'hint_ids'])
  const barEnd = instant(value.bar_end, `${field}.bar_end`)
  requireNotAfter(barEnd, asOf, `${field}.bar_end`, 'meta.as_of')
  if (!barEnds.has(barEnd)) throw new Error(`${field} does not reference a chart bar`)
  const rawValues = record(value.main_values, `${field}.main_values`)
  const mainValues: Record<string, string | null> = {}
  for (const [key, item] of Object.entries(rawValues)) mainValues[text(key, `${field}.main_values key`)] = item === null ? null : decimal(item, `${field}.main_values.${key}`)
  return {
    bar_end: barEnd, main_state: literal(value.main_state, ['BUILD', 'HOLD', 'CLEAR', 'FLAT', 'UNAVAILABLE'], `${field}.main_state`),
    main_values: mainValues, status: normalizeStatus(value.status, `${field}.status`),
    action_ids: uniqueStrings(value.action_ids, `${field}.action_ids`), hint_ids: uniqueStrings(value.hint_ids, `${field}.hint_ids`),
  }
}

function normalizeAction(
  payload: unknown,
  index: number,
  barEnds: Set<string>,
  asOf: string,
  strategy: NewowProductMeta['identity']['strategy'],
): NewowProductAction {
  const field = `actions[${index}]`
  const value = exactRecord({anchor_price:null,...record(payload,field)}, field, ['anchor_price', 'signal_id', 'kind', 'bar_end', 'trading_day', 'reference_price', 'physical_contract', 'segment_id', 'calculation_segment_id', 'related_build_id', 'trade_eligibility', 'sequence'])
  const barEnd = instant(value.bar_end, `${field}.bar_end`)
  requireNotAfter(barEnd, asOf, `${field}.bar_end`, 'meta.as_of')
  if (!barEnds.has(barEnd)) throw new Error(`${field} does not reference a chart bar`)
  const kind = literal(value.kind, ['BUILD', 'CLEAR'], `${field}.kind`)
  const relatedBuildId = nullableText(value.related_build_id, `${field}.related_build_id`)
  const eligibility = literal(value.trade_eligibility, ['ELIGIBLE', 'WARMUP_ONLY', 'NO_ELIGIBLE_ENTRY', 'INITIAL_CLEAR_NO_ENTRY'], `${field}.trade_eligibility`)
  const sequence = count(value.sequence, `${field}.sequence`)
  if (eligibility === 'INITIAL_CLEAR_NO_ENTRY'
    && (!['main_rise', 'trend'].includes(strategy) || kind !== 'CLEAR' || relatedBuildId !== null || sequence !== 0)) {
    throw new Error(`${field} has an invalid INITIAL_CLEAR_NO_ENTRY contract`)
  }
  return {
    signal_id: text(value.signal_id, `${field}.signal_id`), kind,
    bar_end: barEnd, trading_day: day(value.trading_day, `${field}.trading_day`), reference_price: decimal(value.reference_price, `${field}.reference_price`), anchor_price:nullableDecimal(value.anchor_price,`${field}.anchor_price`),
    physical_contract: contract(value.physical_contract, `${field}.physical_contract`), segment_id: text(value.segment_id, `${field}.segment_id`), calculation_segment_id: text(value.calculation_segment_id, `${field}.calculation_segment_id`),
    related_build_id: relatedBuildId,
    trade_eligibility: eligibility,
    sequence,
  }
}

function normalizeHint(payload: unknown, index: number, barEnds: Set<string>, asOf: string): NewowProductHint {
  const field = `hints[${index}]`
  const value = exactRecord(payload, field, ['hint_id', 'kind', 'bar_end', 'known_at', 'anchor_price', 'physical_contract', 'segment_id', 'calculation_segment_id', 'retrospective', 'quantity_effect', 'sequence'])
  const barEnd = instant(value.bar_end, `${field}.bar_end`)
  requireNotAfter(barEnd, asOf, `${field}.bar_end`, 'meta.as_of')
  if (!barEnds.has(barEnd)) throw new Error(`${field} does not reference a chart bar`)
  requireExact(value.retrospective, false, `${field}.retrospective`)
  requireExact(value.quantity_effect, 'none', `${field}.quantity_effect`)
  const knownAt = instant(value.known_at, `${field}.known_at`)
  requireNotAfter(knownAt, asOf, `${field}.known_at`, 'meta.as_of')
  return {
    hint_id: text(value.hint_id, `${field}.hint_id`), kind: text(value.kind, `${field}.kind`), bar_end: barEnd,
    known_at: knownAt, anchor_price: value.anchor_price === null ? null : decimal(value.anchor_price, `${field}.anchor_price`),
    physical_contract: contract(value.physical_contract, `${field}.physical_contract`), segment_id: text(value.segment_id, `${field}.segment_id`), calculation_segment_id: text(value.calculation_segment_id, `${field}.calculation_segment_id`),
    retrospective: false, quantity_effect: 'none', sequence: value.sequence === null ? null : count(value.sequence, `${field}.sequence`),
  }
}

function normalizeReference(payload: unknown, meta: NewowProductMeta, expected: NormalizedExpected): NewowReferenceValue {
  const hasStorageMode = Object.prototype.hasOwnProperty.call(record(payload, 'reference.value'), 'storage_mode')
  const value = exactRecord(payload, 'reference.value', [
    'performance_since', 'performance_through', 'actual_available_through', 'reference_cutoff', 'reference_input_sha256',
    'history_coverage', 'unavailable_days', 'coverage_intervals',
    'summary', 'items', 'next_before', 'executable', 'auto_order', 'allowed_uses',
    ...(Object.prototype.hasOwnProperty.call(record(payload, 'reference.value'), 'curve_trades') ? ['curve_trades'] : []),
    ...(Object.prototype.hasOwnProperty.call(record(payload, 'reference.value'), 'page_performance') ? ['page_performance'] : []),
    ...(hasStorageMode ? ['storage_mode'] : []),
    ...(Object.prototype.hasOwnProperty.call(record(payload, 'reference.value'), 'fusion_comparison') ? ['fusion_comparison'] : []),
    ...(Object.prototype.hasOwnProperty.call(record(payload, 'reference.value'), 'theoretical') ? ['theoretical'] : []),
    ...(Object.prototype.hasOwnProperty.call(record(payload, 'reference.value'), 'holding_curve') ? ['holding_curve'] : []),
  ])
  if (hasStorageMode) requireExact(value.storage_mode, 'persisted', 'reference.storage_mode')
  const performanceSince = day(value.performance_since, 'reference.performance_since')
  const performanceThrough = day(value.performance_through, 'reference.performance_through')
  if (performanceSince > performanceThrough) throw new Error('reference performance window is invalid')
  if (expected.performanceSince !== undefined) requireExact(performanceSince, day(expected.performanceSince, 'expected.performance_since'), 'reference.performance_since')
  if (expected.performanceThrough !== undefined) requireExact(performanceThrough, day(expected.performanceThrough, 'expected.performance_through'), 'reference.performance_through')
  const referenceCutoff = instant(value.reference_cutoff, 'reference.reference_cutoff')
  const historyCoverage = literal(value.history_coverage, ['FULL', 'PARTIAL'], 'reference.history_coverage')
  const unavailableDays = array(value.unavailable_days, 'reference.unavailable_days').map((item, index) => day(item, `reference.unavailable_days[${index}]`))
  requireOrderedUnique(unavailableDays, (item) => item, 'reference.unavailable_days')
  const coverageIntervals = array(value.coverage_intervals, 'reference.coverage_intervals').map((item, index) => {
    const field = `reference.coverage_intervals[${index}]`
    const interval = exactRecord(item, field, ['since', 'through', 'status', 'physical_contract', 'segment_id', 'calculation_segment_id'])
    const since = day(interval.since, `${field}.since`)
    const through = day(interval.through, `${field}.through`)
    if (since > through) throw new Error(`${field} order is invalid`)
    return {
      since, through,
      status: literal(interval.status, ['VALID', 'WARMING', 'PRICE_UNAVAILABLE'], `${field}.status`),
      physical_contract: contract(interval.physical_contract, `${field}.physical_contract`),
      segment_id: text(interval.segment_id, `${field}.segment_id`),
      calculation_segment_id: interval.calculation_segment_id === null ? null : text(interval.calculation_segment_id, `${field}.calculation_segment_id`),
    }
  })
  if (coverageIntervals.some((interval, index) => index > 0 && interval.since <= coverageIntervals[index - 1]!.through)) throw new Error('reference coverage intervals overlap or are unordered')
  if ((historyCoverage === 'FULL') !== coverageIntervals.every((interval) => interval.status === 'VALID')) throw new Error('reference history coverage conflicts with intervals')
  if (unavailableDays.some((day) => !coverageIntervals.some((interval) => interval.status === 'PRICE_UNAVAILABLE' && interval.since <= day && day <= interval.through))) throw new Error('reference unavailable day conflicts with intervals')
  requireNotAfter(referenceCutoff, meta.as_of, 'reference.reference_cutoff', 'meta.as_of')
  const summary = normalizeSummary(value.summary)
  const items = array(value.items, 'reference.items').map((item, index) => normalizeTrade(item, index, meta, referenceCutoff))
  requireReferenceOrder(items)
  if (new Set(items.map((item) => item.reference_trade_id)).size !== items.length) throw new Error('reference.items contains duplicate IDs')
  requireExact(value.executable, false, 'reference.executable')
  requireExact(value.auto_order, false, 'reference.auto_order')
  return {
    page_performance: normalizePagePerformance(value.page_performance, meta.identity.strategy, meta.as_of, meta.identity.frequency),
    performance_since: performanceSince, performance_through: performanceThrough,
    actual_available_through: day(value.actual_available_through, 'reference.actual_available_through'),
    reference_cutoff: referenceCutoff,
    reference_input_sha256: sha256(value.reference_input_sha256, 'reference.reference_input_sha256'),
    history_coverage: historyCoverage, unavailable_days: unavailableDays, coverage_intervals: coverageIntervals,
    ...(value.fusion_comparison === undefined ? {} : { fusion_comparison: normalizeFusion(value.fusion_comparison, performanceSince, performanceThrough, value.reference_input_sha256, value.reference_cutoff) }),
    ...(value.theoretical === undefined ? {} : { theoretical: normalizeTheoretical(value.theoretical) }),
    ...(value.holding_curve === undefined ? {} : { holding_curve: normalizeHoldingCurve(value.holding_curve, referenceCutoff) }),
    summary, items, next_before: nullableText(value.next_before, 'reference.next_before'), executable: false, auto_order: false,
    ...(value.curve_trades === undefined ? {} : { curve_trades: array(value.curve_trades, 'reference.curve_trades').map((item, index) => normalizeTrade(item, index, meta, referenceCutoff)) }),
    ...(hasStorageMode ? { storage_mode: 'persisted' as const } : {}),
    allowed_uses: exactStringArray(value.allowed_uses, ['page_parity_reference', 'research_display'] as const, 'reference.allowed_uses'),
  }
}

function normalizeSummary(payload: unknown): NewowReferenceSummary {
  const value = exactRecord(payload, 'reference.summary', [
    'membership_policy', 'closed_count', 'win_count', 'loss_count', 'flat_count', 'win_rate_pct',
    'mean_return_pct', 'sum_return_percentage_points', 'open_count', 'interrupted_count', 'rollover_interrupted_count', 'data_interrupted_count', 'initial_count',
  ])
  const result = {
    membership_policy: text(value.membership_policy, 'summary.membership_policy'),
    closed_count: count(value.closed_count, 'summary.closed_count'), win_count: count(value.win_count, 'summary.win_count'),
    loss_count: count(value.loss_count, 'summary.loss_count'), flat_count: count(value.flat_count, 'summary.flat_count'),
    win_rate_pct: nullableDecimal(value.win_rate_pct, 'summary.win_rate_pct'), mean_return_pct: nullableDecimal(value.mean_return_pct, 'summary.mean_return_pct'),
    sum_return_percentage_points: nullableDecimal(value.sum_return_percentage_points, 'summary.sum_return_percentage_points'),
    open_count: count(value.open_count, 'summary.open_count'), interrupted_count: count(value.interrupted_count, 'summary.interrupted_count'),
    rollover_interrupted_count: count(value.rollover_interrupted_count, 'summary.rollover_interrupted_count'),
    data_interrupted_count: count(value.data_interrupted_count, 'summary.data_interrupted_count'),
    initial_count: count(value.initial_count, 'summary.initial_count'),
  }
  if (result.closed_count !== result.win_count + result.loss_count + result.flat_count) throw new Error('reference summary CLOSED counts conflict')
  if (result.interrupted_count !== result.rollover_interrupted_count + result.data_interrupted_count) throw new Error('reference summary interrupted counts conflict')
  if (result.closed_count === 0 && (result.win_rate_pct !== null || result.mean_return_pct !== null || result.sum_return_percentage_points !== null)) {
    throw new Error('zero CLOSED summary must keep performance metrics null')
  }
  return result
}

function normalizeTrade(payload: unknown, index: number, meta: NewowProductMeta, referenceCutoff: string): NewowReferenceTrade {
  const field = `reference.items[${index}]`
  const raw = record(payload, field)
  const tradeKeys = Object.prototype.hasOwnProperty.call(raw, 'input_quality_policy')
    ? [
      'reference_trade_id', 'product', 'strategy_code', 'frequency', 'physical_contract', 'segment_id', 'calculation_segment_id', 'formula_versions',
      'reference_model_version', 'futures_adaptation_version', 'input_quality_policy', 'entry_signal_id', 'entry_sequence', 'entry_bar_end', 'entry_trading_day',
      'entry_reference_price', 'exit_signal_id', 'exit_bar_end', 'exit_trading_day', 'exit_reference_price', 'status', 'holding_bars',
      'reference_return_pct', 'mark_bar_end', 'mark_reference_price', 'mark_change_pct', 'interrupted_at', 'interruption_reason',
      'statistics_membership', 'hint_ids',
    ] as const
    : [
      'reference_trade_id', 'product', 'strategy_code', 'frequency', 'physical_contract', 'segment_id', 'calculation_segment_id', 'formula_versions',
      'reference_model_version', 'futures_adaptation_version', 'entry_signal_id', 'entry_sequence', 'entry_bar_end', 'entry_trading_day',
      'entry_reference_price', 'exit_signal_id', 'exit_bar_end', 'exit_trading_day', 'exit_reference_price', 'status', 'holding_bars',
      'reference_return_pct', 'mark_bar_end', 'mark_reference_price', 'mark_change_pct', 'interrupted_at', 'interruption_reason',
      'statistics_membership', 'hint_ids',
    ] as const
  const value = exactRecord(payload, field, tradeKeys)
  requireExact(value.product, meta.identity.product, `${field}.product`)
  requireExact(value.strategy_code, meta.identity.strategy, `${field}.strategy_code`)
  requireExact(value.frequency, meta.identity.frequency, `${field}.frequency`)
  if (!sameStrings(stringArray(value.formula_versions, `${field}.formula_versions`), meta.identity.formula_versions)) throw new Error(`${field}.formula_versions conflict`)
  requireExact(value.reference_model_version, meta.reference_model_version, `${field}.reference_model_version`)
  requireExact(value.futures_adaptation_version, meta.futures_adaptation_version, `${field}.futures_adaptation_version`)
  const tradePolicy = Object.prototype.hasOwnProperty.call(value, 'input_quality_policy')
    ? literal(value.input_quality_policy, ['newow_input_quality_v1', 'newow_daily_input_quality_v2', 'newow_weekly_input_quality_v2'] as const, `${field}.input_quality_policy`)
    : undefined
  if (tradePolicy !== meta.identity.input_quality_policy) throw new Error(`${field}.input_quality_policy conflict`)
  const status = literal(value.status, ['OPEN', 'CLOSED', 'ROLLOVER_INTERRUPTED', 'DATA_INTERRUPTED'], `${field}.status`)
  const exitSignal = nullableText(value.exit_signal_id, `${field}.exit_signal_id`)
  const exitBar = nullableInstant(value.exit_bar_end, `${field}.exit_bar_end`)
  const exitDay = nullableDay(value.exit_trading_day, `${field}.exit_trading_day`)
  const exitPrice = nullableDecimal(value.exit_reference_price, `${field}.exit_reference_price`)
  const referenceReturn = nullableDecimal(value.reference_return_pct, `${field}.reference_return_pct`)
  const entryBar = instant(value.entry_bar_end, `${field}.entry_bar_end`)
  const markBar = nullableInstant(value.mark_bar_end, `${field}.mark_bar_end`)
  const interruptedAt = nullableInstant(value.interrupted_at, `${field}.interrupted_at`)
  if (status === 'CLOSED' && [exitSignal, exitBar, exitDay, exitPrice, referenceReturn].some((item) => item === null)) throw new Error(`${field} CLOSED facts are incomplete`)
  if (status !== 'CLOSED' && [exitSignal, exitBar, exitDay, exitPrice, referenceReturn].some((item) => item !== null)) throw new Error(`${field} non-CLOSED facts expose an exit`)
  requireNotAfter(entryBar, referenceCutoff, `${field}.entry_bar_end`, 'reference.reference_cutoff')
  for (const [name, timestamp] of [['exit_bar_end', exitBar], ['mark_bar_end', markBar], ['interrupted_at', interruptedAt]] as const) {
    if (timestamp === null) continue
    requireNotAfter(timestamp, referenceCutoff, `${field}.${name}`, 'reference.reference_cutoff')
    if (Date.parse(timestamp) < Date.parse(entryBar)) throw new Error(`${field}.${name} order is invalid`)
  }
  if (markBar !== null && interruptedAt !== null && Date.parse(interruptedAt) < Date.parse(markBar)) throw new Error(`${field}.interrupted_at order is invalid`)
  return {
    reference_trade_id: text(value.reference_trade_id, `${field}.reference_trade_id`), product: meta.identity.product,
    strategy_code: meta.identity.strategy, frequency: meta.identity.frequency, physical_contract: contract(value.physical_contract, `${field}.physical_contract`),
    segment_id: text(value.segment_id, `${field}.segment_id`), calculation_segment_id: text(value.calculation_segment_id, `${field}.calculation_segment_id`), formula_versions: meta.identity.formula_versions,
    reference_model_version: meta.reference_model_version, futures_adaptation_version: meta.futures_adaptation_version,
    ...(tradePolicy === undefined ? {} : { input_quality_policy: tradePolicy }),
    entry_signal_id: text(value.entry_signal_id, `${field}.entry_signal_id`), entry_sequence: count(value.entry_sequence, `${field}.entry_sequence`),
    entry_bar_end: entryBar, entry_trading_day: day(value.entry_trading_day, `${field}.entry_trading_day`),
    entry_reference_price: decimal(value.entry_reference_price, `${field}.entry_reference_price`), exit_signal_id: exitSignal,
    exit_bar_end: exitBar, exit_trading_day: exitDay, exit_reference_price: exitPrice, status,
    holding_bars: count(value.holding_bars, `${field}.holding_bars`), reference_return_pct: referenceReturn,
    mark_bar_end: markBar, mark_reference_price: nullableDecimal(value.mark_reference_price, `${field}.mark_reference_price`),
    mark_change_pct: nullableDecimal(value.mark_change_pct, `${field}.mark_change_pct`), interrupted_at: interruptedAt,
    interruption_reason: nullableText(value.interruption_reason, `${field}.interruption_reason`), statistics_membership: nullableText(value.statistics_membership, `${field}.statistics_membership`),
    hint_ids: uniqueStrings(value.hint_ids, `${field}.hint_ids`),
  }
}

export function readNewowIndicatorPane(payload: unknown, component: Exclude<NewowAuxiliaryValue['component'], 'macd' | 'cup_handle'>) {
  const pane = exactRecord(payload, 'indicator pane', ['availability', 'formula_version', 'value'])
  const status = normalizeStatus(pane.availability, 'indicator pane availability')
  const value = normalizeStandaloneAuxiliary(pane.value, component)
  requireExact(value.formula_version, pane.formula_version, 'indicator pane formula')
  return { status, value }
}

function normalizeAuxiliary(payload: unknown, meta: NewowProductMeta, expectedComponent?: NewowAuxiliaryValue['component']): NewowAuxiliaryValue {
  if (record(payload, 'auxiliary.value').component === 'macd') {
    if (expectedComponent !== undefined) requireExact(expectedComponent, 'macd', 'auxiliary.component')
    return normalizeMacd(payload, meta)
  }
  return normalizeStandaloneAuxiliary(payload, expectedComponent)
}

function normalizeStandaloneAuxiliary(payload: unknown, expectedComponent?: NewowAuxiliaryValue['component']): NewowLegacyAuxiliaryValue {
  const value = exactRecord(payload, 'auxiliary.value', ['component', 'formula_version', 'segments', 'repainting', 'formal_signal_eligible', 'page_parity', 'source_category', 'allowed_uses'])
  requireExact(value.source_category, 'guiyi_product_auxiliary_adapter', 'auxiliary.source_category')
  const component = literal(value.component, ['main_force_control', 'up_down_energy', 'trend_reversal', 'zhaoyao_mirror', 'cup_handle'], 'auxiliary.component')
  if (expectedComponent !== undefined) requireExact(component, expectedComponent, 'auxiliary.component')
  const formulaVersion = text(value.formula_version, 'auxiliary.formula_version')
  const segments = array(value.segments, 'auxiliary.segments').map((segment, index) => {
    const field = `auxiliary.segments[${index}]`
    const item = exactRecord(segment, field, ['physical_contract', 'segment_id', 'bar_ends', 'status', 'data'])
    const barEnds = array(item.bar_ends, `${field}.bar_ends`).map((barEnd, barIndex) => instant(barEnd, `${field}.bar_ends[${barIndex}]`))
    requireOrderedUnique(barEnds, (barEnd) => barEnd, `${field}.bar_ends`)
    return {
      physical_contract: contract(item.physical_contract, `${field}.physical_contract`),
      segment_id: text(item.segment_id, `${field}.segment_id`),
      bar_ends: barEnds,
      status: normalizeStatus(item.status, `${field}.status`),
      data: item.data === null ? null : normalizeAuxiliaryData(item.data, component, formulaVersion, barEnds.length, `${field}.data`),
    }
  })
  return {
    component, formula_version: formulaVersion, segments,
    repainting: boolean(value.repainting, 'auxiliary.repainting'), formal_signal_eligible: boolean(value.formal_signal_eligible, 'auxiliary.formal_signal_eligible'),
    page_parity: boolean(value.page_parity, 'auxiliary.page_parity'), source_category: 'guiyi_product_auxiliary_adapter',
    allowed_uses: stringArray(value.allowed_uses, 'auxiliary.allowed_uses'),
  }
}

// Indicator kernel parameters_hash is the first 16 lowercase hex characters of
// its canonical parameter digest; it is distinct from snapshot SHA-256 fields.
function macdParametersHash(value: unknown, field: string): string {
  const result = text(value, field)
  if (!/^[0-9a-f]{16}$/.test(result)) throw new Error(`${field} must match the kernel parameter hash format`)
  return result
}

function normalizeMacd(payload: unknown, meta: NewowProductMeta): NewowMacdValue {
  const field = 'auxiliary.value'
  const value = exactRecord(payload, field, ['component', 'formula_version', 'display_adapter_version', 'parameters', 'parameters_hash', 'segments', 'repainting', 'formal_signal_eligible', 'page_parity', 'source_category', 'allowed_uses'])
  requireExact(value.display_adapter_version, NEWOW_MACD_DISPLAY_ADAPTER_VERSION, `${field}.display_adapter_version`)
  requireExact(value.formula_version, NEWOW_MACD_FORMULA_VERSION, `${field}.formula_version`)
  requireExact(value.source_category, 'guiyi_product_auxiliary_adapter', `${field}.source_category`)
  for (const key of ['repainting', 'formal_signal_eligible', 'page_parity']) requireExact(value[key], false, `${field}.${key}`)
  const expectedParameters = { fast: 12, slow: 26, signal: 9 } as const
  const parameters = exactRecord(value.parameters, `${field}.parameters`, Object.keys(expectedParameters))
  for (const [key, expected] of Object.entries(expectedParameters)) requireExact(parameters[key], expected, `${field}.parameters.${key}`)
  const seen = new Set<string>()
  const asOf = previewInstant(meta.as_of)
  let previousEnd: bigint | null = null
  const segments = array(value.segments, `${field}.segments`).map((payload, index) => {
    const path = `${field}.segments[${index}]`
    const segment = exactRecord(payload, path, ['physical_contract', 'segment_id', 'bar_ends', 'status', 'data'])
    const physical = contract(segment.physical_contract, `${path}.physical_contract`)
    if (physical.replace(/\d+$/, '').toLowerCase() !== meta.identity.product) throw new Error(`${path}.physical_contract conflicts with product`)
    const segmentId = text(segment.segment_id, `${path}.segment_id`)
    if (seen.has(segmentId)) throw new Error(`${path}.segment_id duplicates an owner`)
    seen.add(segmentId)
    const ends = array(segment.bar_ends, `${path}.bar_ends`).map((item, i) => instant(item, `${path}.bar_ends[${i}]`))
    if (!ends.length) throw new Error(`${path}.bar_ends is empty`)
    const endInstants = ends.map(end => {
      const timestamp = previewInstant(end)
      if (timestamp === null || asOf === null || (previousEnd !== null && timestamp <= previousEnd) || timestamp > asOf) throw new Error(`${path}.bar_ends order or as_of conflict`)
      previousEnd = timestamp
      return timestamp
    })
    const data = exactRecord(segment.data, `${path}.data`, ['dif', 'dea', 'histogram'])
    const points = (key: string): NewowMacdPoint[] => {
      const items = array(data[key], `${path}.data.${key}`)
      requireAligned(ends.length, path, items)
      return items.map((payload, i) => {
        const location = `${path}.data.${key}[${i}]`
        const point = exactRecord(payload, location, ['bar_end', 'value', 'ready', 'valid', 'reason'])
        const barEnd = ends[i]!
        if (previewInstant(instant(point.bar_end, `${location}.bar_end`)) !== endInstants[i]) throw new Error(`${location}.bar_end conflicts with segment Bar`)
        const number = point.value === null ? null : finiteNumber(point.value, `${location}.value`)
        const ready = boolean(point.ready, `${location}.ready`), valid = boolean(point.valid, `${location}.valid`)
        const reason = nullableText(point.reason, `${location}.reason`)
        const consistent = ready
          ? valid && number !== null && reason === null
          : number === null && reason !== null && valid === (reason === 'warming_up')
        if (!consistent) throw new Error(`${location} point state contradicts value/reason`)
        return { bar_end: barEnd, value: number, ready, valid, reason }
      })
    }
    const aligned = { dif: points('dif'), dea: points('dea'), histogram: points('histogram') }
    for (const [i, dif] of aligned.dif.entries()) {
      for (const point of [aligned.dea[i]!, aligned.histogram[i]!]) {
        if (point.ready !== dif.ready || point.valid !== dif.valid || point.reason !== dif.reason) throw new Error(`${path}.data[${i}] point states disagree`)
      }
    }
    const status = normalizeStatus(segment.status, `${path}.status`)
    const last = aligned.dif[ends.length - 1]!
    requireExact(status.status, last.ready ? 'ready' : last.valid ? 'warming' : 'unavailable', `${path}.status.status`)
    return { physical_contract: physical, segment_id: segmentId, bar_ends: ends, status, data: aligned }
  })
  return { component: 'macd', formula_version: NEWOW_MACD_FORMULA_VERSION, display_adapter_version: NEWOW_MACD_DISPLAY_ADAPTER_VERSION, parameters: expectedParameters,
    parameters_hash: macdParametersHash(value.parameters_hash, `${field}.parameters_hash`), segments, repainting: false, formal_signal_eligible: false, page_parity: false, source_category: 'guiyi_product_auxiliary_adapter',
    allowed_uses: exactStringArray(value.allowed_uses, ['research_display'] as const, `${field}.allowed_uses`) }
}

function normalizeAuxiliaryData(payload: unknown, component: NewowAuxiliaryValue['component'], formulaVersion: string, size: number, field: string) {
  if (component === 'cup_handle') {
    return array(payload, field).map((item, index) => normalizeCupWitness(item, `${field}[${index}]`, formulaVersion))
  }
  if (component === 'trend_reversal') {
    const value = exactRecord(payload, field, ['wr1', 'wr2', 'bias', 'rebound', 'adjust', 'ma120', 'hhv', 'llv', 'enough', 'bar_count', 'formula_version'])
    const result = {
      wr1: finiteArray(value.wr1, `${field}.wr1`), wr2: finiteArray(value.wr2, `${field}.wr2`),
      bias: finiteArray(value.bias, `${field}.bias`), rebound: finiteArray(value.rebound, `${field}.rebound`),
      adjust: finiteArray(value.adjust, `${field}.adjust`), ma120: finiteArray(value.ma120, `${field}.ma120`),
      hhv: finiteArray(value.hhv, `${field}.hhv`), llv: finiteArray(value.llv, `${field}.llv`),
      enough: boolean(value.enough, `${field}.enough`), bar_count: count(value.bar_count, `${field}.bar_count`),
      formula_version: text(value.formula_version, `${field}.formula_version`),
    }
    requireAligned(size, field, result.wr1, result.wr2, result.bias, result.rebound, result.adjust, result.ma120, result.hhv, result.llv)
    requireExact(result.bar_count, size, `${field}.bar_count`)
    requireExact(result.enough, size >= 120, `${field}.enough`)
    requireExact(result.formula_version, formulaVersion, `${field}.formula_version`)
    return result
  }
  if (component === 'main_force_control') {
    const value = exactRecord(payload, field, ['kongpan', 'status', 'current_status', 'formula_version'])
    const result: NewowMainForceControlData = {
      kongpan: finiteArray(value.kongpan, `${field}.kongpan`), status: stringArray(value.status, `${field}.status`),
      current_status: text(value.current_status, `${field}.current_status`), formula_version: text(value.formula_version, `${field}.formula_version`),
    }
    requireAligned(size, field, result.kongpan, result.status)
    requireExact(result.formula_version, formulaVersion, `${field}.formula_version`)
    return result
  }
  if (component === 'zhaoyao_mirror') {
    const value = exactRecord({tentative:[],confirmation_index:[],last_bar_fresh_peak:false,candidate_peak_index:null,...record(payload,field)}, field, ['entry', 'wash', 'distribution', 'markup', 'exit', 'inducement', 'peaks', 'caution', 'tentative', 'confirmation_index', 'last_bar_fresh_peak', 'candidate_peak_index', 'repainting', 'formal_signal_eligible', 'formula_version'])
    requireExact(value.repainting, true, `${field}.repainting`); requireExact(value.formal_signal_eligible, false, `${field}.formal_signal_eligible`)
    const result: NewowZhaoyaoMirrorData = {
      entry: finiteArray(value.entry, `${field}.entry`), wash: finiteArray(value.wash, `${field}.wash`),
      distribution: finiteArray(value.distribution, `${field}.distribution`), markup: finiteArray(value.markup, `${field}.markup`),
      exit: finiteArray(value.exit, `${field}.exit`), inducement: finiteArray(value.inducement, `${field}.inducement`),
      tentative: value.tentative === undefined ? [] : integerArray(value.tentative, `${field}.tentative`),
      confirmation_index: value.confirmation_index === undefined ? [] : integerArray(value.confirmation_index, `${field}.confirmation_index`),
      last_bar_fresh_peak: value.last_bar_fresh_peak === undefined ? false : boolean(value.last_bar_fresh_peak, `${field}.last_bar_fresh_peak`),
      candidate_peak_index: value.candidate_peak_index == null ? null : integer(value.candidate_peak_index, `${field}.candidate_peak_index`),
      peaks: integerArray(value.peaks, `${field}.peaks`), caution: integerArray(value.caution, `${field}.caution`),
      repainting: true, formal_signal_eligible: false, formula_version: text(value.formula_version, `${field}.formula_version`),
    }
    requireAligned(size, field, result.entry, result.wash, result.distribution, result.markup, result.exit, result.inducement, result.peaks, result.caution)
    requireExact(result.formula_version, formulaVersion, `${field}.formula_version`)
    return result
  }
  const value = exactRecord(payload, field, ['var4', 'ma10', 'band_entry', 'rebound_entry', 'oversold_entry', 'var3', 'ma120', 'formula_version'])
  const result: NewowUpDownEnergyData = {
    var4: array(value.var4, `${field}.var4`).map((item, index) => item === null ? null : finiteNumber(item, `${field}.var4[${index}]`)),
    ma10: finiteArray(value.ma10, `${field}.ma10`), band_entry: integerArray(value.band_entry, `${field}.band_entry`),
    rebound_entry: integerArray(value.rebound_entry, `${field}.rebound_entry`), oversold_entry: integerArray(value.oversold_entry, `${field}.oversold_entry`),
    var3: finiteArray(value.var3, `${field}.var3`), ma120: finiteArray(value.ma120, `${field}.ma120`),
    formula_version: text(value.formula_version, `${field}.formula_version`),
  }
  requireAligned(size, field, result.var4, result.ma10, result.band_entry, result.rebound_entry, result.oversold_entry, result.var3, result.ma120)
  requireExact(result.formula_version, formulaVersion, `${field}.formula_version`)
  return result
}

function normalizeCupWitness(payload: unknown, field: string, formulaVersion: string): NewowCupWitness {
  const value = exactRecord(payload, field, ['witness_id', 'candidate_id', 'left_rim', 'bottom', 'right_rim', 'handle_extreme', 'pivot_price', 'confirmed_at', 'score', 'score_breakdown', 'volume_facts', 'right_leg_median_exact', 'handle_median_exact', 'handle_baseline_median_exact', 'profile_identity', 'formula_version'])
  const result: NewowCupWitness = {
    witness_id: text(value.witness_id, `${field}.witness_id`), candidate_id: text(value.candidate_id, `${field}.candidate_id`),
    left_rim: normalizeCupPivot(value.left_rim, `${field}.left_rim`), bottom: normalizeCupPivot(value.bottom, `${field}.bottom`),
    right_rim: normalizeCupPivot(value.right_rim, `${field}.right_rim`), handle_extreme: normalizeCupPivot(value.handle_extreme, `${field}.handle_extreme`),
    pivot_price: decimal(value.pivot_price, `${field}.pivot_price`), confirmed_at: instant(value.confirmed_at, `${field}.confirmed_at`),
    score: finiteNumber(value.score, `${field}.score`), score_breakdown: pairArray(value.score_breakdown, `${field}.score_breakdown`),
    volume_facts: pairArray(value.volume_facts, `${field}.volume_facts`), right_leg_median_exact: decimal(value.right_leg_median_exact, `${field}.right_leg_median_exact`),
    handle_median_exact: decimal(value.handle_median_exact, `${field}.handle_median_exact`), handle_baseline_median_exact: decimal(value.handle_baseline_median_exact, `${field}.handle_baseline_median_exact`),
    profile_identity: text(value.profile_identity, `${field}.profile_identity`), formula_version: text(value.formula_version, `${field}.formula_version`),
  }
  requireExact(result.formula_version, formulaVersion, `${field}.formula_version`)
  return result
}

function normalizeCupPivot(payload: unknown, field: string): NewowCupPivotValue {
  const value = exactRecord(payload, field, ['kind', 'price', 'pivot_at', 'confirmed_at', 'pivot_index', 'confirmed_index', 'atr_at_pivot'])
  return { kind: text(value.kind, `${field}.kind`), price: decimal(value.price, `${field}.price`), pivot_at: instant(value.pivot_at, `${field}.pivot_at`), confirmed_at: instant(value.confirmed_at, `${field}.confirmed_at`), pivot_index: count(value.pivot_index, `${field}.pivot_index`), confirmed_index: count(value.confirmed_index, `${field}.confirmed_index`), atr_at_pivot: finiteNumber(value.atr_at_pivot, `${field}.atr_at_pivot`) }
}

function normalizeExplanation(payload: unknown, meta: NewowProductMeta): NewowExplanationValue {
  const value = exactRecord(payload, 'explanation.value', ['context', 'composite', 'target_absorb', 'sources', 'page_parity', 'allowed_uses', ...(Object.prototype.hasOwnProperty.call(record(payload, 'explanation.value'), 'decision_v2') ? ['decision_v2'] : [])])
  requireExact(value.page_parity, false, 'explanation.page_parity')
  return {
    ...(value.decision_v2 === undefined ? {} : { decision_v2: normalizeDecisionV2(value.decision_v2, meta) }),
    context: normalizeContext(value.context, meta), composite: normalizeCompositeResult(value.composite, meta),
    target_absorb: normalizeTargetResult(value.target_absorb, meta),
    sources: array(value.sources, 'explanation.sources').map((source, index) => normalizeSourceFact(source, `explanation.sources[${index}]`, meta)), page_parity: false,
    allowed_uses: exactStringArray(value.allowed_uses, ['research_explanation', 'product_display'] as const, 'explanation.allowed_uses'),
  }
}

function normalizeComparator(payload: unknown, meta: NewowProductMeta): NewowComparatorValue {
  const value = exactRecord(payload, 'comparator.value', ['result', 'executable', 'page_parity', 'synthetic_terminal_is_reference_exit', 'allowed_uses'])
  requireExact(value.executable, false, 'comparator.executable'); requireExact(value.page_parity, false, 'comparator.page_parity')
  requireExact(value.synthetic_terminal_is_reference_exit, false, 'comparator.synthetic_terminal_is_reference_exit')
  return { result: value.result === null ? null : normalizeComparatorResult(value.result, meta), executable: false, page_parity: false, synthetic_terminal_is_reference_exit: false, allowed_uses: exactStringArray(value.allowed_uses, ['in_sample_comparison'] as const, 'comparator.allowed_uses') }
}

function normalizeContext(payload: unknown, meta: NewowProductMeta): NewowContextSnapshot {
  const value = exactRecord(payload, 'explanation.context', ['as_of', 'weekly', 'daily', 'hourly', 'missing_frequencies', 'recompute_mode', 'historical_database_knowledge_reconstructed'])
  const asOf = sameInstant(value.as_of, meta.as_of, 'explanation.context.as_of')
  requireExact(value.historical_database_knowledge_reconstructed, false, 'explanation.context.historical_database_knowledge_reconstructed')
  const missing = array(value.missing_frequencies, 'explanation.context.missing_frequencies').map((item, index) => literal(item, FREQUENCIES, `explanation.context.missing_frequencies[${index}]`))
  if (new Set(missing).size !== missing.length) throw new Error('explanation.context.missing_frequencies contains duplicates')
  return { as_of: asOf, weekly: normalizeContextSlot(value.weekly, '1w', meta), daily: normalizeContextSlot(value.daily, '1d', meta), hourly: normalizeContextSlot(value.hourly, '60m', meta), missing_frequencies: missing, recompute_mode: text(value.recompute_mode, 'explanation.context.recompute_mode'), historical_database_knowledge_reconstructed: false }
}

function normalizeContextSlot(payload: unknown, expectedFrequency: NewowProductMeta['identity']['frequency'], meta: NewowProductMeta): NewowContextSlot {
  const field = `explanation.context.${expectedFrequency}`
  const value = exactRecord(payload, field, ['frequency', 'as_of', 'availability', 'confirmation_status', 'identity', 'bar_end', 'source_identity', 'physical_contract', 'segment_id', 'formula_versions', 'main_state'])
  requireExact(value.frequency, expectedFrequency, `${field}.frequency`)
  // Composite context is supplied by trend replay, regardless of the selected page strategy.
  const identity = value.identity === null ? null : normalizeWireIdentity(value.identity, `${field}.identity`, { product: meta.identity.product, strategy: 'trend', frequency: expectedFrequency })
  const formulas = stringArray(value.formula_versions, `${field}.formula_versions`)
  if (identity !== null && !sameStrings(formulas, identity.formula_versions)) throw new Error(`${field}.formula_versions conflict with identity`)
  return { frequency: expectedFrequency, as_of: sameInstant(value.as_of, meta.as_of, `${field}.as_of`), availability: normalizeStatus(value.availability, `${field}.availability`), confirmation_status: normalizeStatus(value.confirmation_status, `${field}.confirmation_status`), identity, bar_end: nullableInstant(value.bar_end, `${field}.bar_end`), source_identity: nullableText(value.source_identity, `${field}.source_identity`), physical_contract: value.physical_contract === null ? null : contract(value.physical_contract, `${field}.physical_contract`), segment_id: nullableText(value.segment_id, `${field}.segment_id`), formula_versions: formulas, main_state: value.main_state === null ? null : literal(value.main_state, ['BUILD', 'HOLD', 'CLEAR', 'FLAT', 'UNAVAILABLE'] as const, `${field}.main_state`) }
}

function normalizeSourceFact(payload: unknown, field: string, meta: NewowProductMeta): NewowSourceFact {
  const value = exactRecord(payload, field, ['role', 'source_category', 'adapter_version', 'formula_versions', 'frequency', 'bar_end', 'physical_contract', 'segment_id', 'as_of', 'dependency_sha256', 'status', 'reason_code'])
  return { role: text(value.role, `${field}.role`), source_category: text(value.source_category, `${field}.source_category`), adapter_version: text(value.adapter_version, `${field}.adapter_version`), formula_versions: stringArray(value.formula_versions, `${field}.formula_versions`), frequency: value.frequency === null ? null : literal(value.frequency, FREQUENCIES, `${field}.frequency`), bar_end: nullableInstant(value.bar_end, `${field}.bar_end`), physical_contract: value.physical_contract === null ? null : contract(value.physical_contract, `${field}.physical_contract`), segment_id: nullableText(value.segment_id, `${field}.segment_id`), as_of: sameInstant(value.as_of, meta.as_of, `${field}.as_of`), dependency_sha256: value.dependency_sha256 === null ? null : sha256(value.dependency_sha256, `${field}.dependency_sha256`), status: literal(value.status, ['ready', 'unavailable', 'evidence_required'], `${field}.status`), reason_code: nullableText(value.reason_code, `${field}.reason_code`) }
}

function normalizeCompositeResult(payload: unknown, meta: NewowProductMeta): NewowCompositeResult {
  const field = 'explanation.composite'
  const value = exactRecord(payload, field, ['status', 'evidence_status', 'reason_code', 'as_of', 'formula_versions', 'source_bars', 'value'])
  const status = normalizeStatusFields(value, field)
  return { ...status, as_of: sameInstant(value.as_of, meta.as_of, `${field}.as_of`), formula_versions: stringArray(value.formula_versions, `${field}.formula_versions`), source_bars: array(value.source_bars, `${field}.source_bars`).map((item, index) => normalizeSourceBars(item, `${field}.source_bars[${index}]`, meta)), value: value.value === null ? null : normalizeCompositeValue(value.value, `${field}.value`) }
}

function normalizeSourceBars(payload: unknown, field: string, meta: NewowProductMeta): NewowSourceBars {
  const value = exactRecord(payload, field, ['usage', 'fact_names', 'frequency', 'physical_contract', 'segment_id', 'source_identities', 'count', 'first_bar_end', 'last_bar_end', 'first_trading_day', 'last_trading_day', 'as_of', 'in_sample', 'repainting', 'repaint_status', 'input_status'])
  const first = nullableInstant(value.first_bar_end, `${field}.first_bar_end`); const last = nullableInstant(value.last_bar_end, `${field}.last_bar_end`)
  if (first !== null && last !== null && Date.parse(first) > Date.parse(last)) throw new Error(`${field} source order is invalid`)
  return { usage: text(value.usage, `${field}.usage`), fact_names: stringArray(value.fact_names, `${field}.fact_names`), frequency: literal(value.frequency, FREQUENCIES, `${field}.frequency`), physical_contract: value.physical_contract === null ? null : contract(value.physical_contract, `${field}.physical_contract`), segment_id: nullableText(value.segment_id, `${field}.segment_id`), source_identities: stringArray(value.source_identities, `${field}.source_identities`), count: count(value.count, `${field}.count`), first_bar_end: first, last_bar_end: last, first_trading_day: nullableDay(value.first_trading_day, `${field}.first_trading_day`), last_trading_day: nullableDay(value.last_trading_day, `${field}.last_trading_day`), as_of: sameInstant(value.as_of, meta.as_of, `${field}.as_of`), in_sample: boolean(value.in_sample, `${field}.in_sample`), repainting: boolean(value.repainting, `${field}.repainting`), repaint_status: normalizeStatus(value.repaint_status, `${field}.repaint_status`), input_status: normalizeStatus(value.input_status, `${field}.input_status`) }
}

function normalizeCompositeValue(payload: unknown, field: string): NewowCompositeValue {
  const value = exactRecord(payload, field, ['decision', 'direction', 'certainty', 'volatility', 'first_action', 'week_day_matrix', 'subfeatures', 'input_facts', 'warning_branches_unreachable', 'diagnostic_tokens', 'ai_copy', 'six_combo_ranking', 'evidence_manifest_sha256', 'page_source_sha256', 'reachability_sha256', 'ai_template_evidence_sha256', 'frozen_results_sha256'])
  requireExact(value.diagnostic_tokens, null, `${field}.diagnostic_tokens`); requireExact(value.ai_copy, null, `${field}.ai_copy`); requireExact(value.six_combo_ranking, null, `${field}.six_combo_ranking`)
  return { decision: normalizeCompositeDecision(value.decision, `${field}.decision`), direction: normalizeCompositeDirection(value.direction, `${field}.direction`), certainty: normalizeCertainty(value.certainty, `${field}.certainty`), volatility: value.volatility === null ? null : normalizeVolatility(value.volatility, `${field}.volatility`), first_action: normalizeFirstAction(value.first_action, `${field}.first_action`), week_day_matrix: normalizeWeekDay(value.week_day_matrix, `${field}.week_day_matrix`), subfeatures: array(value.subfeatures, `${field}.subfeatures`).map((item, index) => normalizeSubfeature(item, `${field}.subfeatures[${index}]`)), input_facts: array(value.input_facts, `${field}.input_facts`).map((item, index) => normalizeCompositeInput(item, `${field}.input_facts[${index}]`)), warning_branches_unreachable: boolean(value.warning_branches_unreachable, `${field}.warning_branches_unreachable`), diagnostic_tokens: null, ai_copy: null, six_combo_ranking: null, evidence_manifest_sha256: sha256(value.evidence_manifest_sha256, `${field}.evidence_manifest_sha256`), page_source_sha256: sha256(value.page_source_sha256, `${field}.page_source_sha256`), reachability_sha256: sha256(value.reachability_sha256, `${field}.reachability_sha256`), ai_template_evidence_sha256: sha256(value.ai_template_evidence_sha256, `${field}.ai_template_evidence_sha256`), frozen_results_sha256: sha256(value.frozen_results_sha256, `${field}.frozen_results_sha256`) }
}

function normalizeCompositeDecision(payload: unknown, field: string): NewowCompositeDecision { const v = exactRecord(payload, field, ['source_key', 'selected_key', 'label', 'position_range', 'fallback_used', 'warning_branches_unreachable', 'position_is_target', 'position_is_hand_count', 'formula_version']); return { source_key: text(v.source_key, `${field}.source_key`), selected_key: text(v.selected_key, `${field}.selected_key`), label: text(v.label, `${field}.label`), position_range: text(v.position_range, `${field}.position_range`), fallback_used: boolean(v.fallback_used, `${field}.fallback_used`), warning_branches_unreachable: boolean(v.warning_branches_unreachable, `${field}.warning_branches_unreachable`), position_is_target: boolean(v.position_is_target, `${field}.position_is_target`), position_is_hand_count: boolean(v.position_is_hand_count, `${field}.position_is_hand_count`), formula_version: text(v.formula_version, `${field}.formula_version`) } }
function normalizeCompositeDirection(payload: unknown, field: string): NewowCompositeDirection { const v = exactRecord(payload, field, ['token', 'certainty_points', 'formula_version']); return { token: text(v.token, `${field}.token`), certainty_points: integer(v.certainty_points, `${field}.certainty_points`), formula_version: text(v.formula_version, `${field}.formula_version`) } }
function normalizeCertainty(payload: unknown, field: string): NewowCertaintyBreakdown { const v = exactRecord(payload, field, ['trend', 'oscillation', 'alignment', 'direction', 'uncapped_total', 'total', 'cap', 'is_probability', 'is_win_rate', 'formula_version']); requireExact(v.is_probability, false, `${field}.is_probability`); requireExact(v.is_win_rate, false, `${field}.is_win_rate`); return { trend: integer(v.trend, `${field}.trend`), oscillation: integer(v.oscillation, `${field}.oscillation`), alignment: integer(v.alignment, `${field}.alignment`), direction: integer(v.direction, `${field}.direction`), uncapped_total: integer(v.uncapped_total, `${field}.uncapped_total`), total: integer(v.total, `${field}.total`), cap: v.cap === null ? null : integer(v.cap, `${field}.cap`), is_probability: false, is_win_rate: false, formula_version: text(v.formula_version, `${field}.formula_version`) } }
function normalizeVolatility(payload: unknown, field: string): NewowCompositeVolatility { const v = exactRecord(payload, field, ['value_pct', 'level', 'true_range_count', 'method', 'is_wilder_atr', 'formula_version']); requireExact(v.is_wilder_atr, false, `${field}.is_wilder_atr`); return { value_pct: decimal(v.value_pct, `${field}.value_pct`), level: text(v.level, `${field}.level`), true_range_count: count(v.true_range_count, `${field}.true_range_count`), method: text(v.method, `${field}.method`), is_wilder_atr: false, formula_version: text(v.formula_version, `${field}.formula_version`) } }
function normalizeFirstAction(payload: unknown, field: string): NewowFirstAction { const v = exactRecord(payload, field, ['rule_token', 'level', 'page_title', 'page_detail', 'token_owner', 'token_is_page_native', 'page_formula_version']); requireExact(v.token_is_page_native, false, `${field}.token_is_page_native`); return { rule_token: text(v.rule_token, `${field}.rule_token`), level: text(v.level, `${field}.level`), page_title: text(v.page_title, `${field}.page_title`), page_detail: text(v.page_detail, `${field}.page_detail`), token_owner: text(v.token_owner, `${field}.token_owner`), token_is_page_native: false, page_formula_version: text(v.page_formula_version, `${field}.page_formula_version`) } }
function normalizeWeekDay(payload: unknown, field: string): NewowWeekDayMatrix { const v = exactRecord(payload, field, ['key', 'name', 'risk', 'position', 'formula_version']); return { key: text(v.key, `${field}.key`), name: text(v.name, `${field}.name`), risk: text(v.risk, `${field}.risk`), position: text(v.position, `${field}.position`), formula_version: text(v.formula_version, `${field}.formula_version`) } }
function normalizeCompositeInput(payload: unknown, field: string): NewowCompositeInputFact { const v = exactRecord(payload, field, ['role', 'value', 'frequency', 'bar_end', 'physical_contract', 'segment_id']); return { role: text(v.role, `${field}.role`), value: text(v.value, `${field}.value`), frequency: literal(v.frequency, FREQUENCIES, `${field}.frequency`), bar_end: instant(v.bar_end, `${field}.bar_end`), physical_contract: contract(v.physical_contract, `${field}.physical_contract`), segment_id: text(v.segment_id, `${field}.segment_id`) } }

function normalizeSubfeature(payload: unknown, field: string): NewowSubfeature {
  const v = exactRecord(payload, field, ['name', 'status', 'value']); let parsed: NewowSubfeature['value']
  if (v.value === null || typeof v.value === 'string') parsed = v.value
  else { const item = record(v.value, `${field}.value`); if ('source_key' in item) parsed = normalizeCompositeDecision(item, `${field}.value`); else if ('token' in item) parsed = normalizeCompositeDirection(item, `${field}.value`); else if ('trend' in item) parsed = normalizeCertainty(item, `${field}.value`); else if ('value_pct' in item) parsed = normalizeVolatility(item, `${field}.value`); else if ('rule_token' in item) parsed = normalizeFirstAction(item, `${field}.value`); else if ('key' in item) parsed = normalizeWeekDay(item, `${field}.value`); else throw new Error(`${field}.value has unexpected fields`) }
  return { name: text(v.name, `${field}.name`), status: normalizeStatus(v.status, `${field}.status`), value: parsed }
}

function normalizeTargetResult(payload: unknown, meta: NewowProductMeta): NewowTargetAbsorbResult {
  const field = 'explanation.target_absorb'; const v = exactRecord(payload, field, ['status', 'evidence_status', 'reason_code', 'as_of', 'display_surface', 'formula_versions', 'source_bars', 'decision_facts', 'value']); const status = normalizeStatusFields(v, field)
  return { ...status, as_of: sameInstant(v.as_of, meta.as_of, `${field}.as_of`), display_surface: nullableText(v.display_surface, `${field}.display_surface`), formula_versions: stringArray(v.formula_versions, `${field}.formula_versions`), source_bars: array(v.source_bars, `${field}.source_bars`).map((item, index) => normalizePageFact(item, `${field}.source_bars[${index}]`)), decision_facts: array(v.decision_facts, `${field}.decision_facts`).map((item, index) => normalizePageFact(item, `${field}.decision_facts[${index}]`)), value: v.value === null ? null : normalizeTargetValue(v.value, `${field}.value`) }
}
function normalizePageFact(payload: unknown, field: string): NewowPageFact { const v = exactRecord(payload, field, ['value', 'frequency', 'bar_end', 'physical_contract', 'segment_id']); if (typeof v.value !== 'string' && typeof v.value !== 'boolean') throw new Error(`${field}.value is invalid`); return { value: v.value, frequency: literal(v.frequency, FREQUENCIES, `${field}.frequency`), bar_end: instant(v.bar_end, `${field}.bar_end`), physical_contract: contract(v.physical_contract, `${field}.physical_contract`), segment_id: text(v.segment_id, `${field}.segment_id`) } }
function normalizeTargetValue(payload: unknown, field: string): NewowTargetAbsorbValue { const v = exactRecord(payload, field, ['target', 'absorb', 'previous_close', 'display_surface', 'subfeatures', 'evidence_manifest_sha256', 'inherited_frozen_results_sha256']); requireExact(v.previous_close, null, `${field}.previous_close`); return { target: normalizeTargetPrice(v.target, `${field}.target`), absorb: normalizeTargetPrice(v.absorb, `${field}.absorb`), previous_close: null, display_surface: text(v.display_surface, `${field}.display_surface`), subfeatures: array(v.subfeatures, `${field}.subfeatures`).map((item, index) => { const s = exactRecord(item, `${field}.subfeatures[${index}]`, ['name', 'status', 'value']); return { name: text(s.name, 'name'), status: normalizeStatus(s.status, 'status'), value: nullableText(s.value, 'value') } }), evidence_manifest_sha256: sha256(v.evidence_manifest_sha256, `${field}.evidence_manifest_sha256`), inherited_frozen_results_sha256: sha256(v.inherited_frozen_results_sha256, `${field}.inherited_frozen_results_sha256`) } }
function normalizeTargetPrice(payload: unknown, field: string): NewowTargetDisplayPrice { const v = exactRecord(payload, field, ['raw_value', 'display_value', 'branch', 'source_frequency', 'bar_end', 'physical_contract', 'segment_id']); return { raw_value: decimal(v.raw_value, `${field}.raw_value`), display_value: text(v.display_value, `${field}.display_value`), branch: text(v.branch, `${field}.branch`), source_frequency: literal(v.source_frequency, FREQUENCIES, `${field}.source_frequency`), bar_end: instant(v.bar_end, `${field}.bar_end`), physical_contract: contract(v.physical_contract, `${field}.physical_contract`), segment_id: text(v.segment_id, `${field}.segment_id`) } }

function normalizeComparatorResult(payload: unknown, meta: NewowProductMeta): NewowComparatorResult { const field = 'comparator.result'; const v = exactRecord(payload, field, ['identity', 'status', 'evidence_status', 'reason_code', 'as_of', 'formula_versions', 'source_bars', 'value']); const status = normalizeStatusFields(v, field); return { identity: normalizeWireIdentity(v.identity, `${field}.identity`, meta.identity), ...status, as_of: sameInstant(v.as_of, meta.as_of, `${field}.as_of`), formula_versions: stringArray(v.formula_versions, `${field}.formula_versions`), source_bars: array(v.source_bars, `${field}.source_bars`).map((item, index) => normalizeComparatorSource(item, `${field}.source_bars[${index}]`)), value: v.value === null ? null : normalizeComparatorProduct(v.value, `${field}.value`, meta) } }
function normalizeComparatorSource(payload: unknown, field: string): NewowComparatorSourceBars { const v = exactRecord(payload, field, ['count', 'first_trading_day', 'last_trading_day', 'first_bar_end', 'last_bar_end', 'source_identities', 'snapshot_kind', 'fact_identity_fields']); return { count: count(v.count, `${field}.count`), first_trading_day: nullableDay(v.first_trading_day, `${field}.first_trading_day`), last_trading_day: nullableDay(v.last_trading_day, `${field}.last_trading_day`), first_bar_end: nullableInstant(v.first_bar_end, `${field}.first_bar_end`), last_bar_end: nullableInstant(v.last_bar_end, `${field}.last_bar_end`), source_identities: stringArray(v.source_identities, `${field}.source_identities`), snapshot_kind: text(v.snapshot_kind, `${field}.snapshot_kind`), fact_identity_fields: stringArray(v.fact_identity_fields, `${field}.fact_identity_fields`) } }
function normalizeComparatorProduct(payload: unknown, field: string, meta: NewowProductMeta): NewowComparatorProductValue { const v = exactRecord(payload, field, ['segments', 'default_segment_id', 'candidate_windows', 'page_formula_version', 'futures_adapter_version', 'page_source_kernel_page_parity', 'futures_adapter_page_parity', 'in_sample', 'executable', 'input_mode', 'subfeatures']); requireExact(v.page_source_kernel_page_parity, true, `${field}.page_source_kernel_page_parity`); requireExact(v.futures_adapter_page_parity, false, `${field}.futures_adapter_page_parity`); requireExact(v.in_sample, true, `${field}.in_sample`); requireExact(v.executable, false, `${field}.executable`); const windows = integerArray(v.candidate_windows, `${field}.candidate_windows`); return { segments: array(v.segments, `${field}.segments`).map((item, index) => normalizeComparatorSegment(item, `${field}.segments[${index}]`, meta, windows)), default_segment_id: nullableText(v.default_segment_id, `${field}.default_segment_id`), candidate_windows: windows, page_formula_version: text(v.page_formula_version, `${field}.page_formula_version`), futures_adapter_version: text(v.futures_adapter_version, `${field}.futures_adapter_version`), page_source_kernel_page_parity: true, futures_adapter_page_parity: false, in_sample: true, executable: false, input_mode: text(v.input_mode, `${field}.input_mode`), subfeatures: array(v.subfeatures, `${field}.subfeatures`).map((item, index) => normalizeSubfeature(item, `${field}.subfeatures[${index}]`)) } }
function normalizeComparatorSegment(payload: unknown, field: string, meta: NewowProductMeta, windows: readonly number[]): NewowComparatorSegment {
  const v = exactRecord(payload, field, ['physical_contract', 'segment_id', 'frequency', 'authoritative_start_trading_day', 'authoritative_end_trading_day', 'source_bars', 'as_of', 'in_sample', 'repainting', 'repaint_status', 'input_snapshot_status', 'status', 'results', 'ranked_windows'])
  requireExact(v.frequency, meta.identity.frequency, `${field}.frequency`)
  const status = normalizeStatus(v.status, `${field}.status`)
  const sourceBars = normalizeComparatorSource(v.source_bars, `${field}.source_bars`)
  const results = array(v.results, `${field}.results`).map((item, index) => normalizeWindow(item, `${field}.results[${index}]`))
  const ranked = integerArray(v.ranked_windows, `${field}.ranked_windows`)
  if (status.reason_code === 'NEWOW_PAGE_COMPARATOR_INSUFFICIENT_BARS') {
    // The owner-segment adapter returns no computed windows below its 20-Bar minimum.
    if (status.status !== 'unavailable' || status.evidence_status !== 'RESEARCH_EVIDENCE_ONLY'
      || sourceBars.count >= 20 || results.length !== 0 || ranked.length !== 0) {
      throw new Error(`${field}.insufficient bars status conflicts with source or results`)
    }
  } else if (!sameNumbers(results.map((item) => item.window), windows)) {
    throw new Error(`${field}.results do not align with candidate_windows`)
  }
  if (ranked.some((window) => !windows.includes(window)) || new Set(ranked).size !== ranked.length) {
    throw new Error(`${field}.ranked_windows is invalid`)
  }
  return {
    physical_contract: contract(v.physical_contract, `${field}.physical_contract`),
    segment_id: text(v.segment_id, `${field}.segment_id`), frequency: meta.identity.frequency,
    authoritative_start_trading_day: day(v.authoritative_start_trading_day, `${field}.authoritative_start_trading_day`),
    authoritative_end_trading_day: day(v.authoritative_end_trading_day, `${field}.authoritative_end_trading_day`),
    source_bars: sourceBars, as_of: sameInstant(v.as_of, meta.as_of, `${field}.as_of`),
    in_sample: boolean(v.in_sample, `${field}.in_sample`), repainting: boolean(v.repainting, `${field}.repainting`),
    repaint_status: normalizeStatus(v.repaint_status, `${field}.repaint_status`),
    input_snapshot_status: normalizeStatus(v.input_snapshot_status, `${field}.input_snapshot_status`),
    status, results, ranked_windows: ranked,
  }
}
function normalizeWindow(payload: unknown, field: string): NewowWindowComparison { const v = exactRecord(payload, field, ['window', 'cumulative_return_pct', 'max_drawdown_pct', 'trade_count', 'win_count', 'loss_count', 'win_rate_pct', 'force_closed_at_end', 'score', 'page_display', 'trades']); const wins = count(v.win_count, `${field}.win_count`); const losses = count(v.loss_count, `${field}.loss_count`); const trades = array(v.trades, `${field}.trades`).map((item, index) => normalizeComparatorTrade(item, `${field}.trades[${index}]`)); if (wins + losses !== count(v.trade_count, `${field}.trade_count`) || trades.length !== wins + losses) throw new Error(`${field}.trade counts conflict`); return { window: count(v.window, `${field}.window`), cumulative_return_pct: decimal(v.cumulative_return_pct, `${field}.cumulative_return_pct`), max_drawdown_pct: decimal(v.max_drawdown_pct, `${field}.max_drawdown_pct`), trade_count: trades.length, win_count: wins, loss_count: losses, win_rate_pct: decimal(v.win_rate_pct, `${field}.win_rate_pct`), force_closed_at_end: boolean(v.force_closed_at_end, `${field}.force_closed_at_end`), score: decimal(v.score, `${field}.score`), page_display: normalizeComparatorDisplay(v.page_display, `${field}.page_display`), trades } }
function normalizeComparatorDisplay(payload: unknown, field: string): NewowComparatorDisplay { const v = exactRecord(payload, field, ['cumulative_return_pct', 'max_drawdown_pct', 'win_rate_pct']); return { cumulative_return_pct: decimal(v.cumulative_return_pct, `${field}.cumulative_return_pct`), max_drawdown_pct: decimal(v.max_drawdown_pct, `${field}.max_drawdown_pct`), win_rate_pct: decimal(v.win_rate_pct, `${field}.win_rate_pct`) } }
function normalizeComparatorTrade(payload: unknown, field: string): NewowComparatorTrade { const v = exactRecord(payload, field, ['entry_bar_end', 'entry_price', 'exit_bar_end', 'exit_price', 'return_pct', 'won', 'synthetic_terminal']); const entry = instant(v.entry_bar_end, `${field}.entry_bar_end`); const exit = instant(v.exit_bar_end, `${field}.exit_bar_end`); if (Date.parse(entry) > Date.parse(exit)) throw new Error(`${field} order is invalid`); return { entry_bar_end: entry, entry_price: decimal(v.entry_price, `${field}.entry_price`), exit_bar_end: exit, exit_price: decimal(v.exit_price, `${field}.exit_price`), return_pct: decimal(v.return_pct, `${field}.return_pct`), won: boolean(v.won, `${field}.won`), synthetic_terminal: boolean(v.synthetic_terminal, `${field}.synthetic_terminal`) } }

function normalizeStatusFields(value: Record<string, unknown>, field: string): NewowFeatureStatus { return normalizeStatus({ status: value.status, evidence_status: value.evidence_status, reason_code: value.reason_code }, field) }
function sameInstant(value: unknown, expected: string, field: string): string { const parsed = instant(value, field); if (Date.parse(parsed) !== Date.parse(expected)) throw new Error(`${field} conflicts with generation as_of`); return parsed }
function finiteNumber(value: unknown, field: string): number { if (typeof value !== 'number' || !Number.isFinite(value)) throw new Error(`${field} must be a finite number`); return value }
function integer(value: unknown, field: string): number { if (typeof value !== 'number' || !Number.isInteger(value)) throw new Error(`${field} must be an integer`); return value }
function finiteArray(value: unknown, field: string): number[] { return array(value, field).map((item, index) => finiteNumber(item, `${field}[${index}]`)) }
function integerArray(value: unknown, field: string): number[] { return array(value, field).map((item, index) => integer(item, `${field}[${index}]`)) }
function pairArray(value: unknown, field: string): Array<readonly [string, number]> { return array(value, field).map((item, index) => { const pair = array(item, `${field}[${index}]`); if (pair.length !== 2) throw new Error(`${field}[${index}] must be a pair`); return [text(pair[0], `${field}[${index}][0]`), finiteNumber(pair[1], `${field}[${index}][1]`)] as const }) }
function requireAligned(expected: number, field: string, ...values: ReadonlyArray<readonly unknown[]>): void { if (values.some((items) => items.length !== expected)) throw new Error(`${field} arrays must align with bar_ends`) }
function sameNumbers(left: readonly number[], right: readonly number[]): boolean { return left.length === right.length && left.every((value, index) => value === right[index]) }

function compareDecimal(left: string, right: string): number {
  const l = decimalParts(left)
  const r = decimalParts(right)
  if (l.sign !== r.sign) return l.sign < r.sign ? -1 : 1
  const scale = Math.max(l.scale, r.scale)
  const lv = l.value * 10n ** BigInt(scale - l.scale)
  const rv = r.value * 10n ** BigInt(scale - r.scale)
  return lv === rv ? 0 : (lv < rv ? -l.sign : l.sign)
}

function decimalParts(value: string): { sign: 1 | -1; value: bigint; scale: number } {
  const match = DECIMAL.exec(value)!
  const sign: 1 | -1 = match[0].startsWith('-') ? -1 : 1
  const unsigned = value.replace(/^[+-]/, '')
  const [mantissa, exponentText] = unsigned.toLowerCase().split('e')
  const [whole, fraction = ''] = mantissa!.split('.')
  const digits = `${whole || '0'}${fraction}`.replace(/^0+(?=\d)/, '')
  const exponent = exponentText === undefined ? 0 : Number(exponentText)
  const scale = fraction.length - exponent
  if (scale >= 0) return { sign, value: BigInt(digits || '0'), scale }
  return { sign, value: BigInt(digits || '0') * 10n ** BigInt(-scale), scale: 0 }
}

function decimal(value: unknown, field: string): string {
  if (typeof value !== 'string' || !DECIMAL.test(value)) throw new Error(`${field} must be a finite Decimal string`)
  const exponent = /[eE]([+-]?\d+)$/.exec(value)?.[1]
  if (exponent !== undefined && (!Number.isSafeInteger(Number(exponent)) || Math.abs(Number(exponent)) > 10000)) throw new Error(`${field} Decimal exponent is invalid`)
  return value
}

function nullableDecimal(value: unknown, field: string): string | null { return value === null ? null : decimal(value, field) }
function record(value: unknown, field: string): Record<string, unknown> { if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error(`${field} must be an object`); return value as Record<string, unknown> }
function exactRecord(value: unknown, field: string, keys: readonly string[]): Record<string, unknown> { const result = record(value, field); const actual = Object.keys(result); if (actual.length !== keys.length || actual.some((key) => !keys.includes(key)) || keys.some((key) => !(key in result))) throw new Error(`${field} has missing or unexpected fields`); return result }
function array(value: unknown, field: string): unknown[] { if (!Array.isArray(value)) throw new Error(`${field} must be an array`); return value }
function text(value: unknown, field: string): string { if (typeof value !== 'string' || !value.trim()) throw new Error(`${field} must be a non-empty string`); return value }
function nullableText(value: unknown, field: string): string | null { return value === null ? null : text(value, field) }
function productCode(value: unknown, field: string): string { const result = text(value, field); if (!/^[a-z]+$/.test(result)) throw new Error(`${field} is invalid`); return result }
function contract(value: unknown, field: string): string { const result = text(value, field); if (!/^[A-Z]+\d{3,4}$/.test(result)) throw new Error(`${field} is invalid`); return result }
function boolean(value: unknown, field: string): boolean { if (typeof value !== 'boolean') throw new Error(`${field} must be boolean`); return value }
function count(value: unknown, field: string): number { if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) throw new Error(`${field} must be a non-negative integer`); return value }
function literal<T extends string>(value: unknown, values: readonly T[], field: string): T { if (typeof value !== 'string' || !values.includes(value as T)) throw new Error(`${field} is invalid`); return value as T }
function requireExact(value: unknown, expected: unknown, field: string): void { if (value !== expected) throw new Error(`${field} is invalid`) }
function day(value: unknown, field: string): string { if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) throw new Error(`${field} must be an ISO date`); const parsed = new Date(`${value}T00:00:00Z`); if (!Number.isFinite(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== value) throw new Error(`${field} is invalid`); return value }
function nullableDay(value: unknown, field: string): string | null { return value === null ? null : day(value, field) }
function instant(value: unknown, field: string): string { if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:?\d{2})$/.test(value) || !Number.isFinite(Date.parse(value))) throw new Error(`${field} must be an ISO instant with timezone`); day(value.slice(0, 10), field); return value }
function nullableInstant(value: unknown, field: string): string | null { return value === null ? null : instant(value, field) }
function sha256(value: unknown, field: string): string { const result = text(value, field); if (!HASH.test(result)) throw new Error(`${field} must be a lowercase SHA-256`); return result }
function stringArray(value: unknown, field: string): string[] { return array(value, field).map((item, index) => text(item, `${field}[${index}]`)) }
function uniqueStrings(value: unknown, field: string): string[] { const items = stringArray(value, field); if (new Set(items).size !== items.length) throw new Error(`${field} contains duplicates`); return items }
function exactStringArray<T extends readonly string[]>(value: unknown, expected: T, field: string): T { const items = stringArray(value, field); if (!sameStrings(items, expected)) throw new Error(`${field} is invalid`); return items as unknown as T }
function sameStrings(left: readonly string[], right: readonly string[]): boolean { return left.length === right.length && left.every((item, index) => item === right[index]) }
function requireOrderedUnique<T>(items: readonly T[], key: (item: T) => string, field: string): void { for (let index = 1; index < items.length; index += 1) if (key(items[index]!) <= key(items[index - 1]!)) throw new Error(`${field} order must be strictly increasing`) }
function requireTimelineOrder<T extends { bar_end: string }>(items: readonly T[], field: string): void { for (let index = 1; index < items.length; index += 1) if (Date.parse(items[index]!.bar_end) < Date.parse(items[index - 1]!.bar_end)) throw new Error(`${field} order is invalid`) }
function requireSequenceOrder<T extends { bar_end: string; sequence: number }>(items: readonly T[], field: string): void { for (let index = 1; index < items.length; index += 1) { const current = items[index]!; const previous = items[index - 1]!; const currentTime = Date.parse(current.bar_end); const previousTime = Date.parse(previous.bar_end); if (currentTime < previousTime || (currentTime === previousTime && current.sequence <= previous.sequence)) throw new Error(`${field} order is invalid`) } }
function requireReferenceOrder(items: readonly NewowReferenceTrade[]): void { for (let index = 1; index < items.length; index += 1) { const previous = items[index - 1]!; const current = items[index]!; const priorKey = [previous.entry_bar_end, String(previous.entry_sequence).padStart(12, '0'), previous.reference_trade_id].join('|'); const currentKey = [current.entry_bar_end, String(current.entry_sequence).padStart(12, '0'), current.reference_trade_id].join('|'); if (currentKey >= priorKey) throw new Error('reference.items order must be strictly descending') } }
function requireNotAfter(value: string, upperBound: string, field: string, upperBoundField: string): void { if (Date.parse(value) > Date.parse(upperBound)) throw new Error(`${field} must not be later than ${upperBoundField}`) }

function deepFreeze<T>(value: T): T {
  if (value !== null && typeof value === 'object' && !Object.isFrozen(value)) {
    for (const child of Object.values(value as Record<string, unknown>)) deepFreeze(child)
    Object.freeze(value)
  }
  return value
}

function normalizeFusion(payload: unknown, since: string, through: string, hash: unknown, cutoff: unknown): import('../api/newowFusion').FusionComparison {
  const value = record(payload, 'fusion')
  const gapFill = value.source_formula_versions !== undefined &&
    stringArray(value.source_formula_versions, 'fusion.source_formula_versions').includes(GAP_FILL_FORMULA)
  requireExact(value.reference_model_version, gapFill ? 'newow_dual_fusion_gap_fill_reference_v1' : 'newow_dual_fusion_trueup_reference_v1', 'fusion.version')
  requireExact(value.page_parity, true, 'fusion.parity')
  requireExact(value.executable, false, 'fusion.executable')
  requireExact(value.performance_since, since, 'fusion.since')
  requireExact(value.performance_through, through, 'fusion.through')
  requireExact(value.reference_input_sha256, hash, 'fusion.hash')
  requireExact(value.reference_cutoff, cutoff, 'fusion.cutoff')
  instant(value.reference_cutoff, 'fusion.cutoff')
  if (!Array.isArray(value.groups) || value.groups.length !== 3 || !Array.isArray(value.items) || typeof value.records_truncated !== 'boolean') throw new Error('invalid fusion')
  const isDecimal = (v: unknown, nullable = true) => {
    try { if (nullable) nullableDecimal(v, 'fusion.number'); else decimal(v, 'fusion.number'); return true } catch { return false }
  }
  const source = (v: unknown) => v === 'trend' || v === 'oscillation'
  value.groups.forEach((raw, i) => {
    const g = record(raw, 'fusion.group')
    requireExact(g.model, ['trend', 'oscillation', 'fusion'][i], 'fusion.model')
    if (![g.closed_count, g.open_count, g.interrupted_count].every(v => Number.isSafeInteger(v) && Number(v) >= 0) || !isDecimal(g.sum_return_percentage_points)) throw new Error('invalid fusion group')
  })
  const ids = new Set()
  if (value.snapshot_schema !== undefined) {
    requireExact(value.snapshot_schema, 'newow_fusion_reference_snapshot_v2', 'fusion.snapshot_schema')
    text(value.reference_revision, 'fusion.reference_revision')
    if (value.next_cursor !== undefined && value.next_cursor !== null) text(value.next_cursor, 'fusion.next_cursor')
    if (value.record_since !== undefined) day(value.record_since, 'fusion.record_since')
    if (value.record_through !== undefined) day(value.record_through, 'fusion.record_through')
    if (!Array.isArray(value.curve)) throw new Error('invalid fusion curve')
  }
  const itemCount = value.items.length
  const trades = [...value.items, ...(Array.isArray(value.curve) ? value.curve : [])]
  trades.forEach((raw, index) => {
    if (index === itemCount) ids.clear()
    const r = record(raw, 'fusion.trade')
    if (typeof r.reference_trade_id !== 'string' || ids.has(r.reference_trade_id) || !source(r.entry_source) || !(r.exit_source === null || source(r.exit_source)) || typeof r.physical_contract !== 'string') throw new Error('invalid fusion trade')
    ids.add(r.reference_trade_id)
    instant(r.entry_bar_end, 'fusion.entry')
    if (Date.parse(String(r.entry_bar_end)) > Date.parse(String(cutoff))) throw new Error('future fusion entry')
    if (r.exit_bar_end !== null) {
      instant(r.exit_bar_end, 'fusion.exit')
      if (Date.parse(String(r.exit_bar_end)) > Date.parse(String(cutoff)) || Date.parse(String(r.exit_bar_end)) < Date.parse(String(r.entry_bar_end))) throw new Error('invalid fusion chronology')
    }
    if (!isDecimal(r.entry_reference_price, false) || Number(r.entry_reference_price) <= 0 || !isDecimal(r.exit_reference_price) || !isDecimal(r.reference_return_pct) || !isDecimal(r.mark_change_pct)) throw new Error('invalid fusion price')
    if (!['CLOSED', 'OPEN', 'ROLLOVER_INTERRUPTED', 'DATA_INTERRUPTED'].includes(String(r.status)) || !['entry_in_window_v1', 'initial_before_window'].includes(String(r.statistics_membership))) throw new Error('invalid fusion status')
    if ((r.status === 'CLOSED') !== (r.exit_source !== null && r.exit_reference_price !== null && r.reference_return_pct !== null)) throw new Error('invalid fusion close')
  })
  if (value.holding_curve !== undefined) value.holding_curve = normalizeHoldingCurve(value.holding_curve, String(cutoff))
  if (value.theoretical !== undefined && value.theoretical !== null) {
    const theory = record(value.theoretical, 'fusion.theoretical')
    requireExact(theory.model_version, 'newow_dual_fusion_hindsight_peak_high_v1', 'fusion.theoretical.version')
    const normalized = normalizeTheoretical({...theory,model_version:'newow_hindsight_peak_reference_v1'})!
    value.theoretical = {...normalized,model_version:'newow_dual_fusion_hindsight_peak_high_v1'}
  }
  value.page_performance = normalizePagePerformance(value.page_performance, 'fusion', String(cutoff), typeof value.frequency === 'string' ? value.frequency : undefined)
  return value as unknown as import('../api/newowFusion').FusionComparison
}

function normalizeDecisionV2(payload: unknown, meta: NewowProductMeta): import('../types/newowDecisionV2').NewowDecisionV2 {
  const value = record(payload, 'decision_v2')
  const cd = record(value.cdv2, 'cdv2')
  requireExact(cd.formula_version, 'newow_composite_decision_cdv2_1_2_0_v1', 'cdv2.version')
  sameInstant(cd.as_of, meta.as_of, 'cdv2.as_of')
  requireExact(cd.executable, false, 'cdv2.executable')
  requireExact(cd.explanation_only, true, 'cdv2.explanation_only')
  requireExact(cd.is_probability, false, 'cdv2.probability')
  requireExact(cd.is_margin_ratio, false, 'cdv2.margin')
  literal(cd.resonance, ['R0','R1','R2','R3','R4'] as const, 'cdv2.resonance')
  if (cd.mismatch !== null) literal(cd.mismatch, ['MM1','MM2','MM3','MM4'] as const, 'cdv2.mismatch')
  text(cd.action, 'cdv2.action'); text(cd.action_code, 'cdv2.action_code')
  const scores = exactRecord(cd.scores, 'cdv2.scores', ['trend','oscillation','resonance','direction','volatility'])
  const deductions = exactRecord(cd.deductions, 'cdv2.deductions', ['j_reduce','care','tent'])
  if (![...Object.values(scores), ...Object.values(deductions), cd.total, cd.cert_extra, cd.certainty_cap, cd.resonance_cap, cd.reference_exposure_cap].every(v => Number.isInteger(v))) throw new Error('invalid cdv2 score')
  const extra = Object.values(deductions).reduce<number>((n,v) => n+Number(v),0)
  const sum = Object.values(scores).reduce<number>((n,v) => n+Number(v),0)
  if (cd.cert_extra !== extra || cd.total !== Math.max(0,Math.min(100,sum+extra))) throw new Error('cdv2 sum conflict')
  for (const axis of ['trend_state','oscillation_state']) {
    const states = exactRecord(cd[axis], 'cdv2.states', ['week','day','m60'])
    for (const state of Object.values(states)) literal(state, axis === 'trend_state' ? ['up','down','unknown'] : ['holding','cleared','idle'], 'cdv2.state')
  }
  const facts = array(cd.facts,'cdv2.facts')
  if (facts.length !== 6) throw new Error('cdv2 facts missing')
  const main = value.main_rise_facts === undefined ? [] : array(value.main_rise_facts, 'main_rise_facts')
  if (main.length && main.length !== 3) throw new Error('main rise period facts missing')
  for (const raw of [...facts, ...main]) {
    const f = record(raw,'cdv2.fact')
    if (f.last_signal_trading_day != null) day(f.last_signal_trading_day, 'cdv2.signal_day')
    text(f.role,'cdv2.role')
    if (!Number.isInteger(f.age) || Number(f.age)<-1) throw new Error('cdv2 age')
    if (f.bar_end !== null) requireNotAfter(instant(f.bar_end,'cdv2.bar_end'),meta.as_of,'cdv2.bar_end','meta.as_of')
    if (f.last_signal !== undefined && f.last_signal !== null) {
      const signal = exactRecord(f.last_signal, 'cdv2.last_signal', ['action_id','kind','bar_end','price','calculation_segment_id'])
      if (f.status !== 'ready' || f.bar_end === null || Number(f.age) < 0) throw new Error('cdv2 signal without ready fact')
      text(f.physical_contract,'cdv2.contract'); text(f.segment_id,'cdv2.segment')
      text(signal.action_id,'cdv2.signal_id')
      literal(signal.kind,['BUILD','CLEAR'] as const,'cdv2.signal_kind')
      requireNotAfter(instant(signal.bar_end,'cdv2.signal_end'),String(f.bar_end),'cdv2.signal_end','cdv2.bar_end')
      const priceValue = Number(decimal(signal.price,'cdv2.signal_price'))
      if (!Number.isFinite(priceValue) || priceValue <= 0) throw new Error('cdv2 signal price')
      text(signal.calculation_segment_id,'cdv2.signal_segment')
      requireExact(signal.calculation_segment_id,f.calculation_segment_id,'cdv2.signal_segment')
    }
  }
  if (cd.period_conflict !== undefined) {
    const p=exactRecord(cd.period_conflict,'period_conflict',['version','hit','code','week_state','day_state'])
    requireExact(p.version,'newow_period_conflict_v3379_v1','period_conflict.version')
    requireExact(p.week_state,record(cd.trend_state,'trend_state').week,'period_conflict.week')
    requireExact(p.day_state,record(cd.trend_state,'trend_state').day,'period_conflict.day')
    const hit=p.week_state==='up' && p.day_state==='down'
    requireExact(p.hit,hit,'period_conflict.hit'); requireExact(p.code,hit?'XP1':null,'period_conflict.code')
  }
  stringArray(cd.missing_roles,'cdv2.missing_roles')
  if (value.prices !== null) {
    const p = record(value.prices,'cross_period_prices')
    requireExact(p.formula_version,'newow_target_absorb_selection_v3_3_81_v1','prices.version')
    sameInstant(p.as_of,meta.as_of,'prices.as_of'); requireExact(p.executable,false,'prices.executable')
    const current = record(p.current_price,'prices.current')
    const price = (raw: unknown) => {
      const fact = record(raw,'price.source')
      const number = decimal(fact.raw,'price.raw')
      if (Number(number)<=0) throw new Error('nonpositive price')
      requireNotAfter(instant(fact.bar_end,'price.bar_end'),meta.as_of,'price.bar_end','meta.as_of')
      requireExact(fact.physical_contract,current.physical_contract,'price.contract'); requireExact(fact.segment_id,current.segment_id,'price.segment')
      for (const field of ['source_identity','source_category','calculation_segment_id']) text(fact[field],field)
      literal(fact.frequency,['1d','1w','60m','1M'] as const,'price.frequency')
      if (fact.display_value !== undefined) decimal(fact.display_value,'price.display')
      if (fact.support_cap_applied !== undefined && typeof fact.support_cap_applied !== 'boolean') throw new Error('invalid price support cap')
    }
    price(current)
    for (const surface of ['shared','status_card']) {
      const selections = exactRecord(p[surface],surface,['target','absorb'])
      for (const fact of Object.values(selections)) if (fact !== null) price(fact)
    }
    if (p.previous_close !== null) {
      price(p.previous_close)
      const previous = record(p.previous_close,'previous')
      requireExact(previous.source_category,'canonical_previous_daily_close','previous.source')
      requireExact(previous.frequency,'1d','previous.frequency')
      if (Date.parse(String(previous.bar_end))>=Date.parse(String(current.bar_end))) throw new Error('previous close order')
    }
  }
  if(cd.care_input!==undefined) {
    const c=record(cd.care_input,'care_input');literal(c.status,['ready','unavailable'],'care.status')
    const size=integer(c.window_size,'care.window');if(size<0||size>66)throw new Error('care window invalid')
    if(c.status==='ready'){boolean(c.value,'care.value');requireNotAfter(instant(c.bar_end,'care.bar_end'),meta.as_of,'care.bar_end','as_of');text(c.physical_contract,'care.contract');text(c.calculation_segment_id,'care.segment')}
    else requireExact(c.value,null,'care.unavailable')
    requireExact(c.contribution,c.value===true?-3:0,'care.contribution');requireExact(record(cd.deductions,'deductions').care,c.contribution,'care.deduction')
  }
  const path = value.daily_weekly_path === undefined ? undefined : normalizeDailyWeeklyPath(value.daily_weekly_path,meta,cd,value.prices)
  return { ...value, ...(path === undefined ? {} : {daily_weekly_path:path}) } as unknown as import('../types/newowDecisionV2').NewowDecisionV2
}

function normalizeDailyWeeklyPath(payload: unknown, meta: NewowProductMeta, cd: Record<string, unknown>, prices?: unknown): import('../types/newowDecisionV2').DailyWeeklyPath {
  const field = 'daily_weekly_path'
  const value = exactRecord({history:null,...record(payload,field)}, field, ['version','as_of','page_parity','executable','source_note','periods','history'])
  const native = value.version === 'guiyi_daily_weekly_backtest_v1'
  if (native !== (record(value.history ?? {}, field).version === 'guiyi_backtest_path_v1')) throw new Error('path source mismatch')
  literal(value.version,['guiyi_daily_weekly_path_v2','guiyi_daily_weekly_path_v3','guiyi_daily_weekly_backtest_v1'],`${field}.version`)
  sameInstant(value.as_of,meta.as_of,`${field}.as_of`)
  requireExact(value.page_parity,!native,`${field}.page_parity`)
  requireExact(value.executable,false,`${field}.executable`)
  text(value.source_note,`${field}.source_note`)
  const rows = array(value.periods,`${field}.periods`)
  if (rows.length !== 3) throw new Error(`${field}.periods must contain independent W1/D1/60m`)
  const periods = rows.map((raw,index) => {
    const name = `${field}.periods[${index}]`
    const hasStop = index === 2 && 'stop' in record(raw, name)
    const row = exactRecord(raw,name,['frequency','state','status','cost','current','target','reason','formula_versions',
      ...(hasStop ? ['stop','stop_reason'] : [])])
    if (hasStop) {
      requireExact(row.stop, null, 'path.stop')
      requireExact(row.stop_reason, 'EVIDENCE_REQUIRED', 'path.stop_reason')
    }
    requireExact(row.frequency,(['1w','1d','60m'] as const)[index],`${name}.frequency`)
    const frequency = row.frequency as '1w' | '1d' | '60m'
    const state = row.state === null ? null : literal(row.state,['buy','hold','sell','wait'] as const,`${name}.state`)
    const status = literal(row.status,['ready','partial','unavailable'] as const,`${name}.status`)
    if (row.reason !== null) literal(row.reason,['PERIOD_CONTEXT_UNAVAILABLE','FLAT_NO_OPEN_ENTRY','OPEN_ENTRY_UNAVAILABLE','TARGET_UNAVAILABLE'] as const,`${name}.reason`)
    const versions = uniqueStrings(row.formula_versions,`${name}.formula_versions`)
    const fact = array(cd.facts,'cdv2.facts').map(f=>record(f,'cdv2.fact')).find(f=>f.role===`trend_${frequency==='1w'?'week':frequency==='60m'?'m60':'day'}`)
    if (fact) requireExact(state,fact.state,`${name}.state_fact`)
    const source = (rawSource: unknown, kind: 'cost' | 'current' | 'target') => {
      if (rawSource === null) return null
      const label = `${name}.${kind}`
      const keys = ['raw','frequency','bar_end','physical_contract','segment_id','calculation_segment_id','source_identity','source_category',...(kind==='cost'?['entry_marker_id']:[])]
      const p = exactRecord(rawSource,label,keys)
      const amount = decimal(p.raw,`${label}.raw`)
      if (!Number.isFinite(Number(amount)) || Number(amount)<=0) throw new Error(`${label}.raw must be positive finite price`)
      literal(p.frequency,kind==='current'?['1d','1w','60m'] as const:[frequency],`${label}.frequency`)
      requireNotAfter(instant(p.bar_end,`${label}.bar_end`),meta.as_of,`${label}.bar_end`,'meta.as_of')
      const physical = contract(p.physical_contract,`${label}.physical_contract`)
      if (!physical.startsWith(meta.identity.product.toUpperCase()) || !/^\d+$/.test(physical.slice(meta.identity.product.length))) throw new Error(`${label}.product conflict`)
      for (const key of ['segment_id','calculation_segment_id','source_identity']) text(p[key],`${label}.${key}`)
      requireExact(p.source_category,kind==='cost'?'canonical_strategy_build':kind==='current'?'canonical_completed_close':'canonical_channel',`${label}.source_category`)
      if (kind==='cost') text(p.entry_marker_id,`${label}.entry_marker_id`)
      if (fact && fact.bar_end !== null) {
        requireExact(p.physical_contract,fact.physical_contract,`${label}.fact_contract`)
        requireExact(p.segment_id,fact.segment_id,`${label}.fact_segment`)
        if (kind==='target') sameInstant(p.bar_end,instant(fact.bar_end,`${label}.fact_bar_end`),`${label}.fact_bar_end`)
      }
      return p as unknown as import('../types/newowDecisionV2').DecisionPriceSource & {entry_marker_id:string}
    }
    const cost = source(row.cost,'cost'), current = source(row.current,'current'), target = source(row.target,'target')
    const available = [cost,current,target].filter((p): p is NonNullable<typeof p> => p !== null)
    for (const p of available) {
      requireExact(p.physical_contract,available[0]!.physical_contract,`${name}.contract`)
      requireExact(p.segment_id,available[0]!.segment_id,`${name}.segment`)
    }
    if (cost && target) requireExact(cost.calculation_segment_id,target.calculation_segment_id,`${name}.calculation_segment_id`)
    for (const p of [cost,target]) if (p && current && p.frequency === current.frequency) requireExact(p.calculation_segment_id,current.calculation_segment_id,`${name}.current_calculation_segment_id`)
    if (cost && current) requireNotAfter(cost.bar_end,current.bar_end,`${name}.entry_bar_end`,`${name}.current_bar_end`)
    const active = state==='buy' || state==='hold'
    if (!active && state!=='sell' && cost) throw new Error(`${name}.flat must not have cost`)
    if (status==='unavailable' && available.length) throw new Error(`${name}.unavailable must not have prices`)
    if (status!=='unavailable' && !current) throw new Error(`${name}.current missing`)
    if (native && cost) throw new Error('unexpected strategy cost')
    if (status==='ready' && (!target || !native && active && !cost)) throw new Error(`${name}.ready missing source`)
    if (status !== 'unavailable') {
      const factVersions = fact?.formula_versions === undefined ? [] : stringArray(fact.formula_versions, `${name}.fact.formula_versions`)
      const gapFill = factVersions.includes(GAP_FILL_FORMULA)
      const expectedFormulas = expectedProductFormulas('trend', gapFill)
      if (factVersions.length > 0) exactStringArray(factVersions, expectedFormulas, `${name}.fact.formula_versions`)
      exactStringArray(versions, expectedFormulas, `${name}.formula_versions`)
    }
    return {frequency,state,status,cost,current,target,...(hasStop ? { stop:null, stop_reason:'EVIDENCE_REQUIRED' as const } : {}),reason:row.reason as string|null,formula_versions:versions}
  })
  return {version:value.version as string,as_of:meta.as_of,page_parity:!native,executable:false,source_note:value.source_note as string,periods,...(value.history == null ? {} : {history:normalizeHistoricalPath(value.history,meta,prices,cd)})}
}


function normalizeTheoretical(payload: unknown): NewowReferenceValue['theoretical'] {
  if (payload === null) return null
  const v = exactRecord(payload, 'theoretical', ['model_version', 'hindsight', 'executable', 'returns', 'sum_return_percentage_points', 'win_rate_pct', 'mean_return_pct'])
  requireExact(v.model_version, 'newow_hindsight_peak_reference_v1', 'theoretical.model_version')
  requireExact(v.hindsight, true, 'theoretical.hindsight')
  requireExact(v.executable, false, 'theoretical.executable')
  const returns = array(v.returns, 'theoretical.returns').map((row, index) => {
    const field = `theoretical.returns[${index}]`
    const r = exactRecord(row, field, ['reference_trade_id', 'return_pct', 'ideal_exit_price'])
    return { reference_trade_id: text(r.reference_trade_id, `${field}.reference_trade_id`), return_pct: decimal(r.return_pct, `${field}.return_pct`), ideal_exit_price: decimal(r.ideal_exit_price, `${field}.ideal_exit_price`) }
  })
  if (new Set(returns.map(r => r.reference_trade_id)).size !== returns.length) throw new Error('duplicate theoretical identity')
  return { model_version: 'newow_hindsight_peak_reference_v1', hindsight: true, executable: false, returns, sum_return_percentage_points: decimal(v.sum_return_percentage_points, 'theoretical.sum'), win_rate_pct: nullableDecimal(v.win_rate_pct, 'theoretical.win'), mean_return_pct: nullableDecimal(v.mean_return_pct, 'theoretical.mean') }
}

function normalizeHoldingCurve(payload: unknown, cutoff: string): import('./newowHoldingCurve').HoldingCurve | null {
  if (payload === null) return null
  const v = exactRecord(payload,'holding_curve',['model_version','page_parity','executable','points'])
  requireExact(v.model_version,'newow_reference_marked_curve_v1','holding.version')
  requireExact(v.page_parity,true,'holding.parity'); requireExact(v.executable,false,'holding.executable')
  const points = array(v.points,'holding.points').map((raw,index) => {
    const f = `holding.points[${index}]`, p = exactRecord(raw,f,['bar_end','trading_day','physical_contract','segment_id','calculation_segment_id','reference_trade_id','entry_trading_day','status','closed_return_percentage_points','floating_return_pct','marked_return_percentage_points'])
    const time = instant(p.bar_end,`${f}.bar_end`); requireNotAfter(time,cutoff,`${f}.bar_end`,'cutoff')
    const state = literal(p.status,['FLAT','HOLDING','INTERRUPTED'],`${f}.status`)
    const tradingDay = day(p.trading_day,`${f}.day`), entryDay = p.entry_trading_day === null ? null : day(p.entry_trading_day,`${f}.entry_day`)
    if (entryDay !== null && entryDay > tradingDay) throw new Error('holding entry day is in future')
    const id = nullableText(p.reference_trade_id,`${f}.trade_id`)
    const floating = nullableDecimal(p.floating_return_pct,`${f}.floating`), marked = nullableDecimal(p.marked_return_percentage_points,`${f}.marked`)
    if (state === 'INTERRUPTED' ? floating !== null || marked !== null : floating === null || marked === null) throw new Error('holding interruption conflicts with values')
    if (state === 'HOLDING' && (id === null || entryDay === null)) throw new Error('holding identity missing')
    if (state === 'FLAT' && (id !== null || entryDay !== null || floating === null || compareDecimal(floating,'0') !== 0)) throw new Error('flat holding identity conflict')
    return {bar_end:time,trading_day:tradingDay,physical_contract:contract(p.physical_contract,`${f}.contract`),segment_id:text(p.segment_id,`${f}.segment`),calculation_segment_id:text(p.calculation_segment_id,`${f}.calculation`),reference_trade_id:id,entry_trading_day:entryDay,status:state,closed_return_percentage_points:decimal(p.closed_return_percentage_points,`${f}.closed`),floating_return_pct:floating,marked_return_percentage_points:marked}
  })
  requireOrderedUnique(points,p=>p.bar_end,'holding.points')
  return {model_version:'newow_reference_marked_curve_v1',page_parity:true,executable:false,points}
}

function normalizeHistoricalPath(payload:unknown,meta:NewowProductMeta,prices:unknown,cd:Record<string,unknown>): import('../types/newowDecisionV2').HistoricalPath {
  const v=record(payload,'path.history')
  const cutoffDay=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(meta.as_of))
  const sourceStrategy=v.source?record(v.source,'path.source').strategy:null
  // An unavailable ownerless path can originate from a separately selected T strategy.
  // Its envelope's strategy does not identify that historical-path request.
  const native = v.version === 'guiyi_backtest_path_v1'
  if (native) {
    requireExact(v.reference_policy, 'native_fills', 'path.history.reference_policy')
  } else {
    const unifiedPath=['oscillation','fusion','osc-test5'].includes(String(sourceStrategy))
    requireExact(v.version,'guiyi_futures_historical_path_v1','path.history.version')
    if(v.source)requireExact(v.reference_policy,unifiedPath?'unified_trueup':'ordinary','path.history.reference_policy')
    else literal(v.reference_policy,['ordinary','unified_trueup'],'path.history.reference_policy')
  }
  requireExact(v.page_parity,false,'path.history.parity');requireExact(v.executable,false,'path.history.executable')
  literal(v.status,['ready','unavailable'],'path.history.status')
  boolean(v.holding,'path.holding')
  if(v.axis_dates!==undefined)array(v.axis_dates,'axis_dates').forEach(d=>day(d,'axis_date'))
  for(const key of ['current','target','cost']) if(v[key]!==null && Number(decimal(v[key],`path.${key}`))<=0) throw new Error('invalid path price')
  for(const key of ['buys','sells']) {
    const points=array(v[key],key).map(raw=>record(raw,key))
    for(const p of points){day(p.date,'path.date');if(String(p.date)>cutoffDay)throw new Error('future historical point');if(Number(decimal(p.price,'path.price'))<=0)throw new Error('path price invalid')}
    if(points.some((p,i)=>i>0 && String(points[i-1]!.date)>String(p.date)))throw new Error('path date order')
  }
  if(v.status==='ready' && (array(v.buys,'buys').length<2 || array(v.sells,'sells').length<1 || v.current===null || !v.source))throw new Error('path samples/source missing')
  for(const raw of array(v.background,'path.background')) {const b=record(raw,'background');day(b.start,'background.start');day(b.end,'background.end');if(String(b.start)>String(b.end) || String(b.end)>cutoffDay)throw new Error('background date order');literal(b.state,['hold','flat'],'background.state')}
  if(v.source) {
    const s=record(v.source,'path.source')
    if (native) {
      text(s.run_id,'path.run_id')
      literal(s.source, ['local','published'], 'path.run_source')
      if (!/^[a-f0-9]{64}$/.test(String(s.result_digest))) throw new Error('path digest')
      literal(s.frequency, ['5m','15m','30m','60m','1d','1w'], 'path.frequency')
    } else requireExact(s.frequency,meta.identity.frequency,'path.frequency')
    day(s.trading_day,'path.trading_day');if(s.snapshot_trading_day!==null)day(s.snapshot_trading_day,'path.snapshot_trading_day');requireNotAfter(instant(s.bar_end,'path.bar_end'),meta.as_of,'bar_end','as_of');sameInstant(s.as_of,meta.as_of,'path.as_of')
    for(const k of ['physical_contract','segment_id','calculation_segment_id'])text(s[k],`path.${k}`)
    literal(s.strategy,['trend','oscillation','main_rise','fusion','osc-test','osc-test2','osc-test3','osc-test4','osc-test5'],'path.strategy')
    if (s.destinations !== undefined) {
      const destinations = exactRecord(s.destinations, 'path.destinations', ['target','cost'])
      for (const field of ['target','cost']) {
        const d = destinations[field]
        if (d === null) { requireExact(v[field], null, 'path.destination'); continue }
        const fact = record(d, 'path.destination')
        requireExact(fact.source_category, 'canonical_channel', 'path.channel')
        requireExact(fact.physical_contract, s.physical_contract, 'path.channel_owner')
        requireExact(fact.segment_id, s.segment_id, 'path.channel_segment')
        literal(fact.frequency, ['1d','1w'], 'path.channel_period')
        text(fact.source_identity, 'path.channel_id')
        text(fact.calculation_segment_id, 'path.channel_calculation')
        if (s.frequency === fact.frequency) requireExact(fact.calculation_segment_id, s.calculation_segment_id, 'path.channel_calculation')
        requireNotAfter(instant(fact.bar_end,'channel.bar_end'),meta.as_of,'channel.bar_end','as_of')
        if (comparePositiveDecimalText(decimal(fact.raw, 'channel.raw'), decimal(v[field], 'path.price')) !== 0) throw new Error('path channel price mismatch')
      }
    }
    if(s.reference_price_policy!=null) requireExact(s.reference_price_policy,'newow_gap_fill_price_v1','path.reference_price_policy')
    const role=`trend_${meta.identity.frequency==='1w'?'week':meta.identity.frequency==='60m'?'m60':'day'}`
    const fact=array(cd.facts,'facts').map(f=>record(f,'fact')).find(f=>f.role===role)
    if(fact?.physical_contract){requireExact(s.physical_contract,fact.physical_contract,'path.fact_owner');requireExact(s.segment_id,fact.segment_id,'path.fact_segment')}
    if(prices) {
      const current=record(record(prices,'prices').current_price,'current')
      requireExact(s.physical_contract,current.physical_contract,'path.owner')
      requireExact(s.segment_id,current.segment_id,'path.segment')
      // Calculation segments include period-specific quality boundaries. A W1
      // or 60m path may share a D1 price without sharing its calculation segment.
      if(current.frequency===s.frequency) requireExact(s.calculation_segment_id,current.calculation_segment_id,'path.calculation_segment')
    }
  }
  if(v.eta!==null) {
    const e=record(v.eta,'path.eta');literal(e.status,['ready','unavailable'],'eta.status')
    if(e.status==='ready') {
      for(const k of ['base','remain','ratio','samples'])if(finiteNumber(e[k],`eta.${k}`)<0)throw new Error('negative ETA field')
      if(Number(e.samples)<2||Number(e.ratio)>1)throw new Error('invalid ETA samples/ratio')
      if(e.elapsed===null){if(e.overdue!==null||typeof e.elapsed_reason!=='string'||!e.elapsed_reason)throw new Error('invalid unknown elapsed')}
      else {if(finiteNumber(e.elapsed,'eta.elapsed')<0)throw new Error('negative elapsed');boolean(e.overdue,'eta.overdue')}
      literal(e.date_status,['ready','unavailable'],'eta.date_status')
      if(e.date_status==='ready') {
        day(e.date,'eta.date');const proof=record(e.date_source,'eta.date_source')
        requireExact(proof.policy,'futures_calendar_ceil_v1','eta.date_policy')
        if(!/^[a-f0-9]{64}$/.test(String(proof.identity)))throw new Error('invalid calendar identity')
        const source=record(v.source,'path.source');requireExact(proof.identity,source.calendar_identity,'eta.calendar_identity')
        requireExact(proof.origin_trading_day,source.snapshot_trading_day,'eta.origin')
        if(String(e.date)<String(source.snapshot_trading_day))throw new Error('ETA before origin')
        if(Number(e.remain)>0&&String(e.date)<=String(source.snapshot_trading_day))throw new Error('positive ETA must advance')
      } else if(e.date!==null||e.date_source!==null||typeof e.date_reason!=='string'||!e.date_reason)throw new Error('invalid unavailable ETA date')
    }
  }
  return v as unknown as import('../types/newowDecisionV2').HistoricalPath
}
