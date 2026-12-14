import assert from 'node:assert/strict'
import test from 'node:test'

import {
  isNewowStrategySwitch,
  parseMarketDetailRoute,
  retiredTradeArchiveIdentity,
  resolveViewSwitchIdentity,
  serializeMarketDetailIdentity,
} from '../src/utils/marketDetailRoute.ts'

test('migrates an omitted view deterministically to Free', () => {
  assert.deepEqual(parseMarketDetailRoute({ symbol: 'jm' }), {
    kind: 'valid', identity: { view: 'free', symbol: 'jm', seriesKind: 'actual_dominant', frequency: '15m' },
  })
})

test('retired chart addresses stay disabled even when an archived receipt can be located', () => {
  const query = { view: 'free', symbol: 'PR', series_kind: 'contract', contract: 'PR2701', frequency: '60m',
    focus_bar_end: '2026-12-08T07:00:00Z', ref_trade: 'archived-trade' }
  assert.deepEqual(parseMarketDetailRoute(query), { kind: 'invalid', code: 'PRODUCT_RETIRED', recovery: null })
  assert.deepEqual(retiredTradeArchiveIdentity(query), {
    view: 'free', symbol: 'pr', seriesKind: 'contract', contract: 'PR2701', frequency: '60m',
    focusBarEnd: query.focus_bar_end,
  })
  for (const invalid of [{ ref_trade: '' }, { focus_bar_end: undefined }, { contract: 'PP2701' }]) {
    assert.equal(retiredTradeArchiveIdentity({ ...query, ...invalid }), null)
  }
  assert.equal(parseMarketDetailRoute({ ...query, symbol: 'pp', contract: 'PP2701' }).kind, 'valid')
})

test('rejects retired analysis links and offers a Free chart recovery', () => {
  assert.equal(parseMarketDetailRoute({ view: 'trend', symbol: 'jm', frequency: '1d' }).kind, 'invalid')
  assert.deepEqual(parseMarketDetailRoute({
    view: 'subing', symbol: 'jm', focus_bar_end: '2026-09-02T02:45:00Z',
  }), {
    kind: 'invalid', code: 'DETAIL_SUBING_IDENTITY_INVALID',
    recovery: { view: 'free', symbol: 'jm', seriesKind: 'actual_dominant', frequency: '15m' },
  })
  assert.equal(parseMarketDetailRoute({ view: 'free', symbol: 'jm', subing_alerts: '1' }).kind, 'invalid')
})

test('pins a historical Newow window and restricts date and revision to that source', () => {
  const query = { view: 'newow', symbol: 'rb', strategy: 'trend', frequency: '1d',
    series_kind: 'actual_dominant', newow_source: 'canonical-recompute', trading_day: '2026-11-06', source_revision: 'a'.repeat(64) }
  const route = parseMarketDetailRoute(query)
  assert.equal(route.kind, 'valid')
  if (route.kind === 'valid') assert.deepEqual(parseMarketDetailRoute(serializeMarketDetailIdentity(route.identity)), route)
  for (const invalid of [{ newow_source: 'after-market' }, { view: 'free' },
    { trading_day: '2026-02-31' }, { trading_day: '3000-01-01' }, { trading_day: undefined }, { source_revision: 'latest' }])
    assert.equal(parseMarketDetailRoute({ ...query, ...invalid }).kind, 'invalid')
  assert.equal(parseMarketDetailRoute({ ...query, source_revision: undefined, trading_day: undefined }).kind, 'valid')
})

test('legacy reference endpoints are retired while the chart keeps its backtest selection', async () => {
  const { activeMarketDetailRoute, retiredMarketChartQuery, serializeActiveMarketDetailIdentity } = await import('../src/utils/marketDetailRoute.ts')
  const query = { view: 'newow', symbol: 'rb', strategy: 'trend', newow_mode: 'dual', newow_source: 'after-market',
    ref_trade: 'retired', ref_stream: 'retired', frequency: '1d', focus_bar_end: '2026-09-02T07:00:00Z' }
  assert.deepEqual(retiredMarketChartQuery(query), { view: 'newow', symbol: 'rb', strategy: 'trend', newow_mode: 'dual', frequency: '1d' })
  const result = activeMarketDetailRoute(query)
  assert.deepEqual(result, { kind: 'valid', identity: { view: 'newow', symbol: 'rb', strategy: 'trend', newowMode: 'dual', seriesKind: 'actual_dominant', frequency: '1d' } })
  const dated = activeMarketDetailRoute({ view: 'newow', symbol: 'rb', frequency: '1m', newow_source: 'canonical-recompute',
    trading_day: '2026-11-06', contract: 'RB2701', series_kind: 'contract' })
  assert.equal(dated.kind, 'invalid')
  const valid = activeMarketDetailRoute({ view: 'newow', symbol: 'rb', frequency: '1d', newow_source: 'canonical-recompute', trading_day: '2026-11-06' })
  assert.equal(valid.kind, 'valid')
  if (valid.kind === 'valid') assert.deepEqual(activeMarketDetailRoute(serializeActiveMarketDetailIdentity(valid.identity)), valid)
})

test('roundtrips a completed Newow focus through the unified route', () => {
  const identity = { view: 'newow' as const, symbol: 'rb', strategy: 'trend' as const,
    seriesKind: 'actual_dominant' as const, frequency: '1d' as const,
    focusBarEnd: '2026-09-02T07:00:00Z' }
  assert.deepEqual(parseMarketDetailRoute(serializeMarketDetailIdentity(identity)), { kind: 'valid', identity })
})

test('rejects explicit fixed-view identity conflicts without correcting the URL', () => {
  assert.deepEqual(parseMarketDetailRoute({
    view: 'trend', symbol: 'jm', series_kind: 'actual_dominant', frequency: '15m',
  }).kind, 'invalid')
  assert.deepEqual(parseMarketDetailRoute({
    view: 'subing', symbol: 'jm', series_kind: 'contract', frequency: '15m',
  }).kind, 'invalid')
})

test('validates flexible identities and requires a contract only for contract series', () => {
  assert.deepEqual(parseMarketDetailRoute({
    view: 'htdy', symbol: 'jm', series_kind: 'continuous', frequency: '60m',
  }), {
    kind: 'valid',
    identity: { view: 'htdy', symbol: 'jm', seriesKind: 'actual_dominant', frequency: '60m' },
  })
  assert.deepEqual(parseMarketDetailRoute({
    view: 'free', symbol: 'jm', series_kind: 'contract', frequency: '1d', contract: 'JM2601',
  }), {
    kind: 'valid',
    identity: { view: 'free', symbol: 'jm', seriesKind: 'contract', contract: 'JM2601', frequency: '1d' },
  })
  assert.equal(parseMarketDetailRoute({
    view: 'free', symbol: 'jm', series_kind: 'contract', frequency: '1d',
  }).kind, 'invalid')
  assert.equal(parseMarketDetailRoute({ view: 'free', symbol: 'jm' }).kind, 'invalid')
})

test('fails closed for unknown values and malformed route fields', () => {
  for (const query of [
    { view: 'unknown', symbol: 'jm', series_kind: 'actual_dominant', frequency: '1d' },
    { view: 'free', symbol: 'jm1', series_kind: 'actual_dominant', frequency: '1d' },
    { view: 'free', symbol: 'jm', series_kind: 'invalid', frequency: '1d' },
    { view: 'free', symbol: 'jm', series_kind: 'actual_dominant', frequency: '2h' },
    { view: 'htdy', symbol: 'jm', series_kind: 'actual_dominant', frequency: '15m', focus_bar_end: '2026-02-30T02:45:00Z' },
    { view: 'trend', symbol: 'jm', focus_bar_end: 'not-an-instant' },
  ]) assert.equal(parseMarketDetailRoute(query).kind, 'invalid')
})

test('serializes only concrete contract and allowed focus fields', () => {
  assert.deepEqual(serializeMarketDetailIdentity({
    view: 'htdy', symbol: 'jm', seriesKind: 'actual_dominant', frequency: '30m',
    contract: 'ignored', focusBarEnd: '2026-09-02T02:45:00Z',
  }), {
    view: 'htdy', symbol: 'jm', series_kind: 'actual_dominant', contract: undefined,
    frequency: '30m', focus_bar_end: '2026-09-02T02:45:00Z',
  })
})

test('switching views restores only active unified view state', () => {
  const restore = {
    newow: { strategy: 'main_rise' as const, frequency: '1w' as const },
    htdy: { seriesKind: 'actual_dominant' as const, frequency: '60m' as const },
    free: { seriesKind: 'actual_dominant' as const, frequency: '5m' as const },
  }
  assert.deepEqual(resolveViewSwitchIdentity('newow', 'rb', null, restore), {
    view: 'newow', symbol: 'rb', strategy: 'main_rise', seriesKind: 'actual_dominant', frequency: '1d',
  })
  assert.deepEqual(resolveViewSwitchIdentity('free', 'rb', null, restore), {
    view: 'free', symbol: 'rb', seriesKind: 'actual_dominant', frequency: '5m',
  })
})

test('reselecting a flexible view preserves its same-symbol contract identity', () => {
  const restore = {
    htdy: { seriesKind: 'actual_dominant' as const, frequency: '60m' as const },
    free: { seriesKind: 'actual_dominant' as const, frequency: '5m' as const },
  }
  for (const view of ['free', 'htdy'] as const) {
    assert.deepEqual(resolveViewSwitchIdentity(view, 'jm', {
      view, symbol: 'jm', seriesKind: 'contract', contract: 'JM2601', frequency: '15m',
    }, restore), {
      view, symbol: 'jm', seriesKind: 'contract', contract: 'JM2601', frequency: '15m',
    })
  }
})

test('switching a flexible contract view to another symbol uses safe restore without old contract', () => {
  const restore = {
    htdy: { seriesKind: 'actual_dominant' as const, frequency: '60m' as const },
    free: { seriesKind: 'actual_dominant' as const, frequency: '5m' as const },
  }
  assert.deepEqual(resolveViewSwitchIdentity('free', 'rb', {
    view: 'free', symbol: 'jm', seriesKind: 'contract', contract: 'JM2601', frequency: '15m',
  }, restore), {
    view: 'free', symbol: 'rb', seriesKind: 'actual_dominant', frequency: '5m',
  })
})

 test('migration preserves physical identities and HTDY focus, rejects malformed and conflicting fields', () => {
  for (const overlay of [undefined, 'none', 'htdy']) {
    const view = overlay === 'htdy' ? 'htdy' : 'free'
    const query = { symbol: 'jm', series_kind: 'contract', contract: 'JM2601', frequency: '60m', overlay }
    assert.deepEqual(parseMarketDetailRoute(query), { kind: 'valid', identity: { view, symbol: 'jm', seriesKind: 'contract', contract: 'JM2601', frequency: '60m' } })
    const focus = { symbol: 'jm', series_kind: 'actual_dominant', frequency: '15m', overlay, focus_bar_end: '2026-09-02T02:45:00Z' }
    const parsed = parseMarketDetailRoute(focus)
    assert.equal(parsed.kind, 'valid')
    if (parsed.kind === 'valid') assert.equal(parsed.identity.focusBarEnd, focus.focus_bar_end)
  }
  for (const query of [
    { symbol: 'jm', overlay: 'unknown' }, { symbol: 'jm', view: ['free'] },
    { symbol: 'jm', contract: ['JM2601'] }, { symbol: 'jm', frequency: ['15m'] },
    { symbol: 'jm', series_kind: 'contract', contract: 'RB2601' },
    { symbol: 'jm', view: 'newow', overlay: 'htdy' },
  ]) assert.equal(parseMarketDetailRoute(query).kind, 'invalid')
})


test('only Newow strategy changes preserve the price shell', async () => {
  const { isNewowStrategySwitch } = await import('../src/utils/marketDetailRoute.ts')
  const previous = { view: 'newow', symbol: 'jm', strategy: 'trend', frequency: '1d', seriesKind: 'actual_dominant' } as const
  for (const strategy of ['oscillation', 'main_rise'] as const) {
    assert.equal(isNewowStrategySwitch(previous, { ...previous, strategy }), true)
    assert.equal(isNewowStrategySwitch({ ...previous, strategy }, previous), true)
  }
  assert.equal(isNewowStrategySwitch(previous, previous), false)
  assert.equal(isNewowStrategySwitch(null, previous), false)
  assert.equal(isNewowStrategySwitch(previous, { ...previous, strategy: 'oscillation', symbol: 'rb' }), false)
  assert.equal(isNewowStrategySwitch(previous, { ...previous, strategy: 'oscillation', frequency: '1w' }), false)
  assert.equal(isNewowStrategySwitch(previous, { ...previous, view: 'free', strategy: undefined }), false)
})


test('dual presentation roundtrips without inventing a fourth strategy kernel', () => {
  const identity = { view: 'newow' as const, symbol: 'jm', strategy: 'trend' as const,
    newowMode: 'dual' as const, seriesKind: 'actual_dominant' as const, frequency: '1w' as const }
  assert.deepEqual(parseMarketDetailRoute(serializeMarketDetailIdentity(identity)), { kind: 'valid', identity })
  assert.equal(isNewowStrategySwitch({ ...identity, newowMode: undefined }, identity), true)
  assert.equal(isNewowStrategySwitch(identity, { ...identity, newowMode: undefined }), true)
  assert.equal(isNewowStrategySwitch(identity, { ...identity, symbol: 'rb' }), false)
  for (const query of [
    { view: 'newow', strategy: 'main_rise', newow_mode: 'dual' },
    { view: 'newow', strategy: 'oscillation', newow_mode: 'dual' },
    { view: 'newow', strategy: 'trend', newow_mode: 'fusion' },
    { view: 'free', newow_mode: 'dual', frequency: '1d', series_kind: 'actual_dominant' },
  ]) assert.equal(parseMarketDetailRoute({ symbol: 'jm', ...query }).kind, 'invalid')
  const mainRise = { view: 'newow', symbol: 'jm', strategy: 'main_rise' }
  assert.equal(parseMarketDetailRoute(mainRise).kind, 'valid')
  assert.equal(parseMarketDetailRoute({ ...mainRise, newow_source: 'after-market' }).kind, 'valid')
})

test('legacy continuous links resolve to actual dominant before any consumer identity is built', () => {
  for (const view of ['free', 'htdy', 'newow']) {
    const result = parseMarketDetailRoute({view, symbol:'jm', series_kind:'continuous', frequency:'15m', contract:'JM2601', focus_bar_end:'2026-09-02T02:45:00Z'})
    assert.equal(result.kind, 'valid', view)
    if (result.kind !== 'valid') continue
    assert.equal(result.identity.seriesKind, 'actual_dominant')
    assert.equal(result.identity.frequency, '15m')
    assert.equal(result.identity.contract, undefined)
    assert.equal(result.identity.focusBarEnd, undefined)
    assert.equal(serializeMarketDetailIdentity(result.identity).series_kind, 'actual_dominant')
  }
  assert.equal(parseMarketDetailRoute({view:'free',symbol:'jm',series_kind:['continuous'],frequency:'15m'}).kind,'invalid')
  assert.equal(parseMarketDetailRoute({view:'free',symbol:'jm',series_kind:'continuous',frequency:'2h'}).kind,'invalid')
})

test('strategy switching preserves every chart identity including unsupported analysis combinations', () => {
  const restore = { newow: { strategy: 'oscillation' as const, frequency: '1d' as const }, htdy: { seriesKind: 'actual_dominant' as const, frequency: '60m' as const }, free: { seriesKind: 'actual_dominant' as const, frequency: '15m' as const } }
  for (const view of ['newow', 'htdy', 'free'] as const) {
    const next = resolveViewSwitchIdentity(view, 'jm', { view: 'free', symbol: 'jm', seriesKind: 'contract', contract: 'JM2601', frequency: '1m' }, restore)
    assert.equal(next.frequency, '1m'); assert.equal(next.seriesKind, 'contract'); assert.equal(next.contract, 'JM2601')
    assert.equal(parseMarketDetailRoute(serializeMarketDetailIdentity(next)).kind, 'valid')
  }
})
