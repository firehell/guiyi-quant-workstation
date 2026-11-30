import assert from 'node:assert/strict'
import test from 'node:test'
import { archiveCoversRecomputeBars, archiveMatchesRecompute, projectMarketReferenceChart } from '../src/utils/newowMarketReference.ts'
import { workstationReferenceDecorations, workstationTradeCallouts } from '../src/utils/newowWorkstationOverlays.ts'
import { defaultChartAnnotations, defaultNewowLayers, defaultVisualOverlays } from '../src/utils/newowVisualOverlays.ts'
import type { BarData } from '../src/types/market.ts'
import type { MarketAfterCloseFrame } from '../src/types/referenceTrading.ts'

const hash = 'a'.repeat(64)
const first = '2026-11-23T07:00:00Z'
const second = '2026-11-24T07:00:00Z'
const bar = (time: string, overrides: Partial<BarData> = {}): BarData => ({
  time, trading_day: time.slice(0, 10), physicalContract: 'JM2701', sourceBarSha256: hash,
  open: 10, high: 12, low: 9, close: 11, volume: 3, ...overrides,
})
const frame = (bar_end: string, overrides: Partial<MarketAfterCloseFrame> = {}): MarketAfterCloseFrame => ({
  bar_end, trading_day: bar_end.slice(0, 10), physical_contract: 'JM2701',
  source_bar_sha256: hash, calculation_segment_id: 'segment-1',
  product: 'jm', strategy: 'trend', frequency: '1d', formula_versions: ['v1'],
  main_state: 'BUILD', main_values: { a: '10.1', b: '10.2' },
  actions: [{ kind: 'BUILD', signal_id: 'signal-1', trade_eligibility: 'ELIGIBLE' }], hints: [],
  ...overrides,
})
const project = (frames: MarketAfterCloseFrame[], bars: BarData[]) => projectMarketReferenceChart(frames, bars, 'jm', 'trend', '1d', 'reference-revision')

test('archive takeover waits for the recompute window and rejects conflicting source facts', () => {
  const recompute = [frame(first), frame(second)]
  assert.equal(archiveMatchesRecompute([], recompute), false)
  assert.equal(archiveMatchesRecompute([frame(first)], recompute), false)
  assert.equal(archiveMatchesRecompute([frame(first), frame(second)], recompute), true)
  for (const mismatch of [
    { source_bar_sha256: 'b'.repeat(64) }, { physical_contract: 'JM2702' },
    { calculation_segment_id: 'segment-2' }, { formula_versions: ['v2'] },
    { main_values: { a: '10.3', b: '10.2' } },
  ]) {
    assert.equal(archiveMatchesRecompute([frame(first), frame(second, mismatch)], recompute), false)
  }
})

test('plots persisted actions and exact numerical lines against matching Canonical Bars', () => {
  const result = project([frame(first), frame(second, { actions: [{ kind: 'CLOSE', source_signal_id: 'fusion-close' }] })], [bar(first), bar(second)])
  assert.deepEqual(result.markers.map(marker => [marker.id, marker.time, marker.shape]), [
    ['signal-1', first, 'arrowUp'], ['fusion-close', second, 'arrowDown'],
  ])
  assert.deepEqual(result.lines[0]?.points, [{ time: first, value: 10.1 }, { time: second, value: 10.1 }])
  assert.equal(result.lines[0]?.sourceRevision, 'reference-revision')
  assert.equal(result.lines[0]?.formulaVersion, 'v1')
  assert.deepEqual(result.markers[1]?.fact, {
    layer: 'research_actions', sourceIdentity: 'reference-revision', formulaVersion: 'v1', physicalContract: 'JM2701', frequency: '1d',
  })
})

test('fusion archive takeover proves the full bar window without requiring the trend formula', () => {
  const fusion = [frame(first, { strategy: 'dual_fusion', formula_versions: ['fusion'] })]
  assert.equal(archiveCoversRecomputeBars(fusion, [frame(first)]), true)
  assert.equal(archiveCoversRecomputeBars(fusion, [frame(first), frame(second)]), false)
  assert.equal(archiveCoversRecomputeBars(fusion, []), false)
  assert.equal(archiveCoversRecomputeBars(fusion, [frame(first, { source_bar_sha256: 'b'.repeat(64) })]), false)
})

test('workstation shows priced callouts only for matched actions and retains unpriced archive markers', () => {
  const matching = frame(first, { actions: [{ kind: 'BUILD', signal_id: 'build', reference_price: '10.75', trade_eligibility: 'ELIGIBLE' }] })
  const unpriced = frame(second, { actions: [{ kind: 'CLEAR', signal_id: 'clear', trade_eligibility: 'INITIAL_CLEAR_NO_ENTRY' }] })
  const chart = project([matching, unpriced], [bar(first), bar(second)])
  const detailed = workstationTradeCallouts(chart.matched, chart.markers, 'Canonical 历史复算', true, '趋势')
  assert.equal(detailed.callouts[0]?.price, '10.75')
  assert.equal(detailed.callouts[0]?.title, '趋势 · 参考建仓')
  assert.equal(detailed.callouts[0]?.sourceLabel, 'Canonical 历史复算')
  assert.deepEqual(detailed.markers.map(item => item.label), ['趋势清仓（无入场）'])
  const simplified = workstationTradeCallouts(chart.matched, chart.markers, 'Canonical 历史复算', false, '趋势')
  assert.deepEqual(simplified.callouts, [])
  assert.deepEqual(simplified.markers.map(item => item.label), ['趋势建仓', '趋势清仓（无入场）'])
  const mismatched = project([matching], [bar(first, { confirmed: false })])
  assert.deepEqual(workstationTradeCallouts(mismatched.matched, mismatched.markers, 'Canonical 历史复算', true).callouts, [])
})

test('workstation projects strategy-specific price bands, channel points and dual shading on matched bars', () => {
  const bars = [bar(first), bar(second)]
  const frames = [
    frame(first, { main_state: 'HOLD', main_values: { a: '10', b: '11', ma35: '9', ma45: '10', upper: '12', lower: '8' } }),
    frame(second, { main_state: 'FLAT' }),
  ]
  const decorations = (mode: 'trend' | 'oscillation' | 'dual_fusion' | 'main_rise') =>
    workstationReferenceDecorations(frames, bars, null, defaultNewowLayers, defaultChartAnnotations, defaultVisualOverlays, hash, mode).main
  assert.deepEqual(decorations('trend').bands.map(({ a, b }) => [a, b]), [[10, 11], [10.1, 10.2]])
  assert.deepEqual(decorations('main_rise').bands.map(({ a, b }) => [a, b]), [[9, 10]])
  assert.deepEqual(decorations('dual_fusion').background, [second])
  assert.deepEqual(decorations('oscillation').channel, [{ time: first, upper: 12, lower: 8 }])
  bars[1] = bar(second, { sourceBarSha256: 'b'.repeat(64) })
  assert.deepEqual(decorations('dual_fusion').background, [])
})

test('clear annotations use only the closed reference record for their own strategy and calculation segment', () => {
  const frames = ['trend', 'oscillation'].map(strategy => frame(first, { strategy, actions: [{
    kind: 'CLEAR', signal_id: 'shared-id', reference_price: '10.75', trade_eligibility: 'ELIGIBLE',
  }] }))
  const trend = { status: 'CLOSED' as const, strategy_code: 'trend' as const, exit_signal_id: 'shared-id',
    exit_bar_end: first, physical_contract: 'JM2701', calculation_segment_id: 'segment-1',
    exit_reference_price: '10.7500', reference_return_pct: '2.35' }
  const records = [trend, { ...trend, strategy_code: 'oscillation' as const, reference_return_pct: '-3.60' },
    { ...trend, calculation_segment_id: 'old-segment' }]
  const read = (i: number, trades = records) => {
    const source = frames[i]!
    const chart = projectMarketReferenceChart([source], [bar(first)], 'jm', source.strategy, '1d')
    return workstationTradeCallouts(chart.matched, chart.markers, 'Canonical 历史复算', true,
      i ? '震荡' : '趋势', trades).callouts[0]
  }
  assert.equal(read(0)?.detail, '10.75(+2.35%)')
  assert.equal(read(1)?.detail, '10.75(-3.60%)')
  assert.equal(read(1, [trend])?.detail, '10.75')
  assert.equal(read(0, [trend, trend])?.detail, '10.75')
})

test('yellow volume scoring requires the whole contiguous matching window and an eligible action', () => {
  const times = Array.from({ length: 10 }, (_, index) => new Date(Date.UTC(2026, 10, 10 + index, 7)).toISOString())
  const bars = times.map((time, index) => bar(time, { high: 105, low: 90, open: 92, close: index === 9 ? 104 : 95, volume: index === 9 ? 100 : 4 }))
  const frames = times.map((time, index) => frame(time, { actions: index === 9 ? [{ kind: 'BUILD', signal_id: 'yellow', trade_eligibility: 'ELIGIBLE' }] : [] }))
  const scores = () => workstationReferenceDecorations(frames, bars, null, defaultNewowLayers, defaultChartAnnotations,
    defaultVisualOverlays, hash, 'trend').main.volumes
  assert.equal(scores().get(Date.parse(times[9]!))?.scores[0]?.total, 6)
  bars[4] = { ...bars[4]!, confirmed: false }
  assert.equal(scores().size, 0)
})

test('suppresses overlays for live, revised, wrong contract, and ambiguous frames', () => {
  for (const displayed of [
    bar(first, { confirmed: false }), bar(first, { sourceBarSha256: undefined }),
    bar(first, { sourceBarSha256: 'b'.repeat(64) }), bar(first, { physicalContract: 'JM2702' }),
  ]) {
    assert.deepEqual(project([frame(first)], [displayed]).markers, [])
  }
  assert.deepEqual(project([frame(first), frame(first)], [bar(first)]).markers, [])
  assert.deepEqual(project([frame(first, { actions: [{ kind: 'BUILD', signal_id: 'fixture', trade_eligibility: 'WARMUP_ONLY' }] })], [bar(first)]).markers, [])
})

test('does not draw lines across a different calculation segment', () => {
  assert.deepEqual(project([frame(first), frame(second, { calculation_segment_id: 'segment-2' })], [bar(first), bar(second)]).lines, [])
})

test('does not draw a saved line across a different formula identity', () => {
  assert.deepEqual(project([frame(first), frame(second, { formula_versions: ['v2'] })], [bar(first), bar(second)]).lines, [])
})

test('saved auxiliary is read through the archive route and bound to the chart identity and token', async () => {
  const { getMarketAfterCloseSection } = await import('../src/api/referenceTrading.ts')
  const { buildNewowFixtureEnvelopeForTest, NEWOW_AS_OF } = await import('../e2e/newow-product.helpers.mjs')
  const identity = { product: 'rb', strategy: 'trend', frequency: '1d', seriesKind: 'actual_dominant' } as const
  const component = 'main_force_control'
  const chart = buildNewowFixtureEnvelopeForTest('chart', 'trend', '1d', false, null, { component })
  const result = buildNewowFixtureEnvelopeForTest('auxiliary', 'trend', '1d', false, null, { component })
  result.meta.snapshot_token = chart.meta.snapshot_token
  result.meta.data_revision_identity = chart.meta.data_revision_identity
  const query = { identity, asOf: NEWOW_AS_OF, section: 'auxiliary', component } as const
  const saved = await getMarketAfterCloseSection(query, { request: async (url, { params }) => {
    assert.equal(url, '/reference-trading/newow/after-close/section')
    assert.deepEqual(params, { product: 'rb', strategy: 'trend', frequency: '1d', section: 'auxiliary', component })
    return { status: 'ready', receipt: hash, chart, result }
  } })
  assert.equal(saved.status, 'ready')
  assert.equal(saved.chart?.meta.snapshot_token, saved.result?.meta.snapshot_token)
  assert.equal(saved.result?.section, 'auxiliary')
  await assert.rejects(() => getMarketAfterCloseSection(query, { request: async () => ({
    status: 'ready', receipt: hash, chart, result: { ...result, meta: { ...result.meta, snapshot_token: 'mismatched' } },
  }) }), /REFERENCE_SNAPSHOT_CHANGED/)
  await assert.rejects(() => getMarketAfterCloseSection({ ...query, asOf: '2026-01-01T00:00:00Z' }, { request: async () => ({
    status: 'ready', receipt: hash, chart, result,
  }) }), /as_of/)
})

test('missing materialized sections stay pending without borrowing another result', async () => {
  const { getMarketAfterCloseSection } = await import('../src/api/referenceTrading.ts')
  const query = {
    identity: { product: 'rb', strategy: 'oscillation', frequency: '1d', seriesKind: 'actual_dominant' },
    asOf: '2026-11-26T07:00:00Z', section: 'comparator',
  } as const
  const result = await getMarketAfterCloseSection(query, {
    request: async () => ({ status: 'pending', receipt: null, chart: null, result: null }),
  })
  assert.equal(result.result, null)
  await assert.rejects(() => getMarketAfterCloseSection(query, {
    request: async () => ({ status: 'pending', receipt: null, chart: {}, result: null }),
  }), /REFERENCE_RESPONSE_INVALID/)
})

test('reads the unchanged five-window comparator from an archived oscillation section', async () => {
  const { getMarketAfterCloseSection } = await import('../src/api/referenceTrading.ts')
  const { buildNewowFixtureEnvelopeForTest, NEWOW_AS_OF } = await import('../e2e/newow-product.helpers.mjs')
  const identity = { product: 'rb', strategy: 'oscillation', frequency: '1d', seriesKind: 'actual_dominant' } as const
  const chart = buildNewowFixtureEnvelopeForTest('chart', 'oscillation', '1d')
  const result = buildNewowFixtureEnvelopeForTest('comparator', 'oscillation', '1d')
  result.meta.snapshot_token = chart.meta.snapshot_token
  result.meta.data_revision_identity = chart.meta.data_revision_identity
  const saved = await getMarketAfterCloseSection({ identity, asOf: NEWOW_AS_OF, section: 'comparator' }, {
    request: async (_url, { params }) => {
      assert.equal(Object.hasOwn(params, 'component'), false)
      return { status: 'ready', receipt: hash, chart, result }
    },
  })
  assert.equal(saved.result?.section, 'comparator')
  if (saved.result?.section === 'comparator') {
    assert.equal(saved.result.value?.executable, false)
    assert.equal(saved.result.value?.synthetic_terminal_is_reference_exit, false)
  }
})
