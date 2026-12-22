import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import { createRenderer, nextTick } from 'vue'

const pageUrl = new URL('../src/pages/market/index.vue', import.meta.url)

test('Home quote board opens daily Newow indicators without a strategy or recompute parameter', async () => {
  const pushes: unknown[] = []
  Object.assign(globalThis, { __marketHomeRoutePushes: pushes })
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp(await loadPage())
  try {
    app.mount(root)
    await nextTick()
    const trigger = findNode(root, node => node.type === 'button' && node.text === 'OPEN_AG')
    assert.ok(trigger)
    ;(trigger.props.onClick as () => void)()
    assert.deepEqual(pushes, [{ name: 'market-chart', query: {
      view: 'newow', symbol: 'ag', series_kind: 'actual_dominant', strategy: undefined,
      contract: undefined, frequency: '1d', focus_bar_end: undefined,
    } }])
  } finally {
    app.unmount()
    Reflect.deleteProperty(globalThis, '__marketHomeRoutePushes')
  }
})

test('Home header opens the selected view and symbol', async () => {
  const pushes: unknown[] = []
  Object.assign(globalThis, { __marketHomeRoutePushes: pushes })
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp(await loadPage())
  try {
    app.mount(root)
    await nextTick()
    const trigger = findNode(root, node => node.type === 'button' && node.text === 'CHOOSE_FREE_CU')
    assert.ok(trigger)
    ;(trigger.props.onClick as () => void)()
    assert.deepEqual(pushes, [{ name: 'market-chart', query: {
      view: 'free', symbol: 'cu', series_kind: 'actual_dominant',
      contract: undefined, frequency: '1d', focus_bar_end: undefined,
    } }])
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

async function loadPage(initialSector = '') {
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
      setup(props, { emit }) { return () => h('button', { rows: props.rows, sector: props.sector, onClick: () => emit('openView', 'newow','ag') }, 'OPEN_AG') },
    })
  `)
  const headerComponent = moduleUrl(`
    import { defineComponent, h } from '${vueUrl}'
    export default defineComponent({
      emits: ['openView'],
      setup(_props, { emit }) { return () => h('button', { onClick: () => emit('openView', 'free', 'cu') }, 'CHOOSE_FREE_CU') },
    })
  `)
  const routerModule = moduleUrl(`
    export function useRoute() { return { query: {} } }
    export function useRouter() {
      return { push(value) { globalThis.__marketHomeRoutePushes.push(value) } }
    }
  `)
  const apiModule = moduleUrl('export function normalizeMarketProductDirectory(value){return value};export async function getMarketProductDirectory() {}\nexport async function getMarketHomeOverview() {}\nexport async function getCurrentAlertEvents() {}\nexport function useShellHealth() {return {refresh:async()=>{}}}')
  const homeModule = moduleUrl(`
    import { ref } from '${vueUrl}'
    function resource(data = null) {
      return { data: ref(data), stale: ref(false), loading: ref(false), unavailable: ref(false), error: ref(null), refresh: async () => {} }
    }
    export function useMarketHome(options) {
      if (options.fetchOverview) throw new Error('Unexpected legacy overview request')
      const directory = resource({ items: [{ product: 'a', product_name: '豆一', sector: 'agriculture' }, { product: 'cu', product_name: '铜', sector: 'nonferrous' }] })
      return { overview: resource(), directory, runtime: resource(), events: resource(), refreshAll: async () => {}, start() {}, dispose() {} }
    }
  `)
  const liveModule = moduleUrl(`
    import { ref } from '${vueUrl}'
    export function useMarketHomeLive() { return { items: ref(new Map()), stale: ref(false), connection: ref('idle'), observedAt: ref(null), start() {}, restart() {}, dispose() {} } }
  `)
  const preferencesModule = moduleUrl(`
    export function loadMarketHomePreferences() {
      return { sector: ${JSON.stringify(initialSector)}, sort: 'default', sortDirection: 'desc', compactDensity: false, detailFrequency: '15m', focusRailCollapsed: false }
    }
    export function saveMarketHomePreferences() {}
  `)
  const workspaceModule = new URL('../src/utils/marketHomeWorkspace.ts', import.meta.url).href
  const routesUrl = new URL('../src/utils/workstationRoutes.ts', import.meta.url).href
  const transpiled = ts.transpileModule(compiled.content, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
  }).outputText
    .replace(/from ['"]@\/api\/detailPriceCache['"]/g, `from '${moduleUrl('export function invalidateWatchPrices() {}')}'`)
    .replace(/import ['"]@\/styles\/marketHome.css['"];?/g, '')
    .replace(/from ['"]@\/utils\/(newowBacktestReader|marketDisplay|marketHomeBoard)['"]/g,
      (_match, specifier: string) => `from '${new URL(`../src/utils/${specifier}.ts`, import.meta.url).href}'`)
    .replace(/from ['"]@\/utils\/marketHomeTab['"]/g, `from '${new URL('../src/utils/marketHomeTab.ts', import.meta.url).href}'`)
    .replace(/from ['"]@\/utils\/productSearch['"]/g, `from '${new URL('../src/utils/productSearch.ts', import.meta.url).href}'`)
    .replace(/from ['"]@\/utils\/productDirectory['"]/g, `from '${new URL('../src/utils/productDirectory.ts', import.meta.url).href}'`)
    .replace(/from ['"]vue['"]/g, `from '${vueUrl}'`)
    .replace(/from ['"]vue-router['"]/g, `from '${routerModule}'`)
    .replace(/from ['"]@\/components\/market\/([^'"]+\.vue)['"]/g, (_match, file: string) => (
      `from '${file === 'MarketHomeHeader.vue' ? headerComponent : file === 'MarketHomeQuoteBoard.vue' ? productComponent : plainComponent}'`
    ))
    .replace(/from ['"]@\/api\/homeSnapshotCache['"]/g, `from '${moduleUrl("export const homeCacheNamespace='test';export const homeSnapshotCache=null")}'`)
    .replace(/from ['"]@\/utils\/marketHomeTypes['"]/g, `from '${new URL('../src/utils/marketHomeTypes.ts', import.meta.url).href}'`)
    .replace(/from ['"]@\/(?:api\/market|composables\/useShellHealth)['"]/g, `from '${apiModule}'`)
    .replace(/from ['"]@\/api\/newowMessages['"]/g, `from '${new URL('../src/api/newowMessages.ts', import.meta.url).href}'`)
    .replace(/from ['"]@\/composables\/useMarketHomeResearch['"]/g, `from '${moduleUrl("import {ref} from '" + vueUrl + "';export function useMarketHomeResearch(){return {reads:ref(new Map()),scanReads:ref(new Map()),running:ref(false),status:ref(''),owners:ref(new Map()),stale:ref(false),scanStale:ref(false),restore(){},run(){},invalidate(){},cancel(){},clearStatus(){}}}")}'`)
    .replace(/from ['"]@\/composables\/useMarketHome['"]/g, `from '${homeModule}'`)
    .replace(/from ['"]@\/composables\/useMarketHomeLive['"]/g, `from '${liveModule}'`)
    .replace(/from ['"]@\/utils\/marketHomePreferences['"]/g, `from '${preferencesModule}'`)
    .replace(/from ['"]@\/utils\/workstationRoutes['"]/g, `from '${routesUrl}'`)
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
