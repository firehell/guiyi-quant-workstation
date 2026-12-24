import assert from 'node:assert/strict'
import test from 'node:test'
import { effectScope, nextTick, ref } from 'vue'
import { useMarketChartStudies } from '../src/composables/useMarketChartStudies.ts'
import type { BarData } from '../src/types/market.ts'
import {
  MARKET_CHART_STUDY_BAR_LIMIT, marketChartStudyIssue, marketChartStudyRequest, marketChartStudyTailRequest,
  projectMarketChartStudyDisplay, projectMarketChartStudyTail,
} from '../src/utils/marketChartStudies.ts'
import {
  defaultMarketDetailPreferences, loadMarketDetailPreferences, saveMarketDetailPreferences,
} from '../src/utils/marketDetailPreferences.ts'
import { SUBING_CROSS_VOLUME as study } from '../src/utils/subingCrossVolume.ts'

const scope = { symbol: 'jm', seriesKind: 'actual_dominant', frequency: '60m', profile: 'free' } as const
const base: BarData = {
  time: '2026-11-20T06:00:00Z', trading_day: '2026-11-20', marketSource: 'canonical',
  open: 103, high: 110, low: 98, close: 105, volume: 30, physicalContract: 'JM2701',
  calculationSegmentId: 'JM2701:2026-11-18', sourceBarSha256: 'd'.repeat(64),
}
const live: BarData = {
  ...base, time: '2026-11-20T07:00:00Z', marketSource: 'completed_live', confirmed: false,
  calculationSegmentId: undefined, sourceBarSha256: undefined,
}
const bars = [base, live, { ...base, confirmed: false }, { ...base, marketSource: 'retained' as const }]
const request = marketChartStudyRequest(scope, [study], bars)!

function event(bar = base) {
  return {
    bar_end: bar.time, trading_day: bar.trading_day, physical_contract: bar.physicalContract,
    segment_id: 'JM2701:2026-10-01', source_bar_sha256: bar.sourceBarSha256 ?? 'e'.repeat(64),
    open: bar.open, high: bar.high, low: bar.low, close: bar.close,
    cross: 'GOLDEN', action: 'LONG', ema21: 101, dif: 1.5, dea: 1,
    volume: bar.volume, same_count: 2,
    ...(bar.marketSource === 'completed_live'
      ? { previous_volume: 30, volume_ratio: 1, volume_tier: 1 }
      : { previous_volume: 10, volume_ratio: 3, volume_tier: 3 }),
    periods: [
      { frequency: '15m', direction: 'UP', bar_end: '2026-11-20T05:45:00Z' },
      { frequency: '30m', direction: 'DOWN', bar_end: '2026-11-20T05:30:00Z' },
      { frequency: '60m', direction: 'UP', bar_end: bar.time },
      { frequency: '1d', direction: 'UNKNOWN', bar_end: null },
    ],
  }
}

function wireBar(bar: BarData) {
  return {
    bar_end: bar.time, trading_day: bar.trading_day, source: bar.marketSource,
    open: String(bar.open), high: String(bar.high), low: String(bar.low), close: String(bar.close),
    volume: String(bar.volume), source_bar_sha256: bar.sourceBarSha256 ?? 'e'.repeat(64),
  }
}

function payload(signal: Record<string, unknown> = event(), rows = [base]) {
  return {
    schema_version: 'guiyi_market_chart_studies_v1', result_schema_version: 'guiyi_feature_result_v1',
    symbol: scope.symbol, series_kind: scope.seriesKind, frequency: scope.frequency, contract: null,
    as_of: base.time, source_revision: 'a'.repeat(64), unavailable_reason: null, segments: [],
    subing_cross_volume: {
      formula_version: 'subing_cross_volume_v1', status: 'READY', events: [signal],
      bar_hashes: rows.filter(row => row.marketSource === 'canonical').map(row => row.sourceBarSha256),
      live_bars: rows.filter(row => row.marketSource === 'completed_live').map(wireBar),
    },
  }
}

test('free preference is opt-in, survives reload, and never mixes with dense studies', () => {
  const preferences = defaultMarketDetailPreferences()
  assert.ok(!preferences.free.studies?.includes(study))
  let saved = ''
  saveMarketDetailPreferences({ ...preferences, free: { ...preferences.free, studies: ['bd', study, study] } },
    { setItem: (_key, value) => { saved = value } })
  const restored = loadMarketDetailPreferences({ getItem: () => saved })
  assert.deepEqual(restored.free.studies, ['bd', study])
  assert.deepEqual(restored.htdy, preferences.htdy)
  assert.equal(marketChartStudyRequest(scope, [...restored.free.studies!, 'ema_21'], bars)?.query.studies, 'bd,ema21')
  assert.equal(request.query.studies, study)
  assert.equal(request.query.profile, 'free')
  assert.deepEqual(request.bars, [base])
  assert.deepEqual(request.ids, [])
  for (const frequency of ['5m', '15m', '30m', '60m', '1d', '1w'] as const)
    assert.ok(marketChartStudyRequest({ ...scope, frequency }, [study], bars))
  assert.equal(marketChartStudyRequest({ ...scope, frequency: '1m' }, [study], bars), null)
  assert.equal(marketChartStudyRequest({ ...scope, seriesKind: 'continuous' }, [study], bars), null)
  assert.equal(marketChartStudyRequest({ ...scope, seriesKind: 'contract', contract: 'JM2705' }, [study], bars), null)
  for (const profile of ['newow', 'htdy', 'subing'] as const)
    assert.equal(marketChartStudyRequest({ ...scope, profile }, [study], bars), null)
})

test('events use the original chart time, count each period once and retain neutral and reduction labels', () => {
  const raw = { ...event(), bar_end: '2026-11-20T14:00:00+08:00', action: 'REDUCE_SHORT', ema21: 106 }
  const result = projectMarketChartStudyDisplay(payload(raw), request)!.subing!
  assert.equal(result.status, 'READY')
  assert.equal(result.events[0]!.time, base.time)
  assert.equal(result.events[0]!.action, 'REDUCE_SHORT')
  assert.equal(result.events[0]!.sameCount, 2)
  assert.equal(result.events[0]!.volumeTier, 3)
  const neutral = { ...raw, action: 'NEUTRAL', ema21: 105, volume_ratio: null, volume_tier: null, previous_volume: 0 }
  const display = projectMarketChartStudyDisplay(payload(neutral), request)!.subing!
  assert.equal(display.events[0]!.volumeRatio, null)
  assert.equal(display.events[0]!.action, 'NEUTRAL')
  for (const action of ['SHORT', 'REDUCE_LONG']) {
    const down = { ...raw, action, cross: 'DEATH', dif: 0.5, ema21: action === 'SHORT' ? 106 : 101 }
    down.periods = down.periods.map(p => p.frequency === '60m' ? { ...p, direction: 'DOWN' } : p)
    assert.equal(projectMarketChartStudyDisplay(payload(down), request)!.subing!.events[0]!.action, action)
  }
})

test('rejects stale identities, malformed events, duplicate cross labels and future resonance', () => {
  const signal = event()
  for (const patch of [
    { bar_end: live.time }, { physical_contract: 'JM2705' }, { segment_id: 'JM2705:2026-10-01' },
    { segment_id: 'JM2701:2026-11-23' }, { source_bar_sha256: 'e'.repeat(64) }, { close: 0 },
    { trading_day: '2026-11-23' }, { volume: 10 }, { action: 'SHORT' }, { volume_ratio: Infinity },
    { same_count: 3 }, { periods: signal.periods.slice(1) },
    { periods: signal.periods.map(period => period.frequency === '15m' ? { ...period, bar_end: base.time } : period) },
  ]) {
    assert.throws(() => projectMarketChartStudyDisplay(payload({ ...signal, ...patch }), request),
      err => marketChartStudyIssue(err).status === 'invalid_source')
  }
  const duplicate = payload()
  duplicate.subing_cross_volume.events.push(event())
  assert.throws(() => projectMarketChartStudyDisplay(duplicate, request))
  assert.throws(() => projectMarketChartStudyDisplay({ ...payload(), segments: [{}] }, request))
  const revised = marketChartStudyRequest(scope, [study], [{ ...base, sourceBarSha256: 'e'.repeat(64) }])!
  assert.notEqual(revised.windowKey, request.windowKey)
  assert.throws(() => projectMarketChartStudyDisplay(payload(), revised))
})

test('physical contracts require their own segment and 5m measures only the four reference periods', () => {
  const contract = marketChartStudyRequest({ ...scope, frequency: '5m', seriesKind: 'contract', contract: 'JM2701' },
    [study], [{ ...base, calculationSegmentId: 'contract:JM2701' }])!
  const signal = event()
  signal.periods[2]!.bar_end = '2026-11-20T03:30:00Z'
  const response = { ...payload(signal), frequency: '5m', series_kind: 'contract', contract: 'JM2701' }
  assert.throws(() => projectMarketChartStudyDisplay(response, contract))
  signal.segment_id = 'contract:JM2701'
  assert.equal(projectMarketChartStudyDisplay(response, contract)!.subing!.events[0]!.sameCount, 2)
})

test('historical checks cover the previous volume and the hashes of bars without events', () => {
  const prior = { ...base, time: '2026-11-20T05:00:00Z', volume: 10, sourceBarSha256: '1'.repeat(64) }
  const history = marketChartStudyRequest(scope, [study], [prior, base])!
  const response = payload(event(), history.bars)
  const display = projectMarketChartStudyDisplay(response, history)!.subing!
  assert.equal(display.cutoff, base.time)
  assert.equal(display.events[0]!.previousVolume, 10)
  for (const previous_volume of [null, 11]) {
    const stale = payload({ ...event(), previous_volume }, history.bars)
    assert.throws(() => projectMarketChartStudyDisplay(stale, history))
  }
  response.subing_cross_volume.events = []
  assert.deepEqual(projectMarketChartStudyDisplay(response, history)!.subing!.events, [])
  response.subing_cross_volume.bar_hashes.reverse()
  assert.throws(() => projectMarketChartStudyDisplay(response, history))
  response.subing_cross_volume.bar_hashes.pop()
  assert.throws(() => projectMarketChartStudyDisplay(response, history))
})

test('paging past the server limit still binds the first visible event to the prior chart volume', () => {
  const rows = Array.from({ length: MARKET_CHART_STUDY_BAR_LIMIT }, (_, index) => {
    const time = new Date(Date.parse(base.time) + index * 3_600_000).toISOString()
    return { ...base, time, trading_day: time.slice(0, 10) }
  })
  const prior = { ...base, time: '2026-11-20T05:00:00Z', volume: 10 }
  const history = marketChartStudyRequest(scope, [study], [prior, ...rows])!
  assert.equal(history.query.count, MARKET_CHART_STUDY_BAR_LIMIT)
  const response = { ...payload(event(), rows), as_of: history.query.last }
  assert.equal(projectMarketChartStudyDisplay(response, history)!.subing!.events.length, 1)
  const changed = marketChartStudyRequest(scope, [study], [{ ...prior, volume: 15 }, ...rows])!
  assert.notEqual(history.key, changed.key)
  assert.throws(() => projectMarketChartStudyDisplay(response, changed))
})

test('a different physical owner or segment never supplies the previous volume', () => {
  for (const prior of [
    { ...base, physicalContract: 'JM2609', calculationSegmentId: 'JM2609:2026-08-01' },
    { ...base, calculationSegmentId: 'JM2701:2026-09-01' },
  ]) {
    const previous = { ...prior, time: '2026-09-28T07:00:00Z', trading_day: '2026-09-28', volume: 123 }
    const history = marketChartStudyRequest(scope, [study], [previous, base])!
    const result = projectMarketChartStudyDisplay(payload(event(), history.bars), history)!.subing!
    assert.equal(result.events[0]!.previousVolume, 10)
  }
})

test('only completed Live rows can extend the validated revision with matching OHLCV', () => {
  const display = projectMarketChartStudyDisplay(payload(), request)!
  const tail = marketChartStudyTailRequest(request, display, bars)!
  assert.deepEqual(tail.completed, [live])
  assert.equal(tail.query.studies, study)
  const response = payload(event(live), [live])
  const projected = projectMarketChartStudyTail(response, tail)
  assert.equal(projected.completed!.subing!.events[0]!.time, live.time)
  assert.equal(projected.issue, null)
  assert.equal(projected.completed!.subing!.cutoff, live.time)
  for (const patch of [{ low: 1 }, { previous_volume: 10 }, { source_bar_sha256: 'f'.repeat(64) }])
    assert.throws(() => projectMarketChartStudyTail(payload({ ...event(live), ...patch }, [live]), tail))
  assert.throws(() => projectMarketChartStudyTail({ ...response, source_revision: 'b'.repeat(64) }, tail))
  const hashed = marketChartStudyTailRequest(request, display, [base, { ...live, sourceBarSha256: 'a'.repeat(64) }])!
  assert.throws(() => projectMarketChartStudyTail(response, hashed))
  const gap = projectMarketChartStudyTail({ ...response, tail_unavailable_reason: 'MARKET_CHART_STUDY_LIVE_GAP' }, tail)
  assert.equal(gap.issue?.reason, 'MARKET_CHART_STUDY_LIVE_GAP')
  assert.equal(gap.completed?.subing?.events.length, 1)
  const invalid = projectMarketChartStudyTail({ ...response, tail_unavailable_reason: 'MARKET_CHART_STUDY_LIVE_IDENTITY_UNAVAILABLE' }, tail)
  assert.equal(invalid.completed, null)
})

test('Live with no crosses verifies the full prefix and records the last verified bar ahead of a gap', () => {
  const display = projectMarketChartStudyDisplay(payload(), request)!
  const later = { ...live, time: '2026-11-20T08:00:00Z' }
  const tail = marketChartStudyTailRequest(request, display, [base, live, later])!
  const response = payload(event(later), [live])
  const gap = { ...response, tail_unavailable_reason: 'MARKET_CHART_STUDY_LIVE_GAP' }
  assert.throws(() => projectMarketChartStudyTail(gap, tail))
  response.subing_cross_volume.events = []
  assert.throws(() => projectMarketChartStudyTail(response, tail))
  assert.equal(projectMarketChartStudyTail(gap, tail).completed!.subing!.cutoff, live.time)
  response.subing_cross_volume.live_bars.push(wireBar(later))
  assert.equal(projectMarketChartStudyTail(response, tail).completed!.subing!.cutoff, later.time)
  const stale = payload({ ...event(later), previous_volume: 10 }, [live, later])
  assert.throws(() => projectMarketChartStudyTail(stale, tail))
  response.subing_cross_volume.live_bars[0]!.close = '1'
  assert.throws(() => projectMarketChartStudyTail(response, tail))
})

test('switching away and back discards old responses, disabling the layer also aborts its Live tail', async () => {
  const visible = ref(false), frequency = ref<'60m' | '30m'>('60m')
  const available = ref(true), pending = ref(false), revision = ref('revision-A')
  const calls: Array<{ signal: AbortSignal, resolve: (value: unknown) => void }> = []
  const read = (_params: unknown, signal: AbortSignal) =>
    new Promise<unknown>(resolve => calls.push({ signal, resolve }))
  const instance = effectScope()
  const state = instance.run(() => useMarketChartStudies(
    () => visible.value ? {
      identity: { ...scope, frequency: frequency.value }, revision, revisionPending: pending,
      allowCompleted: available, allowTail: true, talibMacd: false, toggleMacd() {},
    } : null, () => bars, () => [study], { getMarketChartStudyDisplay: read, getMarketChartStudyTail: read },
  ))!
  try {
    assert.equal(calls.length, 0)
    visible.value = true
    await nextTick()
    frequency.value = '30m'
    await nextTick()
    frequency.value = '60m'
    await nextTick()
    assert.equal(calls.length, 3)
    assert.ok(calls[0]!.signal.aborted && calls[1]!.signal.aborted)
    calls[2]!.resolve(payload())
    await nextTick()
    calls[0]!.resolve({ ...payload(), source_revision: 'c'.repeat(64) })
    calls[1]!.resolve({})
    await nextTick()
    assert.equal(state.canonical.value?.sourceRevision, 'a'.repeat(64))
    assert.equal(state.canonicalIssue.value, null)
    assert.equal(calls.length, 4)
    visible.value = false
    await nextTick()
    assert.ok(calls[3]!.signal.aborted)
    calls[3]!.resolve(payload(event(live), [live]))
    await nextTick()
    assert.equal(state.canonical.value, null)
    assert.equal(state.completed.value, null)
  } finally {
    instance.stop()
  }
})
