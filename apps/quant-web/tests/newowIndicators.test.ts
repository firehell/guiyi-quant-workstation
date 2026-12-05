import assert from 'node:assert/strict'
import test from 'node:test'
import { matchedIndicatorBars, normalizeIndicatorSnapshot } from '../src/api/newowIndicators.ts'
import { buildNewowFixtureEnvelopeForTest } from '../e2e/newow-product.helpers.mjs'

const identity = { product: 'rb', frequency: '1d' } as const
const components = ['zhaoyao_mirror', 'up_down_energy', 'main_force_control', 'trend_reversal'] as const
function response() {
  const chart = buildNewowFixtureEnvelopeForTest('chart', 'trend', '1d').chart.value
  const bars = chart.bars.slice(-2).map((row, index) => ({
    ...row, turnover: null, source_bar_sha256: String(index + 1).repeat(64),
  }))
  const paneData = Object.fromEntries(components.map(component => {
    const pane = buildNewowFixtureEnvelopeForTest('auxiliary', 'trend', '1d', false, null, { component }).auxiliary
    return [component, { availability: pane.status, formula_version: pane.value.formula_version, value: pane.value }]
  }))
  return { bars, pane_data: paneData, trading_day: bars.at(-1).trading_day,
    cutoff: bars.at(-1).bar_end, revision: 'a'.repeat(64) }
}

test('indicator response accepts four formula panes with Canonical contract proofs', () => {
  const raw = response()
  const result = normalizeIndicatorSnapshot(raw, identity)
  assert.equal(result.panes.size, 4)
  assert.equal(result.bars[1].trading_day, raw.trading_day)
  assert.equal(result.bars[1].sourceBarSha256, raw.bars[1].source_bar_sha256)
  for (const changed of [
    { ...raw, revision: 'latest' },
    { ...raw, trading_day: '2026-02-31' },
    { ...raw, bars: [...raw.bars].reverse() },
    { ...raw, bars: [raw.bars[0], { ...raw.bars[1], source_bar_sha256: undefined }] },
    { ...raw, bars: [raw.bars[0], { ...raw.bars[1], physical_contract: 'CU2605' }] },
  ]) assert.throws(() => normalizeIndicatorSnapshot(changed, identity), /INPUT_CONFLICT/)
  assert.throws(() => normalizeIndicatorSnapshot(raw, { ...identity, trading_day: '2026-09-01' }), /INPUT_CONFLICT/)
})

test('only the matching price fingerprint and pane segment owner can reach the chart', () => {
  const raw = response()
  raw.pane_data.main_force_control.value.segments[0].segment_id = 'wrong-owner'
  raw.pane_data.zhaoyao_mirror.formula_version = 'wrong-formula'
  const result = normalizeIndicatorSnapshot(raw, identity)
  assert.equal(result.panes.has('main_force_control'), false)
  assert.equal(result.panes.has('zhaoyao_mirror'), false)
  assert.equal(result.panes.has('up_down_energy'), true)
  const [first, second] = result.bars
  assert.deepEqual(matchedIndicatorBars(result.bars, result.bars), result.bars)
  for (const change of [{ sourceBarSha256: 'f'.repeat(64) }, { close: second.close + 1 },
    { marketSource: 'completed_live' as const }, { confirmed: false }]) {
    assert.deepEqual(matchedIndicatorBars(result.bars, [first, { ...second, ...change }]), [first])
  }
})
