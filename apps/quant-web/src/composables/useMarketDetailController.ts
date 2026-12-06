import { computed, readonly, ref, watch, type Ref } from 'vue'

import {
  useMarketSeries,
  type MarketSeriesIdentity,
  type MarketSeriesMutation,
} from './useMarketSeries.ts'
import type {
  BarData,
  MarketProductDirectoryResponse,
  MarketProductDirectoryItem,
  MarketOverlaySource,
  MarketReadState,
  MarketStudyActivity,
  MarketTickQuote,
  ProductResearchResponse,
} from '../types/market.ts'
import type {
  MarketDetailHeaderModel,
  MarketDetailIdentity,
  MarketDetailRouteResult,
} from '../types/marketDetail.ts'
import { parseMarketDetailRoute } from '../utils/marketDetailRoute.ts'
import { buildMarketDetailHeaderModel } from '../utils/marketDetailViewModel.ts'

export interface MarketDetailControllerState {
  route: MarketDetailRouteResult
  identity: MarketDetailIdentity | null
  generation: number
  header: MarketDetailHeaderModel | null
  loading: boolean
  error: string | null
}

interface MarketDetailSeriesController {
  bars: Ref<BarData[]>
  cachedPriceBars?: Readonly<Ref<BarData[]>>
  activeBar?: Readonly<Ref<BarData | null>>
  studyActivity?: Readonly<Ref<MarketStudyActivity | null>>
  studyCompletedAvailable?: Readonly<Ref<boolean>>
  studyRevisionPending?: Readonly<Ref<boolean>>
  studyRevision?: Readonly<Ref<string | null>>
  quote?: Readonly<Ref<MarketTickQuote | null>>
  loadingBefore?: Ref<boolean>
  historyError?: Ref<string | null>
  hasMoreBefore: Ref<boolean>
  canonicalCoverage: Ref<{ start: string; end: string } | null>
  marketState: Ref<MarketReadState | null>
  liveUnavailable: Ref<boolean>
  overlaySource: Ref<MarketOverlaySource>
  mutation: Ref<MarketSeriesMutation>
  replaceSeries(identity: MarketSeriesIdentity, snapshot?: { before: string }): Promise<void>
  clearSeries(): void
  loadMoreBefore(): Promise<void>
  dispose(): void
}

export interface MarketDetailControllerDependencies {
  routeQuery?: () => Record<string, unknown>
  createSeries?: () => MarketDetailSeriesController
  fetchDirectory?: () => Promise<MarketProductDirectoryResponse>
  /** Test compatibility; responses are projected to static fields only. */
  fetchDominants?: () => Promise<MarketProductDirectoryResponse>
  fetchResearch?: (params: {
    symbol: string
    seriesKind: MarketDetailIdentity['seriesKind']
    contract?: string
  }, signal?: AbortSignal) => Promise<ProductResearchResponse>
}

function browserRouteQuery(): Record<string, string> {
  if (typeof window === 'undefined') return {}
  return Object.fromEntries(new URLSearchParams(window.location.search))
}

async function defaultFetchDirectory(): Promise<MarketProductDirectoryResponse> {
  const { loadMarketProductDirectory } = await import('../api/marketProductDirectoryCache.ts')
  return loadMarketProductDirectory()
}

async function defaultFetchResearch(params: {
  symbol: string
  seriesKind: MarketDetailIdentity['seriesKind']
  contract?: string
}, signal?: AbortSignal): Promise<ProductResearchResponse> {
  const { getProductResearch } = await import('../api/market.ts')
  return getProductResearch(params, signal)
}

export function useMarketDetailController(
  dependencies: MarketDetailControllerDependencies = {},
): {
  state: Readonly<Ref<MarketDetailControllerState>>
  productCatalog: Readonly<Ref<readonly MarketProductDirectoryItem[]>>
  canonicalCoverage: Readonly<Ref<{ readonly start: string; readonly end: string } | null>>
  bars: Readonly<Ref<BarData[]>>
  cachedPriceBars: Readonly<Ref<BarData[]>>
  activeBar: Readonly<Ref<BarData | null>>
  studyActivity: Readonly<Ref<MarketStudyActivity | null>>
  studyCompletedAvailable: Readonly<Ref<boolean>>
  studyRevisionPending: Readonly<Ref<boolean>>
  studyRevision: Readonly<Ref<string | null>>
  quote: Readonly<Ref<MarketTickQuote | null>>
  mutation: Readonly<Ref<MarketSeriesMutation>>
  loadingBefore: Readonly<Ref<boolean>>
  historyError: Readonly<Ref<string | null>>
  hasMoreBefore: Readonly<Ref<boolean>>
  research: Ref<ProductResearchResponse | null>
  researchError: Readonly<Ref<boolean>>
  switchIdentity(identity: MarketDetailIdentity, reload?: boolean): Promise<void>
  loadMoreBefore(): Promise<void>
  dispose(): void
} {
  const createSeries = dependencies.createSeries ?? (() => useMarketSeries({ cachePricePreview: true }))
  const series = createSeries()
  const fetchDirectory = dependencies.fetchDirectory ?? dependencies.fetchDominants ?? defaultFetchDirectory
  const fetchResearch = dependencies.fetchResearch ?? defaultFetchResearch
  const route = parseMarketDetailRoute((dependencies.routeQuery ?? browserRouteQuery)())
  const state = ref<MarketDetailControllerState>({
    route,
    identity: null,
    generation: 0,
    header: null,
    loading: false,
    error: null,
  })
  const productCatalog = ref<MarketProductDirectoryItem[]>([])
  let currentDirectory: MarketProductDirectoryResponse = { items: [] }
  let directoryRequest: Promise<MarketProductDirectoryResponse> | null = null
  let activeSeriesKey: string | null = null
  let pendingSeries: { key: string; promise: Promise<{ ok: boolean }> } | null = null
  let activeResearchKey: string | null = null
  const currentResearch = ref<ProductResearchResponse | null>(null)
  const researchError = ref(false)
  let headerGeneration = 0
  let disposed = false
  let researchController = new AbortController()
  const publicBars = computed(() => series.bars.value)
  const publicMutation = computed(() => series.mutation.value)

  function physicalFocus(identity: MarketDetailIdentity) {
    return identity.view === 'free' && identity.seriesKind === 'contract' ? identity.focusBarEnd : undefined
  }

  function seriesKey(identity: MarketDetailIdentity): string {
    return [identity.symbol, identity.seriesKind, identity.contract ?? '', identity.frequency, physicalFocus(identity)].join(':')
  }

  function researchKey(identity: MarketDetailIdentity): string {
    return [identity.symbol, identity.seriesKind, identity.contract ?? ''].join(':')
  }

  function canKeepHeader(previous: MarketDetailIdentity | null, next: MarketDetailIdentity): boolean {
    if (!previous || !state.value.header || seriesKey(previous) !== seriesKey(next)) return false
    return true
  }

  async function loadDirectory(): Promise<MarketProductDirectoryResponse> {
    if (currentDirectory.items.length > 0) return currentDirectory
    if (!directoryRequest) {
      directoryRequest = fetchDirectory().then((value) => {
        currentDirectory = { items: value.items.map(({ product, product_name, exchange, sector }) => ({ product, product_name, exchange, sector })) }
        productCatalog.value = currentDirectory.items
        return currentDirectory
      }).finally(() => { directoryRequest = null })
    }
    return directoryRequest
  }

  function rebuildHeader(identity: MarketDetailIdentity): void {
    state.value.header = buildMarketDetailHeaderModel({
      identity,
      dominant: null,
      product: currentDirectory.items.find((item) => item.product.toLowerCase() === identity.symbol.toLowerCase()) ?? null,
      bars: series.bars.value,
      research: currentResearch.value,
      marketState: series.marketState.value,
      overlaySource: series.overlaySource.value,
      canonicalCoverage: series.canonicalCoverage.value,
      hasMoreBefore: series.hasMoreBefore.value,
      stale: series.liveUnavailable.value,
    })
  }

  const stopSeriesWatch = watch(
    [
      series.mutation,
      series.marketState,
      series.liveUnavailable,
      series.overlaySource,
      series.canonicalCoverage,
      series.hasMoreBefore,
    ],
    () => {
      const identity = state.value.identity
      if (disposed || !identity || headerGeneration !== state.value.generation || !state.value.header) return
      rebuildHeader(identity)
    },
  )

  async function switchIdentity(identity: MarketDetailIdentity, reload = false): Promise<void> {
    researchController.abort(); researchController = new AbortController()
    const researchSignal = researchController.signal
    const generation = state.value.generation + 1
    const previousIdentity = state.value.identity
    const retainedHeader = canKeepHeader(previousIdentity, identity) ? state.value.header : null
    const nextSeriesKey = seriesKey(identity)
    const reuseSeries = !reload && activeSeriesKey === nextSeriesKey
    const nextResearchKey = researchKey(identity)
    const reuseResearch = activeResearchKey === nextResearchKey && currentResearch.value !== null
    state.value = {
      route: { kind: 'valid', identity },
      identity,
      generation,
      header: retainedHeader,
      loading: retainedHeader === null,
      error: null,
    }
    headerGeneration = retainedHeader ? generation : 0
    if (!reuseResearch) {
      currentResearch.value = null
      activeResearchKey = null
      researchError.value = false
    }
    const metadataRequest = loadDirectory().then(
      (value) => ({ ok: true as const, value }),
      () => ({ ok: false as const }),
    )
    if (identity.view === 'newow' && identity.newowSource === 'canonical-recompute') {
      // The pinned Canonical chart owns its bar window. Drop previous live subscriptions and pending chart reads.
      headerGeneration = 0
      activeSeriesKey = null
      pendingSeries = null
      activeResearchKey = null
      currentResearch.value = null
      state.value.header = null
      series.clearSeries()
      const metadata = await metadataRequest
      if (disposed || state.value.generation !== generation) return
      state.value.loading = false
      if (!metadata.ok) state.value.error = '品种元数据不可用'
      return
    }
    // replaceSeries invalidates its previous generation synchronously. Revoke
    // the completed-key cache at the same boundary so A -> B(pending) -> A
    // cannot mistake B's cleared/in-flight source for the completed A source.
    let seriesRequest: Promise<{ ok: boolean }>
    if (reuseSeries) seriesRequest = Promise.resolve({ ok: true })
    else if (pendingSeries?.key === nextSeriesKey) seriesRequest = pendingSeries.promise
    else {
      activeSeriesKey = null
      const focus = physicalFocus(identity)
      const snapshot = focus ? { before: new Date(Date.parse(focus) + 1).toISOString() } : undefined
      seriesRequest = series.replaceSeries(identity, snapshot).then(
        () => ({ ok: true }),
        () => ({ ok: false }),
      )
      // Only the currently owned request may be shared. Changing axis replaces
      // this slot, so returning A -> B -> A never revives the interrupted A.
      pendingSeries = { key: nextSeriesKey, promise: seriesRequest }
    }
    const researchRequest = !reuseResearch
      ? fetchResearch({
          symbol: identity.symbol,
          seriesKind: identity.seriesKind,
          contract: identity.seriesKind === 'contract' ? identity.contract : undefined,
        }, researchSignal).catch(() => null)
      : Promise.resolve(reuseResearch ? currentResearch.value : null)
    try {
      const [metadata, seriesResult] = await Promise.all([
        metadataRequest,
        seriesRequest,
      ])
      if (disposed || state.value.generation !== generation) return
      if (pendingSeries?.promise === seriesRequest) pendingSeries = null
      const hasCurrentProduct = metadata.ok && metadata.value.items.some(
        (item) => item.product.toLowerCase() === identity.symbol.toLowerCase(),
      )
      if (!metadata.ok || !hasCurrentProduct) {
        series.clearSeries()
        activeSeriesKey = null
        state.value.header = null
        state.value.loading = false
        state.value.error = '品种元数据不可用'
        return
      }
      if (!seriesResult.ok && identity.view !== 'newow') {
        activeSeriesKey = null
        state.value.header = null
        state.value.loading = false
        state.value.error = '详情行情加载失败'
        return
      }
      if (!seriesResult.ok) series.clearSeries()
      activeSeriesKey = seriesResult.ok ? nextSeriesKey : null
      headerGeneration = generation
      rebuildHeader(identity)
      state.value.loading = false
      const research = await researchRequest
      if (disposed || state.value.generation !== generation) return
      currentResearch.value = research
      researchError.value = research === null
      activeResearchKey = research === null ? null : nextResearchKey
      rebuildHeader(identity)
    } catch {
      if (disposed || state.value.generation !== generation) return
      state.value.header = null
      state.value.loading = false
      state.value.error = '详情行情加载失败'
    }
  }

  async function loadMoreBefore(): Promise<void> {
    const generation = state.value.generation
    const identity = state.value.identity
    if (!identity || disposed) return
    await series.loadMoreBefore()
    if (disposed || state.value.generation !== generation) return
    rebuildHeader(identity)
  }

  function dispose(): void {
    if (disposed) return
    disposed = true
    pendingSeries = null
    researchController.abort()
    state.value.generation += 1
    stopSeriesWatch()
    series.dispose()
  }

  return {
    state: readonly(state),
    productCatalog: readonly(productCatalog),
    bars: publicBars,
    cachedPriceBars: series.cachedPriceBars ?? ref([]),
    activeBar: series.activeBar ?? ref(null),
    studyActivity: series.studyActivity ?? ref(null),
    studyCompletedAvailable: series.studyCompletedAvailable ?? ref(false),
    studyRevisionPending: series.studyRevisionPending ?? ref(false),
    studyRevision: series.studyRevision ?? ref(null),
    quote: series.quote ?? ref(null),
    canonicalCoverage: readonly(series.canonicalCoverage),
    mutation: publicMutation,
    loadingBefore: readonly(series.loadingBefore ?? ref(false)),
    historyError: readonly(series.historyError ?? ref(null)),
    hasMoreBefore: readonly(series.hasMoreBefore),
    research: currentResearch,
    researchError: readonly(researchError),
    switchIdentity,
    loadMoreBefore,
    dispose,
  }
}
