import assert from 'node:assert/strict'
import test from 'node:test'

import { nextTick, ref } from 'vue'

import type { MarketSeriesMutation } from '../src/composables/useMarketSeries.ts'
import { useNewowProduct } from '../src/composables/useNewowProduct.ts'

import type {
  BarData,
  DominantContractItem,
  MarketOverlaySource,
  MarketReadState,
  ProductResearchResponse,
} from '../src/types/market.ts'
import type { MarketDetailIdentity } from '../src/types/marketDetail.ts'

const jmIdentity: MarketDetailIdentity = {
  view: 'free', symbol: 'jm', seriesKind: 'actual_dominant', frequency: '15m',
}
const rbIdentity: MarketDetailIdentity = {
  view: 'free', symbol: 'rb', seriesKind: 'actual_dominant', frequency: '15m',
}
const cuIdentity: MarketDetailIdentity = {
  view: 'free', symbol: 'cu', seriesKind: 'actual_dominant', frequency: '15m',
}
const newowIdentity: MarketDetailIdentity = {
  view: 'newow', symbol: 'jm', strategy: 'trend', seriesKind: 'actual_dominant', frequency: '1d',
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((accept, decline) => {
    resolve = accept
    reject = decline
  })
  return { promise, resolve, reject }
}

function bar(symbol: string, close: number): BarData {
  return {
    time: '2026-09-03T02:45:00Z',
    trading_day: '2026-09-03',
    physicalContract: `${symbol.toUpperCase()}2601`,
    open: close - 1,
    high: close + 2,
    low: close - 2,
    close,
    volume: 100,
    turnover: 1_000,
    openInterest: 200,
  }
}

function dominant(symbol: string): DominantContractItem {
  return {
    product: symbol,
    product_name: symbol === 'jm' ? '焦煤' : '螺纹钢',
    sector: '黑色',
    exchange: symbol === 'jm' ? 'DCE' : 'SHFE',
    actual_contract: `${symbol.toUpperCase()}2601`,
    dominant_mapping_date: '2026-09-03',
  }
}

function research(symbol: string): ProductResearchResponse {
  return {
    symbol,
    product_name: symbol === 'jm' ? '焦煤' : '螺纹钢',
    sector: '黑色',
    exchange: symbol === 'jm' ? 'DCE' : 'SHFE',
    series_kind: 'actual_dominant',
    contract: null,
    as_of: '2026-09-03T02:45:00Z',
    current_dominant: `${symbol.toUpperCase()}2601`,
    dominant_mapping_date: '2026-09-03',
    daily_trend: 'neutral',
    weekly_trend: 'neutral',
    position20: null,
    distance_to_20d_high: null,
    distance_to_20d_low: null,
    volume_ratio20: null,
    oi_change_1d: null,
    turnover_change_5d: null,
    atr14_percentile252: null,
    recent_daily: [],
  }
}

function marketState(symbol: string): MarketReadState {
  return {
    symbol,
    series_kind: 'actual_dominant',
    frequency: '15m',
    operational: true,
    phase: 'CLOSED',
    trading_day: '2026-09-03',
    live_eligible: false,
    live_available: false,
    live_contract: null,
    canonical_end: '2026-09-03T02:45:00Z',
    after_market: {},
  }
}

function fakeSeries() {
  const bars = ref<BarData[]>([])
  const hasMoreBefore = ref(false)
  const canonicalCoverage = ref<{ start: string; end: string } | null>(null)
  const loadingInitial = ref(false)
  const loadingBefore = ref(false)
  const marketStateRef = ref<MarketReadState | null>(null)
  const liveUnavailable = ref(false)
  const overlaySource = ref<MarketOverlaySource>('none')
  const mutation = ref<MarketSeriesMutation>({ kind: 'replace' })
  let disposed = false
  let loadMoreCalls = 0
  let replaceCalls = 0
  let clearCalls = 0

  return {
    bars,
    hasMoreBefore,
    canonicalCoverage,
    loadingInitial,
    loadingBefore,
    marketState: marketStateRef,
    liveUnavailable,
    overlaySource,
    mutation,
    async replaceSeries(identity: MarketDetailIdentity) {
      replaceCalls += 1
      bars.value = [bar(identity.symbol, identity.symbol === 'jm' ? 100 : 200)]
      marketStateRef.value = marketState(identity.symbol)
      canonicalCoverage.value = { start: '2026-09-01T02:45:00Z', end: '2026-09-03T02:45:00Z' }
    },
    clearSeries() { clearCalls += 1; bars.value = [] },
    async loadMoreBefore() { loadMoreCalls += 1 },
    dispose() { disposed = true },
    get disposed() { return disposed },
    get loadMoreCalls() { return loadMoreCalls },
    get replaceCalls() { return replaceCalls },
    get clearCalls() { return clearCalls },
  }
}

function deferredSeries() {
  const series = fakeSeries()
  let generation = 0
  const requests: Array<{ identity: MarketDetailIdentity; gate: ReturnType<typeof deferred<void>>; generation: number }> = []
  series.replaceSeries = async (identity: MarketDetailIdentity) => {
    const request = { identity, gate: deferred<void>(), generation: ++generation }
    requests.push(request)
    series.bars.value = []
    series.marketState.value = null
    await request.gate.promise
    if (request.generation !== generation) return
    series.bars.value = [bar(identity.symbol, identity.symbol === 'jm' ? 100 : 200)]
    series.marketState.value = marketState(identity.symbol)
  }
  return { series, requests }
}

test('fixed Canonical recomputation clears the latest subscription and only requests directory metadata', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  let researchCalls = 0
  const controller = useMarketDetailController({ routeQuery: () => ({}), createSeries: () => series,
    fetchDirectory: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => { researchCalls++; return research('jm') } })
  await controller.switchIdentity(newowIdentity)
  await controller.switchIdentity({ ...newowIdentity, newowSource: 'canonical-recompute', newowTradingDay: '2026-11-06' })
  assert.equal(series.clearCalls, 1)
  assert.equal(series.replaceCalls, 1)
  assert.equal(researchCalls, 1)
  assert.equal(controller.state.value.header, null)
  await controller.switchIdentity(newowIdentity)
  assert.equal(series.replaceCalls, 2)
  controller.dispose()
})

test('research transport is cancelled on identity change and dispose', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const signals: AbortSignal[] = []
  const controller = useMarketDetailController({ routeQuery: () => ({}), createSeries: fakeSeries,
    fetchDirectory: async () => ({ items: [dominant('jm'), dominant('rb')] }),
    fetchResearch: (_params, signal) => {
      signals.push(signal!)
      return new Promise((_resolve, reject) => signal?.addEventListener('abort', () => reject(Error('aborted')), { once: true }))
    } })
  const first = controller.switchIdentity(jmIdentity)
  const second = controller.switchIdentity(rbIdentity)
  assert.equal(signals[0].aborted, true)
  controller.dispose()
  assert.equal(signals[1].aborted, true)
  await Promise.all([first, second])
})

test('keeps the quote header and cached metadata while switching Newow strategies', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  let metadataCalls = 0
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'newow', strategy: 'trend', series_kind: 'actual_dominant', frequency: '1d' }),
    createSeries: () => series,
    fetchDominants: async () => { metadataCalls += 1; return { items: [dominant('jm')] } },
    fetchResearch: async () => research('jm'),
  })
  const trend = { ...newowIdentity }
  const oscillation = { ...newowIdentity, strategy: 'oscillation' as const }

  await controller.switchIdentity(trend)
  const retainedHeader = controller.state.value.header
  assert.ok(retainedHeader)
  const switching = controller.switchIdentity(oscillation)

  assert.equal(controller.state.value.header, retainedHeader)
  assert.equal(controller.state.value.loading, false)
  await switching
  assert.equal(metadataCalls, 1)
  assert.equal(series.clearCalls, 0)
  assert.equal(controller.state.value.identity?.strategy, 'oscillation')
})

test('reuses one generic source when only the analysis view changes', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })
  await controller.switchIdentity(jmIdentity)
  const retainedHeader = controller.state.value.header
  await controller.switchIdentity({ ...jmIdentity, view: 'htdy' })

  assert.equal(series.replaceCalls, 1)
  assert.equal(controller.state.value.header?.close, retainedHeader?.close)
  assert.equal(controller.state.value.identity?.view, 'htdy')
})

test('pending prices are shared across same-axis strategy and analysis view switches', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const { series, requests } = deferredSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({}), createSeries: () => series,
    fetchDirectory: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })
  const first = controller.switchIdentity(newowIdentity)
  const second = controller.switchIdentity({ ...newowIdentity, strategy: 'oscillation' })
  const third = controller.switchIdentity({ ...newowIdentity, view: 'free', strategy: undefined })
  assert.equal(requests.length, 1, 'pending shared prices must not be aborted and downloaded again')
  requests[0]!.gate.resolve()
  await Promise.all([first, second, third])
  assert.equal(controller.state.value.identity?.view, 'free')
  assert.equal(controller.state.value.header?.close, 100)
  assert.equal(controller.state.value.generation, 3)
  controller.dispose()
})

test('pending A -> B -> A prices reload the interrupted axis and reject late old writers', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const { series, requests } = deferredSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({}), createSeries: () => series,
    fetchDirectory: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })
  const first = controller.switchIdentity(newowIdentity)
  const second = controller.switchIdentity({ ...newowIdentity, frequency: '60m' })
  const third = controller.switchIdentity({ ...newowIdentity, strategy: 'oscillation' })
  assert.deepEqual(requests.map(request => request.identity.frequency), ['1d', '60m', '1d'])
  requests[2]!.gate.resolve()
  await third
  const header = controller.state.value.header
  requests[0]!.gate.resolve()
  requests[1]!.gate.resolve()
  await Promise.all([first, second])
  assert.equal(controller.state.value.identity?.frequency, '1d')
  assert.equal(controller.state.value.identity?.strategy, 'oscillation')
  assert.equal(controller.state.value.header, header)
  controller.dispose()
})

test('an incompatible product identity clears the old header immediately', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const pendingMetadata = deferred<{ items: DominantContractItem[] }>()
  let calls = 0
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => fakeSeries(),
    fetchDominants: async () => {
      calls += 1
      return calls === 1 ? { items: [dominant('jm'), dominant('rb')] } : pendingMetadata.promise
    },
    fetchResearch: async ({ symbol }) => research(symbol),
  })
  await controller.switchIdentity(jmIdentity)
  const switching = controller.switchIdentity(rbIdentity)

  assert.equal(controller.state.value.header, null)
  assert.equal(controller.state.value.loading, true)
  pendingMetadata.resolve({ items: [dominant('jm'), dominant('rb')] })
  await switching
})

test('late A and B responses cannot overwrite the active C identity', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const jmResearch = deferred<ProductResearchResponse>()
  const rbResearch = deferred<ProductResearchResponse>()
  const cuResearch = deferred<ProductResearchResponse>()
  const series = fakeSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm'), dominant('rb'), dominant('cu')] }),
    fetchResearch: ({ symbol }) => symbol === 'jm' ? jmResearch.promise : symbol === 'rb' ? rbResearch.promise : cuResearch.promise,
  })

  const first = controller.switchIdentity(jmIdentity)
  const second = controller.switchIdentity(rbIdentity)
  const third = controller.switchIdentity(cuIdentity)
  cuResearch.resolve(research('cu'))
  await third

  assert.equal(controller.state.value.identity?.symbol, 'cu')
  assert.equal(controller.state.value.header?.symbol, 'cu')
  assert.equal(controller.state.value.header?.close, 200)
  assert.equal(controller.state.value.loading, false)

  rbResearch.resolve(research('rb'))
  jmResearch.resolve(research('jm'))
  await Promise.all([first, second])
  assert.equal(controller.state.value.identity?.symbol, 'cu')
  assert.equal(controller.state.value.header?.symbol, 'cu')
  assert.equal(controller.state.value.header?.close, 200)
})

test('returning to the last completed identity invalidates an intervening series request', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const { series, requests } = deferredSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm'), dominant('rb')] }),
    fetchResearch: async ({ symbol }) => research(symbol),
  })

  const first = controller.switchIdentity(jmIdentity)
  requests[0]!.gate.resolve()
  await first
  const second = controller.switchIdentity(rbIdentity)
  const third = controller.switchIdentity(jmIdentity)

  assert.deepEqual(requests.map(request => request.identity.symbol), ['jm', 'rb', 'jm'])
  requests[2]!.gate.resolve()
  await third
  requests[1]!.gate.resolve()
  await second

  assert.equal(controller.state.value.identity?.symbol, 'jm')
  assert.equal(controller.state.value.header?.symbol, 'jm')
  assert.equal(controller.state.value.header?.close, 100)
  assert.equal(series.bars.value[0]?.physicalContract, 'JM2601')
})

test('keeps route state explicit and delegates pagination and disposal to useMarketSeries seam', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })

  assert.equal(controller.state.value.route.kind, 'valid')
  assert.equal(controller.research.value, null)
  await controller.switchIdentity(jmIdentity)
  assert.equal(controller.state.value.generation, 1)
  assert.equal(controller.state.value.header?.productName, '焦煤')
  assert.deepEqual(controller.bars.value, series.bars.value)
  assert.equal(controller.research.value?.symbol, 'jm')
  assert.equal(controller.researchError.value, false)
  assert.equal(controller.research.value?.symbol, 'jm')
  assert.equal(controller.researchError.value, false)

  await controller.loadMoreBefore()
  assert.equal(series.loadMoreCalls, 1)
  controller.dispose()
  assert.equal(series.disposed, true)
})

test('keeps sourced market facts readable when optional research is unavailable', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => { throw new Error('private endpoint detail') },
  })

  await controller.switchIdentity(jmIdentity)
  assert.equal(controller.state.value.identity?.symbol, 'jm')
  assert.equal(controller.state.value.header?.symbol, 'jm')
  assert.equal(controller.state.value.header?.close, 100)
  assert.equal(controller.state.value.loading, false)
  assert.equal(controller.state.value.error, null)
  assert.equal(controller.research.value, null)
  assert.equal(controller.researchError.value, true)
})

test('refreshes the header from live series mutations for the active identity', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })

  await controller.switchIdentity(jmIdentity)
  const liveBar = { ...bar('jm', 108), time: '2026-09-03T03:00:00Z' }
  series.bars.value = [bar('jm', 100), liveBar]
  series.marketState.value = { ...marketState('jm'), phase: 'TRADING', live_available: true }
  series.overlaySource.value = 'realtime'
  series.mutation.value = { kind: 'live', bars: [liveBar] }
  await nextTick()

  assert.equal(controller.state.value.header?.close, 108)
  assert.equal(controller.state.value.header?.change, 8)
  assert.equal(controller.state.value.header?.phase, 'TRADING')
  assert.equal(controller.state.value.header?.displaySource, '实时观察')
})

test('fails closed when product metadata is unavailable', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => { throw new Error('metadata offline') },
    fetchResearch: async () => research('jm'),
  })

  await controller.switchIdentity(jmIdentity)
  assert.equal(controller.state.value.header, null)
  assert.deepEqual(controller.bars.value, [])
  assert.equal(controller.state.value.loading, false)
  assert.equal(controller.state.value.error, '品种元数据不可用')
})

test('fails closed when metadata does not contain the requested symbol', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('rb')] }),
    fetchResearch: async () => research('jm'),
  })

  await controller.switchIdentity(jmIdentity)
  assert.equal(controller.state.value.header, null)
  assert.equal(controller.state.value.error, '品种元数据不可用')
})

test('pagination failure preserves the successful identity snapshot', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  series.loadMoreBefore = async () => { throw new Error('older page unavailable') }
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })

  await controller.switchIdentity(jmIdentity)
  const header = controller.state.value.header
  await assert.rejects(controller.loadMoreBefore(), /older page unavailable/)
  assert.equal(controller.state.value.header, header)
  assert.equal(controller.state.value.error, null)
})

test('reports only an active generation market-series failure', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  series.replaceSeries = async () => { throw new Error('page unavailable') }
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'free', series_kind: 'actual_dominant', frequency: '15m' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })

  await controller.switchIdentity(jmIdentity)
  assert.equal(controller.state.value.identity?.symbol, 'jm')
  assert.equal(controller.state.value.header, null)
  assert.equal(controller.state.value.loading, false)
  assert.equal(controller.state.value.error, '详情行情加载失败')
  assert.deepEqual(controller.productCatalog.value, [{ product: 'jm', product_name: '焦煤', exchange: 'DCE', sector: '黑色' }])
})

test('Newow chart starts while generic series is still pending', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const generic = deferred<void>()
  const series = fakeSeries()
  let genericRequests = 0
  series.replaceSeries = async () => {
    genericRequests += 1
    await generic.promise
  }
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'newow', strategy: 'trend', series_kind: 'actual_dominant', frequency: '1d' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })
  let chartRequests = 0
  const product = useNewowProduct({
    identity: ref<MarketDetailIdentity | null>(newowIdentity),
    now: () => new Date('2026-09-03T07:00:00Z'),
    fetchSection: async () => {
      chartRequests += 1
      return new Promise(() => {})
    },
  })

  const switched = controller.switchIdentity(newowIdentity)
  await Promise.resolve()
  await nextTick()

  assert.equal(chartRequests, 1)
  assert.equal(genericRequests, 1, 'Newow shares the page-owned price source')
  generic.resolve()
  await switched
  assert.equal(controller.state.value.loading, false)
  assert.equal(controller.state.value.header?.productName, '焦煤')
  assert.deepEqual(controller.productCatalog.value, [{ product: 'jm', product_name: '焦煤', exchange: 'DCE', sector: '黑色' }])
  product.dispose()
  controller.dispose()
})

test('Free daily reports a Canonical chart read failure', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  let genericRequests = 0
  series.replaceSeries = async () => { genericRequests += 1; throw new Error('strict daily series unavailable') }
  const identity: MarketDetailIdentity = {
    view: 'free', symbol: 'rs', seriesKind: 'actual_dominant', frequency: '1d',
  }
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'rs', view: 'free', series_kind: 'actual_dominant', frequency: '1d' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('rs')] }),
    fetchResearch: async () => { throw new Error('strict daily research is not a Free D1 chart dependency') },
  })

  await controller.switchIdentity(identity)

  assert.equal(genericRequests, 1)
  assert.equal(controller.state.value.error, '详情行情加载失败')
  assert.equal(controller.state.value.loading, false)
  assert.equal(controller.state.value.header, null)
  assert.deepEqual(controller.bars.value, [])
  controller.dispose()
})

test('generic series failure does not suppress an otherwise valid Newow workspace', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  let genericRequests = 0
  series.replaceSeries = async () => {
    genericRequests += 1
    throw new Error('generic series unavailable')
  }
  const controller = useMarketDetailController({
    routeQuery: () => ({ symbol: 'jm', view: 'newow', strategy: 'trend', series_kind: 'actual_dominant', frequency: '1d' }),
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })

  await controller.switchIdentity(newowIdentity)

  assert.equal(genericRequests, 1, 'Newow shares the page-owned price source')
  assert.equal(controller.state.value.error, null)
  assert.equal(controller.state.value.header?.productName, '焦煤')
  controller.dispose()
})

test('retrying an empty successful response reads the same chart identity again', async () => {
  const { useMarketDetailController } = await import('../src/composables/useMarketDetailController.ts')
  const series = fakeSeries()
  const replace = series.replaceSeries
  let requests = 0
  series.replaceSeries = async identity => {
    if (++requests > 1) await replace(identity)
  }
  const controller = useMarketDetailController({
    createSeries: () => series,
    fetchDominants: async () => ({ items: [dominant('jm')] }),
    fetchResearch: async () => research('jm'),
  })
  await controller.switchIdentity(jmIdentity)
  assert.equal(controller.bars.value.length, 0)
  await controller.switchIdentity(jmIdentity, true)
  assert.equal(requests, 2)
  assert.equal(controller.bars.value[0]?.physicalContract, 'JM2601')
  controller.dispose()
})
