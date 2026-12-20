import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import test from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import { createRenderer, defineComponent, h, nextTick, ref } from 'vue'

const sourceRoot = fileURLToPath(new URL('../src/', import.meta.url))
const mockUrl = `data:text/javascript;base64,${Buffer.from(`export class NewowProductRequestError extends Error { constructor(code,classification,diagnostic=null) { super(diagnostic ? diagnostic.message : code); this.code=code; this.classification=classification; this.diagnostic=diagnostic; } } export const calls=[]; export function getNewowProductSection(request, options) { return new Promise((resolve, reject) => calls.push({request, options, resolve, reject})); }`).toString('base64')}`
const mock = await import(mockUrl)
async function componentUrl(name: string): Promise<string> {
  const source = readFileSync(new URL(`../src/components/market/detail/${name}.vue`, import.meta.url), 'utf8')
  const { descriptor } = parse(source.replace('@/utils/newowLevelCard', './utils/newowLevelCard.ts'),
    { filename: resolve(sourceRoot,'panel.vue') })
  const compiled = compileScript(descriptor, { id: 'dual-test', inlineTemplate: true, fs: ts.sys })
  const level = compiled.content.includes('./NewowLevelCard.vue') ? await componentUrl('newow/NewowLevelCard') : null
  const reminder = compiled.content.includes('./NewowPublicTradeStateCard.vue') ? await componentUrl('newow/NewowPublicTradeStateCard') : null
  const nested = compiled.content.includes('./NewowStatusCard.vue') ? await componentUrl('newow/NewowStatusCard') : null
  const pricePanel = compiled.content.includes('./NewowPriceSources.vue') ? await componentUrl('newow/NewowPriceSources') : null
  const pathPanel = compiled.content.includes('./NewowDailyWeeklyPath.vue') ? await componentUrl('newow/NewowDailyWeeklyPath') : null
  const code = ts.transpileModule(compiled.content, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText
    .replace(/from ['"]\.\/NewowLevelCard\.vue['"]/g, "from '" + level + "'")
    .replace(/from ['"]\.\/NewowPublicTradeStateCard\.vue['"]/g, "from '" + reminder + "'")
    .replace("'./utils/newowLevelCard.ts'", "'" + pathToFileURL(resolve(sourceRoot,'utils/newowLevelCard.ts')).href + "'")
    .replace("from './NewowPublicStatusPanels.vue'", "from 'data:text/javascript,export default {render(){return null}}'")
    .replace(/from ['"]\.\/NewowPriceSources\.vue['"]/g, `from '${pricePanel}'`)
    .replace(/from ['"]\.\/NewowStatusCard\.vue['"]/g, `from '${nested}'`)
    .replace(/from ['"]\.\/NewowDailyWeeklyPath\.vue['"]/g, `from '${pathPanel}'`)
    .replace(/from ['"]vue['"]/g, `from '${import.meta.resolve('vue')}'`)
    .replace(/from ['"]@\/api\/newowProduct['"]/g, `from '${mockUrl}'`)
    .replace(/from ['"]@\/([^'"]+)['"]/g, (_match, specifier: string) => {
      for (const suffix of ['', '.ts']) {
        const path = resolve(sourceRoot, `${specifier}${suffix}`)
        if (existsSync(path)) return `from '${pathToFileURL(path).href}'`
      }
      throw new Error(specifier)
    })
  return `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
}
async function component(name: string) { return (await import(await componentUrl(name))).default }
const input = (product = 'jm') => ({ meta: { identity: { product, strategy: 'trend', frequency: '1d' }, as_of: '2026-09-26T15:00:00Z', snapshot_token: product + '-snapshot' } })
const output = () => ({ section: 'explanation', value: { decision_v2: { cdv2: {
  formula_version: 'test', as_of: '2026-09-24T07:00:00Z', total: 78, action: '参考持有', resonance: 'R4', mismatch: null, mismatch_age: -1,
  trend_bias: 'bullish', oscillation_bias: 'bullish', reference_exposure_range: '0–50%', missing_roles: ['trend_m60','oscillation_m60'], scores: {}, deductions: {}, cert_extra: 0, extra_sources: {}, volatility_pct: null,
  facts: ['trend_day','oscillation_day','trend_week','oscillation_week','trend_m60','oscillation_m60'].map(role => ({ role, state: 'hold', status: role.endsWith('m60') ? 'unavailable' : 'ready', age: role.endsWith('day') ? 0 : 2, frequency: role.endsWith('week') ? '1w' : '1d', bar_end: '2026-09-24T07:00:00Z', physical_contract: 'JM2701', segment_id:'owner', reason: null })),
}, prices: null } } })

test('daily/weekly card preserves state tooltips and retry while removing the audit and refresh controls', async () => {
  const Panel = await component('newow/NewowDecisionV2Panel')
  const response = ref(input())
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Panel, { response: response.value }) }))
  app.mount(root)
  assert.match(nodeText(root), /正在读取同一快照/)
  assert.equal(mock.calls.length, 1)
  const button = () => findNode(root, n => n.type === 'button' && nodeText(n) === '重试')!
  assert.equal(mock.calls[0].request.snapshotToken, undefined)
  mock.calls[0].resolve(output())
  await nextTick(); await nextTick()
  const states = findNode(root, n => n.props['aria-label'] === '日周小时策略状态与信号年龄')!
  assert.match(nodeText(states), /周线 持股.*日线 持股.*60分 状态不可用/)
  assert.equal(findNodes(states, n => n.props.class === 'composite-chip').length, 6)
  assert.equal(findNode(root, n => n.props['aria-label'] === '综合决策来源与诊断'), undefined)
  assert.equal(findNode(root, n => n.props['aria-label'] === '刷新综合决策'), undefined)
  assert.doesNotMatch(nodeText(root), /数据来源、信号计龄与参考强度/)
  assert.ok(findNode(states, n => n.props.title === '2 根周K'))
  response.value = { ...input(), value: { bars: [] } } as any
  await nextTick()
  assert.equal(mock.calls.length, 1, 'same snapshot chart paging must not trigger another composite read')
  const reasons = findNode(root, n => n.props['aria-label'] === '共振与错配依据')!
  assert.match(nodeText(reasons), /趋势与震荡三周期同向，噪声正交验证通过/)
  response.value = input('cu')
  await nextTick()
  assert.doesNotMatch(nodeText(root), /78\s*分/)
  mock.calls[1].reject(new mock.NewowProductRequestError('NEWOW_RESOURCE_BUSY','busy'))
  await nextTick(); await nextTick()
  assert.match(nodeText(root), /图表仍在计算/)
  ;(button().props.onClick as Function)()
  response.value = input('rb')
  await nextTick()
  assert.equal(mock.calls[2].options.signal.aborted, true)
  assert.equal(mock.calls[3].request.identity.product, 'rb')
  mock.calls[2].resolve(output())
  await nextTick(); await nextTick()
  assert.doesNotMatch(nodeText(root), /78\s*分/)
  app.unmount()
})

test('composite card keeps compact action header and places scores inside independently folded evidence', async () => {
  const stored = new Map<string,string>()
  Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{getItem:(k:string)=>stored.get(k)??null,setItem:(k:string,v:string)=>stored.set(k,v)}})
  const Panel = await component('newow/NewowDecisionV2Panel')
  const root = element('root'), response = ref(input('cu')), before = mock.calls.length
  const renderer = createRenderer(nodeOperations())
  const app = renderer.createApp(defineComponent({setup:()=>()=>h(Panel,{response:response.value})}))
  app.mount(root)
  const payload=output()
  Object.assign(payload.value.decision_v2.cdv2, { total:65, action:'回补窗口·分批建仓', action_code:'MM4', resonance:'R2', mismatch:'MM4', mismatch_age:0,
    scores:{trend:24,oscillation:22,resonance:10,direction:12,volatility:-3}, certainty_cap:50,resonance_cap:30,reference_exposure_cap:30,reference_exposure_range:'10%–30%',volatility_pct:'2.5',volatility_level:'mid',
    trend_state:{week:'up',day:'up',m60:'unknown'}, oscillation_state:{week:'holding',day:'cleared',m60:'idle'},
    presentation:{version:'guiyi_cdv2_daily_weekly_hourly_presentation_v1',scope:'daily_weekly_hourly',advice:'趋势最新一根上穿 MA10，观察回补。',first_action:{rule_token:'daily_oscillation_cleared',level:'warn',title:'震荡日线已清仓 · 趋势建仓',detail:'等待回补信号。',source_formula_version:'first-action'}} })
  mock.calls[before].resolve(payload); await nextTick(); await nextTick()
  const header=()=>findNode(root,n=>n.props['aria-label']==='展开综合决策'||n.props['aria-label']==='收起综合决策')!
  const body=findNode(root,n=>n.props.class==='decision-v2__body')!
  assert.equal(header().props['aria-expanded'],false)
  assert.equal(body.style.display,'none')
  assert.ok(findNode(body,n=>n.props['aria-label']==='页面决策口径'),'period choice is inside the hidden body')
  assert.match(nodeText(header()),/综合决策.*建仓/)
  ;(header().props.onClick as Function)(); await nextTick()
  assert.equal(header().props['aria-expanded'],true); assert.notEqual(body.style.display,'none')
  assert.equal(stored.get('guiyi_newow_composite_collapsed'),undefined)
  const scores=findNode(root,n=>n.props['aria-label']==='综合决策五项评分')!
  assert.equal(findNodes(scores,n=>String(n.props.class).includes('decision-v2__score')).length,5)
  assert.match(nodeText(scores),/24.*趋势一致.*22.*震荡确认.*10.*共振.*12.*方向拐点.*-3.*波动折损/)
  assert.match(nodeText(root),/错配期·趋势转多.*趋势已转多.*最新一根.*10%–30%/)
  const evidence=()=>findNode(root,n=>n.props['aria-label']==='展开综合依据'||n.props['aria-label']==='收起综合依据')!
  const details=findNode(root,n=>n.props.class==='decision-v2__evidence')!
  assert.equal(evidence().props['aria-expanded'],false); assert.equal(details.style.display,'none')
  ;(evidence().props.onClick as Function)(); await nextTick()
  assert.equal(evidence().props['aria-expanded'],true)
  assert.match(nodeText(details),/2.5%/)
  response.value=input('rb'); await nextTick()
  assert.equal(header().props['aria-expanded'],false, 'new identity always collapses the composite')
  assert.doesNotMatch(nodeText(root),/65 分|错配 MM4|回补窗口/)
  ;(header().props.onClick as Function)(); await nextTick(); app.unmount()
  const second=element('root'), app2=renderer.createApp(defineComponent({setup:()=>()=>h(Panel,{response:input('al')})}))
  app2.mount(second)
  assert.equal(findNode(second,n=>n.props['aria-label']==='展开综合决策')!.props['aria-expanded'],false)
  app2.unmount(); delete (globalThis as any).localStorage
})

test('status card has independent folding, preference restore, explanatory expansion and oscillation facts', async () => {
  const Card = await component('newow/NewowStatusCard')
  const stored = new Map<string,string>()
  Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{getItem:(k:string)=>stored.get(k)??null,setItem:(k:string,v:string)=>stored.set(k,v)}})
  const payload = output().value.decision_v2
  const decision = ref(payload), strategy=ref('trend')
  const root=element('root')
  const renderer=createRenderer(nodeOperations())
  const app=renderer.createApp(defineComponent({setup:()=>()=>h(Card,{decision:decision.value,strategy:strategy.value,loading:false,error:''})}))
  app.mount(root)
  const header=()=>findNode(root,n=>n.props.class==='newow-status-card__header')!
  assert.equal(header().props['aria-expanded'],true)
  assert.match(nodeText(root),/上涨趋势/)
  ;(header().props.onClick as Function)(); await nextTick()
  assert.equal(header().props['aria-expanded'],false)
  assert.equal(stored.get('guiyi_newow_status_card_collapsed'),'1')
  const explain=()=>findNode(root,n=>n.type==='button'&&typeof n.props.class==='string'&&n.props.class.startsWith('newow-status-card__explanation'))!
  ;(header().props.onClick as Function)(); await nextTick()
  ;(explain().props.onClick as Function)(); await nextTick()
  assert.equal(explain().props['aria-expanded'],true)
  strategy.value='oscillation'; await nextTick()
  assert.equal(explain().props['aria-expanded'],false)
  assert.match(nodeText(root),/多周期感知.*日周小时策略状态/)
  const periodRows=findNodes(root,n=>n.props.class==='newow-status-card__period')
  assert.equal(periodRows.length,3)
  assert.match(nodeText(root),/立场与综合卡共享所选口径/)
  ;(header().props.onClick as Function)(); await nextTick(); app.unmount()
  const second=element('root'), app2=renderer.createApp(defineComponent({setup:()=>()=>h(Card,{decision:null,strategy:'trend',loading:false,error:'读取失败'})}))
  app2.mount(second)
  assert.equal(findNode(second,n=>n.props.class==='newow-status-card__header')!.props['aria-expanded'],false)
  assert.doesNotMatch(nodeText(second),/上涨趋势/)
  app2.unmount(); delete (globalThis as any).localStorage
})

interface TestNode { type: string; props: Record<string, unknown>; parent: TestNode | null; children: TestNode[]; text: string; style: Record<string,unknown> }
function element(type: string): TestNode { return { type, props: {}, parent: null, children: [], text: '', style:{} } }
function findNode(node: TestNode, match: (candidate: TestNode) => boolean): TestNode | undefined {
  if (match(node)) return node
  for (const child of node.children) { const found = findNode(child, match); if (found) return found }
  return undefined
}
function findNodes(node: TestNode, match: (candidate: TestNode) => boolean): TestNode[] {
  return [match(node) ? node : null, ...node.children.flatMap((child) => findNodes(child, match))].filter((item): item is TestNode => item !== null)
}
function nodeText(node: TestNode): string { return [node.text, ...node.children.map(nodeText)].join(' ') }
function nodeOperations() {
  return {
    patchProp(node: TestNode, key: string, _previous: unknown, next: unknown) { node.props[key] = next },
    insert(child: TestNode, parent: TestNode, anchor: TestNode | null = null) { if (child.parent) child.parent.children = child.parent.children.filter(node => node !== child); child.parent = parent; const index = anchor === null ? -1 : parent.children.indexOf(anchor); if (index < 0) parent.children.push(child); else parent.children.splice(index, 0, child) },
    remove(child: TestNode) { if (child.parent === null) return; child.parent.children = child.parent.children.filter((item) => item !== child); child.parent = null },
    createElement: (type: string) => element(type), createText(text: string) { const node = element('#text'); node.text = text; return node }, createComment(text: string) { const node = element('#comment'); node.text = text; return node },
    setText(node: TestNode, text: string) { node.text = text }, setElementText(node: TestNode, text: string) { node.text = text; node.children = [] },
    parentNode(node: TestNode) { return node.parent }, nextSibling(node: TestNode) { if (node.parent === null) return null; const index = node.parent.children.indexOf(node); return node.parent.children[index + 1] ?? null }, querySelector() { return null }, setScopeId() {}, insertStaticContent() { return [element('#static'), element('#static')] as const },
  }
}

test('daily weekly path reuses decision snapshot and folds independently with explicit source prices', async () => {
  const Panel = await component('newow/NewowDecisionV2Panel')
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Panel, { response: input() }) }))
  const before = mock.calls.length
  app.mount(root)
  const payload = output() as any
  const price = (raw: string, frequency: string, category: string) => ({ raw,frequency,source_category:category,bar_end:'2026-09-24T07:00:00Z',physical_contract:'JM2701',segment_id:'owner',calculation_segment_id:frequency+'-calc',source_identity:'source' })
  payload.value.decision_v2.daily_weekly_path = {version:'guiyi_daily_weekly_path_v3',page_parity:true,executable:false,periods:[],history:{version:'guiyi_futures_historical_path_v1',reference_policy:'ordinary',page_parity:false,status:'ready',reason:null,holding:true,current:'110',target:'120',cost:'100',buys:[{date:'2026-09-01',price:'100'},{date:'2026-09-15',price:'105'}],sells:[{date:'2026-09-05',price:'120'}],background:[{start:'2026-09-01',end:'2026-09-24',state:'hold'}],eta:{status:'ready',reason:null,base:5,remain:2.5,elapsed:10,samples:2,ratio:0.5,date:null,date_status:'unavailable',date_reason:'CALENDAR_PROOF_UNAVAILABLE',date_source:null,date_limited:false,overdue:true,unit:'个交易日'},source:{frequency:'1d',as_of:'2026-09-24T07:00:00Z'}}}
  mock.calls[before].resolve(payload)
  await nextTick(); await nextTick()
  const section = findNode(root,n=>n.props['aria-label']==='历史波段路径：页面参考，不可执行')!
  const toggle = findNode(section,n=>n.type==='button')!
  assert.equal(toggle.props['aria-expanded'],true)
  ;(toggle.props.onClick as Function)()
  await nextTick()
  assert.equal(toggle.props['aria-expanded'],false)
  assert.equal(mock.calls.length,before+1)
  assert.match(nodeText(section),/约 2.50 个交易日/)
  assert.match(nodeText(section),/仅展示剩余时长，不提供预计日期/)
  assert.ok(findNodes(section,n=>n.type==='line').length>=2)
  assert.equal(findNodes(section,n=>n.type==='polygon').length,1)
  app.unmount()
})


test('hourly fact colors follow hourly states independently of daily direction', async () => {
  const Panel=await component('newow/NewowDecisionV2Panel'), root=element('root')
  const base=mock.calls.length
  const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input()})}))
  app.mount(root)
  const payload=output() as any
  payload.value.decision_v2.cdv2.trend_state={week:'up',day:'up',m60:'down'}
  payload.value.decision_v2.cdv2.oscillation_state={week:'holding',day:'holding',m60:'cleared'}
  for (const f of payload.value.decision_v2.cdv2.facts) {
    if (!f.role.startsWith('trend_')) continue
    f.last_signal = { price:'101', kind:'BUILD', bar_end:'2026-09-18T13:10:00Z' }
    if (f.role === 'trend_m60') f.last_signal_trading_day = '2026-09-21'
  }
  for (const f of payload.value.decision_v2.cdv2.facts) if(f.role.endsWith('m60')) {f.status='ready';f.state='wait';f.frequency='60m'}
  mock.calls[base].resolve(payload); await nextTick(); await nextTick()
  const states=findNode(root,n=>n.props['aria-label']==='日周小时策略状态与信号年龄')!
  const signals = findNode(root,n=>n.props.class==='composite-signal-price-row')!
  assert.match(nodeText(signals), /2026-09-21/)
  assert.doesNotMatch(nodeText(signals), /2026-09-18/)
  const rows=findNodes(states,n=>n.props.class==='composite-chip')
  const hour=rows.filter(n=>nodeText(n).includes('60分'))
  assert.equal(hour.length,2)
  assert.ok(hour.every(n=>n.props.style.color==='#34c759'))
  assert.ok(rows.filter(n=>nodeText(n).includes('日线')).every(n=>n.props.style.color==='#ff3b30'))
  app.unmount()
})

test('current capability binds daily weekly hourly decisions to the exact chart cutoff', async () => {
  const Panel = await component('newow/NewowDecisionV2Panel')
  for (const frequency of ['1d', '1w', '60m']) {
    for (const asOf of ['2026-10-08T07:00:00Z', '2026-09-01T07:00:00Z']) {
      const response = { ...input('rb'), meta: { ...input('rb').meta,
        identity: { product: 'rb', strategy: 'trend', frequency }, as_of: asOf } }
      const before = mock.calls.length
      const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Panel, {
        response, latestCompletedFrequencies: ['1d', '1w', '60m'],
      }) }))
      app.mount(element('root'))
      assert.equal(mock.calls[before].request.asOf, asOf)
      assert.equal(mock.calls[before].request.snapshotToken, 'rb-snapshot')
      assert.equal(mock.calls[before].request.decisionV2, true)
      app.unmount()
    }
  }
})

test('legacy capability and short-minute background keep the frozen cutoff and discard later tokens', async () => {
  const Panel = await component('newow/NewowDecisionV2Panel')
  for (const frequency of ['1d', '1w', '60m', '5m', '15m', '30m']) {
    const before = mock.calls.length
    const response = { ...input(), meta: { ...input().meta, identity: { product: 'jm', strategy: 'trend', frequency } } }
    const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Panel, {
      response, latestCompletedFrequencies: ['5m', '15m', '30m'].includes(frequency) ? ['1d', '1w', '60m'] : undefined,
    }) }))
    app.mount(element('root'))
    assert.equal(mock.calls[before].request.asOf, '2026-09-24T07:00:00.000001Z')
    assert.equal(mock.calls[before].request.snapshotToken, undefined)
    app.unmount()
  }
})

test('capability cutoff change cancels the old historical decision before loading the chart snapshot', async () => {
  const Panel = await component('newow/NewowDecisionV2Panel')
  const latest = ref<string[] | undefined>(undefined), before = mock.calls.length, root = element('root')
  const app = createRenderer(nodeOperations()).createApp(defineComponent({ setup: () => () => h(Panel, {
    response: input('rb'), latestCompletedFrequencies: latest.value,
  }) }))
  app.mount(root)
  assert.equal(mock.calls[before].request.asOf, '2026-09-24T07:00:00.000001Z')
  latest.value = ['1d', '1w', '60m']; await nextTick()
  assert.equal(mock.calls[before].options.signal.aborted, true)
  assert.equal(mock.calls[before + 1].request.asOf, input('rb').meta.as_of)
  assert.equal(mock.calls[before + 1].request.snapshotToken, 'rb-snapshot')
  mock.calls[before].resolve(output()); await nextTick(); await nextTick()
  assert.doesNotMatch(nodeText(root), /78\s*分/)
  app.unmount()
})

test('basis toggles drive composite action and status stance from one completed pair', async () => {
 const Panel=await component('newow/NewowDecisionV2Panel'),root=element('root'),before=mock.calls.length
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input('rb')})}));app.mount(root)
 const value=output(); value.value.decision_v2.cdv2.missing_roles=[]
 for(const f of value.value.decision_v2.cdv2.facts){f.status='ready';f.frequency=f.role.endsWith('week')?'1w':f.role.endsWith('m60')?'60m':'1d';if(f.role==='trend_m60')f.state='sell'}
 mock.calls[before].resolve(value);await nextTick();await nextTick()
 const week=findNode(root,n=>n.props['aria-label']==='周线口径')!,day=findNode(root,n=>n.props['aria-label']==='日线口径')!
 assert.ok(week);assert.ok(day);assert.match(nodeText(root),/积极做多/)
 ;(day.props.onClick as Function)();await nextTick()
 const header=findNode(root,n=>n.props['aria-label']==='展开综合决策'||n.props['aria-label']==='收起综合决策')!
 assert.match(nodeText(header),/等待/);assert.match(nodeText(root),/谨慎持仓/);assert.match(nodeText(root),/周期错配/)
 assert.equal(mock.calls.length,before+1,'basis switches presentation without another data read')
 app.unmount()
})

 test('daily basis suppresses opposite weekly legacy action text and dual rejects unready partner',async()=>{
 const Panel=await component('newow/NewowDecisionV2Panel'),root=element('root'),before=mock.calls.length
 const settings=ref({displayStrategy:'trend',dominantReady:false,dominantAsOf:'2026-09-24T07:00:00Z'})
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input('rb'),...settings.value})}));app.mount(root)
 const payload=output();payload.value.decision_v2.cdv2.trend_state={week:'down',day:'up',m60:'up'} as any
 for(const f of payload.value.decision_v2.cdv2.facts){f.status='ready';f.frequency=f.role.endsWith('week')?'1w':f.role.endsWith('m60')?'60m':'1d';if(f.role==='trend_week')f.state='sell'}
 mock.calls[before].resolve(payload);await nextTick();await nextTick()
 ;(findNode(root,n=>n.props['aria-label']==='日线口径')!.props.onClick as Function)();await nextTick()
 assert.match(nodeText(root),/积极做多/);assert.equal(findNode(root,n=>n.props.class==='decision-v2__interpretation'),undefined)
 settings.value={...settings.value,displayStrategy:'dual'};await nextTick(); mock.calls.at(-1)!.resolve(payload);await nextTick();await nextTick()
 assert.match(nodeText(root),/所选口径不可用/);app.unmount()
 })

test('both cards stay visible without settings and collapsing does not reload facts', async () => {
 const Panel=await component('newow/NewowDecisionV2Panel'), root=element('root'), before=mock.calls.length
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input('rb')})}));app.mount(root)
 const shell=findNode(root,n=>n.props['data-testid']==='composite-card-surface')!
 const status=findNode(root,n=>n.props['data-testid']==='status-card-surface')!
 assert.ok(shell); assert.notEqual(shell.style.display,'none')
 assert.ok(status); assert.notEqual(status.style.display,'none')
 assert.equal(findNode(root,n=>n.props['aria-label']==='显示综合决策卡'),undefined)
 assert.equal(findNode(root,n=>n.props['aria-label']==='显示AI状态卡'),undefined)
 const expand=findNode(root,n=>n.props['aria-label']==='展开综合决策')!
 ;(expand.props.onClick as Function)();await nextTick()
 const collapse=findNode(root,n=>n.props['aria-label']==='收起综合决策')!
 assert.ok(collapse)
 ;(collapse.props.onClick as Function)();await nextTick()
 assert.ok(findNode(root,n=>n.props['aria-label']==='展开综合决策'))
 assert.notEqual(shell.style.display,'none');assert.notEqual(status.style.display,'none')
 assert.equal(mock.calls.length,before+1,'card expansion shares the existing fact read')
 app.unmount()
})

test('path shows only the current request status and explicit sample shortage', async () => {
  const Panel = await component('newow/NewowDecisionV2Panel')
  const root = element('root')
  const response = ref(input('rb'))
  const before = mock.calls.length
  const app = createRenderer(nodeOperations()).createApp(defineComponent({
    setup: () => () => h(Panel, { response: response.value }),
  }))
  app.mount(root)
  const section = () => findNode(root, n => n.props['aria-label'] === '历史波段路径：页面参考，不可执行')!
  assert.match(nodeText(section()), /读取同一截止的历史路径/)
  response.value = input('cu')
  await nextTick()
  const pending = new mock.NewowProductRequestError('REFERENCE_UPDATE_PENDING', 'unavailable')
  mock.calls[before].reject(pending)
  await nextTick(); await nextTick()
  assert.doesNotMatch(nodeText(section()), /参考数据待更新/)
  mock.calls[before + 1].reject(pending)
  await nextTick(); await nextTick()
  assert.match(nodeText(section()), /参考数据待更新/)

  response.value = input('jm')
  await nextTick()
  const payload = output() as any
  payload.value.decision_v2.daily_weekly_path = { history: { status: 'unavailable', reason: 'SAMPLES_MISSING' } }
  mock.calls[before + 2].resolve(payload)
  await nextTick(); await nextTick()
  assert.match(nodeText(section()), /历史区间样本不足两笔/)
  assert.doesNotMatch(nodeText(section()), /参考数据待更新/)
  app.unmount()
})

test('relocated path shares decision generation and clears when switching or unmounting',async()=>{
 const Panel=await component('newow/NewowDecisionV2Panel'),root=element('root'),before=mock.calls.length,response=ref(input('rb')),contexts:any[]=[]
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:response.value,showPath:false,onPathContext:(v:any)=>contexts.push(v)})}));app.mount(root)
 assert.equal(findNode(root,n=>n.props['aria-label']==='历史波段路径：页面参考，不可执行'),undefined)
 mock.calls[before].resolve(output());await nextTick();await nextTick()
 assert.equal(contexts.at(-1).decision.cdv2.total,78);assert.equal(contexts.at(-1).loading,false)
 response.value=input('cu');await nextTick()
 assert.equal(contexts.at(-1).decision,null);assert.equal(contexts.at(-1).loading,true)
 app.unmount();assert.deepEqual(contexts.at(-1),{decision:null,loading:false,error:''})
})


test('explicit main-rise background binds request cutoff and owner; segment switches reject mismatched explanations', async () => {
 const Panel=await component('newow/NewowDecisionV2Panel'), root=element('root'), before=mock.calls.length
 const owner=ref({asOf:input().meta.as_of,physicalContract:'JM2701',segmentId:'owner'}), contexts:any[]=[]
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input(),displayStrategy:'main_rise',mainRiseBackground:true,backgroundLabel:'趋势日周背景',currentState:'持有',expectedOwner:owner.value,showPath:false,onPathContext:(v:any)=>contexts.push(v)})}))
 app.mount(root)
 assert.equal(mock.calls[before].request.asOf,owner.value.asOf)
 const first=output();first.value.decision_v2.cdv2.as_of=mock.calls[before].request.asOf
 mock.calls[before].resolve(first);await nextTick();await nextTick()
 assert.match(nodeText(root),/趋势日周背景/);assert.match(nodeText(root),/主升浪.*持有/)
 assert.equal(contexts.at(-1).decision.cdv2.total,78)
 owner.value={...owner.value,segmentId:'different'};await nextTick()
 assert.equal(contexts.at(-1).decision,null)
 const wrong=output();wrong.value.decision_v2.cdv2.as_of=mock.calls[before+1].request.asOf
 mock.calls[before+1].resolve(wrong);await nextTick();await nextTick()
 assert.equal(contexts.at(-1).decision,null);assert.match(contexts.at(-1).error,/快照不一致/)
 app.unmount()
})

test('quality-only shared background switches clear the old state card and validate the new calculation owner',async()=>{
 const Panel=await component('newow/NewowDecisionV2Panel'),root=element('root'),before=mock.calls.length
 const owner=ref({asOf:input().meta.as_of,physicalContract:'JM2701',segmentId:'owner',calculationSegmentId:'quality',frequency:'1d'}),contexts:any[]=[]
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input(),displayStrategy:'main_rise',mainRiseBackground:true,expectedOwner:owner.value,onPathContext:(v:any)=>contexts.push(v)})}))
 app.mount(root)
 const first=output() as any;first.value.decision_v2.cdv2.as_of=owner.value.asOf
 first.value.decision_v2.prices={current_price:{physical_contract:'JM2701',segment_id:'owner',calculation_segment_id:'quality',frequency:'1d',raw:'100',display_value:'100'},shared:{target:null,absorb:null},status_card:{target:null,absorb:null}}
 mock.calls[before].resolve(first);await nextTick();await nextTick()
 assert.ok(contexts.at(-1).decision)
 owner.value={...owner.value,calculationSegmentId:'next-quality'};await nextTick()
 assert.equal(contexts.at(-1).decision,null);assert.equal(mock.calls.length,before+2)
 mock.calls[before+1].resolve(first);await nextTick();await nextTick()
 assert.equal(contexts.at(-1).decision,null);assert.match(contexts.at(-1).error,/快照不一致/)
 app.unmount()
})

test('price proof preserves guards and visibly distinguishes a frozen background cutoff', async () => {
 const Panel=await component('newow/NewowDecisionV2Panel'), root=element('root')
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input()})}))
 app.mount(root)
 const result=output() as any
 const source={raw:'100',display_value:'100.00',frequency:'1d',bar_end:'2026-09-24T07:00:00Z',physical_contract:'JM2701',segment_id:'owner',calculation_segment_id:'calc',source_identity:'canonical',source_category:'canonical_channel',branch:'target_daily',support_cap_applied:false}
 const absorb={...source,raw:'99',display_value:'99.00',branch:'absorb_daily',support_cap_applied:true}
 result.value.decision_v2.prices={as_of:source.bar_end,formula_version:'selection',current_price:source,previous_close:{...source,bar_end:'2026-09-23T07:00:00Z'},guard_status:'verified_previous_close',shared:{target:source,absorb},status_card:{target:source,absorb}}
 mock.calls.at(-1).resolve(result); await nextTick();await nextTick();await nextTick()
 assert.match(nodeText(root),/原站私有价格逐值一致未证明/)
 assert.match(nodeText(root),/同合约前一有效日线昨收/)
 assert.match(nodeText(root),/守卫状态 verified_previous_close/)
 assert.equal(findNodes(root,n=>n.type==='p'&&nodeText(n).includes('吸筹现价上限')).length,2,'cap explanation is only for absorb rows')
 assert.equal(findNodes(root,n=>n.props.class==='source-conflict'&&nodeText(n).includes('与主图截止不同')).length,1)
 assert.equal(findNode(root,n=>n.type==='details'&&n.props.class==='price-sources')?.props.open,undefined)
 app.unmount()
})

test('one source disclosure contains both main chart and decision price evidence', async () => {
 const Panel=await component('newow/NewowDecisionV2Panel'), root=element('root')
 const chartSources=[{label:'主图当前周期通道 · 目标',available:false,reason:'主图窗口缺少来源',source:null}]
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input(),chartSources})}))
 app.mount(root)
 mock.calls.at(-1).resolve(output()); await nextTick();await nextTick()
 const disclosures=findNodes(root,n=>n.type==='details'&&n.props.class==='price-sources')
 assert.equal(disclosures.length,1)
 assert.match(nodeText(disclosures[0]),/主图当前周期通道 · 目标/)
 assert.match(nodeText(disclosures[0]),/跨周期共享选择 · 目标/)
 assert.match(nodeText(disclosures[0]),/状态卡价格 · 吸筹/)
 app.unmount()
})

for (const frequency of ['1d', '1w']) {
 test(`pending ${frequency} snapshot preserves cutoff and partial roles without a current claim`, async () => {
  const Panel = await component('newow/NewowDecisionV2Panel'), root = element('root'), before = mock.calls.length
  const cutoff = '2026-10-20T07:00:00.000001Z'
  const response = { ...input('fu'), snapshotContext: { frequency, as_of: cutoff, freshness: 'pending_update' } }
  response.meta = { ...response.meta, as_of: cutoff, identity: { ...response.meta.identity, frequency } }
  const contexts: any[] = []
  const app = createRenderer(nodeOperations()).createApp(defineComponent({setup: () => () => h(Panel, {
    response, historical: true, onPathContext: value => contexts.push(value),
  })}))
  app.mount(root)
  assert.equal(mock.calls[before].request.asOf, cutoff, 'verified cutoff must not fall back to a frozen research date')
  assert.equal(mock.calls[before].request.snapshotToken, 'fu-snapshot')
  const notice = findNode(root, n => n.props['aria-label'] === '判断快照时间')!
  assert.equal(notice, undefined, 'owner removed the snapshot sentence from this panel')
  const value = output()
  value.value.decision_v2.cdv2.as_of = cutoff
  mock.calls[before].resolve(value)
  await nextTick(); await nextTick()
  assert.ok(findNode(root, n => n.props['aria-label'] === '日周状态摘要'))
  assert.match(nodeText(root), /60分钟趋势.*状态不可用/)
  assert.match(nodeText(findNode(root, n => n.props['aria-label'] === '日周小时策略状态与信号年龄')!), /日线 持股/)
  assert.deepEqual(contexts.at(-1).decision, value.value.decision_v2)
  app.unmount()
 })
}

test('missing physical warmup is explained as data unavailability rather than a snapshot conflict', async () => {
 const Panel=await component('newow/NewowDecisionV2Panel'), root=element('root')
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input('fu')})}))
 app.mount(root)
 const message='同合约预热历史缺失（fu · FU2701 · 1d），缺失 190 根。请检查数据。'
 mock.calls.at(-1).reject(new mock.NewowProductRequestError('NEWOW_DATA_UNAVAILABLE','unavailable',{message}))
 await nextTick(); await nextTick()
 assert.match(nodeText(root), /同合约预热历史缺失.*FU2701.*190/)
 assert.doesNotMatch(nodeText(root), /快照不一致/)
 assert.ok(findNode(root,n=>n.props['aria-label']==='日周状态摘要'))
 app.unmount()
})

test('workspace mounts the real decision and status cards for a verified pending historical chart', async () => {
 const source=readFileSync(new URL('../src/components/market/detail/newow/NewowProductWorkspace.vue',import.meta.url),'utf8')
 const tag=source.match(/<NewowDecisionV2Panel[^>]*:response="chartResponse"[^>]*\/>/)?.[0]
 assert.ok(tag)
 const compiled=compileTemplate({source:tag,filename:'workspace-decision.vue',id:'workspace-decision'})
 assert.deepEqual(compiled.errors,[])
 const code=compiled.code.replace(/from ["']vue["']/g,`from '${import.meta.resolve('vue')}'`)
 const {render}=await import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`)
 const Panel=await component('newow/NewowDecisionV2Panel'),root=element('root'),before=mock.calls.length
 const response={...input('fu'),value:{bars:[]},snapshotContext:{frequency:'1d',freshness:'pending_update'}}
 const context={chartResponse:response,loader:{currentChartWindow:{value:false},historicalChartWindow:{value:true}},
  selectedStrategy:'trend',dualMode:false,summary:{},chartPriceSources:()=>[],mainRiseOwner:null,
  decisionDominant:null,decisionDominantReady:false,capabilities:{latest_completed_frequencies:['1d']},pathContext:null}
 const app=createRenderer(nodeOperations()).createApp({render:()=>render(context,[])})
 app.component('NewowDecisionV2Panel',Panel);app.mount(root)
 assert.equal(mock.calls.length,before+1,'publication lag must not prevent the dependent decision read')
 assert.equal(findNode(root,n=>n.props['aria-label']==='判断快照时间'),undefined)
 assert.ok(findNode(root,n=>n.props['aria-label']==='日周状态摘要'))
 mock.calls[before].resolve(output());await nextTick();await nextTick()
 assert.match(nodeText(root),/周:持有.*日:持有/)
 app.unmount()
})

test('main-rise hides the basis action and chain, and retains the source fallback conclusion', async () => {
 const Panel=await component('newow/NewowDecisionV2Panel'),root=element('root'),before=mock.calls.length
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{response:input(),displayStrategy:'main_rise'})}))
 app.mount(root);mock.calls[before].resolve(output());await nextTick();await nextTick()
 assert.equal(findNode(root,n=>n.props.class==='composite-action-word'),undefined)
 assert.equal(findNode(root,n=>n.props['aria-label']==='三周期口径链'),undefined)
 const conclusion=findNode(root,n=>String(n.props.class).includes('composite-decision-card'))!
 assert.ok(conclusion);assert.match(nodeText(conclusion),/参考持有/)
 app.unmount()
})


import { renderToString } from 'vue/server-renderer'
import { checkedAuxiliary } from '../src/utils/newowAuxiliaryReference.ts'

test('auxiliary component renders confirmed and tentative evidence, rejects stale pivots and rolls', async () => {
  const Panel = await component('newow/NewowAuxiliaryReference')
  const owner = { physical_contract:'AG2706', segment_id:'s', calculation_segment_id:'c' }
  const rows = Array.from({length:20}, (_,i) => ({ ...owner, bar_end:new Date(Date.UTC(2026,10,i+1)).toISOString(),
    completed:true, observation_eligible:true, high:'200', low:'100', close:i === 18 ? '200' : i === 19 ? '150' : '100' }))
  const pivot = (index,kind,confirmation=null) => ({index,kind,price:rows[index].close,bar_end:rows[index].bar_end,confirmed_at:confirmation})
  const first = pivot(0,'low'), peak = pivot(18,'high',rows[19].bar_end), end = pivot(19,'low')
  const value = { ...owner, bar_end:end.bar_end, version:'newow_aux_3544_v1', price_source:'completed_close',
    frequency:'1d', page_kernel_parity:true, page_parity:false, executable:false, count:20,
    fibonacci:{reason:null, range_source:'high_low_10', current:'150', low:'100', high:'200', levels:['138.2','150','161.8'], position:'50',near:1,zone:2},
    waves:{ reason:null, leg_count:2, tentative:end, legs:[
      {label:'1',start:first,end:peak,direction:'up',change_pct:'100'},
      {label:'2',start:peak,end,direction:'down',change_pct:'-25'}] } }
  assert.equal(checkedAuxiliary(value,rows,'1d'),value)
  const html = await renderToString(h(Panel,{value}))
  for (const text of ['50.00%', '接近', '暂定谷', '确认于', '-25.00%', '可重绘']) assert.ok(html.includes(text), text)
  assert.equal(checkedAuxiliary(value,rows,'60m'),null)
  assert.equal(checkedAuxiliary({...value,executable:true},rows,'1d'),null)
  assert.equal(checkedAuxiliary({...value,segment_id:'old'},rows,'1d'),null)
  peak.confirmed_at = peak.bar_end
  assert.equal(checkedAuxiliary(value,rows,'1d'),null)
  peak.confirmed_at = end.bar_end
  rows[10].observation_eligible = false
  assert.equal(checkedAuxiliary(value,rows,'1d'),null)
})

test('workstation shows guarded five sections and keeps main rise independent', async () => {
  const Panel = await component('newow/NewowPublicStatusPanels')
  const d = output().value.decision_v2
  d.cdv2.cert_extra = -3
  d.cdv2.deductions = {care:-3,j_reduce:0,tent:0}
  const as_of = d.cdv2.as_of
  const owner = { physical_contract:'JM2701',segment_id:'owner',calculation_segment_id:'c' }
  const bar = { ...owner,bar_end:as_of, completed:true, observation_eligible:true }
  const chart = { meta:{identity:{product:'jm',frequency:'1d',strategy:'trend'},as_of}, value:{bars:[bar],frames:[],actions:[]} }
  const study = { ...owner, bar_end:as_of, strategy:'dual_fusion', closed:[], entry:null,
    risk_hits:[{label:'逃顶',ago:2,day:'2026-09-22',end:as_of}] }
  const props = {workstation:true,decision:d,chart,study,strategy:'dual_fusion',dominant:'trend',dominantReady:true,dominantAsOf:as_of}
  const html = await renderToString(h(Panel,props))
  for(const text of ['局面定性','判定依据','执行方案','风险与例外','辅助参考','改变条件','建仓否决生效','2 根前','额外调整 -3 分']) assert.ok(html.includes(text),text)
  d.main_rise_facts = d.cdv2.facts.slice(0,3)
  const main = await renderToString(h(Panel,{...props,strategy:'main_rise'}))
  assert.match(main,/主升浪与跨策略背景/)
  assert.doesNotMatch(main,/建仓否决生效|综合决策口径/)
})

test('path keeps 60m reference facts visible when historical points are insufficient', async () => {
  const Panel = await component('newow/NewowDailyWeeklyPath')
  const path = { history:{status:'unavailable',reason:'TRADE_SAMPLES_MISSING'},
    periods:[{frequency:'60m',state:'hold',status:'ready',cost:{raw:'120'},target:{raw:'150'},stop_reason:'EVIDENCE_REQUIRED'}] }
  const html = await renderToString(h(Panel,{decision:{daily_weekly_path:path}, loading:false,error:''}))
  for (const text of ['60分','120.00','150.00','止损价缺少','至少需要两个参考建仓点']) assert.ok(html.includes(text),text)
})
