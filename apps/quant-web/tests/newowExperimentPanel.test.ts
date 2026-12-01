import assert from 'node:assert/strict'
import test from 'node:test'
import {readFileSync} from 'node:fs'
import {fileURLToPath,pathToFileURL} from 'node:url'
import {resolve} from 'node:path'
import {compileScript,parse} from '@vue/compiler-sfc'
import ts from 'typescript'
import {createRenderer,defineComponent,h,nextTick,ref} from 'vue'
const mockUrl=`data:text/javascript;base64,${Buffer.from(`export const calls=[],history=[];export function getNewowExperimentHistory(request,panel,signal){return new Promise((resolve,reject)=>history.push({request,panel,signal,resolve,reject}))};export function getNewowExperiment(request,signal){return new Promise((resolve,reject)=>calls.push({request,signal,resolve,reject}))}`).toString('base64')}`
const mock=await import(mockUrl)
const chartUrl=`data:text/javascript;base64,${Buffer.from(`export const prices=new Set(),series=[],charts=[];export const CandlestickSeries={type:'Candlestick'},HistogramSeries={type:'Histogram'},LineSeries={type:'Line'};export function createSeriesMarkers(){return {setMarkers(){}}};export function createChart(container,options){let range=null,rangeListener=null,cursorListener=null,hasData=false;const activeSeries=new Set(),primitives=new Set();const scale={fitContent(){},timeToCoordinate(t){return 100},getVisibleLogicalRange(){return null},getVisibleRange(){return range},setVisibleRange(value){if(!hasData)throw Error('cannot project range without bars');if(api.deferRange){api.pendingRange=value;return}range=api.clampRange??value;rangeListener?.()},subscribeVisibleLogicalRangeChange(fn){rangeListener=fn},unsubscribeVisibleLogicalRangeChange(fn){if(rangeListener===fn)rangeListener=null}};const api={options,resources(){return {series:activeSeries.size,primitives:primitives.size,range:Boolean(rangeListener),cursor:Boolean(cursorListener)}},flushRange(){if(api.pendingRange){range=api.clampRange??api.pendingRange;api.pendingRange=null;rangeListener?.()}},emitRange(value){range=value;rangeListener?.()},emitCursor(time){cursorListener?.({time})},setCrosshairPosition(value,time){api.cursor=time},clearCrosshairPosition(){api.cursor=null},subscribeCrosshairMove(fn){cursorListener=fn},unsubscribeCrosshairMove(fn){if(cursorListener===fn)cursorListener=null},resize(){},priceScale(){return {applyOptions(){}}},panes(){return [{setStretchFactor(){}},{setStretchFactor(){}}]},addSeries(definition,options,pane){const record={definition,options,pane,data:[]};series.push(record);const item={priceScale(){return {applyOptions(){}}},attachPrimitive(primitive){primitives.add(primitive)},detachPrimitive(primitive){primitives.delete(primitive)},setData(data){record.data=data;hasData=data.length>0},priceToCoordinate(price){return 220-price/2},createPriceLine(options){const line={...options};prices.add(line);return line},removePriceLine(line){prices.delete(line)}};activeSeries.add(item);return item},removeSeries(item){activeSeries.delete(item)},timeScale(){return {fitContent(){},timeToCoordinate(t){return (typeof t==='number'?t:Date.UTC(t.year,t.month-1,t.day)/1000)%200+100},getVisibleLogicalRange(){return null},subscribeVisibleLogicalRangeChange(){}}},applyOptions(){},remove(){prices.clear()}};api.timeScale=()=>scale;charts.push(api);return api}`).toString('base64')}`
const chartMock=await import(chartUrl)
async function compiledModule(url:URL):Promise<string>{
 const source=readFileSync(url,'utf8'),compiled=compileScript(parse(source,{filename:url.pathname}).descriptor,{id:'experiment',inlineTemplate:true})
 const root=fileURLToPath(new URL('../src/',import.meta.url))
 let code=ts.transpileModule(compiled.content,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}}).outputText.replace(/from ['"]vue['"]/g,`from '${import.meta.resolve('vue')}'`).replace(/from ['"]lightweight-charts['"]/g,`from '${chartUrl}'`).replace(/from ['"]@guiyi\/quant-chart['"]/g,`from '${import.meta.resolve('@guiyi/quant-chart')}'`).replace(/from ['"]@\/api\/newowExperiments['"]/g,`from '${mockUrl}'`).replace(/from ['"]@\/([^'"]+)['"]/g,(_m,s)=>`from '${pathToFileURL(resolve(root,s+'.ts')).href}'`)
 code=code.replace(/from ['"](\.\/[^'"]+)['"]/g,(_m,s)=>s.endsWith('.vue')?_m:`from '${new URL(s+'.ts',url).href}'`)
 for(const match of [...code.matchAll(/from ['"]([^'"]+\.vue)['"]/g)])code=code.replace(match[0],`from '${await compiledModule(new URL(match[1]!,url))}'`)
 return `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
}
async function component(){return (await import(await compiledModule(new URL('../src/components/market/detail/newow/NewowExperimentPanel.vue',import.meta.url)))).default}
interface TestNode { type: string; props: Record<string, unknown>; parent: TestNode | null; children: TestNode[]; text: string }
function element(type: string): TestNode { return { type, props: {}, parent: null, children: [], text: '', clientWidth:800, addEventListener(){}, get options(){return this.children.filter(x=>x.type==='option')}, multiple:false } as TestNode }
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


const flush=async()=>{await nextTick();await nextTick();await nextTick()}
test('mounted panel clears old facts on kind switch and ignores late requests after switch/unmount',async()=>{globalThis.ResizeObserver=class{observe(){}disconnect(){}} as any;const Panel=await component();const root=element('root'),kind=ref('osc-test'),base=mock.calls.length;const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{product:'rb',frequency:'1d',kind:kind.value,asOf:'2026-10-08T07:00:00Z'})}));app.mount(root);await flush();assert.match(nodeText(root),/正在读取实验策略/);kind.value='osc-test4';await flush();assert.equal(mock.calls[base].signal.aborted,true);mock.calls[base].resolve({segments:[],bars:[],markers:[],readiness:{status:'READY'},formula_version:'stale',as_of:'2026-10-08T07:00:00Z'});await flush();assert.doesNotMatch(nodeText(root),/stale/);mock.calls[base+1].resolve({segments:[],bars:[],markers:[],readiness:{status:'DATA_INSUFFICIENT'},formula_version:'fresh',as_of:'2026-10-08T07:00:00Z'});await flush();assert.match(nodeText(root),/数据不足/);assert.match(nodeText(root),/fresh/);kind.value='osc-test2';await flush();assert.doesNotMatch(nodeText(root),/fresh/);app.unmount();assert.equal(mock.calls[base+2].signal.aborted,true)})

test('experiment graph keeps HHV10 facts and renders independent saved overlays with test4 12% anchor',async()=>{
 globalThis.ResizeObserver=class{observe(){}disconnect(){}} as any
 const Panel=await component(),root=element('root'),kind=ref('osc-test4'),base=mock.calls.length
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{product:'rb',frequency:'1d',kind:kind.value,asOf:'2026-10-08T07:00:00Z'})}))
 app.mount(root);await flush()
 const bars=Array.from({length:20},(_,i)=>({bar_end:`2026-09-${String(i+1).padStart(2,'0')}T07:00:00Z`,trading_day:'2026-09-01',physical_contract:'RB2701',segment_id:'a',open:'100',high:String(110+i),low:'90',close:'105',channel_high:'888',channel_low:'777'}))
 mock.calls[base].resolve({bars,markers:[{bar_end:bars[1]!.bar_end,physical_contract:'RB2701',segment_id:'a',action:'BUILD',reference_price:'100',score:1}],segments:[],readiness:{status:'READY'},formula_version:'test',as_of:'2026-10-08T07:00:00Z'});await flush()
 assert.equal(findNode(root,n=>n.type==='button'&&nodeText(n).trim()==='止损参考线'),undefined)
 assert.deepEqual([...chartMock.prices].map((x:any)=>[x.price,x.color,x.title]),[[88,'#3B82F6','止损价（−12%）']])
 const channel=findNode(root,n=>n.type==='button'&&n.props['aria-label']==='唐奇安通道')!
 ;(channel.props.onClick as ()=>void)();await flush()
 assert.ok(chartMock.series.some((s:any)=>s.options?.color==='rgba(52,199,89,0.7)'&&s.data.at(-1)?.value===129))
 assert.ok(chartMock.series.some((s:any)=>s.options?.color==='#f7bb23'&&s.data.at(-1)?.value===888),'business channel stays supplied HHV10')
 kind.value='osc-test';await flush();assert.equal(chartMock.prices.size,0,'request invalidation removes old anchor')
 app.unmount()
})


test('mounted channel popup applies drafts explicitly and invokes existing analysis',async()=>{
 const Controls=(await import(await compiledModule(new URL('../src/components/market/detail/newow/NewowVisualOverlayControls.vue',import.meta.url)))).default
 const root=element('root'),preferences=ref({donchian:false,window:20,stop:false});let analysis=0
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Controls,{modelValue:preferences.value,'onUpdate:modelValue':v=>{preferences.value=v},onAnalyze:()=>analysis++})}))
 app.mount(root);await flush()
 const click=async(label:string)=>{const button=findNode(root,n=>n.type==='button'&&nodeText(n).trim()===label)!;(button.props.onClick as ()=>void)();await flush()}
 const draft=async(value:number)=>{const input=findNode(root,n=>n.type==='input')!;(input.props.onInput as (v:unknown)=>void)({target:{value:String(value)}});await flush()}
 assert.equal(findNode(root,n=>n.props.role==='dialog'),undefined)
 await click('通道');await draft(24);assert.equal(preferences.value.window,20)
 await click('关闭');assert.equal(preferences.value.window,20)
 await click('通道');await draft(121);await click('应用');assert.ok(findNode(root,n=>n.props.role==='alert'));assert.equal(preferences.value.window,20)
 await draft(24);await click('应用');assert.equal(preferences.value.window,24);assert.equal(findNode(root,n=>n.props.role==='dialog'),undefined)
 await click('通道');await click('分析最佳目标价/吸筹价周期');assert.equal(analysis,1);assert.equal(findNode(root,n=>n.props.role==='dialog'),undefined)
 app.unmount()
})


test('experiment presentation keeps model and contract identity while toggling cards and clearing shared context',async()=>{
 globalThis.ResizeObserver=class{observe(){}disconnect(){}} as any
 const Panel=await component(),root=element('root'),kind=ref('osc-test'),base=mock.calls.length,contexts:any[]=[]
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{product:'rb',frequency:'1d',kind:kind.value,asOf:'2026-10-08T07:00:00Z',onContext:(value:any)=>contexts.push(value)},{overview:()=>h('p','共同概览'),'chart-auxiliary':()=>h('p','共同副图'),path:()=>h('p','共同路径')})}))
 app.mount(root);await flush()
 const model=(price:string)=>({dates:['2025-09-01T07:00:00Z','2026-09-01T07:00:00Z'],equity:['0','10'],summary:{cum_return_percentage_points:'10',accuracy_pct:'100',max_drawdown_percentage_points:'0',trade_count:5},trades:Array.from({length:5},(_,i)=>({entry_bar_end:`2026-09-${String(i+1).padStart(2,'0')}T07:00:00Z`,exit_bar_end:`2026-09-${String(i+2).padStart(2,'0')}T07:00:00Z`,entry_reference_price:price,exit_reference_price:'110.125',return_percentage_points:'10',stop_loss:false,confirm_exit:false,force_close:false}))})
 const segment=(id:string,contract:string,status:string,price:string)=>({segment_id:id,physical_contract:contract,status,readiness:{status:'READY'},latest_state:{holding:true,entry_reference_price:price,stop_reference_price:'90',locked_target:null,confirm_reference:null},ordinary:model(price),theoretical:model('200.125')})
 const bars=['old','current'].map((id,i)=>({bar_end:`2026-09-0${i+1}T07:00:00Z`,trading_day:'2026-09-01',physical_contract:i?'RB2701':'RB2610',segment_id:id,open:'100',high:'120',low:'90',close:'110',channel_high:'120',channel_low:'90'}))
 const response={meta:{snapshot_token:'test'},as_of:'2026-10-08T07:00:00Z',formula_version:'unchanged-experiment',readiness:{status:'READY'},segments:[segment('old','RB2610','ROLLOVER_INTERRUPTED','300.125'),segment('current','RB2701','CURRENT','100.125')],bars,markers:bars.map((b,i)=>({marker_id:b.segment_id,...b,action:i?'BUILD':'CLEAR',reference_price:'100.125',score:6,stop_loss:false,confirm_exit:false}))};mock.calls[base].resolve(response);await flush()
 const cards=()=>findNodes(root,n=>n.props.class==='newow-reference__card')
 assert.equal(cards().length,3);assert.match(nodeText(cards()[0]!),/100.13/)
 assert.equal(contexts.at(-1).segmentId,'current');assert.equal(contexts.at(-1).physicalContract,'RB2701')
 assert.equal(findNodes(root,n=>n.type==='dt').length,4)
 assert.match(nodeText(findNode(root,n=>n.props.class==='newow-reference__returns-heading')!),/年化 \+?10(?:\.0+)?%/);assert.match(nodeText(root),/年化收益/);assert.doesNotMatch(nodeText(root),/6分/)
 const callout=findNode(root,n=>n.props['data-action-id']==='current')!;assert.ok(callout);assert.match(nodeText(callout),/建仓 100.13/)
 assert.equal(findNode(root,n=>n.props['data-action-id']==='old'),undefined)
 const click=async(label:string)=>{const button=findNode(root,n=>n.type==='button'&&nodeText(n).trim()===label)!;assert.ok(button,label);(button.props.onClick as ()=>void)();await flush()}
 await click('加载更多参考记录');assert.equal(cards().length,3);mock.history.at(-1).resolve({items:[...response.segments[1].ordinary.trades].reverse(),next_before:null});await flush();assert.equal(cards().length,5)
 await click('收起');assert.equal(cards().length,3)
 await click('理论值');assert.equal(cards().length,0);mock.calls[base+1].resolve(response);await flush();assert.equal(cards().length,3);assert.match(nodeText(cards()[0]!),/200.13/)
 await click('理论值');assert.equal(mock.calls.length,base+2,'repeated theoretical tab click does not reload or exit')
 const select=findNode(root,n=>n.type==='select')!;(select.props['onUpdate:modelValue'] as (value:string)=>void)('old');await flush()
 assert.equal(contexts.at(-1).segmentId,'old');assert.match(nodeText(root),/换月中断/)
 assert.ok(findNode(root,n=>n.props['data-action-id']==='old'));assert.equal(findNode(root,n=>n.props['data-action-id']==='current'),undefined)
 await click('理论值');assert.match(nodeText(cards()[0]!),/200.13/)
 await click('全部');assert.match(nodeText(cards()[0]!),/300.13/)
 assert.ok(findNode(root,n=>n.type==='details'&&nodeText(n).includes('详情与口径')))
 await click('加载更多参考记录');const pendingHistory=mock.history.at(-1)
 kind.value='osc-test4';await flush();assert.equal(pendingHistory.signal.aborted,true);assert.equal(contexts.at(-1),null);assert.equal(cards().length,0)
 pendingHistory.resolve({items:[...response.segments[0].ordinary.trades].reverse(),next_before:null});await flush();assert.equal(cards().length,0,'late old-owner history cannot populate new experiment')
 app.unmount();assert.equal(contexts.at(-1),null)
})

test('snapshot conflict clears experiment panel and exposes explicit fresh retry',async()=>{
 globalThis.ResizeObserver=class{observe(){}disconnect(){}} as any
 const Panel=await component(),root=element('root'),base=mock.calls.length
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{product:'rb',frequency:'1d',kind:'osc-test',asOf:'2026-10-08T07:00:00Z'})}))
 app.mount(root);await flush()
 const trade={entry_bar_end:'2026-09-01T07:00:00Z',exit_bar_end:'2026-09-02T07:00:00Z',entry_reference_price:'100',exit_reference_price:'110',return_percentage_points:'10',force_close:false,stop_loss:false,confirm_exit:false}
 const model={dates:[],equity:[],summary:{cum_return_percentage_points:'10',accuracy_pct:'100',max_drawdown_percentage_points:'0',trade_count:5},total_count:5,trades:[trade,trade,trade]}
 mock.calls[base].resolve({meta:{snapshot_token:'old'},segments:[{segment_id:'owner',physical_contract:'RB2701',status:'CURRENT',ordinary:model,theoretical:model}],bars:[],markers:[],readiness:{status:'READY'},formula_version:'test',as_of:'2026-10-08T07:00:00Z'});await flush()
 const more=findNode(root,n=>n.type==='button'&&nodeText(n).trim()==='加载更多参考记录')!;(more.props.onClick as ()=>void)();await flush()
 mock.history.at(-1).reject(Object.assign(new Error('changed'),{classification:'conflict',code:'NEWOW_SNAPSHOT_GENERATION_CONFLICT'}));await flush()
 assert.equal(findNodes(root,n=>n.props.class==='newow-reference__card').length,0)
 assert.match(nodeText(root),/快照已变化/)
 const retry=findNode(root,n=>n.type==='button'&&nodeText(n).trim()==='重试')!;assert.ok(retry);(retry.props.onClick as ()=>void)();await flush()
 assert.equal(mock.calls.length,base+2,'only explicit retry starts a fresh panel request')
 assert.equal(mock.calls.at(-1).request.snapshot_token,undefined)
 app.unmount()
})


test('experiment slot links viewport and cursor in both directions and revokes them on owner switch',async()=>{
 globalThis.ResizeObserver=class{observe(){}disconnect(){}} as any
 const Panel=await component(),root=element('root'),base=mock.calls.length,chartBase=chartMock.charts.length,kind=ref('osc-test')
 let bridge:any
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Panel,{product:'rb',frequency:'1d',kind:kind.value,asOf:'2026-10-08T07:00:00Z'},{'chart-auxiliary':(value:any)=>{bridge=value;return h('span','linked')}})}))
 app.mount(root);await flush()
 const bars=['2026-09-01','2026-09-02'].map(date=>({bar_end:date+'T07:00:00Z',trading_day:date,physical_contract:'RB2701',segment_id:'a',open:'100',high:'120',low:'90',close:'110',channel_high:'120',channel_low:'90'}))
 mock.calls[base].resolve({bars,markers:[],segments:[],readiness:{status:'READY'},formula_version:'test',as_of:'2026-10-08T07:00:00Z'});await flush()
 const chart=chartMock.charts[chartBase],range={from:{year:2026,month:9,day:1},to:{year:2026,month:9,day:2}}
 chart.emitRange(range);await flush();assert.deepEqual(bridge.viewport,range)
 const subRange={from:range.to,to:range.to};bridge.onViewport(subRange);await flush();assert.deepEqual(chart.timeScale().getVisibleRange(),subRange)
 chart.emitCursor(range.from);await flush();assert.deepEqual(bridge.cursor,range.from)
 bridge.onCursor(range.to);await flush();assert.deepEqual(chart.cursor,range.to)
 bridge.onCursor(null);await flush();assert.equal(chart.cursor,null)
 kind.value='osc-test2';await flush();assert.equal(bridge.viewport,null);assert.equal(bridge.cursor,null)
 chart.emitRange(range);chart.emitCursor(range.from);await flush();assert.equal(bridge.viewport,null);assert.equal(bridge.cursor,null)
 app.unmount()
})


test('shared auxiliary accepts a pending chart with a main viewport without projecting into an empty scale',async()=>{
 globalThis.ResizeObserver=class{observe(){}disconnect(){}} as any
 const Shared=(await import(await compiledModule(new URL('../src/components/market/detail/newow/NewowSharedAuxiliaryStage.vue',import.meta.url)))).default
 const root=element('root'),viewport=ref({from:'2026-09-01',to:'2026-09-02'}),cursor=ref('2026-09-01')
 const app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Shared,{chart:null,auxiliary:null,viewport:viewport.value,cursor:cursor.value})}))
 app.mount(root);await flush()
 viewport.value={from:'2026-09-02',to:'2026-09-03'};cursor.value='2026-09-02';await flush()
 app.unmount()
})


test('shared auxiliary writes newly arrived bars before viewport and suppresses clamped projection echoes',async()=>{
 globalThis.ResizeObserver=class{observe(){}disconnect(){}} as any
 const Shared=(await import(await compiledModule(new URL('../src/components/market/detail/newow/NewowSharedAuxiliaryStage.vue',import.meta.url)))).default
 const source=ref<any>(null),viewport=ref<any>(null),events:any[]=[],base=chartMock.charts.length
 const root=element('root'),app=createRenderer(nodeOperations()).createApp(defineComponent({setup:()=>()=>h(Shared,{chart:source.value,auxiliary:null,viewport:viewport.value,onViewport:(v:any)=>events.push(v)})}))
 app.mount(root);await flush()
 const chart=chartMock.charts[base],requested={from:'2026-09-01',to:'2026-09-03'},clamped={from:'2026-09-02',to:'2026-09-03'}
 assert.match(chart.options.localization.timeFormatter(1791873000),/14:30/)
 assert.equal(chart.options.height,138)
 assert.equal(chartMock.series.at(-1).pane,0,'the standalone auxiliary stays on its only native pane')
 chart.clampRange=clamped;chart.deferRange=true
 source.value={meta:{identity:{product:'rb',strategy:'oscillation',frequency:'1d'}},value:{bars:['2026-09-02','2026-09-03'].map(day=>({bar_end:day+'T07:00:00Z',trading_day:day,physical_contract:'RB2701',segment_id:'a',calculation_segment_id:'a',source_identity:'fixed',open:'100',high:'110',low:'90',close:'105',volume:1})),frames:[],actions:[],hints:[],trend_channel:null,next_before:null}}
 viewport.value=requested;await flush();chart.flushRange();await flush();assert.deepEqual(chart.timeScale().getVisibleRange(),clamped)
 assert.equal(events.length,0,'synchronous projection never feeds a clamped range back')
 chart.emitRange(clamped);await flush();assert.equal(events.length,0,'asynchronous clamped echo remains suppressed')
 const userRange={from:'2026-09-03',to:'2026-09-03'};(findNode(root,n=>n.props.class==='shared-auxiliary__canvas')!.props.onWheelCapturePassive as ()=>void)();chart.emitRange(userRange);await flush();assert.deepEqual(events,[userRange])
 app.unmount()
 assert.deepEqual(chart.resources(),{series:0,primitives:0,range:false,cursor:false})
})

test('shared auxiliary replaces only its selected primitive and revokes a mismatched owner', async () => {
  globalThis.ResizeObserver = class { observe() {} disconnect() {} } as any
  const url = new URL('../src/components/market/detail/newow/NewowSharedAuxiliaryStage.vue', import.meta.url)
  const Shared = (await import(await compiledModule(url))).default
  const meta = {
    snapshot_token: 'snapshot-a', as_of: '2026-09-02T08:00:00Z', data_revision_identity: 'revision-a',
    identity: { product: 'rb', strategy: 'oscillation', frequency: '1d' },
  }
  const bar = {
    bar_end: '2026-09-02T07:00:00Z', trading_day: '2026-09-02', physical_contract: 'RB2701',
    segment_id: 'a', calculation_segment_id: 'a', source_identity: 'fixed',
    open: '100', high: '110', low: '90', close: '105', volume: 1,
  }
  const chart = { meta, value: { bars: [bar], frames: [], actions: [], hints: [], trend_channel: null, next_before: null } }
  const layer = (component: string, data: object | null, snapshot = 'snapshot-a', segmentId = 'a', status = 'ready') => ({
    meta: { ...meta, snapshot_token: snapshot },
    value: { component, formula_version: 'fixture-formula', segments: [{ physical_contract: bar.physical_contract, segment_id: segmentId, bar_ends: [bar.bar_end], status: { status }, data }] },
  })
  const selected = ref<ReturnType<typeof layer> | null>(layer('main_force_control', { kongpan: [12], status: ['有庄控盘'], current_status: '有庄控盘' }))
  const component = ref('main_force_control')
  const startingCharts = chartMock.charts.length
  const app = createRenderer(nodeOperations()).createApp(defineComponent({
    setup: () => () => h(Shared, { chart, auxiliary: selected.value, component: component.value, lifecycle: selected.value ? 'ready' : 'loading' }),
  }))
  const root = element('root')
  app.mount(root)
  const panel = () => findNode(root, n => n.props.class === 'chart-layer-diagnostics')!
  async function showDiagnostics() {
    (panel().props.onToggle as () => void)()
    await flush()
    return nodeText(panel())
  }
  await flush()
  const native = chartMock.charts[startingCharts]
  assert.deepEqual(native.resources(), { series: 1, primitives: 1, range: true, cursor: true })

  const accepted = await showDiagnostics()
  assert.match(accepted, /newow\.main_force_control · 就绪/)
  assert.match(accepted, /fixture-formula/)
  assert.match(accepted, /revision-a/)
  assert.match(accepted, /2026-09-02T07:00:00Z/)
  assert.doesNotMatch(accepted, /2026-09-02T08:00:00Z/)

  selected.value = layer('main_force_control', { kongpan: [12], status: ['HOLD'], current_status: 'HOLD' })
  await flush()
  assert.match(await showDiagnostics(), /newow\.main_force_control · 缺少输入/)

  component.value = 'up_down_energy'
  selected.value = null
  await flush()
  assert.match(await showDiagnostics(), /newow\.up_down_energy · 加载中/)
  assert.deepEqual(native.resources(), { series: 1, primitives: 0, range: true, cursor: true })

  selected.value = layer('up_down_energy', null, 'snapshot-a', 'a', 'warming')
  await flush()
  const warming = await showDiagnostics()
  assert.match(warming, /newow\.up_down_energy · 预热中/)
  assert.match(warming, /fixture-formula/)

  selected.value = layer('up_down_energy', { var4: [2], ma10: [1] })
  await flush()
  assert.equal(chartMock.charts.length, startingCharts + 1)
  assert.deepEqual(native.resources(), { series: 1, primitives: 1, range: true, cursor: true })

  for (const [snapshot, segment] of [['snapshot-a', 'other-calculation-segment'], ['obsolete', 'a']]) {
    selected.value = layer('up_down_energy', { var4: [2], ma10: [1] }, snapshot, segment)
    await flush()
    assert.deepEqual(native.resources(), { series: 1, primitives: 0, range: true, cursor: true })
    assert.match(nodeText(root), /当前合约段的辅助指标未就绪/)
    const rejected = await showDiagnostics()
    assert.match(rejected, /newow\.up_down_energy · 来源无效/)
    assert.match(rejected, /CHART_AUXILIARY_SOURCE_INVALID/)
    assert.doesNotMatch(rejected, /fixture-formula/)
  }

  app.unmount()
  assert.deepEqual(native.resources(), { series: 0, primitives: 0, range: false, cursor: false })
})

test('experiment main draws the geometric peak at close and clears on toggle or missing calculation identity', async () => {
  globalThis.ResizeObserver = class { observe() {} disconnect() {} } as any
  const Panel = await component(), root = element('root'), base = mock.calls.length
  const kind = ref('osc-test')
  const app = createRenderer(nodeOperations()).createApp(defineComponent({
    setup: () => () => h(Panel, { product: 'rb', frequency: '1d', kind: kind.value, asOf: '2026-10-08T07:00:00Z' }),
  }))
  app.mount(root)
  await flush()
  const bars = Array.from({ length: 20 }, (_, i) => {
    const day = `2026-09-${String(i + 1).padStart(2, '0')}`
    return { bar_end: day + 'T07:00:00Z', trading_day: day, physical_contract: 'RB2701', segment_id: 's',
      calculation_segment_id: 'quality-s', open: '102', high: '114', low: '90', close: i === 0 ? '106' : '100',
      channel_high: '120', channel_low: '90' }
  })
  const response = { meta: { snapshot_token: 'fixture' }, as_of: '2026-10-08T07:00:00Z', formula_version: 'test',
    segments: [], bars, markers: [], readiness: { status: 'READY' } }
  mock.calls[base].resolve(response)
  await flush()
  const markers = () => findNodes(root, n => n.props['data-testid'] === 'experiment-caution')
  assert.equal(markers().length, 1)
  const stem = findNode(markers()[0]!, n => n.type === 'line')!
  assert.equal(stem.props.y2, 220 - 106 / 2)
  assert.equal(stem.props['stroke-dasharray'], '3 3')
  const toggle = findNode(root, n => n.type === 'button' && nodeText(n) === '小心标记')!
  ;(toggle.props.onClick as () => void)()
  await flush()
  assert.equal(markers().length, 0)
  ;(toggle.props.onClick as () => void)()
  await flush()
  assert.equal(markers().length, 1)
  kind.value = 'osc-test4'
  await flush()
  assert.equal(markers().length, 0)
  mock.calls[base + 1].resolve({ ...response, bars: bars.map(b => ({ ...b, calculation_segment_id: undefined })) })
  await flush()
  assert.equal(markers().length, 0)
  app.unmount()
})
