import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import { createRenderer, nextTick } from 'vue'

const pageUrl = new URL('../src/pages/market/index.vue', import.meta.url)

test('ordinary Market Home product clicks prefer daily over the first open minute frequency', async () => {
  const pushes: unknown[] = []
  Object.assign(globalThis, { __marketHomeRoutePushes: pushes })
  const Page = await loadPage()
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp(Page)

  try {
    app.mount(root)
    await nextTick()
    const trigger = findNode(root, (node) => node.type === 'button' && node.text === 'OPEN_AG')
    assert.ok(trigger, 'Market Home table must expose its real product-open handler')
    ;(trigger.props.onClick as () => void)()

    assert.deepEqual(pushes, [{
      name: 'market-chart',
      query: {
        view: 'newow', symbol: 'ag', strategy: 'trend', series_kind: 'actual_dominant',
        contract: undefined, frequency: '1d', focus_bar_end: undefined,
      },
    }])
  } finally {
    app.unmount()
    Reflect.deleteProperty(globalThis, '__marketHomeRoutePushes')
  }
})

test('Home header choice enters selected view and symbol through the page handler', async () => {
  const pushes: unknown[] = []
  Object.assign(globalThis, { __marketHomeRoutePushes: pushes })
  const Page = await loadPage()
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp(Page)
  try {
    app.mount(root)
    await nextTick()
    const trigger = findNode(root, (node) => node.type === 'button' && node.text === 'CHOOSE_HTDY_CU')
    assert.ok(trigger, 'Home must connect explicit header selection to its route handler')
    ;(trigger.props.onClick as () => void)()
    assert.deepEqual(pushes, [{ name: 'market-chart', query: {
      view: 'htdy', symbol: 'cu', series_kind: 'actual_dominant', contract: undefined,
      frequency: '1d', focus_bar_end: undefined,
    } }])
  } finally {
    app.unmount()
    Reflect.deleteProperty(globalThis, '__marketHomeRoutePushes')
  }
})

test('Market Foundation opens the remaining products without requesting legacy capabilities', async () => {
  const pushes: unknown[] = []
  Object.assign(globalThis, { __marketHomeRoutePushes: pushes })
  const Page = await loadPage('', true)
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp(Page)
  try {
    app.mount(root)
    await nextTick()
    const trigger = findNode(root, node => node.type === 'button' && node.text === '白银 AG')
    assert.ok(trigger)
    ;(trigger.props.onClick as () => void)()
    assert.deepEqual(pushes, [{ name: 'market-chart', query: {
      view: 'newow', symbol: 'ag', strategy: 'trend', series_kind: 'actual_dominant',
      contract: undefined, frequency: '1d', focus_bar_end: undefined, newow_source: 'after-market',
    } }])
  } finally {
    app.unmount()
    Reflect.deleteProperty(globalThis, '__marketHomeRoutePushes')
  }
})

test('develop home selects daily canonical recomputation without legacy capabilities', async () => {
  const pushes: unknown[] = []
  Object.assign(globalThis, { __marketHomeRoutePushes: pushes })
  const app = createRenderer(nodeOperations()).createApp(await loadPage('', false, 'develop'))
  const root = element('root')
  try {
    app.mount(root)
    await nextTick()
    const trigger = findNode(root, node => node.type === 'button' && node.text === 'OPEN_AG')
    assert.ok(trigger)
    ;(trigger.props.onClick as () => void)()
    assert.deepEqual(pushes, [{ name: 'market-chart', query: {
      view: 'newow', symbol: 'ag', strategy: 'trend', series_kind: 'actual_dominant',
      contract: undefined, frequency: '1d', focus_bar_end: undefined, newow_source: 'canonical-recompute',
    } }])
  } finally {
    app.unmount()
    Reflect.deleteProperty(globalThis, '__marketHomeRoutePushes')
  }
})

test('historical messages pin the trading day for single strategies and retain the dual archived chart', async () => {
  const pushes: { query: Record<string, unknown> }[] = []
  Object.assign(globalThis, { __marketHomeRoutePushes: pushes })
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp(await loadPage('', true, 'develop', 'messages'))
  try {
    app.mount(root)
    await nextTick()
    for (const strategy of ['trend', 'dual_fusion']) {
      const link = findNode(root, node => node.type === 'button' && node.text === strategy)
      assert.ok(link)
      ;(link.props.onClick as () => void)()
    }
    const [single, dual] = pushes.map(item => item.query)
    assert.equal(single!.newow_source, 'canonical-recompute')
    assert.equal(single!.trading_day, '2026-11-27')
    assert.equal(dual!.newow_source, 'after-market')
    assert.equal(dual!.newow_mode, 'dual')
    assert.equal(dual!.trading_day, undefined)
    assert.equal(single!.focus_bar_end, '2026-11-27T07:00:00Z')
    assert.equal(dual!.focus_bar_end, single!.focus_bar_end)
  } finally {
    app.unmount()
    Reflect.deleteProperty(globalThis, '__marketHomeRoutePushes')
  }
})

test('restored sector and the complete product universe reach the quote board', async () => {
  const Page = await loadPage('agriculture'), root = element('root')
  const app = createRenderer(nodeOperations()).createApp(Page)
  try {
    app.mount(root); await nextTick()
    const list = findNode(root, node => node.type === 'button' && node.text === 'OPEN_AG')!
    assert.equal(list.props.sector, 'agriculture')
    assert.deepEqual((list.props.rows as { symbol: string }[]).map(row => row.symbol), ['a', 'cu'])
  } finally { app.unmount() }
})

test('Market Foundation automatically loads all daily indicators once across sector changes', async () => {
  const reads: unknown[][] = []
  Object.assign(globalThis, { __marketHomeDailyReads: reads })
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp(await loadPage('agriculture', true, 'develop'))
  try {
    app.mount(root)
    await nextTick()
    assert.deepEqual(reads, [[]])
    const board = findNode(root, node => node.type === 'button' && node.text === '白银 AG')!
    ;(board.props.onSector as (sector: string) => void)('stock_index')
    await nextTick()
    assert.deepEqual(reads, [[]])
  } finally {
    app.unmount()
    Reflect.deleteProperty(globalThis, '__marketHomeDailyReads')
  }
})

async function loadPage(initialSector = '', marketFoundation = false, mode = 'test', panel = '') {
  const legacyCapabilities = !marketFoundation && mode !== 'develop'
  const source = readFileSync(pageUrl, 'utf8')
  const { descriptor, errors } = parse(source, { filename: pageUrl.pathname })
  assert.deepEqual(errors, [])
  const compiled = compileScript(descriptor, { id: 'market-home-route-test', inlineTemplate: true })
  const vueUrl = import.meta.resolve('vue')
  const plainComponent = moduleUrl(`
    import { defineComponent, h } from '${vueUrl}'
    export default defineComponent({ setup() { return () => h('div') } })
  `)
  const productComponent = moduleUrl(`
    import { defineComponent, h } from '${vueUrl}'
    export default defineComponent({
      props: ['rows', 'sector'],
      emits: ['openView'],
      setup(props, { emit }) { return () => h('button', { rows: props.rows, sector: props.sector, onClick: () => emit('openView', 'newow','ag') }, props.rows.some(row => row.name === '白银') ? '白银 AG' : 'OPEN_AG') },
    })
  `)
  const headerComponent = moduleUrl(`
    import { defineComponent, h } from '${vueUrl}'
    export default defineComponent({
      emits: ['openView'],
      setup(_props, { emit }) { return () => h('button', { onClick: () => emit('openView', 'htdy', 'cu') }, 'CHOOSE_HTDY_CU') },
    })
  `)
  const routerModule = moduleUrl(`
    export function useRoute() { return { query: { panel: ${JSON.stringify(panel)} } } }
    export function useRouter() {
      return { push(value) { globalThis.__marketHomeRoutePushes.push(value) } }
    }
  `)
  const messageComponent = moduleUrl(`
    import { defineComponent, h } from '${vueUrl}'
    export default defineComponent({
      emits:['openNewow'],
      setup(_props, { emit }) {
        return () => h('div', ['trend','dual_fusion'].map(strategy => h('button',{
          onClick: () => emit('openNewow', { strategy, symbol:'y', frequency:'1d',
            trading_day:'2026-11-27', bar_end:'2026-11-27T07:00:00Z' })
        },strategy)))
      },
    })
  `)
  const naiveModule = moduleUrl(`
    import { defineComponent, h } from '${vueUrl}'
    export const NButton = defineComponent({ setup(_props, { slots }) { return () => h('button', slots.default?.()) } })
  `)
  const apiModule = moduleUrl('export function normalizeMarketProductDirectory(value){return value};export async function getMarketProductDirectory() {}\nexport async function getMarketHomeOverview() {}\nexport async function getCurrentAlertEvents() {}\nexport async function getRuntimeHealth() {}')
  const homeModule = moduleUrl(`
    import { ref } from '${vueUrl}'
    function resource(data = null) {
      return { data: ref(data), stale: ref(false), loading: ref(false), unavailable: ref(false), error: ref(null), refresh: async () => {} }
    }
    export function useMarketHome(options) {
      if (${marketFoundation} && options.fetchOverview) throw new Error('Unexpected legacy overview request')
      const directory = resource(${marketFoundation} ? { items: [{ product: 'ag', product_name: '白银' }] } : null)
      return { overview: resource(), directory, runtime: resource(), events: resource(), refreshAll: async () => {}, start() {}, dispose() {} }
    }
  `)
  const liveModule = moduleUrl(`
    import { ref } from '${vueUrl}'
    export function useMarketHomeLive() { return { items: ref(new Map()), stale: ref(false), connection: ref('idle'), observedAt: ref(null), start() {}, restart() {}, dispose() {} } }
  `)
  const capabilitiesModule = moduleUrl(`
    import { ref } from '${vueUrl}'
    export function useNewowCapabilities() {
      return {
        state: ref('${legacyCapabilities ? 'ready' : 'unavailable'}'), error: ref(null),
        openFrequenciesFor: () => ${legacyCapabilities ? "['5m', '1d', '1w']" : '[]'},
        load: () => { if (${!legacyCapabilities}) throw new Error('Unexpected legacy capability request') },
      }
    }
  `)
  const viewModelModule = moduleUrl(`
    export function buildMarketHomeViewModel() {
      return { rows: [{ symbol: 'a', sector: 'agriculture' }, { symbol: 'cu', sector: 'nonferrous' }], overview: { availability: 'unavailable' }, runtime: { status: 'unavailable' }, events: { availability: 'unavailable' } }
    }
  `)
  const preferencesModule = moduleUrl(`
    export function loadMarketHomePreferences() {
      return { sector: ${JSON.stringify(initialSector)}, sort: 'default', sortDirection: 'desc', compactDensity: false, detailFrequency: '15m', focusRailCollapsed: false }
    }
    export function saveMarketHomePreferences() {}
  `)
  const workspaceModule = new URL('../src/utils/marketHomeWorkspace.ts', import.meta.url).href
  const routesUrl = new URL('../src/utils/marketHomeRoutes.ts', import.meta.url).href
  const transpiled = ts.transpileModule(compiled.content, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
  }).outputText
    .replace('import.meta.env?.VITE_GUIYI_MARKET_FOUNDATION', JSON.stringify(marketFoundation ? '1' : '0'))
    .replace('import.meta.env?.MODE', JSON.stringify(mode))
    .replace(/import ['"]@\/styles\/marketHome.css['"];?/g, '')
    .replace(/from ['"]@\/utils\/(newowBacktestReader|marketDisplay|marketHomeBoard|marketWatchPreferences)['"]/g,
      (_match, specifier: string) => `from '${new URL(`../src/utils/${specifier}.ts`, import.meta.url).href}'`)
    .replace(/from ['"]@\/utils\/marketHomeTab['"]/g, `from '${new URL('../src/utils/marketHomeTab.ts', import.meta.url).href}'`)
    .replace(/from ['"]@\/utils\/productSearch['"]/g, `from '${new URL('../src/utils/productSearch.ts', import.meta.url).href}'`)
    .replace(/from ['"]@\/utils\/productDirectory['"]/g, `from '${new URL('../src/utils/productDirectory.ts', import.meta.url).href}'`)
    .replace(/from ['"]vue['"]/g, `from '${vueUrl}'`)
    .replace(/from ['"]vue-router['"]/g, `from '${routerModule}'`)
    .replace(/from ['"]naive-ui['"]/g, `from '${naiveModule}'`)
    .replace(/from ['"]@\/components\/market\/([^'"]+\.vue)['"]/g, (_match, file: string) => (
      `from '${file === 'MarketHomeHeader.vue' ? headerComponent : file === 'MarketHomeQuoteBoard.vue' ? productComponent : file === 'MarketHomeMessages.vue' ? messageComponent : plainComponent}'`
    ))
    .replace(/from ['"]@\/api\/detailPriceCache['"]/g, `from '${moduleUrl('export function invalidateWatchPrices(){}')}'`)
    .replace(/from ['"]@\/api\/homeSnapshotCache['"]/g, `from '${moduleUrl("export const homeCacheNamespace='test';export const homeSnapshotCache=null")}'`)
    .replace(/from ['"]@\/utils\/marketHomeTypes['"]/g, `from '${new URL('../src/utils/marketHomeTypes.ts', import.meta.url).href}'`)
    .replace(/from ['"]@\/api\/(?:market|runtime)['"]/g, `from '${apiModule}'`)
    .replace(/from ['"]@\/api\/newowMessages['"]/g, `from '${new URL('../src/api/newowMessages.ts', import.meta.url).href}'`)
    .replace(/from ['"]@\/composables\/useMarketHomeResearch['"]/g, `from '${moduleUrl("import {ref} from '" + vueUrl + "';export function useMarketHomeResearch(){return {reads:ref(new Map()),scanReads:ref(new Map()),owners:ref(new Map()),stale:ref(false),scanStale:ref(false),running:ref(false),status:ref(''),restore:async()=>{},run(...args){globalThis.__marketHomeDailyReads?.push(args)},invalidate(){},cancel(){},clearStatus(){}}}")}'`)
    .replace(/from ['"]@\/composables\/useMarketHome['"]/g, `from '${homeModule}'`)
    .replace(/from ['"]@\/composables\/useMarketHomeLive['"]/g, `from '${liveModule}'`)
    .replace(/from ['"]@\/composables\/useNewowCapabilities['"]/g, `from '${capabilitiesModule}'`)
    .replace(/from ['"]@\/utils\/marketHomeViewModel['"]/g, `from '${viewModelModule}'`)
    .replace(/from ['"]@\/utils\/marketHomePreferences['"]/g, `from '${preferencesModule}'`)
    .replace(/from ['"]@\/utils\/marketHomeRoutes['"]/g, `from '${routesUrl}'`)
    .replace(/from ['"]@\/utils\/newowHomeCards['"]/g, `from '${new URL('../src/utils/newowHomeCards.ts', import.meta.url).href}'`)
    .replace(/from ['"]@\/utils\/marketHomeWorkspace['"]/g, `from '${workspaceModule}'`)
    .replace(/from ['"]@\/utils\/marketHomeLiveView['"]/g, `from '${new URL('../src/utils/marketHomeLiveView.ts', import.meta.url).href}'`)
  return (await import(moduleUrl(transpiled))).default
}

function moduleUrl(source: string): string {
  return `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`
}

interface TestNode {
  style?: { display: string }
  type: string
  parent: TestNode | null
  children: TestNode[]
  props: Record<string, unknown>
  text: string
}

function element(type: string): TestNode {
  return { style: { display: '' }, type, parent: null, children: [], props: {}, text: '' }
}

function findNode(node: TestNode, predicate: (candidate: TestNode) => boolean): TestNode | null {
  if (predicate(node)) return node
  for (const child of node.children) {
    const match = findNode(child, predicate)
    if (match) return match
  }
  return null
}

function nodeOperations() {
  return {
    patchProp(node: TestNode, key: string, _previous: unknown, next: unknown) { node.props[key] = next },
    insert(child: TestNode, parent: TestNode, anchor: TestNode | null = null) {
      child.parent = parent
      const index = anchor === null ? -1 : parent.children.indexOf(anchor)
      if (index < 0) parent.children.push(child)
      else parent.children.splice(index, 0, child)
    },
    remove(child: TestNode) {
      if (child.parent === null) return
      child.parent.children = child.parent.children.filter((item) => item !== child)
      child.parent = null
    },
    createElement: (type: string) => element(type),
    createText(text: string) { const node = element('#text'); node.text = text; return node },
    createComment(text: string) { const node = element('#comment'); node.text = text; return node },
    setText(node: TestNode, text: string) { node.text = text },
    setElementText(node: TestNode, text: string) { node.text = text; node.children = [] },
    parentNode: (node: TestNode) => node.parent,
    nextSibling(node: TestNode) {
      if (node.parent === null) return null
      const index = node.parent.children.indexOf(node)
      return node.parent.children[index + 1] ?? null
    },
    querySelector: () => null,
    setScopeId() {},
    insertStaticContent: () => [element('#static'), element('#static')] as const,
  }
}
