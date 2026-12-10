import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  isCurrentGeneration,
  mergeInitialPage,
  prependHistoricalPage,
  useMarketSeries,
} from '../src/composables/useMarketSeries.ts'
import { MarketSeriesPhysicalIdentityError, resolveHistoricalPhysicalContract } from '../src/utils/marketBarDisplay.ts'
import type { MarketBarsPageResponse, MarketReadState } from '../src/types/market.ts'

function page(
  bars: Array<{ bar_end: string; close: number }>,
  pageMeta: { has_more_before: boolean; next_before: string | null },
  canonicalCoverage: { start: string; end: string } | null = null,
): MarketBarsPageResponse {
  return {
    request: {
      series_kind: 'continuous',
      symbol: 'jm',
      contract: null,
      frequency: '15m',
      before: null,
      limit: 1200,
    },
    bars: bars.map((bar) => ({
      bar_end: bar.bar_end,
      trading_day: bar.bar_end.slice(0, 10),
      open: bar.close - 1,
      high: bar.close + 1,
      low: bar.close - 2,
      close: bar.close,
      volume: 10,
      turnover: null,
      open_interest: null,
    })),
    canonical_coverage: canonicalCoverage,
    page: pageMeta,
    resolved_contract_segments: [],
  }
}

describe('market historical series', () => {
  it('loads a fixed contract endpoint at its historical cursor without opening Live', async () => {
    const endpoint = '2023-01-03T14:00:00.000Z'
    const before = '2023-01-03T14:00:00.001Z'
    let requested: string | null | undefined
    const series = useMarketSeries({
      fetchPage: async (params) => {
        requested = params.before
        const response = page([{ bar_end: endpoint, close: 4076 }], { has_more_before: false, next_before: null })
        response.request = { ...response.request, series_kind: 'contract', symbol: 'rb', contract: 'RB2305', frequency: '60m' }
        return response
      },
      fetchState: async () => { throw new Error('Fixed archive must not query Live state') },
      createWebSocket: () => { throw new Error('Fixed archive must not open a Live socket') },
    })
    try {
      await series.replaceSeries({ seriesKind: 'contract', symbol: 'rb', contract: 'RB2305', frequency: '60m' }, { before })
      assert.equal(requested, before)
      assert.equal(Date.parse(series.bars.value.at(-1)!.time), Date.parse(endpoint))
    } finally {
      series.dispose()
    }
  })

  it('aborts the underlying old page on switching and disposal', async () => {
    const signals: AbortSignal[] = []
    const series = useMarketSeries({ fetchPage: (_params, signal) => {
      signals.push(signal!)
      return new Promise((_resolve, reject) => signal?.addEventListener('abort',
        () => reject(new DOMException('Aborted', 'AbortError')), { once: true }))
    } })
    const old = series.replaceSeries({ symbol: 'jm', seriesKind: 'actual_dominant', frequency: '15m' })
    const current = series.replaceSeries({ symbol: 'rb', seriesKind: 'actual_dominant', frequency: '15m' })
    assert.equal(signals[0].aborted, true)
    series.dispose()
    assert.equal(signals[1].aborted, true)
    await Promise.all([old, current])
  })
  it('binds contract history to the normalized requested physical contract', () => {
    const response = page([
      { bar_end: '2026-08-07T09:15:00Z', close: 101 },
      { bar_end: '2026-08-07T09:30:00Z', close: 102 },
    ], { has_more_before: false, next_before: null })
    response.request = { ...response.request, series_kind: 'contract', contract: ' jm2609 ' }

    assert.deepEqual(mergeInitialPage(response).bars.map((bar) => bar.physicalContract), ['JM2609', 'JM2609'])
  })

  it('binds actual-dominant history to its one inclusive resolved segment', () => {
    const response = page([
      { bar_end: '2026-08-07T09:15:00Z', close: 101 },
      { bar_end: '2026-08-08T09:15:00Z', close: 102 },
    ], { has_more_before: false, next_before: null })
    response.request = { ...response.request, series_kind: 'actual_dominant' }
    response.resolved_contract_segments = [
      { contract: ' jm2609 ', start_trading_day: '2026-08-07', end_trading_day: '2026-08-07' },
      { contract: 'JM2701', start_trading_day: '2026-08-08', end_trading_day: '2026-08-08' },
    ]

    assert.deepEqual(mergeInitialPage(response).bars.map((bar) => bar.physicalContract), ['JM2609', 'JM2701'])
  })

  it('fails closed when an actual-dominant bar has no resolved segment', () => {
    const response = page([{ bar_end: '2026-08-07T09:15:00Z', close: 101 }], { has_more_before: false, next_before: null })
    response.request = { ...response.request, series_kind: 'actual_dominant' }

    assert.throws(
      () => mergeInitialPage(response),
      (error: unknown) => error instanceof MarketSeriesPhysicalIdentityError
        && error.code === 'MARKET_SERIES_SEGMENT_CONFLICT',
    )
  })

  it('fails closed when an actual-dominant bar matches multiple resolved segments', () => {
    const response = page([{ bar_end: '2026-08-07T09:15:00Z', close: 101 }], { has_more_before: false, next_before: null })
    response.request = { ...response.request, series_kind: 'actual_dominant' }
    response.resolved_contract_segments = [
      { contract: 'JM2609', start_trading_day: '2026-08-01', end_trading_day: '2026-08-07' },
      { contract: 'JM2701', start_trading_day: '2026-08-07', end_trading_day: '2026-08-10' },
    ]

    assert.throws(
      () => mergeInitialPage(response),
      (error: unknown) => error instanceof MarketSeriesPhysicalIdentityError
        && error.code === 'MARKET_SERIES_SEGMENT_CONFLICT',
    )
  })

  it('fails closed when the resolved segment has no physical contract', () => {
    const response = page([{ bar_end: '2026-08-07T09:15:00Z', close: 101 }], { has_more_before: false, next_before: null })
    response.request = { ...response.request, series_kind: 'actual_dominant' }
    response.resolved_contract_segments = [
      { contract: ' ', start_trading_day: '2026-08-07', end_trading_day: '2026-08-07' },
    ]

    assert.throws(
      () => mergeInitialPage(response),
      (error: unknown) => error instanceof MarketSeriesPhysicalIdentityError
        && error.code === 'MARKET_SERIES_SEGMENT_CONFLICT',
    )
  })

  it('leaves continuous history physically unbound', () => {
    const response = page([{ bar_end: '2026-08-07T09:15:00Z', close: 101 }], { has_more_before: false, next_before: null })

    assert.equal(mergeInitialPage(response).bars[0].physicalContract, undefined)
  })

  it('maps prepend bars from the prepend page identity rather than the current page', () => {
    const currentPage = page([{ bar_end: '2026-08-08T09:15:00Z', close: 102 }], { has_more_before: true, next_before: '2026-08-07T09:15:00Z' })
    currentPage.request = { ...currentPage.request, series_kind: 'actual_dominant' }
    currentPage.resolved_contract_segments = [
      { contract: 'JM2701', start_trading_day: '2026-08-08', end_trading_day: '2026-08-08' },
    ]
    const olderPage = page([{ bar_end: '2026-08-07T09:15:00Z', close: 101 }], { has_more_before: false, next_before: null })
    olderPage.request = { ...olderPage.request, series_kind: 'actual_dominant' }
    olderPage.resolved_contract_segments = [
      { contract: 'JM2609', start_trading_day: '2026-08-07', end_trading_day: '2026-08-07' },
    ]

    const result = prependHistoricalPage(mergeInitialPage(currentPage).bars, olderPage)

    assert.deepEqual(result.bars.map((bar) => bar.physicalContract), ['JM2609', 'JM2701'])
  })

  it('sorts and deduplicates an initial page by formal bar_end', () => {
    const result = mergeInitialPage(page([
      { bar_end: '2026-08-07T09:30:00Z', close: 102 },
      { bar_end: '2026-08-07T09:15:00Z', close: 101 },
      { bar_end: '2026-08-07T09:30:00Z', close: 103 },
    ], { has_more_before: true, next_before: '2026-08-07T09:15:00Z' }))

    assert.deepEqual(result.bars.map((bar) => [bar.time, bar.close]), [
      ['2026-08-07T09:15:00Z', 101],
      ['2026-08-07T09:30:00Z', 103],
    ])
  })

  it('prepends an older page without duplicating an overlapping bar_end', () => {
    const current = mergeInitialPage(page([
      { bar_end: '2026-08-07T09:30:00Z', close: 102 },
      { bar_end: '2026-08-07T09:45:00Z', close: 103 },
    ], { has_more_before: true, next_before: '2026-08-07T09:30:00Z' }))

    const result = prependHistoricalPage(current.bars, page([
      { bar_end: '2026-08-07T09:15:00Z', close: 101 },
      { bar_end: '2026-08-07T09:30:00Z', close: 102 },
    ], { has_more_before: false, next_before: null }))

    assert.deepEqual(result.bars.map((bar) => bar.time), [
      '2026-08-07T09:15:00Z',
      '2026-08-07T09:30:00Z',
      '2026-08-07T09:45:00Z',
    ])
  })

  it('rejects a page response from an older identity generation', () => {
    assert.equal(isCurrentGeneration(4, 5), false)
    assert.equal(isCurrentGeneration(5, 5), true)
  })

  it('requests 300 bars for the initial view and each older-history page', async () => {
    const requests: Array<{ before?: string; limit: number }> = []
    const series = useMarketSeries({
      fetchPage: async (request) => {
        requests.push({ before: request.before, limit: request.limit })
        return request.before
          ? page(
            [liveBar('2026-08-07T09:15:00Z', 99)],
            { has_more_before: false, next_before: null },
          )
          : page(
            [liveBar('2026-08-07T09:30:00Z', 100)],
            { has_more_before: true, next_before: '2026-08-07T09:30:00Z' },
          )
      },
      fetchState: async () => state({ live_eligible: false, live_available: false }),
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    await series.loadMoreBefore()

    assert.deepEqual(requests, [
      { before: undefined, limit: 300 },
      { before: '2026-08-07T09:30:00Z', limit: 300 },
    ])
  })

  it('shares an in-flight older-history request with concurrent callers', async () => {
    let resolveOlder: ((value: MarketBarsPageResponse) => void) | undefined
    const series = useMarketSeries({
      fetchPage: (request) => request.before
        ? new Promise<MarketBarsPageResponse>((resolve) => { resolveOlder = resolve })
        : Promise.resolve(page(
            [liveBar('2026-08-07T09:30:00Z', 100)],
            { has_more_before: true, next_before: '2026-08-07T09:30:00Z' },
          )),
      fetchState: async () => state({ live_eligible: false, live_available: false }),
    })
    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })

    const first = series.loadMoreBefore()
    let secondSettled = false
    const second = series.loadMoreBefore().then(() => { secondSettled = true })
    await Promise.resolve()
    assert.equal(secondSettled, false)

    resolveOlder?.(page([liveBar('2026-08-07T09:15:00Z', 99)], { has_more_before: false, next_before: null }))
    await Promise.all([first, second])
    assert.equal(secondSettled, true)
    assert.equal(series.bars.value.length, 2)
  })

  it('keeps the original identity when pagination and a replacement start in one tick', async () => {
    const requests: Array<{ symbol: string; before?: string }> = []
    const series = useMarketSeries({
      fetchPage: async (request) => {
        requests.push({ symbol: request.symbol, before: request.before })
        return page(
          [liveBar('2026-08-07T09:30:00Z', request.symbol === 'ag' ? 100 : 200)],
          { has_more_before: request.symbol === 'ag' && !request.before, next_before: request.symbol === 'ag' && !request.before ? '2026-08-07T09:30:00Z' : null },
        )
      },
      fetchState: async () => state({ live_eligible: false, live_available: false }),
    })
    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })

    const older = series.loadMoreBefore()
    const replacement = series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'rb', frequency: '15m' })
    await Promise.all([older, replacement])

    assert.deepEqual(requests, [
      { symbol: 'ag', before: undefined },
      { symbol: 'rb', before: undefined },
      { symbol: 'ag', before: '2026-08-07T09:30:00Z' },
    ])
  })

  it('binds an older-history request to the identity that started it', async () => {
    const requests: MarketBarsPageRequest[] = []
    const series = useMarketSeries({
      fetchPage: async (request) => {
        requests.push(request)
        return page(
          [liveBar(request.before ? '2026-08-07T09:15:00Z' : '2026-08-07T09:30:00Z', 100)],
          { has_more_before: !request.before, next_before: request.before ? null : '2026-08-07T09:30:00Z' },
        )
      },
      fetchState: async () => state({ live_eligible: false, live_available: false }),
    })
    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })

    const older = series.loadMoreBefore()
    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'rb', frequency: '15m' })
    await older

    assert.equal(requests.find((request) => request.before)?.symbol, 'ag')
  })

  it('clears the old public series before a replacement identity can fail', async () => {
    let rejectReplacement: ((reason: Error) => void) | undefined
    const series = useMarketSeries({
      fetchPage: (request) => request.symbol === 'ag'
        ? Promise.resolve(page(
            [{ bar_end: '2026-08-07T09:30:00Z', close: 100 }],
            { has_more_before: true, next_before: '2026-08-07T09:30:00Z' },
          ))
        : new Promise((_resolve, reject) => { rejectReplacement = reject }),
      fetchState: async () => state({ live_eligible: false, live_available: false }),
    })
    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '60m' })

    const replacement = series.replaceSeries({ seriesKind: 'contract', symbol: 'jm', contract: 'JM2609', frequency: '60m' })
    assert.deepEqual(series.bars.value, [])
    assert.equal(series.hasMoreBefore.value, false)
    assert.equal(series.canonicalCoverage.value, null)
    rejectReplacement?.(new Error('replacement unavailable'))
    await assert.rejects(replacement, /replacement unavailable/)
    assert.deepEqual(series.bars.value, [])
  })

  it('keeps the API next_before cursor for the earliest formal bar', () => {
    const result = mergeInitialPage(page([
      { bar_end: '2026-08-07T09:15:00Z', close: 101 },
      { bar_end: '2026-08-07T09:30:00Z', close: 102 },
    ], { has_more_before: true, next_before: '2026-08-07T09:15:00Z' }))

    assert.equal(result.nextBefore, '2026-08-07T09:15:00Z')
    assert.equal(result.hasMoreBefore, true)
  })

  it('exposes the queried series canonical coverage instead of a physical contract guess', async () => {
    const series = useMarketSeries({
      fetchPage: async () => page(
        [
          liveBar('2023-01-03T01:01:00Z', 90),
          liveBar('2026-08-10T07:00:00Z', 100),
        ],
        { has_more_before: true, next_before: '2026-08-10T07:00:00Z' },
        { start: '2023-01-03T01:01:00Z', end: '2026-08-10T07:00:00Z' },
      ),
      fetchState: async () => state({
        phase: 'CLOSED',
        live_eligible: false,
        live_available: false,
        after_market: { last_successful_trading_day: '2026-08-07' },
      }),
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })

    assert.deepEqual(series.canonicalCoverage.value, {
      start: '2023-01-03T01:01:00Z',
      end: '2026-08-10T07:00:00Z',
    })
  })

  it('merges an older page into the full loaded canonical coverage', async () => {
    let calls = 0
    const series = useMarketSeries({
      fetchPage: async () => {
        calls += 1
        return calls === 1
          ? page(
            [
              liveBar('2026-06-24T18:30:00Z', 100),
              liveBar('2026-08-10T07:00:00Z', 101),
            ],
            { has_more_before: true, next_before: '2026-06-24T18:30:00Z' },
            { start: '2026-06-24T18:30:00Z', end: '2026-08-10T07:00:00Z' },
          )
          : page(
            [
              liveBar('2026-05-07T18:16:00Z', 98),
              liveBar('2026-06-24T18:30:00Z', 100),
            ],
            { has_more_before: true, next_before: '2026-05-07T18:16:00Z' },
            { start: '2026-05-07T18:16:00Z', end: '2026-06-24T18:30:00Z' },
          )
      },
      fetchState: async () => state({
        phase: 'CLOSED',
        live_eligible: false,
        live_available: false,
        after_market: { last_successful_trading_day: '2026-08-07' },
      }),
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    await series.loadMoreBefore()

    assert.deepEqual(series.canonicalCoverage.value, {
      start: '2026-05-07T18:16:00Z',
      end: '2026-08-10T07:00:00Z',
    })
  })
})

function state(overrides: Partial<MarketReadState> = {}): MarketReadState {
  return {
    symbol: 'ag',
    series_kind: 'actual_dominant',
    frequency: '15m',
    operational: true,
    phase: 'TRADING',
    trading_day: '2026-08-07',
    live_eligible: true,
    live_available: true,
    live_contract: 'AG2601',
    canonical_end: '2026-08-07T09:30:00Z',
    after_market: {},
    ...overrides,
  }
}

class FakeSocket {
  onopen: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onclose: (() => void) | null = null
  closed = false
  readonly url: string

  constructor(url: string) {
    this.url = url
  }

  close() {
    this.closed = true
  }

  message(payload: object) {
    this.onmessage?.({ data: JSON.stringify(payload) })
  }

  disconnect() {
    this.onclose?.()
  }
}

function liveBar(bar_end: string, close: number) {
  return {
    bar_end,
    trading_day: bar_end.slice(0, 10),
    open: close - 1,
    high: close + 1,
    low: close - 2,
    close,
    volume: 10,
    turnover: null,
    open_interest: null,
  }
}

describe('market Live overlay', () => {
  it('binds snapshot bars to the snapshot physical contract', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: ' ag2601 ', bars: [
      liveBar('2026-08-07T09:45:00Z', 101),
    ] })

    assert.equal(series.bars.value[series.bars.value.length - 1]?.physicalContract, 'AG2601')
  })

  it('fails closed when a contract snapshot identity differs from the requested contract', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state({ series_kind: 'contract' }),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'contract', symbol: 'ag', contract: 'AG2601', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2605', bars: [
      liveBar('2026-08-07T09:45:00Z', 101),
    ] })

    assert.equal(series.liveUnavailable.value, true)
    assert.deepEqual(series.bars.value.map((bar) => bar.close), [100])
  })

  it('accepts the snapshot physical contract for actual-dominant overlays', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2605', bars: [
      liveBar('2026-08-07T09:45:00Z', 101),
    ] })

    assert.equal(series.bars.value[series.bars.value.length - 1]?.physicalContract, 'AG2605')
  })

  it('reuses the established snapshot identity for ordinary bars', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state({ live_contract: 'AG9999' }),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [] })
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 101) })

    assert.equal(series.bars.value[series.bars.value.length - 1]?.physicalContract, 'AG2601')
  })

  it('does not guess a physical contract for an ordinary bar before any snapshot identity', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state({ live_contract: 'AG9999' }),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 101) })

    assert.equal(series.bars.value[series.bars.value.length - 1]?.close, 100)
  })

  it('uses reset authority for the next matching bar and rejects the prior trading day', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [] })
    sockets[0].message({ type: 'reset', trading_day: '2026-08-08', contract: 'AG2605' })
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 101) })
    assert.equal(series.bars.value[series.bars.value.length - 1]?.close, 100)
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-08T09:45:00Z', 102) })

    assert.equal(series.bars.value[series.bars.value.length - 1]?.physicalContract, 'AG2605')
  })

  it('replaces the overlay identity when a snapshot changes physical contract', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [
      liveBar('2026-08-07T09:45:00Z', 101),
    ] })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-08', contract: 'AG2605', bars: [
      liveBar('2026-08-08T09:45:00Z', 102),
    ] })

    assert.deepEqual(series.bars.value.map((bar) => [bar.close, bar.physicalContract]), [
      [100, undefined],
      [102, 'AG2605'],
    ])
  })

  it('merges only snapshot bars strictly after the canonical seam and replaces duplicate live ends', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [
      liveBar('2026-08-07T09:30:00Z', 999),
      liveBar('2026-08-07T09:45:00Z', 101),
    ] })
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 102) })

    assert.deepEqual(series.bars.value.map((bar) => [bar.time, bar.close]), [
      ['2026-08-07T09:30:00Z', 100],
      ['2026-08-07T09:45:00Z', 102],
    ])
  })

  it('drops the transient overlay on a websocket reset while retaining canonical history', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [] })
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 101) })
    sockets[0].message({ type: 'reset', trading_day: '2026-08-10', contract: 'AG2610' })

    assert.deepEqual(series.bars.value.map((bar) => bar.close), [100])
  })

  it('ignores late REST and websocket messages from a replaced series generation', async () => {
    let resolveAgOlder: ((value: MarketBarsPageResponse) => void) | undefined
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: (request) => {
        if (request.symbol !== 'ag') {
          return Promise.resolve(page([liveBar('2026-08-07T09:30:00Z', 200)], { has_more_before: false, next_before: null }))
        }
        if (request.before) {
          return new Promise<MarketBarsPageResponse>((resolve) => { resolveAgOlder = resolve })
        }
        return Promise.resolve(page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: true, next_before: '2026-08-07T09:30:00Z' }))
      },
      fetchState: async (request) => state({ symbol: request.symbol, live_contract: `${request.symbol.toUpperCase()}2601` }),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    const olderAg = series.loadMoreBefore()
    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'jm', frequency: '15m' })
    resolveAgOlder?.(page([liveBar('2026-08-07T09:15:00Z', 99)], { has_more_before: false, next_before: null }))
    await olderAg
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 101) })

    assert.deepEqual(series.bars.value.map((bar) => bar.close), [200])
  })

  it('retains history after a socket disconnect and reconciles the full current snapshot after reconnect', async () => {
    const sockets: FakeSocket[] = []
    const scheduled: Array<() => void> = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
      scheduleReconnect: (callback) => {
        scheduled.push(callback)
        return scheduled.length
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [] })
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 101) })
    assert.equal(series.studyCompletedAvailable.value, true)
    sockets[0].disconnect()
    assert.equal(series.liveUnavailable.value, true)
    assert.equal(series.studyCompletedAvailable.value, false)
    assert.deepEqual(series.bars.value.map(bar => bar.marketSource), ['canonical', 'completed_live'])
    scheduled[0]()

    assert.equal(new URL(sockets[1].url).searchParams.has('after'), false)
    sockets[1].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [] })
    sockets[1].message({ type: 'bar', bar: liveBar('2026-08-07T10:00:00Z', 102) })
    assert.equal(series.liveUnavailable.value, false)
  })

  it('keeps CLOSED and BREAK phases historical-safe without treating quiet bars as an error or reconnect', async () => {
    const sockets: FakeSocket[] = []
    const scheduled: Array<() => void> = []
    const make = async (phase: string, eligible: boolean) => {
      const series = useMarketSeries({
        fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
        fetchState: async () => state({
          phase,
          live_eligible: eligible,
          live_available: eligible,
          after_market: phase === 'CLOSED'
            ? { last_successful_trading_day: '2026-08-07' }
            : {},
        }),
        createWebSocket: (url: string) => {
          const socket = new FakeSocket(url)
          sockets.push(socket)
          return socket
        },
        scheduleReconnect: (callback) => {
          scheduled.push(callback)
          return scheduled.length
        },
      })
      await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
      return series
    }

    const closed = await make('CLOSED', false)
    const breaking = await make('BREAK', true)
    assert.equal(closed.liveUnavailable.value, false)
    assert.equal(breaking.liveUnavailable.value, false)
    assert.equal(sockets.length, 1)
    assert.equal(scheduled.length, 0)
  })

  it('waits for the after-market canonical seam when opened after close', async () => {
    let calls = 0
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => {
        calls += 1
        return calls === 1
          ? page([liveBar('2026-08-07T07:00:00Z', 100)], { has_more_before: false, next_before: null })
          : page([
            liveBar('2026-08-07T07:00:00Z', 100),
            liveBar('2026-08-10T07:00:00Z', 101),
          ], { has_more_before: false, next_before: null })
      },
      fetchState: async () => state({
        phase: 'CLOSED',
        trading_day: '2026-08-10',
        live_eligible: false,
        live_available: false,
        canonical_end: '2026-08-07T07:00:00Z',
        after_market: { last_successful_trading_day: null },
      }),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })

    assert.equal(sockets.length, 1)
    sockets[0].message({ type: 'state', state: state({
      phase: 'CLOSED',
      trading_day: '2026-08-10',
      live_eligible: false,
      live_available: false,
      canonical_end: '2026-08-10T07:00:00Z',
      after_market: { last_successful_trading_day: null },
    }) })
    await new Promise<void>((resolve) => setImmediate(resolve))

    assert.equal(sockets[0].closed, true)
    assert.equal(calls, 2)
    assert.deepEqual(series.bars.value.map((bar) => bar.time), [
      '2026-08-07T07:00:00Z',
      '2026-08-10T07:00:00Z',
    ])
  })

  it('restores a post-close display snapshot without treating it as realtime Live', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([
        liveBar('2026-08-10T07:00:00Z', 100),
      ], { has_more_before: false, next_before: null }),
      fetchState: async () => state({
        phase: 'CLOSED',
        trading_day: '2026-08-10',
        live_eligible: false,
        live_available: false,
        canonical_end: '2026-08-10T07:00:00Z',
        after_market: { last_successful_trading_day: null },
      }),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({
      type: 'snapshot',
      source: 'post_close',
      trading_day: '2026-08-10',
      contract: 'AG2601',
      bars: [liveBar('2026-08-10T07:15:00Z', 101)],
    })

    assert.equal(series.overlaySource.value, 'post_close')
    assert.equal(series.studyCompletedAvailable.value, false)
    assert.deepEqual(series.bars.value.map((bar) => bar.time), [
      '2026-08-10T07:00:00Z',
      '2026-08-10T07:15:00Z',
    ])
    assert.equal(series.marketState.value?.live_eligible, false)
  })

  for (const scenario of ['post-close', 'reconnect', 'realtime', 'new owner', 'new day', 'different history owner'] as const) {
    it(`hands off the archived endpoint safely for ${scenario}`, async () => {
      const previousEnd = '2026-08-10T06:59:00Z'
      const revisedEnd = '2026-08-10T07:00:00Z'
      const sockets: FakeSocket[] = []
      const closed = state({ phase: 'CLOSED', status_stream: true, trading_day: '2026-08-10',
        live_eligible: false, live_available: false, live_contract: null, canonical_end: previousEnd })
      const archive = { ...closed, canonical_end: revisedEnd, canonical_trading_day: closed.trading_day,
        canonical_contract: 'AG2601' }
      let resolveHistory!: (result: MarketBarsPageResponse) => void
      const laterHistory = new Promise<MarketBarsPageResponse>((resolve) => { resolveHistory = resolve })
      let historyReads = 0
      let reconnect: () => void = () => assert.fail('reconnect not scheduled')
      const isRealtime = scenario === 'realtime'
      const series = useMarketSeries({
        fetchPage: async () => ++historyReads === 1
          ? page([liveBar(previousEnd, 99)], { has_more_before: false, next_before: null }) : laterHistory,
        fetchState: async () => isRealtime ? { ...closed, phase: 'TRADING', live_eligible: true,
          live_available: true, live_contract: 'AG2601' } : closed,
        scheduleReconnect: callback => { reconnect = callback; return callback },
        clearReconnect: () => {},
        createWebSocket: url => {
          const socket = new FakeSocket(url)
          sockets.push(socket)
          return socket
        },
      })
      try {
        await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '1m' })
        const socket = sockets[0]!
        socket.message({ type: 'snapshot', source: isRealtime ? 'realtime' : 'post_close', trading_day: '2026-08-10',
          contract: 'AG2601', bars: [liveBar(revisedEnd, 100)] })
        socket.message({ type: 'state', state: archive })
        socket.message({ type: 'reset', trading_day: null, contract: null })
        if (scenario === 'reconnect') {
          socket.disconnect()
          reconnect()
          sockets[1]!.message({ type: 'state', state: archive })
          sockets[1]!.message({ type: 'snapshot', source: 'none', trading_day: null, contract: null, bars: [] })
        }
        if (scenario === 'new owner' || scenario === 'new day') {
          const changed = scenario === 'new owner' ? { canonical_contract: 'AG2701' }
            : { trading_day: '2026-08-11', phase: 'UNKNOWN' as const }
          socket.message({ type: 'state', state: { ...archive, ...changed } })
          assert.equal(series.bars.value.at(-1)?.close, 99)
          assert.equal(series.overlaySource.value, 'none')
          return
        }
        assert.equal(series.bars.value.at(-1)?.close, 100)
        assert.equal(series.overlaySource.value, 'post_close')
        assert.equal(series.studyCompletedAvailable.value, false)

        const finalPage = page([liveBar(previousEnd, 99), liveBar(revisedEnd, 101)],
          { has_more_before: false, next_before: null })
        finalPage.request.series_kind = 'actual_dominant'
        finalPage.resolved_contract_segments = [{
          contract: scenario === 'different history owner' ? 'AG2701' : 'AG2601',
          start_trading_day: '2026-08-10', end_trading_day: '2026-08-10',
        }]
        resolveHistory(finalPage)
        await new Promise<void>(resolve => setImmediate(resolve))
        if (scenario === 'different history owner') {
          assert.equal(series.bars.value.at(-1)?.close, 100)
          assert.equal(series.overlaySource.value, 'post_close')
          return
        }
        assert.deepEqual(series.bars.value.map(bar => [bar.time, bar.close, bar.marketSource]), [
          [previousEnd, 99, 'canonical'], [revisedEnd, 101, 'canonical'],
        ])
        assert.equal(series.overlaySource.value, 'none')
        assert.equal(series.studyCompletedAvailable.value, false)
      } finally {
        series.dispose()
      }
    })
  }

  it('opens the post-close handoff for an explicitly requested real contract', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([
        liveBar('2026-08-10T07:00:00Z', 100),
      ], { has_more_before: false, next_before: null }),
      fetchState: async () => state({
        series_kind: 'contract',
        phase: 'CLOSED',
        trading_day: '2026-08-10',
        live_eligible: false,
        live_available: false,
        live_contract: null,
        canonical_end: '2026-08-10T07:00:00Z',
        after_market: { last_successful_trading_day: null },
      }),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({
      seriesKind: 'contract',
      symbol: 'ag',
      contract: 'AG2601',
      frequency: '15m',
    })

    assert.equal(sockets.length, 1)
    assert.match(sockets[0].url, /series_kind=contract/)
    assert.match(sockets[0].url, /contract=AG2601/)
  })

  it('preserves an empty post-close reconnect but clears an explicit none source', async () => {
    const sockets: FakeSocket[] = []
    const scheduled: Array<() => void> = []
    const series = useMarketSeries({
      fetchPage: async () => page([
        liveBar('2026-08-10T07:00:00Z', 100),
      ], { has_more_before: false, next_before: null }),
      fetchState: async () => state({
        phase: 'CLOSED',
        trading_day: '2026-08-10',
        live_eligible: false,
        live_available: false,
        canonical_end: '2026-08-10T07:00:00Z',
        after_market: {
          last_successful_trading_day: null,
          last_failure: { trading_day: '2026-08-10', error_code: 'UPDATE_FAILED' },
        },
      }),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
      scheduleReconnect: (callback) => {
        scheduled.push(callback)
        return scheduled.length
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({
      type: 'snapshot',
      source: 'post_close',
      trading_day: '2026-08-10',
      contract: 'AG2601',
      bars: [liveBar('2026-08-10T07:15:00Z', 101)],
    })
    sockets[0].disconnect()
    scheduled[0]()
    sockets[1].message({
      type: 'snapshot',
      source: 'post_close',
      trading_day: '2026-08-10',
      contract: 'AG2601',
      bars: [],
    })

    assert.equal(series.overlaySource.value, 'post_close')
    assert.equal(series.studyCompletedAvailable.value, false)
    assert.deepEqual(series.bars.value.map((bar) => bar.time), [
      '2026-08-10T07:00:00Z',
      '2026-08-10T07:15:00Z',
    ])

    sockets[1].message({
      type: 'snapshot',
      source: 'none',
      trading_day: null,
      contract: null,
      bars: [],
    })
    assert.equal(series.overlaySource.value, 'none')
    assert.deepEqual(series.bars.value.map((bar) => bar.time), [
      '2026-08-10T07:00:00Z',
    ])
  })

  it('drops old post-close bars when a reconnect snapshot changes day or contract', async () => {
    for (const replacement of [
      { tradingDay: '2026-08-11', contract: 'AG2601' },
      { tradingDay: '2026-08-10', contract: 'AG2605' },
    ]) {
      const sockets: FakeSocket[] = []
      const scheduled: Array<() => void> = []
      const series = useMarketSeries({
        fetchPage: async () => page([
          liveBar('2026-08-10T07:00:00Z', 100),
        ], { has_more_before: false, next_before: null }),
        fetchState: async () => state({
          phase: 'CLOSED',
          trading_day: '2026-08-10',
          live_eligible: false,
          live_available: false,
          live_contract: null,
          canonical_end: '2026-08-10T07:00:00Z',
          after_market: { last_successful_trading_day: null },
        }),
        createWebSocket: (url: string) => {
          const socket = new FakeSocket(url)
          sockets.push(socket)
          return socket
        },
        scheduleReconnect: (callback) => {
          scheduled.push(callback)
          return scheduled.length
        },
      })

      await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
      sockets[0].message({
        type: 'snapshot',
        source: 'post_close',
        trading_day: '2026-08-10',
        contract: 'AG2601',
        bars: [liveBar('2026-08-10T07:15:00Z', 101)],
      })
      sockets[0].disconnect()
      scheduled[0]()
      sockets[1].message({
        type: 'snapshot',
        source: 'post_close',
        trading_day: replacement.tradingDay,
        contract: replacement.contract,
        bars: [],
      })

      assert.equal(series.overlaySource.value, 'none')
      assert.deepEqual(series.bars.value.map((bar) => bar.time), [
        '2026-08-10T07:00:00Z',
      ])
      series.dispose()
    }
  })

  it('tracks an empty realtime snapshot identity before the first bar arrives', async () => {
    const sockets: FakeSocket[] = []
    const scheduled: Array<() => void> = []
    const series = useMarketSeries({
      fetchPage: async () => page([
        liveBar('2026-08-07T09:30:00Z', 100),
      ], { has_more_before: false, next_before: null }),
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
      scheduleReconnect: (callback) => {
        scheduled.push(callback)
        return scheduled.length
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({
      type: 'snapshot',
      source: 'realtime',
      trading_day: '2026-08-07',
      contract: 'AG2601',
      bars: [],
    })
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 101) })
    sockets[0].disconnect()
    scheduled[0]()
    sockets[1].message({
      type: 'snapshot',
      source: 'realtime',
      trading_day: '2026-08-08',
      contract: 'AG2605',
      bars: [],
    })

    assert.equal(series.overlaySource.value, 'none')
    assert.deepEqual(series.bars.value.map((bar) => bar.time), [
      '2026-08-07T09:30:00Z',
    ])
  })

  it('keeps the canonical page visible and retries the initial state request', async () => {
    let stateReads = 0
    let retry: (() => void) | undefined
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => {
        if (++stateReads === 1) throw new Error('state unavailable')
        return state({ canonical_end: '2026-08-07T09:30:00Z' })
      },
      scheduleReconnect: callback => { retry = callback; return 1 },
      createWebSocket: url => { const socket = new FakeSocket(url); sockets.push(socket); return socket },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    assert.equal(series.bars.value.length, 1)
    assert.equal(series.liveUnavailable.value, true)
    assert.ok(retry)
    retry()
    await new Promise<void>(resolve => setImmediate(resolve))
    const recovered = liveBar('2026-08-07T09:45:00Z', 101)
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [recovered, recovered] })
    assert.deepEqual(series.bars.value.map(({ time, open, high, low, close, volume }) =>
      [time, open, high, low, close, volume]), [
      ['2026-08-07T09:30:00Z', 99, 101, 98, 100, 10],
      ['2026-08-07T09:45:00Z', 100, 102, 99, 101, 10],
    ])
    assert.equal(series.liveUnavailable.value, false)
    series.dispose()
  })

  it('does not open a Live socket for continuous, non-rank1 contract, daily, or weekly history', async () => {
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }),
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'continuous', symbol: 'ag', frequency: '15m' })
    await series.replaceSeries({ seriesKind: 'contract', symbol: 'ag', contract: 'AG2509', frequency: '15m' })
    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '1d' })
    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '1w' })

    assert.equal(sockets.length, 0)
  })

  it('replaces a canonical advance and drops now-formal live bars without losing later live bars', async () => {
    let calls = 0
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => {
        calls += 1
        return calls === 1
          ? page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null })
          : page([
            liveBar('2026-08-07T09:30:00Z', 100),
            liveBar('2026-08-07T09:45:00Z', 101),
          ], { has_more_before: false, next_before: null })
      },
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [
      liveBar('2026-08-07T09:45:00Z', 150),
      liveBar('2026-08-07T10:00:00Z', 160),
    ] })
    sockets[0].message({ type: 'state', state: state({ canonical_end: '2026-08-07T09:45:00Z' }) })
    await Promise.resolve()

    assert.deepEqual(series.bars.value.map((bar) => [bar.time, bar.close]), [
      ['2026-08-07T09:30:00Z', 100],
      ['2026-08-07T09:45:00Z', 101],
      ['2026-08-07T10:00:00Z', 160],
    ])
  })

  it('refreshes the canonical edge before closing a socket on after-market CLOSED state', async () => {
    let calls = 0
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => {
        calls += 1
        return calls === 1
          ? page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null })
          : page([
            liveBar('2026-08-07T09:30:00Z', 100),
            liveBar('2026-08-07T09:45:00Z', 101),
          ], { has_more_before: false, next_before: null })
      },
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'state', state: state({
      phase: 'CLOSED',
      live_available: false,
      canonical_end: '2026-08-07T09:45:00Z',
    }) })
    await new Promise<void>((resolve) => setImmediate(resolve))

    assert.equal(sockets[0].closed, true)
    assert.equal(calls, 2)
    assert.deepEqual(series.bars.value.map((bar) => [bar.time, bar.close]), [
      ['2026-08-07T09:30:00Z', 100],
      ['2026-08-07T09:45:00Z', 101],
    ])
  })

  it('keeps the socket open until a CLOSED canonical refresh resolves', async () => {
    let calls = 0
    let resolveRefresh: ((value: MarketBarsPageResponse) => void) | undefined
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => {
        calls += 1
        if (calls === 1) {
          return page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null })
        }
        return new Promise<MarketBarsPageResponse>((resolve) => { resolveRefresh = resolve })
      },
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'state', state: state({
      phase: 'CLOSED',
      live_available: false,
      canonical_end: '2026-08-07T09:45:00Z',
    }) })

    assert.equal(sockets[0].closed, false)
    resolveRefresh?.(page([
      liveBar('2026-08-07T09:30:00Z', 100),
      liveBar('2026-08-07T09:45:00Z', 101),
    ], { has_more_before: false, next_before: null }))
    await new Promise<void>((resolve) => setImmediate(resolve))

    assert.equal(sockets[0].closed, true)
  })

  it('drops stale Live bars and handles a failed CLOSED canonical refresh', async () => {
    let calls = 0
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => {
        calls += 1
        if (calls === 1) {
          return page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null })
        }
        throw new Error('canonical refresh unavailable')
      },
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 150) })
    sockets[0].message({ type: 'state', state: state({
      phase: 'CLOSED',
      live_available: false,
      canonical_end: '2026-08-07T09:45:00Z',
    }) })
    await Promise.resolve()
    await Promise.resolve()

    assert.equal(sockets[0].closed, true)
    assert.equal(series.liveUnavailable.value, true)
    assert.deepEqual(series.bars.value.map((bar) => [bar.time, bar.close]), [
      ['2026-08-07T09:30:00Z', 100],
    ])
  })

  it('retains a post-close snapshot when the announced canonical refresh fails', async () => {
    let calls = 0
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => {
        calls += 1
        if (calls === 1) {
          return page([liveBar('2026-08-10T07:00:00Z', 100)], { has_more_before: false, next_before: null })
        }
        throw new Error('canonical refresh unavailable')
      },
      fetchState: async () => state({
        phase: 'CLOSED',
        trading_day: '2026-08-10',
        live_eligible: false,
        live_available: false,
        live_contract: null,
        canonical_end: '2026-08-10T07:00:00Z',
        after_market: { last_successful_trading_day: null },
      }),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({
      type: 'snapshot',
      source: 'post_close',
      trading_day: '2026-08-10',
      contract: 'AG2601',
      bars: [liveBar('2026-08-10T07:15:00Z', 101)],
    })
    sockets[0].message({ type: 'state', state: state({
      phase: 'CLOSED',
      trading_day: '2026-08-10',
      live_eligible: false,
      live_available: false,
      live_contract: null,
      canonical_end: '2026-08-10T07:15:00Z',
      after_market: { last_successful_trading_day: null },
    }) })
    await new Promise<void>((resolve) => setImmediate(resolve))

    assert.equal(series.overlaySource.value, 'post_close')
    assert.deepEqual(series.bars.value.map((bar) => [bar.time, bar.close]), [
      ['2026-08-10T07:00:00Z', 100],
      ['2026-08-10T07:15:00Z', 101],
    ])
  })

  it('drops stale Live bars when an advanced canonical refresh returns an empty page', async () => {
    let calls = 0
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: async () => {
        calls += 1
        return calls === 1
          ? page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null })
          : page([], { has_more_before: false, next_before: null })
      },
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'bar', bar: liveBar('2026-08-07T09:45:00Z', 150) })
    sockets[0].message({ type: 'state', state: state({
      phase: 'CLOSED',
      live_available: false,
      canonical_end: '2026-08-07T09:45:00Z',
    }) })
    await Promise.resolve()
    await Promise.resolve()

    assert.equal(sockets[0].closed, true)
    assert.equal(series.liveUnavailable.value, true)
    assert.deepEqual(series.bars.value.map((bar) => [bar.time, bar.close]), [
      ['2026-08-07T09:30:00Z', 100],
    ])
  })

  it('keeps the newest canonical edge when same-series refresh responses resolve out of order', async () => {
    let pageCalls = 0
    let resolveOlderRefresh: ((value: MarketBarsPageResponse) => void) | undefined
    let resolveNewerRefresh: ((value: MarketBarsPageResponse) => void) | undefined
    const sockets: FakeSocket[] = []
    const series = useMarketSeries({
      fetchPage: () => {
        pageCalls += 1
        if (pageCalls === 1) {
          return Promise.resolve(page([liveBar('2026-08-07T09:30:00Z', 100)], { has_more_before: false, next_before: null }))
        }
        if (pageCalls === 2) {
          return new Promise<MarketBarsPageResponse>((resolve) => { resolveOlderRefresh = resolve })
        }
        return new Promise<MarketBarsPageResponse>((resolve) => { resolveNewerRefresh = resolve })
      },
      fetchState: async () => state(),
      createWebSocket: (url: string) => {
        const socket = new FakeSocket(url)
        sockets.push(socket)
        return socket
      },
    })

    await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
    sockets[0].message({ type: 'snapshot', source: 'realtime', trading_day: '2026-08-07', contract: 'AG2601', bars: [
      liveBar('2026-08-07T09:45:00Z', 150),
      liveBar('2026-08-07T10:00:00Z', 160),
      liveBar('2026-08-07T10:15:00Z', 170),
    ] })
    sockets[0].message({ type: 'state', state: state({ canonical_end: '2026-08-07T09:45:00Z' }) })
    sockets[0].message({ type: 'state', state: state({ canonical_end: '2026-08-07T10:00:00Z' }) })

    resolveNewerRefresh?.(page([
      liveBar('2026-08-07T09:30:00Z', 100),
      liveBar('2026-08-07T09:45:00Z', 101),
      liveBar('2026-08-07T10:00:00Z', 102),
    ], { has_more_before: false, next_before: null }))
    await Promise.resolve()
    resolveOlderRefresh?.(page([
      liveBar('2026-08-07T09:30:00Z', 100),
      liveBar('2026-08-07T09:45:00Z', 101),
    ], { has_more_before: false, next_before: null }))
    await Promise.resolve()

    assert.deepEqual(series.bars.value.map((bar) => [bar.time, bar.close]), [
      ['2026-08-07T09:30:00Z', 100],
      ['2026-08-07T09:45:00Z', 101],
      ['2026-08-07T10:00:00Z', 102],
      ['2026-08-07T10:15:00Z', 170],
    ])
  })
})

describe('history pagination recovery', () => {
  it('preserves the cursor and loaded bars after failure and retries explicitly', async () => {
    let calls = 0
    const series = useMarketSeries({
      fetchPage: async () => {
        calls += 1
        if (calls === 1) return page([{ bar_end: '2026-08-07T07:00:00Z', close: 100 }], { has_more_before: true, next_before: '2026-08-07T07:00:00Z' })
        if (calls === 2) throw new Error('temporary')
        return page([{ bar_end: '2026-08-06T07:00:00Z', close: 99 }], { has_more_before: false, next_before: null })
      },
      fetchState: async () => { throw new Error('offline') },
    })
    await series.replaceSeries({ symbol: 'jm', seriesKind: 'continuous', frequency: '1d' })
    await assert.rejects(series.loadMoreBefore())
    assert.ok(series.historyError.value)
    assert.equal(series.bars.value.length, 1)
    assert.equal(series.hasMoreBefore.value, true)
    await series.loadMoreBefore()
    assert.equal(series.historyError.value, null)
    assert.equal(series.hasMoreBefore.value, false)
    assert.equal(series.bars.value.length, 2)
    series.dispose()
  })

  it('rejects a nonadvancing server cursor without corrupting loaded history', async () => {
    const series = useMarketSeries({
      fetchPage: async () => page([{ bar_end: '2026-08-07T07:00:00Z', close: 100 }], { has_more_before: true, next_before: '2026-08-07T07:00:00Z' }),
      fetchState: async () => { throw new Error('offline') },
    })
    await series.replaceSeries({ symbol: 'jm', seriesKind: 'continuous', frequency: '1d' })
    await assert.rejects(series.loadMoreBefore(), /CURSOR_NOT_ADVANCING/)
    assert.equal(series.bars.value.length, 1)
    assert.ok(series.historyError.value)
    series.dispose()
  })
})

describe('volume display page ownership',()=>{
 it('joins adjacent verified cursor pages but not an arbitrary same-contract page',()=>{
  const make=(days:string[])=>{
   const response=page(days.map(day=>({bar_end:`2026-08-${day}T07:00:00Z`,close:100})),{has_more_before:false,next_before:null})
   response.request.series_kind='actual_dominant'
   response.resolved_contract_segments=[{contract:'JM2701',start_trading_day:`2026-08-${days[0]}`,end_trading_day:`2026-08-${days.at(-1)}`}]
   return response
  }
  const current=mergeInitialPage(make(['12','13'])).bars,older=make(['10','11'])
  assert.notEqual(prependHistoricalPage(current,older).bars[0]!.calculationSegmentId,current[0]!.calculationSegmentId)
  older.request.before=current[0]!.time
  const joined=prependHistoricalPage(current,older).bars
  assert.equal(new Set(joined.map(bar=>bar.calculationSegmentId)).size,1)
  const rolled=make(['10','11']);rolled.request.before=current[0]!.time;rolled.resolved_contract_segments[0]!.contract='JM2609'
  assert.equal(new Set(prependHistoricalPage(current,rolled).bars.map(bar=>bar.calculationSegmentId)).size,2)
 })
})

it('ignores obsolete preview frames and retains completed bars from the prior trading day during a roll', async () => {
  const sockets: FakeSocket[] = []
  const currentDay = '2026-08-10'
  const series = useMarketSeries({
    fetchPage: async () => page([liveBar('2026-08-07T06:30:00Z', 99)], { has_more_before: false, next_before: null }),
    fetchState: async () => state({ trading_day: currentDay, live_contract: 'AG2605', canonical_end: '2026-08-07T06:30:00Z', status_stream: true }),
    createWebSocket: url => {
      const socket = new FakeSocket(url)
      sockets.push(socket)
      return socket
    },
  })
  await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '15m' })
  const socket = sockets[0]!
  const night = { ...liveBar('2026-08-07T13:15:00Z', 101), trading_day: currentDay }
  const next = { ...liveBar('2026-08-07T13:30:00Z', 102), trading_day: currentDay }
  const prior = liveBar('2026-08-07T07:00:00Z', 100)
  socket.message({ type: 'snapshot', source: 'realtime', trading_day: currentDay, contract: 'AG2605', bars: [night] })
  socket.message({ type: 'retained', trading_day: '2026-08-07', contract: 'AG2601', bars: [prior] })
  socket.message({ type: 'preview', quote: null, activity: {
    contract: 'AG2605', generation: 'candidate-1', observed_at: '2026-08-07T13:19:00Z',
    received_at: '2026-08-07T13:19:00Z', bar: next,
  } })
  assert.deepEqual(series.bars.value.map(bar => bar.close), [99, 100, 101])
  assert.equal(series.bars.value[1]?.physicalContract, 'AG2601')
  assert.deepEqual(series.bars.value.map(bar => bar.marketSource), ['canonical', 'retained', 'completed_live'])
  assert.equal(series.studyCompletedAvailable.value, true)
  socket.message({ type: 'bar', bar: next })
  assert.equal(series.bars.value.at(-1)?.close, 102)
  socket.message({ type: 'retained', trading_day: null, contract: null, bars: [] })
  assert.deepEqual(series.bars.value.map(bar => bar.close), [99, 101, 102])
  socket.message({ type: 'state', state: state({ trading_day: currentDay, live_contract: 'AG2701',
    canonical_end: '2026-08-07T06:30:00Z', status_stream: true }) })
  assert.equal(series.studyCompletedAvailable.value, false)
  assert.equal(series.bars.value.at(-1)?.physicalContract, 'AG2605')
  series.dispose()
})

it('coalesces a same-end daily archive revision and rereads loaded older pages over the status stream', async () => {
  const first = '2026-08-07T06:30:00Z', last = '2026-08-07T07:00:00Z'
  const requests: Array<string | undefined> = []
  const sockets: FakeSocket[] = []
  const start = state({ frequency: '1d', phase: 'CLOSED', live_eligible: false, live_available: false, live_contract: null,
    canonical_end: last, status_stream: true })
  let currentState: MarketReadState = start
  let revision = 0
  const series = useMarketSeries({
    fetchPage: async ({ before }) => {
      requests.push(before)
      return before ? page([liveBar(first, 99 + revision)], { has_more_before: false, next_before: null })
        : page([liveBar(last, 100 + revision)], { has_more_before: true, next_before: last })
    },
    fetchState: async () => currentState,
    createWebSocket: url => {
      const socket = new FakeSocket(url)
      sockets.push(socket)
      return socket
    },
  })
  await series.replaceSeries({ seriesKind: 'actual_dominant', symbol: 'ag', frequency: '1d' })
  await series.loadMoreBefore()
  assert.deepEqual(series.bars.value.map(bar => bar.close), [99, 100])

  revision = 10
  currentState = { ...start, canonical_revision: 'a'.repeat(64) }
  for (let n = 0; n < 3; n++) sockets[0].message({ type: 'state', state: currentState })
  await new Promise<void>(resolve => setImmediate(resolve))
  assert.deepEqual(series.bars.value.map(bar => bar.close), [109, 110])
  assert.deepEqual(requests, [undefined, last, undefined, last])
  assert.equal(series.hasMoreBefore.value, false)
  sockets[0].message({ type: 'state', state: currentState })
  await new Promise<void>(resolve => setImmediate(resolve))
  assert.equal(requests.length, 4)
  series.dispose()
})
