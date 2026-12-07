import assert from 'node:assert/strict'
import { registerHooks } from 'node:module'
import { setImmediate as flush } from 'node:timers/promises'
import test from 'node:test'
import { effectScope, ref } from 'vue'
import { isRegisteredNewowBacktest, newowFillMarkers, newowFillWindows, readNewowChartRun, type NewowFillSelection, type NewowFillWindow } from '../src/utils/newowBacktestFills.ts'
import type { BarData, KlineBarWindow } from '../src/types/market.ts'

const run = readNewowChartRun({ product: 'jm', strategy: 'trend', frequency: '30m' }, { result: {
  run_id: 'trend-jm', result_digest: 'a'.repeat(64), product: 'jm', strategy_id: 'newow_trend',
  signal_frequency: '30m', source: 'published', completed_at: '2026-12-02T08:00:00Z',
  since: '2023-01-01', through: '2026-12-02', contracts: ['JM2609', 'JM2701'],
} })!
const bar = (time: string, trading_day = '2026-11-30', physicalContract = 'JM2701'): BarData => ({
  marketSource: 'canonical', confirmed: true, time, trading_day, physicalContract,
  open: 1511, high: 1516, low: 1509, close: 1515, volume: 100,
})

test('request windows are bounded, stable while panning and absent outside recorded coverage', () => {
  const bars = [
    bar('2026-07-06T03:00:00Z', '2026-07-06', 'JM2609'),
    bar('2026-08-18T03:00:00Z', '2026-08-18', 'JM2609'),
    bar('2026-08-19T03:00:00Z', '2026-08-19'),
    bar('2026-11-27T15:00:00Z'),
    bar('2026-11-30T01:30:00Z'),
    bar('2026-12-03T03:00:00Z', '2026-12-03'),
  ]
  const full = newowFillWindows(run, bars, { from: bars[0]!.time, through: bars[4]!.time })
  assert.deepEqual([...new Set(full.map(item => item.contract))], ['JM2609', 'JM2701'])
  assert.ok(full.every(item => Date.parse(item.through) - Date.parse(item.after) <= 31 * 86_400_000))
  const local = newowFillWindows(run, bars, { from: bars[3]!.time, through: bars[4]!.time })
  assert.ok(local.length && local.every(item => item.contract === 'JM2701'))
  assert.deepEqual(local, newowFillWindows(run, bars, { from: '2026-11-27T14:58:00Z', through: bars[4]!.time }))
  assert.deepEqual(newowFillWindows(run, bars, { from: bars[5]!.time, through: bars[5]!.time }), [])
})

test('a 45-day visible span splits into reusable non-overlapping API windows', () => {
  const bars = Array.from({ length: 46 }, (_, index) => {
    const time = new Date(Date.UTC(2026, 8, 1 + index, 3)).toISOString()
    return bar(time, time.slice(0, 10))
  })
  const windows = newowFillWindows(run, bars, { from: bars[0]!.time, through: bars.at(-1)!.time })
  assert.equal(windows.length, 4)
  for (let index = 1; index < windows.length; index++) {
    assert.equal(windows[index - 1]!.through, windows[index]!.after)
  }
})

test('executes no nearest-bar or cross-contract placement and deduplicates native fill IDs', () => {
  const anchor = bar('2026-11-27T15:00:00Z')
  const fill = {
    native_trade_id: 'real-id', contract: 'JM2701', trading_day: '2026-11-30',
    chart_bar_end: '2026-11-27T23:00:00+08:00', native_fill_at: '2026-11-27T22:32:00+08:00',
    modeled_fill_at: '2026-11-27T22:31:00+08:00',
    side: 'SELL', position_effect: 'CLOSE', price: '1515', quantity: 1,
  }
  const markers = newowFillMarkers(run, [anchor], [fill, fill])
  assert.equal(markers.length, 1)
  assert.equal(markers[0]!.time, anchor.time)
  assert.equal(markers[0]!.label, '回测平仓')
  assert.match(markers[0]!.tooltip!, /22:32.*1515.*1 手/)
  for (const rejected of [
    bar(anchor.time, '2026-11-27'), bar(anchor.time, '2026-11-30', 'JM2609'),
    bar('2026-11-27T15:01:00Z'), { ...anchor, confirmed: false },
  ]) assert.deepEqual(newowFillMarkers(run, [rejected], [fill]), [])
})

const selected = { product: 'jm', strategy: 'dual_fusion', frequency: '1w' } as const
const latest = {
  run_id: 'latest-jm', result_digest: 'f'.repeat(64), product: 'jm', strategy_id: 'newow_dual_fusion',
  signal_frequency: '1w', source: 'local', completed_at: '2026-12-01T08:00:00Z',
  since: '2026-10-01', through: '2026-11-30', contracts: ['JM2701'],
}

test('latest chart result must prove the selected identity and physical scope', () => {
  assert.equal(readNewowChartRun(selected, { result: null }), null)
  assert.deepEqual(readNewowChartRun(selected, { result: latest }), {
    ...selected, source: 'local', runId: latest.run_id, resultDigest: latest.result_digest,
    completedAt: latest.completed_at, since: latest.since, through: latest.through, contracts: latest.contracts,
  })
  for (const invalid of [
    { strategy_id: 'newow_trend' }, { product: 'j' }, { signal_frequency: '1d' }, { source: 'research' },
    { contracts: ['J2701'] }, { through: '2026-02-30' }, { result_digest: 'digest' },
  ]) assert.throws(() => readNewowChartRun(selected, { result: { ...latest, ...invalid } }))
})

test('weekly markers anchor only to the exact bar of the same trading week and show stored close net profit', () => {
  const weekly = readNewowChartRun(selected, { result: latest })!
  const anchor = bar('2026-11-27T07:00:00Z', '2026-11-27')
  const fill = {
    native_trade_id: 'close-id', contract: 'JM2701', trading_day: '2026-11-23',
    chart_bar_end: anchor.time, native_fill_at: '2026-11-23T01:01:00Z',
    modeled_fill_at: '2026-11-23T01:01:00Z',
    side: 'SELL', position_effect: 'CLOSE_TODAY', price: '1515', quantity: 1, closed_trade_net_pnl: '-0.01',
  }
  const [marker] = newowFillMarkers(weekly, [anchor], [fill])
  assert.match(marker?.tooltip ?? '', /双策略.*回测平仓.*净收益 -0\.01/)
  assert.deepEqual(newowFillMarkers(weekly, [anchor], [{ ...fill, trading_day: '2026-11-20' }]), [])
  assert.deepEqual(newowFillMarkers({ ...weekly, frequency: '1d' }, [anchor], [fill]), [])
  const [open] = newowFillMarkers(weekly, [anchor], [{ ...fill, side: 'BUY', position_effect: 'OPEN' }])
  assert.doesNotMatch(open?.tooltip ?? '', /净收益/)
  for (const frequency of ['5m', '1d', '1w'] as const) {
    const window = newowFillWindows({ ...weekly, frequency }, [anchor], { from: anchor.time, through: anchor.time })
    assert.ok(window.length > 0)
    if (frequency === '1w') assert.ok(window.some(item => Date.parse(item.after) < Date.parse(fill.native_fill_at)))
  }
})

test('only registered products, periods and strategies may look up chart fills', () => {
  for (const strategy of ['trend', 'oscillation'] as const) {
    for (const frequency of ['15m', '30m', '60m'] as const) {
      assert.equal(isRegisteredNewowBacktest({ product: 'si', strategy, frequency }), true)
      for (const product of ['ic', 'im']) {
        assert.equal(isRegisteredNewowBacktest({ product, strategy, frequency }),
          strategy === 'oscillation' || frequency !== '60m')
      }
      for (const product of ['a', 'b', 'bz', 'eb', 'eg', 'jd']) {
        assert.equal(isRegisteredNewowBacktest({ product, strategy, frequency }), false)
      }
    }
  }
  for (const frequency of ['1m', '5m', '1d', '1w'] as const) {
    assert.equal(isRegisteredNewowBacktest({ product: 'si', strategy: 'trend', frequency }), false)
  }
  for (const strategy of ['main_rise', 'dual_fusion'] as const) {
    assert.equal(isRegisteredNewowBacktest({ product: 'si', strategy, frequency: '15m' }), false)
  }
})

test('discovery waits for a viewport, refreshes without blanking markers and drops late replies for other strategies', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: new Date('2026-12-01T09:00:00Z') })
  const moduleUrl = new URL('../src/composables/useNewowBacktestFills.ts', import.meta.url).href
  const selected = { product: 'jm', strategy: 'trend', frequency: '30m' } as const
  const latest = { result_digest: 'f'.repeat(64), run_id: 'latest-jm', product: 'jm', strategy_id: 'newow_trend',
    signal_frequency: '30m', source: 'local', completed_at: '2026-12-01T08:00:00Z',
    since: '2026-10-01', through: '2026-11-30', contracts: ['JM2701'] }
  const transportSymbol = Symbol.for('newowChartTestTransport')
  const apiUrl = 'data:text/javascript,' + encodeURIComponent(`
    const transport = globalThis[Symbol.for('newowChartTestTransport')]
    export const { readLatestNewowBacktest, readBacktestChartFills } = transport
  `)
  const lookups: Array<{ selection: NewowFillSelection; signal: AbortSignal; resolve(value: unknown): void }> = []
  const reads: NewowFillWindow[] = []
  const anchor = bar('2026-11-27T07:00:00Z', '2026-11-27')
  const scope = effectScope()
  Object.assign(globalThis, { [transportSymbol]: {
    readLatestNewowBacktest: (selection: NewowFillSelection, signal: AbortSignal) =>
      new Promise(resolve => lookups.push({ selection, signal, resolve })),
    readBacktestChartFills: async (id: string, window: NewowFillWindow) => {
      reads.push(window)
      const at = '2026-11-27T06:55:00Z'
      const inWindow = Date.parse(at) > Date.parse(window.after) && Date.parse(at) <= Date.parse(window.through)
      return {
        run_id: id, product: 'jm', strategy_id: latest.strategy_id, signal_frequency: latest.signal_frequency,
        result_digest: latest.result_digest, ...window, total: inWindow ? 1 : 0,
        items: inWindow ? [{ native_trade_id: 'stored', contract: window.contract, trading_day: '2026-11-27',
          chart_bar_end: anchor.time, native_fill_at: at, modeled_fill_at: at, side: 'SELL', position_effect: 'CLOSE',
          price: '1515', quantity: 1, closed_trade_net_pnl: '123.45' }] : [],
      }
    },
  } })
  t.after(() => { scope.stop(); Reflect.deleteProperty(globalThis, transportSymbol) })
  const hook = registerHooks({ resolve(specifier, context, nextResolve) {
    if (context.parentURL === moduleUrl && specifier === '@/api/backtestCenter') return { url: apiUrl, shortCircuit: true }
    return nextResolve(specifier, context)
  } })
  const { useNewowBacktestFills } = await import(moduleUrl).finally(() => hook.deregister())
  const chosen = ref<NewowFillSelection>({ ...selected, frequency: '1w' })
  const viewport = ref<KlineBarWindow | null>(null)
  const state = scope.run(() => useNewowBacktestFills(() => chosen.value, () => [anchor], () => viewport.value, () => 'proof'))!
  await flush()
  assert.equal(lookups.length, 0)
  viewport.value = { from: anchor.time, through: anchor.time }
  await flush()
  assert.equal(lookups.length, 0)
  chosen.value = { ...selected, product: 'bz' }
  await flush()
  assert.equal(lookups.length, 0)
  assert.equal(reads.length, 0)
  chosen.value = selected
  await flush()
  assert.deepEqual(lookups[0]!.selection, selected)
  assert.equal(reads.length, 0)
  assert.deepEqual(state.markers.value, [])
  lookups[0]!.resolve({ result: latest })
  await flush()
  t.mock.timers.tick(120)
  await flush()
  assert.match(state.markers.value[0]!.tooltip, /净收益 123\.45/)
  const fillsRead = reads.length

  t.mock.timers.tick(30_000)
  await flush()
  assert.equal(lookups.length, 2)
  assert.equal(state.markers.value.length, 1)
  assert.equal(reads.length, fillsRead)
  chosen.value = { ...selected, strategy: 'oscillation' }
  assert.equal(state.run.value, null)
  assert.deepEqual(state.markers.value, [])
  await flush()
  assert.ok(lookups[1]!.signal.aborted)
  lookups[1]!.resolve({ result: { ...latest, run_id: 'stale-reply' } })
  lookups[2]!.resolve({ result: null })
  await flush()
  assert.equal(state.run.value, null)
  assert.equal(reads.length, fillsRead)

  chosen.value = selected
  await flush()
  assert.equal(lookups.length, 4)
  assert.deepEqual(state.markers.value, [])
  lookups[3]!.resolve({ result: latest })
  await flush()
  assert.equal(state.markers.value.length, 1)
  assert.equal(reads.length, fillsRead)
})
