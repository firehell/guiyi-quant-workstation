import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import { createRenderer, defineComponent, h, nextTick, ref } from 'vue'
import { getNewowAiAnalysis, validateAiAnalysis, historicalAnalysisAsOf } from '../src/api/newowAiAnalysis.ts'
const asOf='2026-09-24T07:00:00.000001Z'
function output(product='jm') { return {schema_version:'newow_ai_analysis_v2',product,as_of:asOf,formula_version:'newow_ai_summary_ranking_page_v1',futures_adapter_version:'guiyi_newow_ai_segment_valuation_v1',page_source_sha256:'b12da74d89a7ac304d7479999d11f13ab53ced834a8472f937d78a0c1bd03709',page_kernel_parity:true,page_parity:false,executable:false,combos:['1w','1d','60m'].flatMap(frequency=>['oscillation','trend'].map(strategy=>({strategy,frequency,since:frequency==='1w'?'2024-06-01':frequency==='1d'?'2025-09-01':'2026-04-01',through:'2026-09-24',source_bars:100,input_sha256:'a'.repeat(64),summary:{cumulative_return:'25.50',win_rate:60,max_drawdown:'12.50',trade_count:10,terminal_valuation_count:1,segment_count:1,warming_segment_count:0},reason_code:null,score:'0.5000',confidence:'high',is_best:strategy==='trend'&&frequency==='1w'})))} }
test('transport binds exact cutoff, product and page contract; rejects invalid metrics and identities',async()=>{
  let called:any
  assert.equal((await getNewowAiAnalysis('jm',asOf,{request:async(path,config)=>{called={path,config};return output()}})).combos.length,6)
  assert.equal(called.path,'/market/newow/ai-analysis');assert.deepEqual(called.config.params,{product:'jm',as_of:asOf})
  assert.equal(validateAiAnalysis(output(),'rb',asOf),false)
  assert.equal(validateAiAnalysis(output(),'jm','2026-09-24T07:00:00.000002Z'),false)
  for(const mutate of [(v:any)=>{v.combos[0].frequency='60m'},(v:any)=>{v.executable=true},(v:any)=>{v.combos[0]=v.combos[1]},(v:any)=>{v.combos[0].score='NaN'},(v:any)=>{v.combos[0].summary.terminal_valuation_count=11},(v:any)=>{v.combos[0].is_best=true},(v:any)=>{v.combos[0].input_sha256=null}]){const v=output();mutate(v);assert.equal(validateAiAnalysis(v,'jm',asOf),false)}
  await assert.rejects(getNewowAiAnalysis('jm',asOf,{request:async()=>output('rb')}),/NEWOW_AI_RESPONSE_INVALID/)
  await assert.rejects(getNewowAiAnalysis('jm',asOf,{request:async()=>{throw {response:{status:429,data:{detail:{code:'NEWOW_RESOURCE_BUSY'}}}}}}),/NEWOW_RESOURCE_BUSY/)
  await assert.rejects(getNewowAiAnalysis('jm',asOf,{request:async()=>{throw {response:{status:409,data:{detail:{code:'NEWOW_AFTER_MARKET_ONLY'}}}}}}),/NEWOW_AFTER_MARKET_ONLY/)
  await assert.rejects(getNewowAiAnalysis('jm',asOf,{request:async()=>{throw new Error('private_transport_detail')}}),/NEWOW_AI_REQUEST_UNAVAILABLE/)
})
const mockUrl=`data:text/javascript;base64,${Buffer.from('export const calls=[];export function getNewowAiAnalysis(product,asOf,options){return new Promise((resolve,reject)=>calls.push({product,asOf,options,resolve,reject}));}').toString('base64')}`
const mock=await import(mockUrl)
const dialogUrl=`data:text/javascript;base64,${Buffer.from(`import {defineComponent,h} from '${import.meta.resolve('vue')}';export default defineComponent({props:['open','title','identityKey','variant'],setup(p,{slots}){return()=>p.open?h('section',{},[h('h2',{},p.title),slots.default?.(),slots.footer?.()]):null}})`).toString('base64')}`
async function component(){const {descriptor}=parse(readFileSync(new URL('../src/components/market/detail/newow/NewowAiAnalysisDialog.vue',import.meta.url),'utf8'));const code=ts.transpileModule(compileScript(descriptor,{id:'ai-test',inlineTemplate:true}).content,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}}).outputText.replace(/from ['"]vue['"]/g,`from '${import.meta.resolve('vue')}'`).replace(/from ['"]\.\/NewowDetailDialog.vue['"]/g,`from '${dialogUrl}'`).replace(/from ['"]@\/utils\/marketDisplay['"]/g,`from '${new URL('../src/utils/marketDisplay.ts',import.meta.url).href}'`).replace(/from ['"]@\/api\/newowAiAnalysis['"]/g,`from '${mockUrl}'`);return(await import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`)).default}
interface N{type:string;props:Record<string,any>;parent:N|null;children:N[];text:string}
const element=(type:string):N=>({type,props:{},parent:null,children:[],text:''})
const text=(n:N):string=>[n.text,...n.children.map(text)].join(' ')
const find=(n:N,p:(n:N)=>boolean):N|undefined=>p(n)?n:n.children.map(c=>find(c,p)).find(Boolean)
const host={patchProp(n:N,k:string,_p:any,v:any){n.props[k]=v},insert(n:N,p:N,a:N|null=null){if(n.parent)n.parent.children=n.parent.children.filter(x=>x!==n);n.parent=p;const i=a?p.children.indexOf(a):-1;i<0?p.children.push(n):p.children.splice(i,0,n)},remove(n:N){if(n.parent)n.parent.children=n.parent.children.filter(x=>x!==n);n.parent=null},createElement:element,createText(t:string){const n=element('#text');n.text=t;return n},createComment(t:string){const n=element('#comment');n.text=t;return n},setText(n:N,t:string){n.text=t},setElementText(n:N,t:string){n.text=t;n.children=[]},parentNode(n:N){return n.parent},nextSibling(n:N){return n.parent?.children[n.parent.children.indexOf(n)+1]??null},setScopeId(){},querySelector(){return null},insertStaticContent(){return[element('#static'),element('#static')]as const}}
test('dialog request/loading/rerun/adopt/error and stale/close/unmount cancellation',async()=>{
  const Panel=await component(),root=element('root'),open=ref(false),product=ref('jm');let adopted:any;const base=mock.calls.length
  const app=createRenderer(host).createApp(defineComponent({setup:()=>()=>h(Panel,{open:open.value,product:product.value,asOf,identityKey:product.value,onAdopt:(c:any)=>{adopted=c}})}))
  app.mount(root);assert.equal(mock.calls.length,base);open.value=true;await nextTick();assert.equal(mock.calls.length,base+1);assert.match(text(root),/正在比较/)
  mock.calls[base].resolve(output());await nextTick();await nextTick();assert.match(text(root),/牛哇页面参考比较.*趋势策略.*周线/)
  find(root,n=>n.type==='button'&&text(n)==='采纳推荐')!.props.onClick();assert.equal(adopted.frequency,'1w');assert.equal(adopted.strategy,'trend')
  find(root,n=>n.type==='button'&&text(n)==='重新比较')!.props.onClick();await nextTick();assert.equal(mock.calls.length,base+2);assert.equal(find(root,n=>n.type==='button'&&text(n)==='采纳推荐')!.props.disabled,true)
  product.value='rb';await nextTick();assert.equal(mock.calls[base+1].options.signal.aborted,true);mock.calls[base+1].resolve(output());await nextTick();await nextTick();assert.match(text(root),/正在比较/)
  mock.calls[base+2].reject(new Error('private_error_detail'));await nextTick();await nextTick();assert.match(text(root),/分析数据暂不可用/);assert.doesNotMatch(text(root),/private_error_detail/)
  find(root,n=>n.type==='button'&&text(n)==='重新比较')!.props.onClick();await nextTick();const last=mock.calls.at(-1);open.value=false;await nextTick();assert.equal(last.options.signal.aborted,true);assert.doesNotMatch(text(root),/推荐/)
  open.value=true;await nextTick();const final=mock.calls.at(-1);app.unmount();assert.equal(final.options.signal.aborted,true)
})

test('disabled comparison shows the six contract combinations and four-step rule without requesting evidence', async () => {
  const Panel = await component(), root = element('root'), callCount = mock.calls.length
  const app = createRenderer(host).createApp(defineComponent({setup: () => () => h(Panel, {
    open: true, product: 'rb', asOf, identityKey: 'rb', available: false,
  })}))
  app.mount(root)
  assert.equal(mock.calls.length, callCount)
  const table = find(root, n => n.type === 'tbody')!
  assert.equal(table.children.filter(n => n.type === 'tr').length, 6)
  assert.match(text(table), /待核验/)
  assert.match(text(root), /趋势的参考清仓先出现/)
  assert.equal(find(root, n => n.type === 'button' && text(n) === '采纳推荐')?.props.disabled, true)
  app.unmount()
})

test('explicit legacy history analysis preserves exact microsecond cutoff', async () => {
  assert.equal(historicalAnalysisAsOf('2026-10-08T07:00:00Z'),asOf)
  assert.equal(historicalAnalysisAsOf('2026-09-24T07:00:00Z'),'2026-09-24T07:00:00Z')
  let params: unknown
  await getNewowAiAnalysis('jm','2026-10-08T07:00:00Z',{historicalSnapshot:true,request:async(_,config)=>{params=config.params;return output()}})
  assert.deepEqual(params,{product:'jm',as_of:asOf})
})

test('equal scores preserve display order while recommendation can prefer more trades', async()=>{
  const Panel=await component(),root=element('root'),base=mock.calls.length
  const app=createRenderer(host).createApp(defineComponent({setup:()=>()=>h(Panel,{open:true,product:'jm',asOf,identityKey:'tie'})}))
  app.mount(root)
  const value=output();value.combos[1]!.summary.trade_count=20
  mock.calls[base].resolve(value);await nextTick();await nextTick()
  assert.match(text(root),/同分比较交易数/)
  assert.doesNotMatch(text(root),/综合评分第 1/)
  app.unmount()
})

test('v3 requests latest completed Canonical cutoff and keeps v2 wire readable', async () => {
  const current = '2026-10-08T07:00:00Z'
  const payload = { ...output(), schema_version: 'newow_ai_analysis_v3', as_of: current }
  let params: unknown
  const accepted = await getNewowAiAnalysis('jm', current, { request: async (_, config) => { params = config.params; return payload } })
  assert.deepEqual(params, { product: 'jm', as_of: current })
  assert.equal(accepted.schema_version, 'newow_ai_analysis_v3')
  assert.equal(validateAiAnalysis(output(), 'jm', asOf), true)
  assert.equal(validateAiAnalysis({ ...payload, schema_version: 'newow_ai_analysis_v4' }, 'jm', current), false)
})

test('optional daily four-step result must match the existing daily cutoff and input identity', () => {
  const response = { ...output(), schema_version: 'newow_ai_analysis_v3', four_step: {
    since: '2025-09-01', through: '2026-09-24', source_bars: 100, input_sha256: 'a'.repeat(64),
    model_version: 'newow_dual_four_step_page_v1', futures_adapter_version: 'guiyi_newow_four_step_segment_valuation_v1',
    page_source_sha256: 'b'.repeat(64), summary: null, page_baseline: null, reason_code: 'NEWOW_FOUR_STEP_NO_ENTRIES',
  } }
  assert.equal(validateAiAnalysis(response, 'jm', asOf), true)
  response.four_step.input_sha256 = 'c'.repeat(64)
  assert.equal(validateAiAnalysis(response, 'jm', asOf), false)
})

test('candidate four-step accepts only the gap-fill model and its exact public source', () => {
  const response = { ...output(), schema_version: 'newow_ai_analysis_v4', four_step: {
    since: '2025-09-01', through: '2026-09-24', source_bars: 100, input_sha256: 'a'.repeat(64),
    model_version: 'newow_dual_four_step_gap_fill_page_v1',
    futures_adapter_version: 'guiyi_newow_four_step_segment_valuation_v1',
    page_source_sha256: '16ff7e4284f5bea252da84d6ad7ae2f29ba1fcf443c126cd85a46fa36af91796',
    summary: null, page_baseline: null, reason_code: 'NEWOW_FOUR_STEP_NO_ENTRIES',
  } }
  assert.equal(validateAiAnalysis(response, 'jm', asOf), true)
  assert.equal(validateAiAnalysis({ ...response, schema_version: 'newow_ai_analysis_v3' }, 'jm', asOf), false)
  response.four_step.page_source_sha256 = 'b'.repeat(64)
  assert.equal(validateAiAnalysis(response, 'jm', asOf), false)
})

test('gap-fill ranking binds the new summary version and source to the gap-fill four-step model', async () => {
  const response = { ...output(), schema_version: 'newow_ai_analysis_v5',
    formula_version: 'newow_ai_summary_ranking_gap_fill_page_v1',
    page_source_sha256: '624f8216ebafd26f911665bef6473ec188326c87c9b0b772783b7d3cf408d836',
    four_step: {
      since: '2025-09-01', through: '2026-09-24', source_bars: 100, input_sha256: 'a'.repeat(64),
      model_version: 'newow_dual_four_step_gap_fill_page_v1',
      futures_adapter_version: 'guiyi_newow_four_step_segment_valuation_v1',
      page_source_sha256: '16ff7e4284f5bea252da84d6ad7ae2f29ba1fcf443c126cd85a46fa36af91796',
      summary: null, page_baseline: null, reason_code: 'NEWOW_FOUR_STEP_NO_ENTRIES',
    },
  }
  assert.equal(validateAiAnalysis(response, 'jm', asOf), true)
  const chart = { strategy:'main_rise', frequency:'5m', trading_day:'2026-09-24', revision:'a'.repeat(64) }
  const request = async (path, config) => {
    assert.equal(path, '/market/newow/historical-chart')
    assert.deepEqual(config.params, { product:'jm', strategy:'main_rise', frequency:'5m', trading_day:chart.trading_day, section:'comparison' })
    return { revision:chart.revision, trading_day:chart.trading_day, comparison:response }
  }
  // The original formula remains verifiable, but cannot populate a workstation account comparison.
  await assert.rejects(getNewowAiAnalysis('jm', asOf, { request, chart }))
  const native = { schema_version:'newow_backtest_comparison_v1', product:'jm', as_of:asOf, executable:false,
    four_step_reason:'NO_NATIVE_STRATEGY', combos:output().combos.map(({strategy,frequency}) =>
      ({strategy,frequency,reason:'no_run',summary:null,score:null,is_best:false})) }
  const current = async (path, config) => ({ ...await request(path,config), comparison:native })
  assert.equal(await getNewowAiAnalysis('jm', asOf, {request:current,chart}), native)
  native.combos[0].is_best = true
  await assert.rejects(getNewowAiAnalysis('jm', asOf, {request:current,chart}))
  await assert.rejects(getNewowAiAnalysis('jm', asOf, { request, chart:{...chart, revision:'b'.repeat(64)} }))
  assert.equal(validateAiAnalysis({ ...response, formula_version: output().formula_version }, 'jm', asOf), false)
  assert.equal(validateAiAnalysis({ ...response, page_source_sha256: output().page_source_sha256 }, 'jm', asOf), false)
})


test('a fixed historical chart permits comparison but cannot switch to latest on adopt', async () => {
  const Panel = await component(), root = element('root')
  const chart = { strategy:'trend', frequency:'1d', trading_day:'2026-09-24', revision:'a'.repeat(64) }
  const app = createRenderer(host).createApp(Panel, { open:true, product:'jm', asOf, historical:true, chart,
    identityKey:'jm-historical', onAdopt:() => assert.fail('changed historical identity') })
  app.mount(root)
  const call = mock.calls.at(-1)
  assert.equal(call.options.chart.revision,chart.revision)
  call.resolve(output())
  await nextTick()
  await nextTick()
  const button = find(root,n=>n.type==='button'&&text(n)==='采纳推荐')!
  assert.equal(button.props.disabled,true)
  button.props.onClick()
  assert.match(text(root),/固定历史观察/)
  app.unmount()
})


test('workstation comparison accepts only the pinned run and exposes no four-step page estimate', async () => {
  const run = {runId:'sample',source:'local',resultDigest:'a'.repeat(64),frequency:'1d',strategy:'trend',
    contracts:['JM2701'],since:'2026-09-01',through:'2026-09-23'}
  const chart = { strategy:'trend', frequency:'1d', trading_day:'2026-09-24', revision:'a'.repeat(64), run }
  const combos = output().combos.map(({strategy,frequency}) =>
    ({strategy,frequency,reason:'no_run',summary:null,score:null,is_best:false}))
  const selected = combos.find(r=>r.strategy==='trend' && r.frequency==='1d')
  Object.assign(selected, {product:'jm',run_id:run.runId,source:run.source,result_digest:run.resultDigest,
    contracts:run.contracts,formula_version:'formula',profile_id:'p',input_sha256:'b'.repeat(64),
    data_revision:'c'.repeat(64),since:run.since,through:run.through,reason:null,
    summary:{net_return:'0.01',max_drawdown:'0.02',trade_count:1,win_rate:'1',settled_at:'2026-09-23T15:30:00+08:00'}})
  const comparison = {schema_version:'newow_backtest_comparison_v1',product:'jm',as_of:asOf,executable:false,
    four_step_reason:'NO_NATIVE_STRATEGY',combos}
  const request = async (_,config) => {
    assert.equal(config.params.run_id,run.runId)
    assert.equal(config.params.chart_source,run.source)
    assert.equal(config.params.expected_result_digest,run.resultDigest)
    return { revision:chart.revision, trading_day:chart.trading_day,comparison }
  }
  assert.equal(await getNewowAiAnalysis('jm', asOf, { request, chart }), comparison)
  const Panel=await component(),root=element('root')
  const app=createRenderer(host).createApp(Panel,{open:true,product:'jm',asOf,identityKey:'test',chart})
  app.mount(root)
  mock.calls.at(-1).resolve(comparison)
  await nextTick()
  await nextTick()
  assert.match(text(root), /净收益率.*1\.00%.*日线四步法尚无回测中心独立策略/s)
  assert.doesNotMatch(text(root), /累计参考收益|底仓 50%|期末参考估值/)
  app.unmount()
  selected.result_digest = 'e'.repeat(64)
  await assert.rejects(getNewowAiAnalysis('jm', asOf, { request, chart }))
})
