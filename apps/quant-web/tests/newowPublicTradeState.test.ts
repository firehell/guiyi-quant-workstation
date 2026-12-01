import test from 'node:test'
import assert from 'node:assert/strict'
import { newowPublicTradeCard, newowPublicTrendState, type NewowPublicTradeFacts, type PublicSessionPhase } from '../src/utils/newowPublicTradeState.ts'

// Witness from strategy-detail v3.5.11 SHA256 624f8216ebafd26f911665bef6473ec188326c87c9b0b772783b7d3cf408d836.
// resolveTradeState (15483–15502), renderStrategyStateCard (15637–15826), trend renderer (15830–16082).
// The table preserves the stock page's HHMM boundary samples; only the fixture maps these to exchange phases.
const base: NewowPublicTradeFacts = {
  kind: 'trend', period: '1d', clock: { phase: 'open' }, ready: true, dailySignal: 'hold', buyToday: true,
  latestTrade: { holding: true, buyPrice: 80 }, price: 84, trendLine: 81, oscLine: 77, targetType: 'target',
  target: 98, weeklyTarget: 112.5, weeklyCost: 72.5, volumeConfirmed: false, volumeRatio: 0.67,
}
function osc(extra: Partial<NewowPublicTradeFacts> = {}) { return newowPublicTradeCard({ ...base, kind: 'osc', ...extra }) }
function trend(extra: Partial<NewowPublicTradeFacts> = {}) { return newowPublicTradeCard({ ...base, ...extra }) }
function originalPhase(hm: number, td: boolean): PublicSessionPhase {
  if (hm < 0) return 'unknown'
  if (!td) return 'closed'
  if (hm < 930) return 'pre'
  if (hm < 1430) return 'open'
  if (hm < 1500) return 'near_close'
  return 'post'
}

test('public trend resolver preserves original ordered gates and all four daily combinations at each boundary', () => {
  const cases = [
    [-1,    true,  'S0b S0b S0b S0b'],
    [1000,  false, 'CLOSED CLOSED CLOSED CLOSED'],
    [929,   true,  'PRE PRE PRE PRE'],
    [930,   true,  'S1 S2 S3 S4'],
    [1429,  true,  'S1 S2 S3 S4'],
    [1430,  true,  'S1 S2 S6 S5'],
    [1459,  true,  'S1 S2 S6 S5'],
    [1500,  true,  'S7_HOLD S7_WAIT S7_HOLD S7_WAIT'],
  ] as const
  for (const [hm, td, expected] of cases) {
    const clock = { phase: originalPhase(hm, td) }
    const states = [false, true].flatMap(buyToday => (['buy', 'wait'] as const).map(dailySignal =>
      newowPublicTrendState({ ...base, clock, buyToday, dailySignal })))
    assert.equal(states.join(' '), expected)
    assert.equal(newowPublicTrendState({ ...base, clock, ready: false, dailySignal: null, buyToday: null }), 'S0a')
    assert.equal(newowPublicTrendState({ ...base, clock, dailySignal: null }), 'S0b')
    assert.equal(newowPublicTrendState({ ...base, clock, buyToday: null }), 'S0b')
  }
  assert.equal(trend({ dailySignal: 'hold', buyToday: false }).id, 'S1')
  assert.equal(trend({ dailySignal: 'sell', buyToday: false }).id, 'S2')
  assert.equal(trend({ clock: { phase: 'break' } }).id, 'BREAK')
})

test('trend prices, signals, scope, volumes and S7 history de-dup follow original visibility', () => {
  const one = trend({ buyToday: false })
  assert.deepEqual([one.prices[0]?.value, one.floatingReturn, one.action, one.scope], [80, 5, '建仓 买入', undefined])
  assert.equal(trend({ buyToday: false, latestTrade: { holding: true, buyPrice: 80, buyBarIsLive: true } }).prices[0]?.value, null)
  const cases = [
    ['wait', false, 'open', 'S2', '趋势判定线', true, false], ['hold', true, 'open', 'S3', '参考价', false, true],
    ['wait', true, 'open', 'S4', '趋势判定线', true, true], ['wait', true, 'near_close', 'S5', '趋势判定线', true, true],
    ['hold', true, 'near_close', 'S6', '参考价', false, true],
  ] as const
  for (const [dailySignal, buyToday, phase, id, label, scoped, volume] of cases) {
    const c = trend({ period: '15m', dailySignal, buyToday, clock: { phase } })
    assert.deepEqual([c.id, c.prices[0]?.label, c.prices[0]?.value, Boolean(c.scope), Boolean(c.scopeHint), !!c.volume, c.action],
      [id, label, label === '参考价' ? 84 : 81, scoped, true, volume, undefined])
  }
  assert.equal(trend().volume?.label, '缩量 0.67x')
  assert.equal(trend({ volumeRatio: NaN }).volume, undefined)
  assert.equal(trend({ clock: { phase: 'open', minutesToConfirm: 75 } }).line, '距确认还有 1 小时 15 分')
  const post = { phase: 'post' } as const
  assert.deepEqual(trend({ clock: post }).prices, [])
  assert.equal(trend({ clock: post }).volumeHint, '今日缩量触发（量比 0.67x），可靠性偏低。')
  assert.equal(trend({ clock: post, latestTrade: null }).prices[0]?.label, '建仓价')
  assert.deepEqual(trend({ clock: post, latestTrade: undefined }).prices, [])
  assert.equal(trend({ clock: { phase: 'closed' } }).floatingReturn, 5)
})

test('oscillation phases and current-chart holding status follow local reference trades', () => {
  const pairs = [
    ['pre', 'OSC_PRE', 'OSC_PRE'], ['closed', 'OSC_CLOSED', 'OSC_CLOSED'], ['open', 'OSC_OPEN_HOLD', 'OSC_OPEN_FLAT'],
    ['near_close', 'OSC_OPEN_HOLD', 'OSC_OPEN_FLAT'], ['post', 'OSC_POST_HOLD', 'OSC_POST_FLAT'],
    ['break', 'OSC_BREAK', 'OSC_BREAK'],
  ] as const
  for (const [phase, holdId, flatId] of pairs) {
    const c = osc({ clock: { phase } })
    assert.deepEqual([c.id, c.prices.map(row => row.value), c.floatingReturn], [holdId, [80, 98], 5])
    const flat = osc({ clock: { phase }, latestTrade: null })
    assert.deepEqual([flat.id, flat.prices.map(row => row.value), flat.floatingReturn], [flatId, [77], undefined])
  }
  assert.equal(osc({ clock: null }).id, 'OSC_UNKNOWN')
  assert.equal(osc({ latestTrade: undefined }).id, 'OSC_REFERENCE_UNKNOWN')
  assert.equal(osc({ latestTrade: { holding: false, buyPrice: 81 } }).id, 'OSC_OPEN_FLAT')
  assert.deepEqual(osc({ period: '1w' }).prices.map(x => x.value), [80, 112.5])
  assert.deepEqual(osc({ period: '1w', weeklyTarget: NaN }).prices.map(x => x.value), [80, 98])
  assert.deepEqual(osc({ period: '1w', targetType: 'cost' }).prices.map(x => x.value), [80])
  assert.deepEqual(osc({ latestTrade: null, oscLine: -1 }).prices, [])
})

test('original day/week copy for all eight combinations with and without weekly prices', () => {
  const cases = [
    ['holding','holding',true,  '日线周线同向持仓，目标看周线 112.50','日线周线同向持仓'],
    ['holding','holding',false, '日线周线同向持仓，目标看周线 112.50','日线周线同向持仓'],
    ['holding','flat',true,     '日线持仓、周线未建仓：中线支撑尚未确认','日线持仓、周线未建仓：中线支撑尚未确认'],
    ['holding','flat',false,    '日线已建仓、周线未建仓：回落至周线吸筹 72.50 才有更大机会','日线已建仓、周线未建仓'],
    ['flat','holding',true,     '日线已清仓、周线未清仓：可继续持有至周线目标 112.50','日线已清仓、周线未清仓'],
    ['flat','holding',false,    '日线已清仓、周线未清仓：周线上涨未到位，可高抛低吸做到周线目标 112.50','日线已清仓、周线未清仓：周线上涨未到位，可高抛低吸'],
    ['flat','flat',true,        '日线周线均未建仓：等周线吸筹 72.50','日线周线均未建仓'],
    ['flat','flat',false,       '日线周线均未建仓：等周线吸筹 72.50','日线周线均未建仓'],
  ] as const
  for (const [oscDay, oscWeek, holding, withPrices, withoutPrices] of cases) {
    const fields = { oscDay, oscWeek, latestTrade: { holding, buyPrice: 80 } }
    assert.equal(osc(fields).cycle, withPrices)
    assert.equal(osc({ ...fields, weeklyTarget: null, weeklyCost: 0 }).cycle, withoutPrices)
  }
  assert.equal(osc({ oscDay: 'holding' }).cycle, '')
  assert.equal(osc({ oscWeek: 'flat' }).cycle, '')
  assert.equal(osc({ clock: null, oscDay: 'holding', oscWeek: 'flat' }).cycle, undefined)
  assert.equal(trend({ oscDay: 'holding', oscWeek: 'flat' }).cycle, undefined)
})
