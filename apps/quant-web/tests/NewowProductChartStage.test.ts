import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import test from 'node:test'

import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import { createRenderer, defineComponent, h, nextTick, ref } from 'vue'

import {
  NEWOW_PRODUCT_CHART_ADAPTER_KEY,
  type NewowProductChartAdapter,
} from '../src/components/market/detail/newow/newowProductChartPrimitives.ts'
import type { NewowProductSectionResponse } from '../src/types/newowProduct.ts'

const componentUrl = new URL('../src/components/market/detail/newow/NewowProductChartStage.vue', import.meta.url)
const workspaceUrl = new URL('../src/components/market/detail/newow/NewowProductWorkspace.vue', import.meta.url)
const sourceRoot = fileURLToPath(new URL('../src/', import.meta.url))

test('empty main chart legend follows the selected strategy instead of defaulting to main rise', async () => {
  const Stage = await loadComponent()
  const expected = { trend: '趋势带', oscillation: '震荡区间', main_rise: '主升浪' } as const
  for (const [strategy, label] of Object.entries(expected)) {
    const fakeChart = {
      addSeries: () => ({ setData() {} }), removeSeries() {},
      timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null, scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
      subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
    }
    const app = createRenderer(nodeOperations()).createApp(defineComponent({
      setup: () => () => h(Stage, { response: null, strategy, selectedSignalId: null }),
    }))
    app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
    const root = element('root')
    app.mount(root); await nextTick()
    const legend = findNode(root, (node) => node.props.class === 'newow-product-chart-stage__main-legend')
    assert.equal(textContent(legend!), `${label}ⓘ`)
    app.unmount()
  }
})

test('chart settings use one trigger and preserve the host tools', async () => {
  const Stage = await loadComponent()
  const root = element('root')
  const fakeChart = {
    addSeries: () => ({ setData() {} }), removeSeries() {},
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null, scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({
    setup: () => () => h(Stage, { response:null, strategy:'trend', selectedSignalId:null }, {
      'main-controls': () => h('button', { 'data-testid':'host-control' }, '宿主操作'),
    }),
  }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  app.mount(root); await nextTick()
  const trigger = () => findNode(root, node => node.type === 'button' && textContent(node) === '图表设置')!
  assert.equal(trigger().props['aria-expanded'], false)
  ;(trigger().props.onClick as () => void)(); await nextTick()
  assert.equal(trigger().props['aria-expanded'], true)
  assert.ok(findCheckbox(root, '纯净模式'))
  assert.ok(findCheckbox(root, '唐奇安通道'))
  const tools = findNode(root,n=>n.type==='details'&&n.props.class==='newow-product-chart-stage__tools')!
  assert.ok(tools)
  assert.equal(Boolean(tools.props.open),false,'tools are initially folded')
  assert.ok(findNode(tools,n=>n.props['data-testid']==='host-control'))
  app.unmount()
})

test('trend A/B boundaries render as lightweight one-pixel lines above the columns', async () => {
  const Stage = await loadComponent()
  const response = chartResponse()
  response.meta.identity.strategy = 'trend'
  response.meta.identity.profile_id = 'newow_product_trend_60m_v1'
  response.meta.identity.formula_versions = ['newow_escape_d123_page_v2', 'newow_trend_band_page_v3', 'newow_trend_marker_initial_clear_v2']
  response.value!.frames[0]!.main_state = 'HOLD'
  response.value!.frames[0]!.main_values = { a: '99', b: '101' }
  response.value!.actions = []
  response.value!.hints = []
  const lineOptions: Array<Record<string, unknown>> = []
  const fakeChart = {
    addSeries(definition: { type: string }, options: Record<string, unknown>) {
      if (definition.type === 'Candlestick' || definition.type === 'Line' && options.lineVisible !== false) {
        assert.deepEqual(options.priceFormat, { type: 'price', precision: 2, minMove: 0.01 })
      }
      if (definition.type === 'Line' && options.lineVisible !== false) lineOptions.push(options)
      return { setData() {}, attachPrimitive() {}, detachPrimitive() {}, createPriceLine() {} }
    },
    removeSeries() {},
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null, scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response, strategy: 'trend', selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  app.mount(element('root')); await nextTick()

  assert.deepEqual(lineOptions.map(options => options.lineWidth), [1, 1])
  assert.deepEqual(lineOptions.map(options => options.lineStyle), [2, 2])
  app.unmount()
})

test('keeps action labels passive and preserves an established viewport and focus when earlier data arrives', async () => {
  const Stage = await loadComponent()
  let range = { from: 0, to: 1 }
  let rangeListener: ((value: typeof range) => void) | undefined
  let clickListener: ((value: { hoveredInfo: { objectKind: string; objectId: string } }) => void) | undefined
  let loads = 0
  const selected: string[] = []
  const focused: string[] = []
  const scale = {
    fitContent() {},
    setVisibleLogicalRange(value: typeof range) { range = value },
    getVisibleLogicalRange: () => range,
    scrollToRealTime() {},
    subscribeVisibleLogicalRangeChange(callback: typeof rangeListener) { rangeListener = callback },
    unsubscribeVisibleLogicalRangeChange() { rangeListener = undefined },
  }
  const fakeChart = {
    addSeries: () => ({ setData() {} }), removeSeries() {}, timeScale: () => scale,
    subscribeClick(callback: typeof clickListener) { clickListener = callback },
    unsubscribeClick() { clickListener = undefined }, resize() {}, remove() {},
  }
  const response = ref(chartResponse())
  const selectedSignalId = ref<string | null>('build-stable')
  const focusRequestId = ref(0)
  const stage = ref<{ revealSignal: (id: string) => boolean } | null>(null)
  const Host = defineComponent({ setup: () => () => h(Stage, {
    ref: stage, response: response.value, strategy: response.value.meta.identity.strategy,
    selectedSignalId: selectedSignalId.value, focusRequestId: focusRequestId.value,
    hasMoreBefore: true, loading: false,
    onLoadEarlier: () => { loads += 1 },
    'onSelect-signal': (id: string) => selected.push(id),
    'onFocus-resolved': (id: string) => focused.push(id),
  }) })
  const renderer = createRenderer(nodeOperations())
  const app = renderer.createApp(Host)
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  const root = element('root')

  app.mount(root)
  await nextTick()
  await nextTick()
  assert.equal(stage.value!.revealSignal('build-stable'), true)
  assert.deepEqual(focused, ['build-stable'])

  focusRequestId.value = 1
  await nextTick()
  assert.deepEqual(focused, ['build-stable', 'build-stable'], 'a new explicit locate request must re-center and acknowledge the same signal')

  range = { from: 20, to: 21 }
  rangeListener!(range)
  range = { from: -1, to: 1 }
  rangeListener!(range)
  assert.equal(loads, 1)

  assert.equal(clickListener, undefined, 'native chart clicks do not register an interaction handler')
  assert.deepEqual(selected, [], 'clicking a native marker must not open signal details')


  range = { from: 0.25, to: 1.25 }
  rangeListener!(range)
  response.value = prependBar(response.value)
  await nextTick()
  assert.deepEqual(range, { from: 1.25, to: 2.25 }, 'prepended data must preserve the physical viewport')
  assert.deepEqual(focused, ['build-stable', 'build-stable'], 'later data must not reset an acknowledged locate request')

  const chartRoot = findNode(root, (node) => node.props['data-testid'] === 'newow-product-chart-stage')!
  assert.equal(chartRoot.props['data-strategy'], 'oscillation')
  assert.equal(chartRoot.props['data-frequency'], '60m')
  assert.equal(chartRoot.props['data-selected-signal-id'], 'build-stable')
  app.unmount()
  assert.equal(rangeListener, undefined)
  assert.equal(clickListener, undefined)
})

test('dense same-Bar hints stay queryable by exact ID without adding native markers or anchor series', async () => {
  const Stage = await loadComponent()
  const source = readFileSync(componentUrl, 'utf8')
  assert.doesNotMatch(source, /defineModel|strategy-options|frequency-options|select-symbol/)
  const markerSets: Array<Array<{ id: string; text: string }>> = []
  const seriesData: unknown[][] = []
  const fakeChart = {
    addSeries: () => ({ setData(value: unknown[]) { seriesData.push(value) } }), removeSeries() {},
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null, scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const response = chartResponse()
  const value = response.value!
  value.hints = Array.from({ length: 24 }, (_, index) => ({ ...value.hints[0]!, hint_id: `hint-${index}`, sequence: index + 2 }))
  value.frames[0]!.hint_ids = value.hints.map(hint => hint.hint_id)
  value.actions[0]!.sequence = 1
  value.actions.unshift({ ...value.actions[0]!, signal_id: 'clear-stable', kind: 'CLEAR', sequence: 0 })
  value.frames[0]!.action_ids.unshift('clear-stable')
  const selected: string[] = []
  const Host = defineComponent({ setup: () => () => h(Stage, {
    response,
    strategy: response.meta.identity.strategy,
    selectedSignalId: null,
    'onSelect-hint': (id: string) => selected.push(id),
  }) })
  const app = createRenderer(nodeOperations()).createApp(Host)
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart, markerSets))
  const root = element('root')
  app.mount(root)
  await nextTick()

  assert.deepEqual(markerSets.flatMap((items) => items.map((marker) => marker.id)), ['clear-stable', 'build-stable'])
  assert.equal(seriesData.some((items) => items.some((item) => (
    typeof item === 'object' && item !== null && 'value' in item && item.value === 88
  ))), false, 'hidden Hint anchors must not affect the native price scale')
  for (const hint of value.hints) {
    const button = findNode(root, (node) => node.props['data-hint-id'] === hint.hint_id)
    assert.ok(button, `complete Hint entry remains available: ${hint.hint_id}`)
    assert.equal(button.props['data-hint-tone'], 'entry')
    ;(button.props.onClick as () => void)()
  }
  assert.deepEqual(selected, value.hints.map(hint => hint.hint_id), 'same-kind same-Bar entries retain distinct selection IDs')
  assert.doesNotMatch(source, /<ul[\s\S]*来源/)
  app.unmount()
})

test('process labels and cycle counts follow candles and revoke on switches or empty snapshots', async () => {
  const Stage = await loadComponent()
  const response = ref<NewowProductSectionResponse<'chart'> | null>(chartResponse())
  response.value!.meta.identity.strategy = 'main_rise'
  response.value!.value!.hints[0]!.kind = 'MAGIC11:4低'
  response.value!.value!.frames[0]!.main_values = { ma35: '100', ma45: '99', magic11_count: '1' }
  const switching = ref(false)
  let x = 210
  const scale = {
    width: () => 500, timeToCoordinate: () => x, fitContent() {}, setVisibleLogicalRange() {},
    getVisibleLogicalRange: () => null, scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {},
  }
  const fakeChart = {
    addSeries: () => ({ setData() {}, createPriceLine() {}, attachPrimitive() {}, detachPrimitive() {}, priceToCoordinate: (price: number) => price * 2 }),
    removeSeries() {}, panes: () => [400, 100, 100].map(height => ({ getHeight: () => height, setStretchFactor() {} })),
    timeScale: () => scale, subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response: response.value, strategy: 'main_rise', selectedSignalId: null, strategySwitching: switching.value,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  const root = element('root'); app.mount(root); await nextTick(); await nextTick()
  const hint = () => findNode(root, node => node.props['data-process-hint-id'] === 'hint-stable')
  assert.ok(hint()); assert.equal(textContent(hint()!), '4低')
  assert.equal((hint()!.props.style as any).left, '210px')
  assert.equal(hint()!.props['data-anchor-price'], '88')
  assert.ok(findNode(root, node => node.props['data-cycle-count-bar'] != null))
  const toggle = findCheckbox(root, '过程提示 / 小心标记')
  assert.ok(toggle)
  ;(toggle.props.onChange as () => void)(); await nextTick(); await nextTick()
  assert.equal(hint(), undefined)
  ;(toggle.props.onChange as () => void)(); await nextTick(); await nextTick()
  assert.ok(hint())
  switching.value = true; await nextTick(); await nextTick(); assert.equal(hint(), undefined)
  switching.value = false; await nextTick(); await nextTick(); assert.ok(hint())
  x = -5
  const plot = findNode(root, node => typeof node.props.onPointermove === 'function')!
  ;(plot.props.onPointermove as () => void)(); await nextTick(); await nextTick(); assert.equal(hint(), undefined)
  response.value = null; await nextTick(); await nextTick()
  assert.equal(findNode(root, node => node.props['data-cycle-count-bar'] != null), undefined)
  app.unmount()
})

test('connects action labels to the exact server reference price coordinate', async () => {
  const Stage = await loadComponent()
  const response = chartResponse()
  const fakeChart = {
    addSeries: () => ({
      setData() {}, createPriceLine() {}, attachPrimitive() {}, detachPrimitive() {},
      priceToCoordinate: (price: number) => price * 2,
    }),
    removeSeries() {}, panes: () => [{ getHeight: () => 400, setStretchFactor() {} }, { getHeight: () => 100, setStretchFactor() {} }, { getHeight: () => 100, setStretchFactor() {} }],
    timeScale: () => ({
      width: () => 500, timeToCoordinate: () => 210,
      fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null,
      scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {},
    }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response, strategy: response.meta.identity.strategy, selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  const root = element('root')
  app.mount(root); await nextTick(); await nextTick()

  const label = findNode(root, node => node.props['data-action-id'] === 'build-stable')
  assert.ok(label)
  assert.equal(label.type, 'div')
  assert.equal(label.props.onClick, undefined)
  assert.equal(label.props.tabindex, undefined)
  assert.equal(label.props['data-reference-price'], '90')
  assert.equal(label.props['data-anchor-y'], 180)
  assert.match(textContent(label), /建仓.*建仓价:90/)
  const line = findNode(root, node => node.type === 'polyline')
  assert.match(String(line?.props.points), /^210,180 /)
  app.unmount()
})

test('reprojects server-price action labels while the user changes the price scale', async () => {
  const Stage = await loadComponent()
  const response = chartResponse()
  let coordinateFactor = 2
  const fakeChart = {
    addSeries: () => ({
      setData() {}, createPriceLine() {}, attachPrimitive() {}, detachPrimitive() {},
      priceToCoordinate: (price: number) => price * coordinateFactor,
    }),
    removeSeries() {}, panes: () => [{ getHeight: () => 400, setStretchFactor() {} }, { getHeight: () => 100, setStretchFactor() {} }, { getHeight: () => 100, setStretchFactor() {} }],
    timeScale: () => ({
      width: () => 500, timeToCoordinate: () => 210,
      fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null,
      scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {},
    }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response, strategy: response.meta.identity.strategy, selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  const root = element('root')
  app.mount(root); await nextTick(); await nextTick()

  assert.equal(findNode(root, node => node.props['data-action-id'] === 'build-stable')?.props['data-anchor-y'], 180)
  coordinateFactor = 3
  const chartSurface = findNode(root, node => node.props.class === 'newow-product-chart-stage__chart')
  assert.equal(typeof chartSurface?.props.onPointermove, 'function')
  ;(chartSurface!.props.onPointermove as () => void)()
  await new Promise<void>((resolve) => queueMicrotask(resolve))
  await nextTick()
  assert.equal(findNode(root, node => node.props['data-action-id'] === 'build-stable')?.props['data-anchor-y'], 270)
  app.unmount()
})

test('same identity resets a retained viewport when a loading transition returns a different time axis', async () => {
  const Stage = await loadComponent()
  let range = { from: 12, to: 42 }
  const ranges: Array<typeof range> = []
  const response = ref<MutableChartResponse | null>(strategyResponse('trend'))
  const fakeChart = {
    addSeries: () => ({ setData() {}, createPriceLine() {} }), removeSeries() {},
    timeScale: () => ({
      fitContent() {},
      setVisibleLogicalRange(value: typeof range) { range = value; ranges.push(value) },
      getVisibleLogicalRange: () => range,
      scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {},
    }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response: response.value, strategy: 'trend', selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  app.mount(element('root')); await nextTick()
  range = { from: 12, to: 42 }

  response.value = null; await nextTick()
  const incompatible = strategyResponse('trend')
  incompatible.value!.bars[0]!.bar_end = '2026-08-16T07:00:00Z'
  incompatible.value!.frames[0]!.bar_end = '2026-08-16T07:00:00Z'
  response.value = incompatible; await nextTick()

  assert.notDeepEqual(range, { from: 12, to: 42 })
  assert.equal(ranges.length >= 2, true)
  app.unmount()
})

test('same product and frequency strategy switches keep viewport while replacing mutually exclusive overlays', async () => {
  const Stage = await loadComponent()
  let range = { from: 12, to: 42 }
  const ranges: Array<typeof range> = []
  const bandCalls: unknown[][] = []
  const channelCalls: unknown[][] = []
  const candleCalls: unknown[][] = []
  const { NewowProductBandPrimitive } = await import('../src/components/market/detail/newow/newowProductBandPrimitive.ts')
  const { NewowTrendChannelPrimitive } = await import('../src/components/market/detail/newow/newowTrendChannelPrimitive.ts')
  const originalBand = NewowProductBandPrimitive.prototype.setData
  const originalChannel = NewowTrendChannelPrimitive.prototype.setData
  NewowProductBandPrimitive.prototype.setData = function (items) { bandCalls.push([...items]); return originalBand.call(this, items) }
  NewowTrendChannelPrimitive.prototype.setData = function (items) { channelCalls.push([...items]); return originalChannel.call(this, items) }
  try {
    const response = ref<MutableChartResponse | null>(strategyResponse('trend'))
    const strategy = ref<'trend' | 'oscillation' | 'main_rise'>('trend')
    const switching = ref(false)
    const fakeChart = {
      addSeries: (definition: { type: string }) => ({ setData(items: unknown[]) { if (definition.type === 'Candlestick') candleCalls.push([...items]) }, createPriceLine() {} }), removeSeries() {},
      timeScale: () => ({
        fitContent() {},
        setVisibleLogicalRange(value: typeof range) { range = value; ranges.push(value) },
        getVisibleLogicalRange: () => range,
        scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {},
      }),
      subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
    }
    const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
      response: response.value, strategy: strategy.value, strategySwitching: switching.value, selectedSignalId: null,
    }) }))
    app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
    app.mount(element('root')); await nextTick()
    range = { from: 12, to: 42 }

    const acceptedCandles = candleCalls.at(-1)
    switching.value = true; response.value = null; strategy.value = 'oscillation'; await nextTick()
    assert.deepEqual(candleCalls.at(-1), acceptedCandles, 'strategy loading preserves market candles while revoking strategy overlays')
    assert.deepEqual(bandCalls.at(-1), [])
    assert.deepEqual(channelCalls.at(-1), [])
    switching.value = false; response.value = strategyResponse('oscillation'); await nextTick()
    assert.deepEqual(range, { from: 12, to: 42 })
    assert.deepEqual(bandCalls.at(-1), [])
    assert.equal(channelCalls.at(-1)?.length, 1)

    strategy.value = 'main_rise'; response.value = strategyResponse('main_rise'); await nextTick()
    assert.deepEqual(range, { from: 12, to: 42 })
    assert.equal(bandCalls.at(-1)?.length, 1)
    assert.deepEqual(channelCalls.at(-1), [])

    switching.value = true; response.value = null; await nextTick()
    switching.value = false; await nextTick()
    assert.deepEqual(candleCalls.at(-1), [], 'failed strategy transition revokes retained price display')
    response.value = strategyResponse('main_rise'); await nextTick()

    const incompatible = strategyResponse('trend')
    incompatible.value!.bars[0]!.bar_end = '2026-08-15T06:00:00Z'
    incompatible.value!.frames[0]!.bar_end = '2026-08-15T06:00:00Z'
    strategy.value = 'trend'; response.value = incompatible; await nextTick()
    assert.notDeepEqual(range, { from: 12, to: 42 })
    assert.equal(ranges.length >= 4, true)
    app.unmount()
  } finally {
    NewowProductBandPrimitive.prototype.setData = originalBand
    NewowTrendChannelPrimitive.prototype.setData = originalChannel
  }
})

test('creates main-pane volume plus auxiliary pane with zero/color and releases resources', async () => {
  const Stage = await loadComponent()
  const records: Array<{ definition: { type: string }; options: Record<string, unknown>; pane: number; data: Array<{ value: number; color: string }> }> = []
  let removed = false
  let disconnected = false
  const resizeCalls: unknown[][] = []
  const panes = [pane(), pane(), pane()]
  let paneCount = 1
  const fakeChart = {
    addPane: () => panes[paneCount++], panes: () => panes.slice(0, paneCount),
    addSeries(definition: { type: string }, options: Record<string, unknown>, index = 0) {
      paneCount = Math.max(paneCount, index + 1)
      const record = { definition, options, pane: index, data: [] as Array<{ value: number; color: string }> }; records.push(record)
      return { setData(data: typeof record.data) { record.data = data }, attachPrimitive() {}, detachPrimitive() {}, createPriceLine() {} }
    }, removeSeries() {},
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null, scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize(...args: unknown[]) { resizeCalls.push(args) }, remove() { removed = true },
  }
  const response = chartResponse()
  response.value!.bars[0]!.volume = 0
  response.value!.bars.push({ ...bar('2026-08-15T08:00:00Z', '2026-08-15'), close: '99', volume: 9 })
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response,
    strategy: response.meta.identity.strategy,
    selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, { ...adapter(fakeChart), createResizeObserver: () => ({ observe() {}, disconnect() { disconnected = true } }) })
  app.mount(element('root')); await nextTick()
  assert.equal(paneCount, 2)
  const volume = records.find(record => record.pane === 0 && record.options.priceScaleId === 'volume')!
  assert.equal(volume.data[0]!.value, 0)
  assert.equal(volume.data[0]!.color, 'rgba(255,59,48,0.6)')
  assert.deepEqual(volume.data.map(point => [point.value, point.color]), [[0, 'rgba(255,59,48,0.6)'], [9, 'rgba(52,199,89,0.6)']])
  assert.equal(records.filter(record => record.pane === 1).length > 0, true, 'keep empty auxiliary pane without manufacturing an indicator zero')
  assert.equal(resizeCalls.at(-1)?.[2], true, 'pane labels require completed native layout before reading pane heights')
  app.unmount()
  assert.equal(removed, true); assert.equal(disconnected, true)
})

test('channel primitive replaces strategy-owned data on snapshot pagination and clears invalidated snapshots', async () => {
  const { NewowTrendChannelPrimitive } = await import('../src/components/market/detail/newow/newowTrendChannelPrimitive.ts')
  const calls: unknown[][] = []
  const original = NewowTrendChannelPrimitive.prototype.setData
  NewowTrendChannelPrimitive.prototype.setData = function (points) {
    calls.push([...points])
    return original.call(this, points)
  }
  try {
    const Stage = await loadComponent()
    const response = ref<MutableChartResponse | null>(chartResponse())
    response.value!.meta.identity.strategy = 'trend'
    response.value!.meta.identity.profile_id = 'newow_product_trend_60m_v1'
    response.value!.meta.identity.formula_versions = ['newow_escape_d123_page_v2', 'newow_trend_band_page_v3', 'newow_trend_marker_initial_clear_v2']
    response.value!.value!.frames[0]!.main_values = { a: '99', b: '101' }
    response.value!.value!.trend_channel = channelFor(response.value!.value!.bars, 110, 90)
    const attached: string[] = []
    const fakeChart = {
      addSeries() {
        return {
          setData() {}, createPriceLine() {},
          attachPrimitive(value: object) { attached.push(value.constructor.name) },
          detachPrimitive() {},
        }
      }, removeSeries() {},
      timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null, scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
      subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
    }
    const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
      response: response.value,
      strategy: response.value?.meta.identity.strategy ?? 'trend',
      selectedSignalId: null,
    }) }))
    app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
    app.mount(element('root')); await nextTick()
    assert.equal(attached.includes('NewowTrendChannelPrimitive'), true)
    assert.equal(calls.at(-1)?.length, 1)

    response.value = JSON.parse(JSON.stringify(response.value))
    response.value!.meta.snapshot_token = 'snapshot-b'
    response.value!.value!.page_identity = 'c'.repeat(64)
    response.value!.value!.trend_channel = channelFor(response.value!.value!.bars, 120, 80)
    await nextTick()
    assert.deepEqual(calls.at(-1), [{ time: 1786777200, upper: 120, lower: 80 }])

    response.value = prependBar(response.value!)
    response.value!.value!.trend_channel = channelFor(response.value!.value!.bars, 121, 79)
    await nextTick()
    assert.equal(calls.at(-1)?.length, 2, 'pagination replaces the primitive with the merged aligned page')

    response.value = chartResponse()
    await nextTick()
    assert.deepEqual(calls.at(-1), [{ time: 1786777200, upper: 110, lower: 90 }], 'strategy switch replaces trend facts with oscillation facts')
    response.value = null
    await nextTick()
    assert.deepEqual(calls.at(-1), [], 'snapshot invalidation clears trend points')
    app.unmount()
  } finally {
    NewowTrendChannelPrimitive.prototype.setData = original
  }
})

test('signed MACD bars share the selected auxiliary pane and switch/invalidated snapshots remove every old series', async () => {
  const Stage = await loadComponent()
  const records: Array<{ definition: { type: string }; pane: number; data: Array<{ value?: number; color?: string; time: unknown }>; removed: boolean }> = []
  const chart = ref<NewowProductSectionResponse<'chart'> | null>(prependBar(chartResponse()))
  const times = chart.value!.value!.bars.map(bar => bar.bar_end)
  const points = times.map((bar_end, index) => ({ bar_end, value: index === 0 ? -2 : 3, ready: true, valid: true, reason: null }))
  const valid = { section: 'auxiliary', meta: chart.value!.meta, status: ready(), value: { component: 'macd', segments: [{ segment_id: 'segment-1', physical_contract: 'JM2601', bar_ends: times, status: ready(), data: { dif: points, dea: points, histogram: points } }] } }
  const auxiliary = ref<typeof valid | null>(valid)
  const lifecycle = ref<'ready' | 'loading' | 'input_conflict'>('ready')
  const switching = ref(false)
  const fakeChart = {
    addSeries(definition: { type: string }, _options: unknown, pane = 0) {
      const record = { definition, pane, data: [] as Array<{ value?: number; color?: string; time: unknown }>, removed: false }; records.push(record)
      return { record, setData(data: typeof record.data) { record.data = data } }
    }, removeSeries(series: { record: typeof records[number] }) { series.record.removed = true },
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null, scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response: chart.value,
    strategy: chart.value?.meta.identity.strategy ?? 'oscillation',
    strategySwitching: switching.value,
    auxiliaryResponse: auxiliary.value,
    auxiliaryLifecycle: lifecycle.value,
    selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  const root = element('root')
  app.mount(root); await nextTick()
  const histogram = records.find(record => record.pane === 1 && record.definition.type === 'Histogram')!
  assert.deepEqual(histogram.data.map(point => [point.value, point.color]), [[-2, '#80DCA1'], [3, '#FF8383']])
  const candleTimes = records.find(record => record.definition.type === 'Candlestick')!.data.map(point => point.time)
  assert.deepEqual(histogram.data.map(point => point.time), candleTimes)
  const pure = findCheckbox(root, '纯净模式')!
  const activeAuxiliary = () => records.filter(record => record.pane > 0 && !record.removed)
  const setPure = pure.props.onChange as () => void
  setPure(); await nextTick()
  assert.deepEqual(activeAuxiliary(), [])
  ;(findCheckbox(root, '纯净模式')!.props.onChange as () => void)(); await nextTick()
  assert.equal(activeAuxiliary().filter(record => record.pane === 1).length, 4)
  assert.equal(activeAuxiliary().filter(record => record.pane > 1).length, 0)
  const wrongOwner = { ...valid.value.segments[0]!, segment_id: 'different-calculation-segment' }
  auxiliary.value = { ...valid, value: { ...valid.value, segments: [wrongOwner] } }
  await nextTick()
  const stage = findNode(root, node => node.props['data-testid'] === 'newow-product-chart-stage')!
  assert.equal(stage.props['data-auxiliary-state'], 'error')
  assert.equal(stage.props['data-auxiliary-component'], '')
  assert.equal(activeAuxiliary().length, 1, 'only the auxiliary anchor remains')

  auxiliary.value = valid; await nextTick()
  assert.equal(activeAuxiliary().length, 4)
  switching.value = true; lifecycle.value = 'loading'; auxiliary.value = null; await nextTick()
  assert.equal(activeAuxiliary().length, 4, 'loading retains the last accepted value')
  lifecycle.value = 'input_conflict'; await nextTick()
  assert.equal(activeAuxiliary().length, 1, 'confirmed conflict clears the previously accepted value')
  switching.value = false; lifecycle.value = 'ready'; auxiliary.value = valid; await nextTick()
  assert.equal(activeAuxiliary().length, 4)

  auxiliary.value = { ...valid, meta: { ...valid.meta, snapshot_token: 'invalidated' } }
  await nextTick()
  assert.equal(records.filter(record => record.pane === 1 && record.data.some(point => point.value !== undefined) && !record.removed).length, 0)
  chart.value = null; await nextTick()
  assert.equal(records.filter(record => !record.removed && record.data.length > 0).length, 0, 'price, volume and auxiliary clear together')
  app.unmount()
})

test('zhaoyao mirror uses one dedicated primitive and retries paint on a new equal response', async (t) => {
  const Stage = await loadComponent()
  const attached: object[] = []
  const records: Array<{ pane: number; data: Array<{ value?: number }> }> = []
  const chart = prependBar(chartResponse())
  const times = chart.value!.bars.map(item => item.bar_end)
  const auxiliary = ref({ section: 'auxiliary', meta: chart.meta, status: ready(), value: {
    component: 'zhaoyao_mirror', formula_version: 'newow_zhaoyao_mirror_repainting_page_v1',
    segments: [{ segment_id: 'segment-1', physical_contract: 'JM2601', bar_ends: times, status: ready(), data: {
      entry: [1, 2], wash: [2, 1], distribution: [3, 1], markup: [4, 2], exit: [5, 0], inducement: [6, 1], peaks: [9, 9], caution: [0, 50],
      repainting: true, formal_signal_eligible: false, formula_version: 'newow_zhaoyao_mirror_repainting_page_v1',
    } }],
  } } as NewowProductSectionResponse<'auxiliary'>)
  const stage = ref<{ inspectLayers: () => ReadonlyArray<{ indicatorId: string; status: string }> } | null>(null)
  const fakeChart = {
    addSeries(_definition: unknown, _options: unknown, pane = 0) {
      const record = { pane, data: [] as Array<{ value?: number }> }; records.push(record)
      return {
        setData(data: typeof record.data) { record.data = data },
        attachPrimitive(value: object) { attached.push(value) },
        detachPrimitive(value: object) { attached.splice(attached.indexOf(value), 1) },
        createPriceLine() {},
      }
    }, removeSeries() {},
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null, scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    ref: stage, response: chart,
    strategy: chart.meta.identity.strategy,
    auxiliaryResponse: auxiliary.value,
    auxiliaryLifecycle: 'ready',
    selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  app.mount(element('root')); await nextTick()
  const mirror = attached.find(value => value.constructor.name === 'NewowZhaoyaoMirrorPrimitive') as { paneViews(): unknown[] }
  assert.ok(mirror)
  assert.equal(records.filter(record => record.pane === 1 && record.data.some(point => point.value !== undefined)).length, 0)
  const { NewowZhaoyaoMirrorPrimitive } = await import('../src/components/market/detail/newow/newowZhaoyaoMirrorPrimitive.ts')
  const failure = t.mock.method(NewowZhaoyaoMirrorPrimitive.prototype, 'paneViews', () => { throw new Error('fixture later view error') })
  assert.deepEqual(mirror.paneViews(), [])
  await Promise.resolve()
  assert.equal(attached.includes(mirror), false)
  const diagnostic = () => stage.value!.inspectLayers().find(layer => layer.indicatorId === 'newow.zhaoyao_mirror')
  assert.equal(diagnostic()?.status, 'renderer_failure')
  failure.mock.restore()
  auxiliary.value = { ...auxiliary.value }; await nextTick(); await nextTick()
  assert.equal(diagnostic()?.status, 'ready')
  assert.equal(attached.some(value => value.constructor.name === 'NewowZhaoyaoMirrorPrimitive' && value !== mirror), true)
  app.unmount()
})

test('same chart instance restores identity-specific layers and viewport across dual A -> loading -> B -> A', async () => {
  const Stage = await loadComponent()
  let range: { from: number; to: number } | null = { from: 0, to: 1 }
  const response = ref<MutableChartResponse | null>(strategyResponse('trend'))
  const partner = ref<MutableChartResponse | null>(strategyResponse('oscillation'))
  const fakeChart = { addSeries: () => ({ setData(data: unknown[]) { if (data.length === 0) range = null } }), removeSeries() {},
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange(value: typeof range) { range = value }, getVisibleLogicalRange: () => range,
      scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response: response.value, strategy: response.value?.meta.identity.strategy ?? 'trend', comparisonResponse: partner.value, selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  const root = element('root'); app.mount(root); await nextTick()
  const actions = () => findCheckbox(root, '建仓 / 清仓')!
  range = { from: 10, to: 20 }
  ;(actions().props.onChange as () => void)(); await nextTick()
  assert.equal(actions().props.checked, false)
  response.value = null; partner.value = null; await nextTick(); await nextTick()
  response.value = strategyResponse('oscillation'); await nextTick(); await nextTick()
  range = { from: 30, to: 40 }
  response.value = strategyResponse('trend'); await nextTick(); await nextTick()
  assert.deepEqual(range, { from: 10, to: 20 })
  assert.equal(actions().props.checked, false)
  ;(actions().props.onChange as () => void)(); await nextTick()
  assert.equal(actions().props.checked, true, 'restored hidden layers remain recoverable through the folded tools')
  app.unmount()
})

test('action diagnostics follow the rendered strategy and clear old provenance during a switch', async () => {
  const Stage = await loadComponent()
  const response = ref<MutableChartResponse | null>(chartResponse())
  const switching = ref(false)
  const stage = ref<{ inspectLayers: () => ReadonlyArray<{
    indicatorId: string; status: string; sourceIdentity: string | null; dataCutoff: string | null; formulaVersion: string | null
  }> } | null>(null)
  let failMarkers = false
  let detached = 0
  const fakeChart = {
    addSeries: () => ({ setData() {} }), removeSeries() {}, resize() {}, remove() {},
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null,
      subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    ref: stage, response: response.value, strategy: 'oscillation', loading: response.value === null,
    strategySwitching: switching.value,
    selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, {
    ...adapter(fakeChart),
    createSeriesMarkers: () => ({
      setMarkers() { if (failMarkers) throw new Error('native marker rejected') },
      detach() { detached++ },
    }) as never,
  })
  const root = element('root')
  app.mount(root); await nextTick()

  const actions = () => stage.value!.inspectLayers().find(layer => layer.indicatorId === 'newow_actions')!
  assert.equal(actions().status, 'ready')
  assert.equal(actions().sourceIdentity, response.value!.meta.input_content_sha256)
  assert.equal(actions().dataCutoff, response.value!.value!.bars[0]!.bar_end)
  assert.equal(actions().formulaVersion, response.value!.meta.identity.formula_versions.join(' / '))
  failMarkers = true
  response.value = { ...response.value! }; await nextTick()
  assert.equal(actions().status, 'renderer_failure')
  assert.equal(actions().sourceIdentity, null)
  assert.equal(detached, 1)
  failMarkers = false
  response.value = { ...response.value! }; await nextTick()
  assert.equal(actions().status, 'ready')

  const toggle = findCheckbox(root, '建仓 / 清仓')!
  ;(toggle.props.onChange as () => void)(); await nextTick()
  assert.equal(actions().status, 'hidden')
  ;(toggle.props.onChange as () => void)(); await nextTick()
  switching.value = true; await nextTick()
  assert.equal(actions().status, 'loading')
  assert.equal(actions().sourceIdentity, null)
  assert.equal(actions().formulaVersion, null)
  assert.equal(actions().dataCutoff, null)
  response.value = null; switching.value = false; await nextTick()
  assert.equal(actions().status, 'loading')
  app.unmount()
})

test('main layers report actual cutoffs and revoke stale pattern, prices and strategy identities', async () => {
  const Stage = await loadComponent()
  const { buildNewowProductChartModel } = await import('../src/components/market/detail/newow/newowProductChartPrimitives.ts')
  const response = ref(strategyResponse('trend'))
  response.value.meta.identity.frequency = '1d'
  response.value.meta.data_revision_identity = 'revision-trend'
  response.value.value!.trend_channel = channelFor(response.value.value!.bars, 110, 90)
  const strategy = ref<'trend' | 'main_rise'>('trend')
  const switching = ref(false)
  const bars = buildNewowProductChartModel(response.value).bars
  const selection = ref({
    key: 'fixture-pattern', windowKey: 'fixture-window', ownerKey: 'fixture-owner', bars,
    pattern: { type: 'flat-base', score: 80, params: { startIdx: 0, endIdx: 0, upperPrice: 110, lowerPrice: 90 } },
  })
  const stage = ref<{ inspectLayers: () => ReadonlyArray<{
    indicatorId: string; renderer: string; status: string; sourceIdentity: string | null
    dataCutoff: string | null; formulaVersion: string | null; lastError: string | null
  }> } | null>(null)
  const prices = new Set<unknown>()
  const fakeChart = {
    addSeries: () => ({
      setData() {},
      createPriceLine(input: { title: string }) {
        const line = { ...input, applyOptions() {} }
        prices.add(line)
        return line
      },
      removePriceLine(input: unknown) { prices.delete(input) },
    }),
    removeSeries() {}, resize() {}, remove() {},
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null,
      subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
  }
  const targetSource = {
    sourceIdentity: 'target-input', formulaVersion: 'target-formula', frequency: '1d', dataCutoff: bars[0]!.barEnd,
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    ref: stage, response: response.value, strategy: strategy.value, strategySwitching: switching.value,
    patternSelection: selection.value, patternWindowKey: 'fixture-window',
    targetPrice: strategy.value === 'trend' ? '120' : null, targetPriceSource: targetSource, selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  app.mount(element('root')); await nextTick()
  const layers = (indicator: string) => stage.value!.inspectLayers().filter(layer => layer.indicatorId === indicator)
  const band = () => layers('newow_trend').find(layer => layer.renderer === 'primitive' && layer.status === 'ready')
  assert.equal(band()?.dataCutoff, bars[0]!.barEnd)
  assert.equal(band()?.sourceIdentity, 'revision-trend')
  assert.deepEqual(layers('newow_trend').filter(layer => layer.renderer === 'line').map(layer => layer.status), ['ready', 'ready'])
  assert.equal(layers('newow_pattern')[0]!.status, 'ready')
  assert.equal(layers('newow_pattern')[0]!.formulaVersion, 'newow_public_patterns_v3379_v1')
  const target = layers('newow_price_reference').find(layer => layer.status === 'ready')
  assert.equal(target?.sourceIdentity, 'target-input')
  assert.equal(target?.formulaVersion, 'target-formula')
  assert.equal(target?.dataCutoff, bars[0]!.barEnd)

  const channel = response.value.value!.trend_channel!.points[0]!
  channel.status = { ...ready(), status: 'unavailable', reason_code: 'NEWOW_TREND_CHANNEL_OWNER_CONFLICT' }
  await nextTick()
  const invalidChannel = layers('newow_trend').find(layer => layer.formulaVersion === 'newow_hhv_llv_channel_page_v1')
  assert.equal(invalidChannel?.status, 'invalid_source')
  assert.equal(invalidChannel?.lastError, 'NEWOW_TREND_CHANNEL_OWNER_CONFLICT')
  channel.status.reason_code = 'NEWOW_TREND_CHANNEL_WARMUP_INSUFFICIENT'
  await nextTick()
  assert.equal(layers('newow_trend').find(layer => layer.formulaVersion === 'newow_hhv_llv_channel_page_v1')?.status, 'warming')

  selection.value = { ...selection.value, bars: bars.map(bar => ({ ...bar, volume: bar.volume + 1 })) }
  await nextTick()
  const rejected = layers('newow_pattern')[0]!
  assert.equal(rejected.status, 'invalid_source')
  assert.equal(rejected.sourceIdentity, null)
  assert.equal(rejected.lastError, 'NEWOW_PATTERN_WINDOW_MISMATCH')

  switching.value = true; await nextTick()
  assert.ok(layers('newow_trend').every(layer => layer.status === 'loading' && layer.sourceIdentity === null))
  assert.equal(layers('newow_trend').filter(layer => layer.renderer === 'line').length, 0)
  assert.equal(layers('newow_price_reference').some(layer => layer.sourceIdentity !== null), false)
  assert.ok([...prices].every(line => (line as { title: string }).title !== '目标价'))

  strategy.value = 'main_rise'
  response.value = strategyResponse('main_rise')
  response.value.meta.data_revision_identity = 'revision-main-rise'
  selection.value = { ...selection.value, windowKey: 'old-window' }
  switching.value = false; await nextTick()
  assert.equal(layers('newow_trend').length, 0)
  const mainRise = layers('newow_main_rise').find(layer => layer.renderer === 'primitive')
  assert.equal(mainRise?.status, 'ready')
  assert.equal(mainRise?.sourceIdentity, 'revision-main-rise')
  assert.equal(layers('newow_process')[0]!.status, 'ready')
  app.unmount()
  assert.equal(prices.size, 0)
})

test('a failing Newow main line removes its old native series and recovers without losing candles', async () => {
  const Stage = await loadComponent()
  const response = ref(strategyResponse('trend'))
  const stage = ref<{ inspectLayers: () => ReadonlyArray<{ indicatorId: string; renderer: string; status: string; lastError: string | null }> } | null>(null)
  const liveSeries = new Set<{ type: string; color?: string }>()
  let fail = false
  const chart = {
    addSeries(definition: { type: string }, options: { color?: string }) {
      const series = {
        type: definition.type, color: options.color,
        setData() {
          if (fail && options.color === '#2563EB') throw new Error('native line paint error')
        },
      }
      liveSeries.add(series)
      return series
    },
    removeSeries(item: { type: string; color?: string }) { liveSeries.delete(item) },
    resize() {}, remove() {},
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null,
      subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    ref: stage, response: response.value, strategy: 'trend', selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, {
    ...adapter(chart),
    // Keep chartAdapter identity intact when checking that the original native series is removed.
    createChart: () => {
      const add = chart.addSeries.bind(chart)
      return {
        ...chart, panes: () => [pane(), pane(), pane()], addPane: () => pane(),
        addSeries(definition: { type: string }, options: { color?: string }) {
          return Object.assign(add(definition, options), {
            attachPrimitive() {}, detachPrimitive() {}, createPriceLine() {}, priceScale: () => ({ applyOptions() {} }),
          })
        },
      } as never
    },
  })
  app.mount(element('root')); await nextTick()
  const lineDiagnostics = () => stage.value!.inspectLayers().filter(layer => layer.indicatorId === 'newow_trend' && layer.renderer === 'line')
  assert.deepEqual(lineDiagnostics().map(layer => layer.status), ['ready', 'ready'])
  const candles = [...liveSeries].find(series => series.type === 'Candlestick')
  assert.ok(candles)

  fail = true
  response.value = { ...response.value }; await nextTick()
  assert.equal(lineDiagnostics().find(layer => layer.status === 'renderer_failure')?.lastError, 'CHART_RENDERER_UPDATE_FAILED')
  assert.equal(lineDiagnostics().filter(layer => layer.status === 'ready').length, 1)
  assert.ok(liveSeries.has(candles))
  assert.equal([...liveSeries].some(series => series.color === '#2563EB'), false)

  fail = false
  response.value = { ...response.value }; await nextTick()
  assert.deepEqual(lineDiagnostics().map(layer => layer.status), ['ready', 'ready'])
  assert.equal([...liveSeries].filter(series => series.color === '#2563EB').length, 1)
  app.unmount()
  assert.equal(liveSeries.size, 0)
})

for (const failedPane of ['primary', 'primary write', 'extra MACD', 'extra MACD write'] as const) test(`a failed ${failedPane} axis releases its pane slot and a sibling still renders`, async () => {
  const Stage = await loadComponent()
  const response = ref(strategyResponse('trend'))
  const extra = failedPane.startsWith('extra')
  const failIndex = extra ? 2 : 1
  const failWrite = failedPane.endsWith('write')
  const activePanes = ref([
    ...(extra ? [{ component: 'macd', lifecycle: 'loading', response: null, error: null }] : []),
    { component: 'main_force_control', lifecycle: 'loading', response: null, error: null },
  ])
  const stage = ref<{ inspectLayers: () => ReadonlyArray<{ indicatorId: string; pane: unknown; status: string; dataCutoff: string | null }> } | null>(null)
  const swaps: Array<[number, number]> = []
  const live = new Set<object>()
  let fail = true
  const chart = {
    addSeries(_definition: unknown, _options: unknown, index = 0) {
      let hasZeroLine = false
      const item = {
        setData() {
          if (fail && failWrite && index === failIndex && hasZeroLine) throw new Error('could not write the axis')
        },
        attachPrimitive() {}, detachPrimitive() {},
        priceScale: () => ({ applyOptions() {} }),
        createPriceLine(options: { price: number }) {
          if (index === failIndex && fail && !failWrite) throw new Error('could not allocate the zero line')
          if (options.price === 0) hasZeroLine = true
          return { applyOptions() {} }
        },
        removePriceLine() {},
      }
      live.add(item)
      return item
    },
    removeSeries(item: object) { assert.ok(live.delete(item)) },
    resize() {}, remove() {},
    panes: () => [pane(), pane(), pane(), pane()], addPane: () => pane(),
    swapPanes(left: number, right: number) { swaps.push([left, right]) },
    timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null,
      subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    ref: stage, response: response.value, strategy: 'trend', selectedSignalId: null, extraAuxiliaryPanes: activePanes.value,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, { ...adapter(chart), createChart: () => chart as never })
  app.mount(element('root')); await nextTick()
  const diagnostics = () => stage.value!.inspectLayers()
  assert.ok(diagnostics().some(item => item.indicatorId === 'auxiliary_axis' && item.status === 'renderer_failure'))
  assert.ok(diagnostics().some(item => item.indicatorId === 'newow.main_force_control' && item.status === 'loading'))
  const afterFailure = live.size
  fail = false
  response.value = { ...response.value }
  activePanes.value = [...activePanes.value]; await nextTick(); await nextTick()
  if (extra) assert.ok(diagnostics().some(item => item.indicatorId === 'macd' && item.status === 'loading'))
  assert.ok(diagnostics().every(item => item.status !== 'renderer_failure'))
  const axes = diagnostics().filter(item => item.indicatorId === 'auxiliary_axis')
  assert.equal(axes.length, extra ? 3 : 2)
  assert.ok(axes.every(axis => axis.status === 'ready' && axis.dataCutoff === response.value.value?.bars.at(-1)?.bar_end))
  assert.equal(live.size, afterFailure + 1)
  assert.deepEqual(swaps, [extra ? [2, 3] : [1, 2]])
  app.unmount()
  assert.equal(live.size, 0)
})

test('dual overlay projects both strategies at prices, exposes blue/orange labels and clears on exit', async () => {
  const Stage = await loadComponent()
  const response = prependBar(strategyResponse('trend'))
  response.value!.frames[0]!.main_values = { a: '99', b: '101' }
  const partner = ref<MutableChartResponse | null>(prependBar(strategyResponse('oscillation')))
  const detached: string[] = []
  const attached: Array<{ setData(data: unknown[]): void; constructor: { name: string } }> = []
  const fakeChart = { addSeries: () => ({ setData() {}, createPriceLine() {},
    attachPrimitive(value: typeof attached[number]) { attached.push(value) }, detachPrimitive(value: typeof attached[number]) { detached.push(value.constructor.name) }, priceToCoordinate: (price: number) => price * 2 }),
    removeSeries() {}, panes: () => [{ getHeight: () => 400, setStretchFactor() {} }, { getHeight: () => 100, setStretchFactor() {} }, { getHeight: () => 100, setStretchFactor() {} }],
    timeScale: () => ({ width: () => 600, timeToCoordinate: () => 210, fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null,
      scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response, strategy: 'trend', comparisonResponse: partner.value, selectedSignalId: null, showTools: false,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  const root = element('root'); app.mount(root); await nextTick(); await nextTick()
  assert.ok(findNode(root, n => n.props['aria-label'] === '双策略本视图摘要'))
  assert.ok(findNode(root, n => n.props['aria-label'] === '双策略标注密度'))
  const actions = findCheckbox(root, '建仓 / 清仓')!
  if (actions && actions.props.checked === false) {
    ;(actions.props.onChange as () => void)(); await nextTick(); await nextTick()
  }
  for (const origin of ['trend', 'oscillation']) {
    const label = findNode(root, n => n.props['data-origin-strategy'] === origin)
    assert.ok(label)
    assert.equal(label.props['data-anchor-y'], 180)
    assert.match(String(label.props.class), new RegExp(`origin-${origin}`))
  }
  const simple = findNode(root, n => n.type === 'button' && textContent(n) === '简')!
  ;(simple.props.onClick as () => void)(); await nextTick(); await nextTick()
  for (const origin of ['trend', 'oscillation']) {
    const label = findNode(root, n => n.props['data-origin-strategy'] === origin)!
    assert.equal(textContent(findNode(label, n => n.type === 'strong')!), '建仓 90.00')
    assert.match(String(label.props.title), new RegExp(origin === 'trend' ? '趋势策略' : '震荡策略'))
    assert.equal(label.props['data-reference-price'], '90')
    assert.equal(label.props['data-anchor-y'], 180)
  }
  const background = attached.find(p => p.constructor.name === 'NewowDualBackgroundPrimitive')!
  assert.ok(background)
  partner.value = null; await nextTick(); await nextTick()
  assert.equal(findNode(root, n => n.props['aria-label'] === '双策略本视图摘要'), undefined)
  assert.equal(findNode(root, n => n.props['data-origin-strategy'] === 'oscillation'), undefined)
  assert.ok(detached.includes('NewowDualBackgroundPrimitive'))
  app.unmount()
})


test('reference price lines use supplied values and remove stale levels on replacement or invalidation', async () => {
  const Stage = await loadComponent()
  const active = new Set<{ price: number; title?: string; lineStyle?: number; axisLabelVisible?: boolean }>()
  const response = ref<MutableChartResponse | null>(strategyResponse('trend'))
  const target = ref<string | null>('3143')
  const absorb = ref<string | null>('3088')
  const fakeChart = { addSeries: () => ({ setData() {},
    createPriceLine(options: { price: number; title?: string }) { const line = { ...options, applyOptions() {} }; active.add(line); return line },
    removePriceLine(line: { price: number }) { active.delete(line) },
  }), removeSeries() {}, timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null,
    scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    response: response.value, strategy: 'trend', selectedSignalId: null, targetPrice: target.value, absorbPrice: absorb.value,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  const root = element('root'); app.mount(root); await nextTick()
  const priceStrip = findNode(root, n => n.props['aria-label'] === '主图参考价格')!
  assert.match(textContent(priceStrip), /目标价: 3143\.00.*吸筹价: 3088\.00/)
  const prices = () => [...active].filter(line => line.title === '目标价' || line.title === '吸筹价')
  assert.deepEqual(prices().map(line => [line.title, line.price, line.lineStyle, line.axisLabelVisible]), [['目标价', 3143, 1, true], ['吸筹价', 3088, 1, true]])
  target.value = null; absorb.value = '3090'; await nextTick()
  assert.deepEqual(prices().map(line => [line.title, line.price]), [['吸筹价', 3090]])
  absorb.value = 'NaN'; await nextTick()
  assert.equal(prices().length, 0)
  target.value = '3143'; await nextTick()
  response.value = null; await nextTick()
  assert.equal(prices().length, 0)
  app.unmount()
})

test('oscillation breakout is an orange native price line and is revoked on strategy switch or loading', async () => {
  const Stage = await loadComponent()
  const payload = chartResponse()
  const bars = Array.from({ length: 12 }, (_, i) => bar(`2026-08-15T${String(i + 1).padStart(2, '0')}:00:00Z`, '2026-08-15'))
  bars[9] = { ...bars[9]!, open: '110', close: '95', high: '112', volume: 20 }
  payload.value!.bars = bars
  payload.value!.frames = bars.map(item => ({ bar_end: item.bar_end, main_state: 'FLAT', main_values: { upper: '112', lower: '90' }, status: ready(), action_ids: [], hint_ids: [] }))
  payload.value!.actions = []; payload.value!.hints = []
  const response = ref<MutableChartResponse | null>(payload)
  const loading = ref(false)
  const selectedStrategy = ref('oscillation')
  const stage = ref<{ inspectLayers: () => ReadonlyArray<{ indicatorId: string; formulaVersion: string | null; dataCutoff: string | null }> } | null>(null)
  const active = new Set<Record<string, unknown>>()
  const fakeChart = { addSeries: () => ({ setData() {},
    createPriceLine(options: Record<string, unknown>) { const line = { ...options, applyOptions() {} }; active.add(line); return line },
    removePriceLine(line: Record<string, unknown>) { active.delete(line) },
  }), removeSeries() {}, timeScale: () => ({ fitContent() {}, setVisibleLogicalRange() {}, getVisibleLogicalRange: () => null,
    scrollToRealTime() {}, subscribeVisibleLogicalRangeChange() {}, unsubscribeVisibleLogicalRangeChange() {} }),
    subscribeClick() {}, unsubscribeClick() {}, resize() {}, remove() {},
  }
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Stage, {
    ref: stage, response: response.value, strategy: selectedStrategy.value, loading: loading.value, selectedSignalId: null,
  }) }))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY, adapter(fakeChart))
  app.mount(element('root')); await nextTick()
  const breakout = () => [...active].filter(line => String(line.title).startsWith('突破'))
  assert.deepEqual(breakout().map(line => [line.title, line.price, line.color, line.lineStyle, line.axisLabelVisible]), [['突破 6/7', 95, '#FF9800', 2, true]])
  const diagnostics = stage.value!.inspectLayers()
  const level = diagnostics.find(layer => layer.indicatorId === 'newow_breakout_reference')
  const markers = diagnostics.find(layer => layer.indicatorId === 'newow_breakouts')
  assert.equal(level?.formulaVersion, 'newow_oscillation_breakout_line_page_v1')
  assert.equal(level?.dataCutoff, bars.at(-1)!.bar_end)
  assert.equal(markers?.dataCutoff, null)
  loading.value = true; await nextTick()
  assert.equal(breakout().length, 0, 'refresh loading revokes the old line even when a ready response is retained')
  loading.value = false; await nextTick()
  assert.equal(breakout().length, 1)
  selectedStrategy.value = 'trend'; await nextTick()
  assert.equal(breakout().length, 0, 'new strategy cannot briefly expose the old oscillation overlay')
  selectedStrategy.value = 'oscillation'; await nextTick()
  assert.equal(breakout().length, 1)
  response.value = { ...payload, status: { ...ready(), status: 'warming' } }; await nextTick()
  assert.equal(breakout().length, 0)
  response.value = payload; await nextTick()
  assert.equal(breakout().length, 1)
  response.value = strategyResponse('trend'); await nextTick()
  assert.equal(breakout().length, 0)
  response.value = null; await nextTick()
  assert.equal(breakout().length, 0)
  app.unmount()
})

test('stop reference is always visible, uses accepted BUILD, and revokes on owner loading or empty viewport', async () => {
 const Stage=await loadComponent()
 const response=ref<MutableChartResponse|null>(chartResponse()),loading=ref(false),switching=ref(false),strategy=ref('oscillation'),partner=ref<MutableChartResponse|null>(null)
 const active=new Set<Record<string,unknown>>()
 let range:{from:number;to:number}|null=null,changed:(range:unknown)=>void=()=>{}
 const fakeChart={addSeries:()=>({setData(){},createPriceLine(options:Record<string,unknown>){const line={...options,applyOptions(){}};active.add(line);return line},removePriceLine(line:Record<string,unknown>){active.delete(line)}}),removeSeries(){},timeScale:()=>({fitContent(){},setVisibleLogicalRange(){},getVisibleLogicalRange:()=>range,scrollToRealTime(){},subscribeVisibleLogicalRangeChange(callback:(range:unknown)=>void){changed=callback},unsubscribeVisibleLogicalRangeChange(){}}),subscribeClick(){},unsubscribeClick(){},resize(){},remove(){}}
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Stage,{response:response.value,strategy:strategy.value,selectedSignalId:null,loading:loading.value,strategySwitching:switching.value,comparisonResponse:partner.value})}))
 app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY,adapter(fakeChart))
 const root=element('root');app.mount(root);await nextTick()
 const stops=()=>[...active].filter(l=>String(l.title).startsWith('止损价'))
 assert.equal(findNode(root,n=>n.type==='button'&&textContent(n)==='止损参考线'),undefined)
 assert.deepEqual(stops().map(l=>[Number(Number(l.price).toFixed(8)),l.color,l.lineStyle]),[[83.7,'#3B82F6',2]])
 response.value=prependBar(chartResponse());await nextTick()
 range={from:0,to:0};changed(range)
 assert.equal(Number(Number(stops()[0]!.price).toFixed(8)),83.7,'scrolling BUILD offscreen preserves observed stop in same owner')
 range=null;response.value=chartResponse();await nextTick()
 loading.value=true;await nextTick();assert.equal(stops().length,0)
 loading.value=false;await nextTick();assert.equal(stops().length,1)
 const trend=strategyResponse('trend');trend.value!.actions[0]!.reference_price='200';partner.value=trend;await nextTick()
 assert.equal(Number(Number(stops()[0]!.price).toFixed(8)),83.7,'dual anchor stays oscillation BUILD despite trend BUILD at 200')
 switching.value=true;await nextTick();assert.equal(stops().length,0,'strategy switching alone clears old stop')
 switching.value=false;await nextTick();assert.equal(stops().length,1)
 response.value!.status.status='warming';await nextTick();assert.equal(stops().length,0,'status invalidation without changing value clears stop')
 response.value!.status.status='ready';await nextTick();assert.equal(stops().length,1)
 strategy.value='trend';await nextTick();assert.equal(stops().length,0,'selected strategy mismatch clears old stop')
 strategy.value='oscillation';await nextTick();assert.equal(stops().length,1)
 range={from:1,to:2};changed(range);assert.equal(stops().length,0)
 range=null;response.value=null;await nextTick();assert.equal(stops().length,0)
 app.unmount()
})

test('dual stop maps a longer oscillation window to primary visible time and owner, not partner indexes', async () => {
 const Stage=await loadComponent(),base=strategyResponse('trend'),partner=strategyResponse('oscillation')
 const first=bar('2026-08-15T07:00:00Z','2026-08-15'),second=bar('2026-08-15T08:00:00Z','2026-08-15'),earlier=bar('2026-08-15T06:00:00Z','2026-08-15')
 base.value!.bars=[first,second];partner.value!.bars=[earlier,first,second]
 partner.value!.actions[0]!.bar_end=first.bar_end
 const active=new Set<Record<string,unknown>>()
 const fakeChart={addSeries:()=>({setData(){},createPriceLine(options:Record<string,unknown>){const line={...options,applyOptions(){}};active.add(line);return line},removePriceLine(line:Record<string,unknown>){active.delete(line)}}),removeSeries(){},timeScale:()=>({fitContent(){},setVisibleLogicalRange(){},getVisibleLogicalRange:()=>({from:0,to:0}),scrollToRealTime(){},subscribeVisibleLogicalRangeChange(){},unsubscribeVisibleLogicalRangeChange(){}}),subscribeClick(){},unsubscribeClick(){},resize(){},remove(){}}
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Stage,{response:base,comparisonResponse:partner,strategy:'trend',selectedSignalId:null})}))
 app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY,adapter(fakeChart))
 const root=element('root');app.mount(root);await nextTick()
 assert.equal(findNode(root,n=>n.props['data-testid']==='newow-product-chart-stage')!.props['data-comparison-active'],true)

 const stops=[...active].filter(l=>String(l.title).startsWith('止损价'))
 assert.equal(stops.length,1,'oscillation BUILD on primary visible first bar remains accepted despite an extra earlier partner bar')
 assert.equal(Number(Number(stops[0]!.price).toFixed(8)),83.7)
 app.unmount()
})

function pane() { return { getHeight: () => 100, setStretchFactor() {}, setHeight() {}, setPreserveEmptyPane() {} } }

function adapter(fakeChart: object, markerSets: Array<Array<{ id: string; text: string }>> = []): NewowProductChartAdapter {
  return {
    createChart: (_container, options) => {
      assert.equal(options.crosshair?.mode, 0, 'crosshair follows pointer prices without candle magnet snapping')
      const chart = fakeChart as { addSeries: (...args: unknown[]) => object; panes?: () => unknown[]; addPane?: () => unknown }
      const add = chart.addSeries.bind(chart)
      chart.addSeries = (...args) => ({ attachPrimitive() {}, detachPrimitive() {}, createPriceLine() {}, priceScale: () => ({ applyOptions() {} }), ...add(...args) })
      chart.panes ??= () => [pane(), pane(), pane()]
      chart.addPane ??= () => pane()
      return chart as never
    },
    createSeriesMarkers: () => ({ setMarkers(markers: Array<{ id: string; text: string }>) { markerSets.push(markers) } }) as never,
    createResizeObserver: () => ({ observe() {}, disconnect() {} }),
  }
}

function chartResponse(): MutableChartResponse {
  const bars = [bar('2026-08-15T07:00:00Z', '2026-08-15')]
  return {
    meta: {
      schema_version: 'newow_product_detail_v4',
      identity: { product: 'jm', strategy: 'oscillation', frequency: '60m', series_kind: 'actual_dominant', profile_id: 'newow_product_oscillation_60m_v2', formula_versions: ['newow_hhv_llv_channel_page_v1', 'newow_oscillation_trueup_kernel111_v1'] },
      as_of: '2026-08-15T09:00:00Z', read_at: '2026-08-15T09:00:01Z', input_content_sha256: 'a'.repeat(64), data_revision_identity: null,
      snapshot_token: 'snapshot-a', reference_model_version: 'newow_trueup_reference_zero_cost_v1', futures_adaptation_version: 'newow_futures_quality_segment_v3',
    },
    section: 'chart', status: ready(), value: {
      chart_from: '2026-08-15', chart_through: '2026-08-15', page_identity: 'b'.repeat(64), price_unavailable_days: [], bars,
      frames: [{ bar_end: bars[0]!.bar_end, main_state: 'BUILD', main_values: { upper: '110', lower: '90' }, status: ready(), action_ids: ['build-stable'], hint_ids: ['hint-stable'] }],
      actions: [{ signal_id: 'build-stable', kind: 'BUILD', bar_end: bars[0]!.bar_end, trading_day: bars[0]!.trading_day, reference_price: '90', physical_contract: 'JM2601', segment_id: 'segment-1', related_build_id: null, trade_eligibility: 'ELIGIBLE', sequence: 0 }],
      hints: [{ hint_id: 'hint-stable', kind: 'D4', bar_end: bars[0]!.bar_end, known_at: '2026-08-15T08:30:00Z', anchor_price: '88', physical_contract: 'JM2601', segment_id: 'segment-1', retrospective: false, quantity_effect: 'none', sequence: 1 }],
      diagnostics: [], next_before: 'older-page', repainting: false, formal_signal_eligible: true, allowed_uses: ['product_chart', 'reference_input'],
    },
  } as MutableChartResponse
}

function strategyResponse(strategy: 'trend' | 'oscillation' | 'main_rise'): MutableChartResponse {
  const response = chartResponse()
  response.meta.identity.strategy = strategy
  response.meta.reference_model_version = strategy === 'oscillation' ? 'newow_trueup_reference_zero_cost_v1' : 'newow_marker_reference_zero_cost_v4'
  response.meta.identity.profile_id = `newow_product_${strategy}_60m_v1`
  if (strategy === 'trend') {
    response.meta.identity.formula_versions = ['newow_escape_d123_page_v2', 'newow_trend_band_page_v3', 'newow_trend_marker_initial_clear_v2']
    response.value!.frames[0]!.main_values = { a: '99', b: '101' }
  } else if (strategy === 'main_rise') {
    response.meta.identity.formula_versions = ['newow_buy_d456_page_v1', 'newow_escape_d123_page_v2', 'newow_magic11_page_v1', 'newow_main_rise_j_reduce_page_v1', 'newow_main_rise_ma35_ma45_page_v1']
    response.value!.frames[0]!.main_values = { ma35: '99', ma45: '101' }
  }
  return response
}

function prependBar(response: MutableChartResponse): MutableChartResponse {
  const earlier = bar('2026-08-15T06:00:00Z', '2026-08-15')
  return {
    ...response,
    value: {
      ...response.value!,
      bars: [earlier, ...response.value!.bars],
      frames: [{ bar_end: earlier.bar_end, main_state: 'FLAT', main_values: { upper: '109', lower: '89' }, status: ready(), action_ids: [], hint_ids: [] }, ...response.value!.frames],
    },
  }
}

function channelFor(bars: NonNullable<MutableChartResponse['value']>['bars'], upper: number, lower: number) {
  return {
    kind: 'trend_channel' as const,
    period: 10 as const,
    formula_version: 'newow_hhv_llv_channel_page_v1' as const,
    points: bars.map((item) => ({
      bar_end: item.bar_end,
      upper: String(upper),
      lower: String(lower),
      formula_version: 'newow_hhv_llv_channel_page_v1' as const,
      status: ready(),
      physical_contract: item.physical_contract,
      segment_id: item.segment_id,
      calculation_segment_id: item.calculation_segment_id,
      source_identity: item.source_identity,
    })),
  }
}

function bar(barEnd: string, tradingDay: string) {
  return { bar_end: barEnd, trading_day: tradingDay, open: '100', high: '110', low: '90', close: '101', volume: 10, open_interest: 20, physical_contract: 'JM2601', segment_id: 'segment-1', calculation_segment_id: 'segment-1', source_identity: 'canonical:jm:JM2601:60m', observation_eligible: true, completed: true as const }
}

function ready() { return { status: 'ready' as const, evidence_status: 'ACTIVE_CODE_VERIFIED' as const, reason_code: null } }

async function componentModule(url: URL): Promise<string> {
  const source = readFileSync(url, 'utf8')
  const { descriptor, errors } = parse(source, { filename: url.pathname })
  assert.deepEqual(errors, [])
  const compiled = compileScript(descriptor, { id: 'newow-product-stage', inlineTemplate: true })
  let transpiled = ts.transpileModule(compiled.content, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
  }).outputText
    .replace(/from ['"]vue['"]/g, `from '${import.meta.resolve('vue')}'`)
    .replace(/from ['"]lightweight-charts['"]/g, `from '${import.meta.resolve('lightweight-charts')}'`)
    .replace(/from ['"](@guiyi\/quant-chart(?:\/volume)?)['"]/g, (_match, specifier: string) => `from '${import.meta.resolve(specifier)}'`)
    .replace(/from ['"](\.[^'"]+\.ts)['"]/g, (_match, specifier: string) => `from '${new URL(specifier, url).href}'`)
    .replace(/from ['"]@\/([^'"]+)['"]/g, (_match, specifier: string) => {
      const path = resolveSourceImport(specifier)
      return `from '${pathToFileURL(path).href}'`
    })
  const overlayStub = 'export const useDetailOverlay = () => ({ onNativeClose() {}, onBackdrop() {} })'
  transpiled = transpiled.replace(/from ['"]\.\.\/overlay\/useDetailOverlay['"]/g,
    `from 'data:text/javascript;base64,${Buffer.from(overlayStub).toString('base64')}'`)
  for (const match of [...transpiled.matchAll(/from ['"]([^'"]+\.vue)['"]/g)]) {
    const child = match[1]!.startsWith('file:') ? new URL(match[1]!) : new URL(match[1]!, url)
    transpiled = transpiled.replace(match[0], `from '${await componentModule(child)}'`)
  }
  return `data:text/javascript;base64,${Buffer.from(transpiled).toString('base64')}`
}

async function loadComponent() { return (await import(await componentModule(componentUrl))).default }

function resolveSourceImport(specifier: string): string {
  for (const suffix of ['', '.ts', '.vue']) {
    const path = resolve(sourceRoot, `${specifier}${suffix}`)
    if (existsSync(path)) return path
  }
  throw new Error(`cannot resolve source import: ${specifier}`)
}

interface TestNode { type: string; props: Record<string, unknown>; parent: TestNode | null; children: TestNode[]; text: string; clientWidth: number; clientHeight: number; dataset: Record<string, string>; style: { display: string } }
function element(type: string): TestNode { return { type, props: {}, parent: null, children: [], text: '', clientWidth: 800, clientHeight: 600, dataset: {}, style: { display: '' } } }
function findNode(node: TestNode, match: (candidate: TestNode) => boolean): TestNode | undefined {
  if (match(node)) return node
  for (const child of node.children) { const found = findNode(child, match); if (found) return found }
  return undefined
}
function findCheckbox(root: TestNode, label: string): TestNode | undefined {
  const named = findNode(root, node => node.type === 'input' && node.props['aria-label'] === label)
  if (named) return named
  const wrapper = findNode(root, node => node.type === 'label' && textContent(node) === label)
  return wrapper && findNode(wrapper, node => node.type === 'input')
}
function textContent(node: TestNode): string { return `${node.text}${node.children.map(textContent).join('')}` }
function nodeOperations() {
  return {
    patchProp(node: TestNode, key: string, _previous: unknown, next: unknown) { node.props[key] = next },
    insert(child: TestNode, parent: TestNode, anchor: TestNode | null = null) { if (child.parent) child.parent.children = child.parent.children.filter(node => node !== child); child.parent = parent; const index = anchor === null ? -1 : parent.children.indexOf(anchor); if (index < 0) parent.children.push(child); else parent.children.splice(index, 0, child) },
    remove(child: TestNode) { if (child.parent === null) return; child.parent.children = child.parent.children.filter((item) => item !== child); child.parent = null },
    createElement: (type: string) => element(type),
    createText(text: string) { const node = element('#text'); node.text = text; return node }, createComment(text: string) { const node = element('#comment'); node.text = text; return node },
    setText(node: TestNode, text: string) { node.text = text }, setElementText(node: TestNode, text: string) { node.text = text; node.children = [] },
    parentNode(node: TestNode) { return node.parent }, nextSibling(node: TestNode) { if (node.parent === null) return null; const index = node.parent.children.indexOf(node); return node.parent.children[index + 1] ?? null }, querySelector() { return null }, setScopeId() {}, insertStaticContent() { return [element('#static'), element('#static')] as const },
  }
}

type MutableChartResponse = Mutable<NewowProductSectionResponse<'chart'>>
type Mutable<T> = { -readonly [K in keyof T]: T[K] extends readonly (infer U)[] ? Mutable<U>[] : T[K] extends object ? Mutable<T[K]> : T[K] }

test('independent caution layer survives auxiliary selection and clears on strategy switch',async()=>{
  const Stage=await loadComponent(),response=ref(chartResponse()),switching=ref(false)
  const value = response.value.value!, template = value.frames[0]!
  value.bars = Array.from({ length: 21 }, (_, i) => ({
    ...bar(`2026-08-14T${String(i).padStart(2, '0')}:00:00Z`, '2026-08-14'), close: i === 0 ? '106' : '100',
  }))
  value.frames = value.bars.map(b => ({ ...template, bar_end: b.bar_end, action_ids: [], hint_ids: [] }))
  value.actions = []
  value.hints = []
  const b=value.bars[8]!
  response.value.value!.caution_events=[{event_id:'a'.repeat(64),frequency:response.value.meta.identity.frequency,peak_bar_end:b.bar_end,first_visible_at:b.bar_end,invalidated_at:null,invalidation_reason:null,display_state:'tentative',age_bars:0,home_visible:true,detail_visible:true,max_tentative_age_bars:10,visibility_basis:'completed_bar',display_policy_version:'guiyi_caution_completed_state_v2',page_parity:false,bar_end:b.bar_end,peak_day:b.trading_day,confirmed_at:null,as_of:b.bar_end,tentative:true,physical_contract:b.physical_contract,segment_id:b.segment_id,calculation_segment_id:b.calculation_segment_id,formula_version:'newow_zhaoyao_mirror_repainting_page_v2',repainting:true,executable:false}]
  const scale={width:()=>500,timeToCoordinate:()=>210,fitContent(){},setVisibleLogicalRange(){},getVisibleLogicalRange:()=>null,scrollToRealTime(){},subscribeVisibleLogicalRangeChange(){},unsubscribeVisibleLogicalRangeChange(){}}
  const fakeChart={addSeries:()=>({setData(){},createPriceLine(){},attachPrimitive(){},detachPrimitive(){},priceToCoordinate:(price:number)=>price*2}),removeSeries(){},panes:()=>[400,100,100].map(height=>({getHeight:()=>height,setStretchFactor(){}})),timeScale:()=>scale,subscribeClick(){},unsubscribeClick(){},resize(){},remove(){}}
  const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Stage,{response:response.value,strategy:'oscillation',selectedSignalId:null,strategySwitching:switching.value})}))
  app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY,adapter(fakeChart));const root=element('root');app.mount(root);await nextTick();await nextTick()
  const layer=()=>findNode(root,n=>n.props.class==='newow-caution-overlay')!
  assert.match(textContent(layer()),/小心/)
  const trigger=findNode(root,n=>n.props['data-testid']==='newow-caution-trigger')!
  const capsule=findNode(trigger,n=>n.type==='rect')!
  assert.equal(capsule.props.width,'32')
  assert.equal(capsule.props.height,'16')
  assert.equal(capsule.props.rx,'8')
  const stem=findNode(trigger,n=>n.type==='line')!
  assert.equal(stem.props['stroke-dasharray'],'3 3')
  assert.equal((trigger.props.style as Record<string,string>).top,'186px')
  assert.equal(trigger.props['aria-expanded'],false)
  ;(trigger.props.onClick as (event:object)=>void)({stopPropagation(){}})
  await nextTick()
  const explanation=findNode(root,n=>n.props['data-testid']==='newow-caution-explanation')!
  assert.match(textContent(explanation),/小心 · 照妖镜几何峰.*5%.*回看重绘/)
  assert.equal(trigger.props['aria-expanded'],true)
  ;(trigger.props.onKeydown as (event:object)=>void)({key:'Escape',stopPropagation(){}})
  await nextTick()
  assert.equal(findNode(root,n=>n.props['data-testid']==='newow-caution-explanation'),undefined)
  ;(trigger.props.onClick as (event:object)=>void)({stopPropagation(){}})
  await nextTick()
  const toggle = findCheckbox(root, '过程提示 / 小心标记')!
  ;(toggle.props.onChange as () => void)(); await nextTick(); await nextTick()
  assert.equal(findNode(root,n=>n.props['data-testid']==='newow-caution-trigger'), undefined)
  ;(toggle.props.onChange as () => void)(); await nextTick(); await nextTick()
  const restored = findNode(root,n=>n.props['data-testid']==='newow-caution-trigger')!
  ;(restored.props.onClick as (event:object)=>void)({stopPropagation(){}})
  await nextTick()
  const existing=response.value.value!.caution_events![0]!
  response.value={...response.value,value:{...response.value.value!,caution_events:[{...existing,display_state:'invalidated',tentative:false,invalidated_at:existing.as_of,invalidation_reason:'CONDITION_WITHDRAWN'}]}}
  await nextTick();await nextTick()
  assert.match(textContent(findNode(root,n=>n.props['data-testid']==='newow-caution-explanation')!),/照妖镜几何峰/)
  assert.doesNotMatch(textContent(layer()),/已失效|暂定/)
  switching.value=true;await nextTick();await nextTick()
  assert.doesNotMatch(textContent(layer()),/小心/)
  assert.equal(findNode(root,n=>n.props['data-testid']==='newow-caution-explanation'),undefined)
  app.unmount()
})

test('page theme repaints breakout volume without a market request and disconnects observers',async()=>{
  const previousDocument=globalThis.document,previousObserver=globalThis.MutationObserver
  let theme='light',observations=0,disconnected=0
  const callbacks:Array<()=>void>=[]
  const body={getAttribute:(name:string)=>name==='data-theme'?theme:null}
  globalThis.document={body,documentElement:{getAttribute:()=>null},addEventListener(){},removeEventListener(){}} as unknown as Document
  globalThis.MutationObserver=class {constructor(callback:()=>void){callbacks.push(callback)}observe(){observations++}disconnect(){disconnected++}} as unknown as typeof MutationObserver
  let volumes:Array<{color:string}>=[]
  try{
    const Stage=await loadComponent(),response=chartResponse(),value=response.value!
    const template=value.frames[0]!
    value.bars=Array.from({length:10},(_,i)=>({...bar(`2026-08-${String(i+6).padStart(2,'0')}T07:00:00Z`,`2026-08-${String(i+6).padStart(2,'0')}`),volume:100}))
    value.bars[9]={...value.bars[9]!,open:'90',close:'108',volume:200}
    value.frames=value.bars.map(b=>({...template,bar_end:b.bar_end,action_ids:b===value.bars[9]?['build-stable']:[],hint_ids:b===value.bars[9]?['hint-stable']:[]}))
    const scale={width:()=>500,timeToCoordinate:()=>210,fitContent(){},setVisibleLogicalRange(){},getVisibleLogicalRange:()=>null,scrollToRealTime(){},subscribeVisibleLogicalRangeChange(){},unsubscribeVisibleLogicalRangeChange(){}}
    const fakeChart={addSeries:(_definition:unknown,options:any)=>({setData(data:any){if(options?.priceScaleId==='volume')volumes=data},update(row:any){if(options?.priceScaleId==='volume'){const i=volumes.findIndex(v=>(v as any).time===row.time);if(i<0)volumes.push(row);else volumes[i]=row}},createPriceLine(){},attachPrimitive(){},detachPrimitive(){},priceToCoordinate:(p:number)=>p*2}),removeSeries(){},panes:()=>[400,100,100].map(height=>({getHeight:()=>height,setStretchFactor(){}})),timeScale:()=>scale,subscribeClick(){},unsubscribeClick(){},resize(){},remove(){}}
    const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Stage,{response,strategy:'oscillation',selectedSignalId:null})}))
    app.provide(NEWOW_PRODUCT_CHART_ADAPTER_KEY,adapter(fakeChart));app.mount(element('root'));await nextTick();await nextTick()
    assert.equal(volumes.at(-1)?.color,'#D9A400');assert.ok(observations>=2)
    theme='dark';for(const callback of callbacks)callback();await nextTick();await nextTick()
    assert.equal(volumes.at(-1)?.color,'#FFD60A')
    app.unmount();assert.equal(disconnected,callbacks.length)
  }finally{globalThis.document=previousDocument;globalThis.MutationObserver=previousObserver}
})
