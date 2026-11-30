import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { normalizeSubingReference, subingCallouts } from '../src/utils/subingReference.ts'
import { formatMarketDecimal } from '../src/utils/marketDisplay.ts'

export const referenceFixture = (symbol = 'jm') => ({ symbol, frequency: '15m', series_kind: 'actual_dominant', formula_version: 'subing_ths_15m_v3', reference_model_version: 'subing_reference_reverse_close_v1', as_of: '2026-09-08T16:00:00+08:00', performance_since: '2026-08-12', performance_through: '2026-09-08', reference_cutoff: '2026-09-08T15:00:00+08:00', input_snapshot_hash: 'a'.repeat(64), executable: false, auto_order: false, source: 'historical_replay', research_status: 'ready', summary: { closed_count: 0, win_count: 0, loss_count: 0, flat_count: 0, open_count: 0, interrupted_count: 0, rollover_interrupted_count: 0, data_interrupted_count: 0, initial_count: 0, win_rate_pct: null, mean_return_pct: null, sum_return_percentage_points: '0' }, signals: [], indicators: [], items: [], next_before: null })

test('reference normalizer rejects wrong authority and unsafe financial values', () => {
  assert.equal(normalizeSubingReference(referenceFixture(), 'jm').summary.sum_return_percentage_points, '0')
  for (const patch of [{ symbol: 'rb' }, { executable: true }, { auto_order: true }, { formula_version: 'old' }, { source: 'events' }, { summary: { ...referenceFixture().summary, mean_return_pct: 1.2 } }]) assert.throws(() => normalizeSubingReference({ ...referenceFixture(), ...patch }, 'jm'))
})

test('new research periods require matching formula identity', () => {
  for (const [frequency, formula_version] of [['30m', 'subing_ths_30m_v1'], ['60m', 'subing_ths_60m_v1']]) {
    assert.equal(normalizeSubingReference({ ...referenceFixture(), frequency, formula_version }, 'jm').frequency, frequency)
    assert.throws(() => normalizeSubingReference({ ...referenceFixture(), frequency }, 'jm'))
  }
})

test('daily quality response exposes break and exact 34-bar eligibility', () => {
  const daily = {
    ...referenceFixture(), frequency: '1d', formula_version: 'subing_ths_1d_v1',
    reference_model_version: 'subing_reference_reverse_close_quality_segment_v2',
    research_status: 'INDICATOR_READY_CROSS_UNEVALUABLE',
    quality_policy_version: 'subing-d1-quality-segment-v1',
    coverage_intervals: [{ since: '2026-08-12', through: '2026-09-08', status: 'INDICATOR_READY_CROSS_UNEVALUABLE', physical_contract: 'JM2601', segment_id: 'owner', calculation_segment_id: 'calculation' }],
    quality_interruptions: [{ bar_end: '2026-08-11T15:00:00+08:00', trading_day: '2026-08-11', physical_contract: 'JM2601', segment_id: 'owner', classification: 'NONPOSITIVE_CLOSE', classification_version: 'rqdata-d1-nonpositive-close-v1', request_sha256: 'b'.repeat(64), response_sha256: 'c'.repeat(64) }],
    quality_chart_bars: [{ bar_end: '2026-09-08T15:00:00+08:00', trading_day: '2026-09-08', open: '100', high: '101', low: '99', close: '100', volume: '1', turnover: '100', open_interest: '20', physical_contract: 'JM2601', segment_id: 'owner', calculation_segment_id: 'calculation' }],
  }
  assert.equal(normalizeSubingReference(daily, 'jm').research_status, 'INDICATOR_READY_CROSS_UNEVALUABLE')
  assert.throws(() => normalizeSubingReference({ ...daily, research_status: 'ready' }, 'jm'))
})

test('daily data interruption requires exact reason, day, and no synthetic mark', () => {
  const daily = {
    ...referenceFixture(), frequency: '1d', formula_version: 'subing_ths_1d_v1',
    reference_model_version: 'subing_reference_reverse_close_quality_segment_v2', research_status: 'WARMING',
    quality_policy_version: 'subing-d1-quality-segment-v1', coverage_intervals: [], quality_interruptions: [], quality_chart_bars: [],
    summary: { ...referenceFixture().summary, interrupted_count: 1, data_interrupted_count: 1, rollover_interrupted_count: 0 },
    items: [{ reference_trade_id: 'trade', side: 'LONG', physical_contract: 'JM2601', segment_id: 'owner', calculation_segment_id: 'calculation', entry_signal_id: 'signal', entry_bar_end: '2026-08-01T15:00:00+08:00', entry_trading_day: '2026-08-01', entry_reference_price: '100', exit_signal_id: null, exit_bar_end: null, exit_trading_day: null, exit_reference_price: null, status: 'DATA_INTERRUPTED', holding_bars: 2, reference_return_pct: null, mark_bar_end: null, mark_reference_price: null, mark_change_pct: null, interrupted_at: '2026-08-04T15:00:00+08:00', interruption_reason: 'NONPOSITIVE_CLOSE', interruption_trading_day: '2026-08-04', initial: false }],
  }
  assert.equal(normalizeSubingReference(daily, 'jm').items[0].status, 'DATA_INTERRUPTED')
  assert.throws(() => normalizeSubingReference({ ...daily, items: [{ ...daily.items[0], mark_reference_price: '101' }] }, 'jm'))
})

test('reference indicator rendering preserves warmup nulls as chart whitespace', () => {
  const chart = readFileSync(new URL('../src/components/kline/KlineChart.vue', import.meta.url), 'utf8')
  assert.match(chart, /referenceIndicatorOverlay\(renderedBars, props\.referenceIndicators\)/)
  assert.match(chart, /Number\.isFinite\(point\.value\)/)
  assert.match(chart, /\{ time: chartTime\(bar\) \}/)
})

test('retained-only workspace excludes historical quality overlays while chart keeps whitespace support', () => {
  const workspace = readFileSync(new URL('../src/components/market/detail/subing/SubingAlertLayer.vue', import.meta.url), 'utf8')
  const chart = readFileSync(new URL('../src/components/kline/KlineChart.vue', import.meta.url), 'utf8')
  assert.doesNotMatch(workspace, /useSubingReference|useHistoricalSignalRanges/)
  assert.doesNotMatch(workspace, /quality-breaks|reference-callouts/)
  assert.match(workspace, /actualEventsToOwnedMarkers/)
  assert.match(chart, /props\.qualityBreaks/)
  assert.match(chart, /values\.push\(\{ time \}\)/)
  assert.match(chart, /occupied\.add\(key\)/)
  assert.match(chart, /\[\.\.\.ordinary, \.\.\.quality\]\.sort\(\(left, right\) => compareChartTimes\(left\.time, right\.time\)\)/)
  assert.match(chart, /chartTimeKey\(left\)\.localeCompare\(chartTimeKey\(right\)\)/)
})

test('chart callouts use compact price lines and Chinese-market return colors', () => {
  const [build, profitableReverse, losingReverse, sameDirection] = subingCallouts([
    { signal_id: 'build', bar_end: '2026-09-03T02:30:00Z', trading_day: '2026-09-03', physical_contract: 'JM2601', segment_id: 'segment', calculation_segment_id: 'calculation', direction: 'buy', reference_price: '24.560000', action: 'OPEN_LONG', entry_trade_id: 'open', closed_trade_id: null, closed_return_pct: null },
    { signal_id: 'gain', bar_end: '2026-09-03T02:45:00Z', trading_day: '2026-09-03', physical_contract: 'JM2601', segment_id: 'segment', calculation_segment_id: 'calculation', direction: 'sell', reference_price: '24.080000', action: 'REVERSE_TO_SHORT', entry_trade_id: 'short', closed_trade_id: 'long', closed_return_pct: '0.730000' },
    { signal_id: 'loss', bar_end: '2026-09-03T03:00:00Z', trading_day: '2026-09-03', physical_contract: 'JM2601', segment_id: 'segment', calculation_segment_id: 'calculation', direction: 'buy', reference_price: '23.370000', action: 'REVERSE_TO_LONG', entry_trade_id: 'long', closed_trade_id: 'short', closed_return_pct: '-1.270000' },
    { signal_id: 'same', bar_end: '2026-09-03T03:15:00Z', trading_day: '2026-09-03', physical_contract: 'JM2601', segment_id: 'segment', calculation_segment_id: 'calculation', direction: 'buy', reference_price: '23.510000', action: 'SAME_DIRECTION', entry_trade_id: null, closed_trade_id: null, closed_return_pct: null },
  ])

  assert.deepEqual(build, { id: 'build', time: '2026-09-03T02:30:00Z', physicalContract: 'JM2601', price: '24.560000', title: '建仓', detail: '建仓价: 24.56', tone: 'neutral', above: false })
  assert.deepEqual(profitableReverse, { id: 'gain', time: '2026-09-03T02:45:00Z', physicalContract: 'JM2601', price: '24.080000', title: '平多·开空', detail: '24.08 (+0.73%)', tone: 'gain', above: true })
  assert.deepEqual(losingReverse, { id: 'loss', time: '2026-09-03T03:00:00Z', physicalContract: 'JM2601', price: '23.370000', title: '平空·开多', detail: '23.37 (-1.27%)', tone: 'loss', above: false })
  assert.deepEqual(sameDirection, { id: 'same', time: '2026-09-03T03:15:00Z', physicalContract: 'JM2601', price: '23.510000', title: '同向·不加仓', detail: '23.51', tone: 'neutral', above: false })
})
test('callout density falls back to compact passive markers without overlapping labels', async () => {
  const { layoutReferenceCallouts } = await import('../src/utils/referenceCalloutLayout.ts')
  const result = layoutReferenceCallouts(Array.from({ length: 20 }, (_, i) => ({ x: 130 + i, y: 190, callout: { id: String(i), time: '', physicalContract: 'JM2601', price: '100', title: '开多', detail: '100', tone: 'neutral' as const, above: false } })), 360, 400)
  assert.ok(result.some((item) => item.compact))
  const cards = result.filter((item) => !item.compact)
  for (let i = 0; i < cards.length; i++) for (let j = i + 1; j < cards.length; j++) assert.ok(cards[i].left + cards[i].width <= cards[j].left || cards[j].left + cards[j].width <= cards[i].left || cards[i].top + cards[i].height <= cards[j].top || cards[j].top + cards[j].height <= cards[i].top)
})

test('same timestamp with another or missing physical owner is never a reference anchor', async () => {
  const { matchesReferenceBar } = await import('../src/utils/referenceCalloutLayout.ts')
  const callout = { time: '2026-09-03T02:45:00Z', physicalContract: 'JM2601' }
  assert.equal(matchesReferenceBar(callout, { time: callout.time, physicalContract: 'JM2605' }), false)
  assert.equal(matchesReferenceBar(callout, { time: callout.time }), false)
  assert.equal(matchesReferenceBar(callout, { time: '2026-09-03T10:45:00+08:00', physicalContract: 'JM2601' }), true)
})

test('display rounds Decimal text without binary floating point or changing raw financial facts', async () => {
  const { referenceDecimalDisplay } = await import('../src/utils/subingReference.ts')
  assert.equal(referenceDecimalDisplay('1.235000000000000000000000001'), '+1.24')
  assert.equal(referenceDecimalDisplay('-0.004'), '0.00')
  assert.equal(referenceDecimalDisplay('99999999999999999999.995'), '+100000000000000000000.00')
  assert.equal(referenceDecimalDisplay('66.666666666666666666', false), '66.67')
})

test('reference prices keep exact Decimal display text without meaningless trailing zeroes', () => {
  assert.equal(formatMarketDecimal('718.070000000000000000'), '718.07')
})

test('SuBing workspace keeps precise chart location for retained records', () => {
  const workspace = readFileSync(new URL('../src/components/market/detail/subing/SubingAlertLayer.vue', import.meta.url), 'utf8')
  assert.match(workspace, /chartRegion\.value\?\.scrollIntoView/)
})
