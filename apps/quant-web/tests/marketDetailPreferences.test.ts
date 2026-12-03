import assert from 'node:assert/strict'
import test from 'node:test'

import {
  MARKET_DETAIL_PREFERENCES_KEY,
  defaultMarketDetailPreferences,
  loadMarketDetailPreferences,
  replaceFreeDetailPreferences,
  saveMarketDetailPreferences,
} from '../src/utils/marketDetailPreferences.ts'

function storage(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial))
  return { getItem: (key: string) => values.get(key) ?? null, setItem: (key: string, value: string) => values.set(key, value), values }
}

test('missing, corrupt, and wrong-version storage fail closed', () => {
  assert.deepEqual(loadMarketDetailPreferences(null), defaultMarketDetailPreferences())
  assert.deepEqual(loadMarketDetailPreferences(storage({ 'guiyi.market.detail.preferences.v1': '{bad' })), defaultMarketDetailPreferences())
  assert.deepEqual(loadMarketDetailPreferences(storage({ 'guiyi.market.detail.preferences.v1': '{"version":2}' })), defaultMarketDetailPreferences())
})

test('new free charts start with EMA10 and EMA21; an explicitly empty saved selection remains empty', () => {
  const preferences = loadMarketDetailPreferences(storage())
  assert.deepEqual(preferences.free.optionalEmaIndicators, ['ema_10', 'ema_21'])
  assert.deepEqual(preferences.htdy.optionalEmaIndicators, [])
  const target = storage()
  saveMarketDetailPreferences({ ...preferences, free: { ...preferences.free, optionalEmaIndicators: [] } }, target)
  assert.deepEqual(loadMarketDetailPreferences(target).free.optionalEmaIndicators, [])
})

test('v9 migrates generic settings to free only and never selects HTDY', () => {
  const result = loadMarketDetailPreferences(storage({
    'guiyi.market.chart.preferences.v9': JSON.stringify({ version: 9, selectedOverlay: 'htdy', period: '60m', optionalEmaIndicators: ['ema_21', 'bad'], showRangeDetector: true }),
  }))
  assert.equal(result.lastView, 'newow')
  assert.deepEqual(result.newow, { strategy: 'trend', frequency: '1d' })
  assert.deepEqual(result.free, { seriesKind: 'actual_dominant', frequency: '60m', optionalEmaIndicators: ['ema_21'], showRangeDetector: true })
  assert.deepEqual(result.htdy, defaultMarketDetailPreferences().htdy)
})

test('normalizes invalid saved values and isolates HTDY from Free', () => {
  const result = loadMarketDetailPreferences(storage({
    'guiyi.market.detail.preferences.v1': JSON.stringify({ version: 1, lastView: 'bad', htdy: { seriesKind: 'contract', frequency: 'bad', optionalEmaIndicators: ['ema_60', 'bad'], showRangeDetector: 1 }, free: { seriesKind: 'continuous', frequency: '5m', optionalEmaIndicators: ['ema_10'], showRangeDetector: true } }),
  }))
  assert.equal(result.lastView, 'newow')
  assert.deepEqual(result.htdy, { seriesKind: 'actual_dominant', frequency: '15m', optionalEmaIndicators: ['ema_60'], showRangeDetector: false })
  assert.deepEqual(result.free, { seriesKind: 'actual_dominant', frequency: '5m', optionalEmaIndicators: ['ema_10'], showRangeDetector: true })
})

test('saving never persists a contract or unsupported values', () => {
  const target = storage()
  saveMarketDetailPreferences({ ...defaultMarketDetailPreferences(), free: { seriesKind: 'continuous', frequency: '1d', optionalEmaIndicators: ['ema_60'], showRangeDetector: true } }, target)
  assert.deepEqual(JSON.parse(target.values.get('guiyi.market.detail.preferences.v2')!), {
    version: 2, lastView: 'newow', newow: { strategy: 'trend', frequency: '1d' },
    htdy: defaultMarketDetailPreferences().htdy,
    free: { seriesKind: 'actual_dominant', frequency: '1d', optionalEmaIndicators: ['ema_60'], showRangeDetector: true },
  })
})

test('replacing Free preferences preserves HTDY and the current view', () => {
  const current = {
    ...defaultMarketDetailPreferences(),
    lastView: 'htdy' as const,
    htdy: { seriesKind: 'actual_dominant' as const, frequency: '30m' as const, optionalEmaIndicators: ['ema_60' as const], showRangeDetector: true },
  }

  assert.deepEqual(replaceFreeDetailPreferences(current, {
    seriesKind: 'contract', frequency: '1w', optionalEmaIndicators: ['ema_10'], showRangeDetector: true,
  }), {
    version: 2,
    lastView: 'htdy',
    newow: { strategy: 'trend', frequency: '1d' },
    htdy: current.htdy,
    free: { seriesKind: 'actual_dominant', frequency: '1w', optionalEmaIndicators: ['ema_10'], showRangeDetector: true },
  })
})

test('Free BOLL is opt-in, round trips through v2, and leaves existing profiles available', () => {
  const original = defaultMarketDetailPreferences()
  original.free = { ...original.free, frequency: '30m', optionalEmaIndicators: ['ema_21'], showRangeDetector: true }
  const target = storage({
    [MARKET_DETAIL_PREFERENCES_KEY]: JSON.stringify({
      ...original, htdy: { ...original.htdy, showBoll: true },
    }),
  })
  const restored = loadMarketDetailPreferences(target)
  assert.deepEqual(restored, original)
  const enabled = replaceFreeDetailPreferences(restored, { ...restored.free, showBoll: true })
  saveMarketDetailPreferences(enabled, target)
  assert.deepEqual(loadMarketDetailPreferences(target), {
    ...original, free: { ...original.free, showBoll: true },
  })
  saveMarketDetailPreferences(replaceFreeDetailPreferences(enabled, original.free), target)
  assert.deepEqual(loadMarketDetailPreferences(target), original)
})

test('current continuous preferences migrate without losing period and indicators and notify once', () => {
  const target = storage({'guiyi.market.detail.preferences.v2': JSON.stringify({...defaultMarketDetailPreferences(),
    htdy:{seriesKind:'continuous',frequency:'30m',optionalEmaIndicators:['ema_60'],showRangeDetector:true},
    free:{seriesKind:'continuous',frequency:'1w',optionalEmaIndicators:['ema_10'],showRangeDetector:false}})})
  let notices=0
  const result=loadMarketDetailPreferences(target,()=>{notices++})
  assert.equal(result.htdy.seriesKind,'actual_dominant')
  assert.equal(result.free.seriesKind,'actual_dominant')
  assert.equal(result.htdy.frequency,'30m')
  assert.deepEqual(result.htdy.optionalEmaIndicators,['ema_60'])
  assert.equal(result.htdy.showRangeDetector,true)
  assert.equal(result.free.frequency,'1w')
  assert.equal(notices,1)
  saveMarketDetailPreferences(result,target)
  loadMarketDetailPreferences(target,()=>{notices++})
  assert.equal(notices,1)
})

test('TA-Lib MACD preferences round trip without changing another workspace default', () => {
  const target = storage()
  const defaults = defaultMarketDetailPreferences()
  assert.equal(defaults.talibMacd, undefined)
  saveMarketDetailPreferences({ ...defaults, talibMacd: ['subing', 'free', 'free'] }, target)
  assert.deepEqual(loadMarketDetailPreferences(target).talibMacd, ['free', 'subing'])
})

test('generic chart styles and research overlays round trip only for their selected profile', () => {
  const target = storage()
  const preferences = defaultMarketDetailPreferences()
  const free = { ...preferences.free, logPrice: true as const, showDynamicRange: true as const,
    strokes: { ema_21: { color: '#3157bd', lineWidth: 3 as const } } }
  saveMarketDetailPreferences(replaceFreeDetailPreferences(preferences, free), target)
  const restored = loadMarketDetailPreferences(target)
  assert.deepEqual(restored.free, free)
  assert.deepEqual(restored.htdy, preferences.htdy)
})
