import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import type { Cdv2 } from '../src/types/newowDecisionV2'
import { deriveLevelFromTf, levelFamily, newowLevelTimeframes, renderLevelCard, type NewowLevelInput } from '../src/utils/newowLevelCard.ts'

type SignalFact = Cdv2['facts'][number]
const golden = JSON.parse(readFileSync(new URL('./fixtures/newowLevelCard.v3511.json', import.meta.url), 'utf8'))
const states = ['holding', 'cleared', 'idle'] as const
const asOf = '2026-09-14T07:00:00.000001Z'

test('27 public week/day/hour combinations reproduce badge, exit and whole-card visibility', () => {
  for (const week of states) for (const day of states) for (const hour of states) {
    const tf = { week: { status: week }, day: { status: day }, '60min': { status: hour } }
    const text = golden.rows[[week, day, hour].join(',')]
    assert.deepEqual(deriveLevelFromTf(tf), golden.levels[text ?? '暂无信号'])
    assert.equal(renderLevelCard(tf)?.text ?? null, text)
  }
})

test('unready values hide the card; partial input preserves fixed cell order and never fabricates price or date', () => {
  for (const tf of [undefined, null, {}, { week: null, day: null, '60min': null }]) assert.equal(renderLevelCard(tf), null)
  const level = renderLevelCard({ day: { status: 'cleared', date: '2026-09-14' }, '60min': { status: 'holding', price: '29.125' } })
  assert.deepEqual(level?.cells.map(c => [c.label, c.state, c.detail]), [
    ['周线', '—', ''], ['日线', '清仓', ''], ['60分', '持股', '¥29.13'],
  ])
  assert.equal(renderLevelCard({ week: { status: 'holding', price: '3220', date: '--' } })?.cells[0]?.detail, '¥3220.00')
})

test('source strategies and local aliases resolve to their native timeframe buckets', () => {
  for (const s of ['xichou-lagao', 'oscillation', 'osc-test', 'osc-test2', 'osc-test3', 'osc-test4', 'osc-test5']) assert.equal(levelFamily(s), 'oscillation')
  for (const s of ['trend', 'huanglantai']) assert.equal(levelFamily(s), 'trend')
  for (const s of ['dual', 'dual_fusion']) {
    assert.equal(levelFamily(s, 'osc'), 'oscillation')
    assert.equal(levelFamily(s, 'oscillation'), 'oscillation')
    assert.equal(levelFamily(s, null), 'trend')
  }
  for (const s of ['main_rise', 'zhushenglang', 'osc-test6']) assert.equal(levelFamily(s), null)
})

function fact(role: string, action: 'BUILD' | 'CLEAR' | null): SignalFact {
  const frequency = role.endsWith('_day') ? '1d' : role.endsWith('_week') ? '1w' : '60m'
  return {
    role, frequency, age: action ? 2 : -1, state: action === 'BUILD' ? 'hold' : 'wait',
    bar_end: asOf, physical_contract: 'RB2701', segment_id: 's1', calculation_segment_id: role,
    last_signal_trading_day: action ? '2026-09-14' : null,
    last_signal: action ? { action_id: role + '-action', kind: action, bar_end: '2026-09-11T13:10:00Z',
      price: '3250.60', calculation_segment_id: role } : null,
    source_category: 'canonical_strategy_replay', reason: null, status: 'ready',
  }
}
function input(facts: SignalFact[]): NewowLevelInput {
  const missing = ['trend', 'oscillation'].flatMap(axis => ['week', 'day', 'm60'].map(period => axis + '_' + period))
    .filter(role => !facts.some(row => row.role === role)).map(role => fact(role, null))
  return { decision: { cdv2: { as_of: asOf, facts: [...facts, ...missing] } as Cdv2, prices: null }, strategy: 'trend', asOf,
    owner: { physicalContract: 'RB2701', segmentId: 's1' } }
}
const card = (sample: NewowLevelInput) => renderLevelCard(newowLevelTimeframes(sample))

test('an unavailable week cannot turn a verified day holding into a daily exit instruction', () => {
  const week = fact('trend_week', null)
  const sample = input([week, fact('trend_day', 'BUILD')])
  assert.equal(card(sample)?.key, 'day')
  week.status = 'unavailable'
  assert.equal(newowLevelTimeframes(sample), null)
  week.status = 'ready'
  delete week.last_signal
  assert.equal(newowLevelTimeframes(sample), null)
  sample.decision!.cdv2.facts = sample.decision!.cdv2.facts.filter(f => f !== week)
  assert.equal(newowLevelTimeframes(sample), null)
  const idle = newowLevelTimeframes(input([]))
  assert.deepEqual(Object.values(idle ?? {}).map(f => f?.status), ['idle', 'idle', 'idle'])
  assert.equal(renderLevelCard(idle), null)
})

test('the latest source marker persists after the clearing bar and uses the trading day after Friday night', () => {
  const sample = input([fact('trend_week', 'CLEAR'), fact('trend_day', null), fact('oscillation_m60', 'BUILD')])
  assert.equal(card(sample)?.key, 'none')
  assert.deepEqual(card(sample)?.cells.map(c => [c.state, c.detail]), [['清仓', '¥3250.60·09-14'], ['—', ''], ['—', '']])
  sample.strategy = 'osc-test3'
  assert.equal(card(sample)?.key, '60min')
  sample.strategy = 'main_rise'
  assert.equal(card(sample), null)
})

test('missing trading day keeps the signal price without guessing from a night timestamp', () => {
  const row = fact('trend_day', 'BUILD')
  delete row.last_signal_trading_day
  assert.equal(card(input([row]))?.cells[1].detail, '¥3250.60')
  row.last_signal_trading_day = '2026-10-09'
  row.last_signal!.bar_end = '2026-09-30T13:10:00Z'
  row.bar_end = '2026-10-09T07:00:00Z'
  const sample = input([row])
  sample.asOf = sample.decision!.cdv2.as_of = row.bar_end
  assert.equal(card(sample)?.cells[1].detail, '¥3250.60·10-09')
})

test('dual fallback needs a compatible source at the same instant; switching leader selects its own three facts', () => {
  const sample = input([fact('trend_week', 'CLEAR'), fact('oscillation_day', 'BUILD')])
  sample.strategy = 'dual'
  assert.equal(card(sample), null)
  sample.dominantReady = true
  sample.dominantAsOf = '2026-09-14T15:00:00.000001+08:00'
  assert.equal(card(sample)?.key, 'none')
  sample.dominant = 'oscillation'
  assert.equal(card(sample)?.key, 'day')
  sample.dominantAsOf = '2026-09-14T07:00:00.000002Z'
  assert.equal(card(sample), null)
})

test('mixed owners, duplicate roles, future signals and different cutoff reject the whole projection', () => {
  for (const mutate of [
    (row: SignalFact) => { row.physical_contract = 'RB2705' },
    (row: SignalFact) => { row.segment_id = 'later' },
    (row: SignalFact) => { row.last_signal!.calculation_segment_id = 'later' },
    (row: SignalFact) => { row.frequency = '1w' },
    (row: SignalFact) => { row.source_category = 'preview' },
    (row: SignalFact) => { row.last_signal!.bar_end = '2026-09-14T07:00:00.000002Z' },
  ]) {
    const row = fact('trend_day', 'BUILD')
    mutate(row)
    assert.equal(card(input([fact('trend_week', 'CLEAR'), row])), null)
  }
  assert.equal(card(input([fact('trend_day', 'CLEAR'), fact('trend_day', 'BUILD')])), null)
  const sample = input([fact('trend_week', 'CLEAR')])
  sample.asOf = '2026-09-14T07:00:00Z'
  assert.equal(card(sample), null)
})
