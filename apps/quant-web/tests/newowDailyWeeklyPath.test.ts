import assert from 'node:assert/strict'
import test from 'node:test'

import { buildNewowFixtureEnvelopeForTest, NEWOW_AS_OF } from '../e2e/newow-product.helpers.mjs'
import { normalizeNewowProductResponse } from '../src/utils/newowProductTypes.ts'

function pathWire() {
  const raw = buildNewowFixtureEnvelopeForTest('explanation','trend','1d') as any
  const source = (frequency: string, amount: string, category: string) => ({ raw:amount, frequency,bar_end:NEWOW_AS_OF, physical_contract:'RB2701',segment_id:'owner',calculation_segment_id:frequency+'-calc',source_identity:'canonical-revision',source_category:category })
  const rows = ['1w','1d','60m'].map(frequency => ({ frequency,state:'hold',status:'ready',reason:null,
    formula_versions:['newow_escape_d123_page_v2','newow_trend_band_page_v3','newow_trend_marker_initial_clear_v2'],
    cost:{...source(frequency,frequency==='1w'?'90':'101','canonical_strategy_build'),entry_marker_id:frequency+'-entry'},
    current:source('1d','110','canonical_completed_close'),target:source(frequency,frequency==='1w'?'160':'125','canonical_channel'),
  }))
  raw.explanation.value.decision_v2 = {
    cdv2:{formula_version:'newow_composite_decision_cdv2_1_2_0_v1',as_of:NEWOW_AS_OF,executable:false,explanation_only:true,is_probability:false,is_margin_ratio:false,
      resonance:'R0',mismatch:null,action:'等待',action_code:'WAIT',scores:{trend:0,oscillation:0,resonance:0,direction:0,volatility:0},deductions:{j_reduce:0,care:0,tent:0},total:0,cert_extra:0,certainty_cap:0,resonance_cap:0,reference_exposure_cap:0,
      trend_state:{week:'up',day:'up',m60:'up'},oscillation_state:{week:'idle',day:'idle',m60:'idle'},missing_roles:['oscillation_m60'],
      facts:['trend_week','trend_day','trend_m60','oscillation_week','oscillation_day','oscillation_m60'].map(role=>({role,age:-1,bar_end:role.startsWith('trend')?NEWOW_AS_OF:null,state:role.startsWith('trend')?'hold':null,physical_contract:'RB2701',segment_id:'owner'})),
    },prices:null,daily_weekly_path:{version:'guiyi_daily_weekly_path_v2',as_of:NEWOW_AS_OF,page_parity:true,executable:false,source_note:'同周期 canonical path',periods:rows},
  }
  return raw
}
const pathRequest = {product:'rb',strategy:'trend',frequency:'1d',seriesKind:'actual_dominant',section:'explanation',asOf:NEWOW_AS_OF} as const

test('runtime normalizer preserves full independent daily weekly path sources', () => {
  const parsed = normalizeNewowProductResponse(pathWire(),pathRequest)
  assert.equal(parsed.section,'explanation')
  const path = (parsed.value as any).decision_v2.daily_weekly_path
  assert.equal(path.periods[0].cost.raw,'90')
  assert.equal(path.periods[1].cost.raw,'101')
  assert.equal(path.periods[0].cost.entry_marker_id,'1w-entry')
})

test('period prices use the trend fact pricing version even in an oscillation explanation', () => {
  const raw = buildNewowFixtureEnvelopeForTest('explanation', 'oscillation', '1d') as any
  raw.explanation.value.decision_v2 = pathWire().explanation.value.decision_v2
  const { cdv2, daily_weekly_path: path } = raw.explanation.value.decision_v2
  const gapFill = 'newow_gap_fill_price_v1'
  for (const [index, row] of path.periods.entries()) {
    row.formula_versions = [...row.formula_versions, gapFill].sort()
    cdv2.facts[index].formula_versions = [...row.formula_versions]
  }
  const request = { ...pathRequest, strategy: 'oscillation' } as const
  const value = normalizeNewowProductResponse(raw, request).value as any
  assert.ok(value.decision_v2.daily_weekly_path.periods.every((row: any) => row.formula_versions.includes(gapFill)))

  path.periods[0].formula_versions = path.periods[0].formula_versions.filter((version: string) => version !== gapFill)
  assert.throws(() => normalizeNewowProductResponse(raw, request), /periods\[0\]\.formula_versions/)
})

test('runtime normalizer rejects path identity, source category, future and pre-entry current', () => {
  for (const mutate of [
    (path: any)=>path.periods[0].cost.physical_contract='RB2610',
    (path: any)=>path.periods[0].target.segment_id='foreign',
    (path: any)=>path.periods[0].target.calculation_segment_id='foreign',
    (path: any)=>path.periods[0].cost.entry_marker_id='',
    (path: any)=>path.periods[0].target.frequency='1d',
    (path: any)=>path.periods[0].target.source_category='page_batch',
    (path: any)=>path.periods[0].current.bar_end='2099-09-27T07:00:00Z',
    (path: any)=>path.periods[0].current.bar_end='2000-09-27T07:00:00Z',
    (path: any)=>path.periods[2].target.frequency='1d',
    (path: any)=>path.periods[2].cost.segment_id='old',
    (path: any)=>path.periods[2].target.calculation_segment_id='old',
    (path: any)=>path.executable=true,
  ]) {
    const raw = pathWire(); mutate(raw.explanation.value.decision_v2.daily_weekly_path)
    assert.throws(()=>normalizeNewowProductResponse(raw,pathRequest),/path/)
  }
})

import { historicalPathGeometry } from '../src/utils/newowDailyWeeklyPath.ts'
function historyWire(){
  const raw=pathWire(),p=raw.explanation.value.decision_v2.daily_weekly_path
  p.version='guiyi_daily_weekly_path_v3'
  p.history={version:'guiyi_futures_historical_path_v1',reference_policy:'ordinary',status:'ready',reason:null,holding:true,current:'110',target:'125',cost:'100',page_parity:false,executable:false,
    buys:[{date:'2026-08-01',price:'100'},{date:'2026-08-15',price:'105'}],sells:[{date:'2026-08-08',price:'120'}],background:[],eta:null,
    source:{frequency:'1d',trading_day:NEWOW_AS_OF.slice(0,10),snapshot_trading_day:NEWOW_AS_OF.slice(0,10),calendar_identity:null,physical_contract:'RB2701',segment_id:'owner',calculation_segment_id:'1d-calc',bar_end:NEWOW_AS_OF,as_of:NEWOW_AS_OF,strategy:'trend',price_source:'canonical_channel',background_status:'unavailable'}}
  return raw
}
test('new history rejects invalid prices, owner, sample, order and future points',()=>{
  normalizeNewowProductResponse(historyWire(),pathRequest)
  for(const mutate of [(h:any)=>h.current='bad',(h:any)=>h.source.physical_contract='OTHER',(h:any)=>h.buys=[],(h:any)=>h.buys.reverse(),(h:any)=>h.buys[1].date='2099-01-01']){
    const raw=historyWire();mutate(raw.explanation.value.decision_v2.daily_weekly_path.history)
    assert.throws(()=>normalizeNewowProductResponse(raw,pathRequest))
  }
})
test('history geometry has bounded labels, hollow points and separate buy/sell paths',()=>{
  const h=historyWire().explanation.value.decision_v2.daily_weekly_path.history
  for(const width of [480,1200]){
    const g=historicalPathGeometry(h,width)
    assert.equal(g.buy.length,2);assert.equal(g.sell.length,1)
    assert.ok(g.segments.some(s=>s.holding));assert.ok(g.segments.some(s=>!s.holding))
    assert.ok(g.labels.every(l=>Number.isFinite(l.y)&&l.x>=45&&l.x<=width-100))
    assert.ok(!g.envelope.includes('NaN'))
  }
})

test('Shanghai historical dates accept an overnight UTC cutoff without admitting tomorrow',()=>{
  const asOf='2026-09-03T17:00:00Z',raw=JSON.parse(JSON.stringify(historyWire()).replaceAll(NEWOW_AS_OF,asOf))
  raw.meta.as_of=asOf;raw.meta.read_at='2026-09-03T17:01:00Z'
  const d=raw.explanation.value.decision_v2
  d.cdv2.as_of=asOf;d.daily_weekly_path.as_of=asOf
  const h=d.daily_weekly_path.history;h.source.as_of=asOf
  h.buys[1].date='2026-09-04';h.background=[{start:'2026-09-03',end:'2026-09-04',state:'hold'}]
  normalizeNewowProductResponse(structuredClone(raw),{...pathRequest,asOf})
  h.buys[1].date='2026-09-05'
  assert.throws(()=>normalizeNewowProductResponse(raw,{...pathRequest,asOf}))
})

test('history presentation formats long prices and supplies finite price-axis ticks',()=>{
 const h=historyWire().explanation.value.decision_v2.daily_weekly_path.history
 h.buys[0].price='100.000000000000000000'
 const g=historicalPathGeometry(h,900)
 assert.ok(g.labels.some(l=>l.text==='建 100.00'))
 assert.equal(g.yTicks.length,4)
 assert.ok(g.yTicks.every(t=>Number.isFinite(t.y)&&!t.label.includes('000000')))
})

for (const frequency of ['1d','1w','60m'] as const) {
 test(`historical ${frequency} path binds calculation identity within its own period`,()=>{
  const raw=historyWire(), addon=raw.explanation.value.decision_v2
  raw.meta.identity.frequency=frequency;raw.explanation.value.decision_v2.daily_weekly_path.history.source.frequency=frequency
  raw.meta.identity.profile_id=`newow_product_trend_${frequency}_v1`
  if(frequency==='1w')raw.meta.futures_adaptation_version='newow_futures_weekly_quality_segment_v1'
  addon.daily_weekly_path.history.source.calculation_segment_id=frequency+'-calc'
  const current=addon.daily_weekly_path.periods.find((row:any)=>row.frequency==='1d').current
  addon.prices={formula_version:'newow_target_absorb_selection_v3_3_81_v1',as_of:NEWOW_AS_OF,executable:false,current_price:current,previous_close:null,shared:{target:null,absorb:null},status_card:{target:null,absorb:null}}
  const request={...pathRequest,frequency}
  normalizeNewowProductResponse(raw,request)
  for(const field of ['physical_contract','segment_id']) {
   const bad=structuredClone(raw);bad.explanation.value.decision_v2.daily_weekly_path.history.source[field]='foreign'
   assert.throws(()=>normalizeNewowProductResponse(bad,request),/path/)
  }
  if(frequency==='1d') {
   const bad=structuredClone(raw);bad.explanation.value.decision_v2.daily_weekly_path.history.source.calculation_segment_id='foreign'
   assert.throws(()=>normalizeNewowProductResponse(bad,request),/path.calculation_segment/)
  }
 })
}

test('unified historical path retains OPEN holding cost and exact Test5 strategy without page parity alias',()=>{
 for(const strategy of ['oscillation','fusion','osc-test5']){
  const raw=historyWire(),h=raw.explanation.value.decision_v2.daily_weekly_path.history
  Object.assign(h,{version:'guiyi_futures_historical_path_v1',reference_policy:'unified_trueup',page_parity:false});h.source.strategy=strategy
  const parsed=normalizeNewowProductResponse(raw,pathRequest) as any,history=parsed.value.decision_v2.daily_weekly_path.history
  assert.equal(history.holding,true);assert.equal(history.cost,'100');assert.equal(history.source.strategy,strategy);assert.equal(history.buys.length,2);assert.equal(history.sells.length,1)
  const old=structuredClone(raw);old.explanation.value.decision_v2.daily_weekly_path.history.version='newow_historical_path_v3402_v1';assert.throws(()=>normalizeNewowProductResponse(old,pathRequest),/path.history.version/)
  const parity=structuredClone(raw);parity.explanation.value.decision_v2.daily_weekly_path.history.page_parity=true;assert.throws(()=>normalizeNewowProductResponse(parity,pathRequest),/path.history.parity/)
 }
})

test('ownerless unavailable Test5 and Test1 paths use explicit version parity independent of envelope strategy',()=>{
 for(const [strategy,version,parity] of [['trend','unified_trueup',false],['oscillation','ordinary',false]] as const){
  const raw=historyWire(),h=raw.explanation.value.decision_v2.daily_weekly_path.history
  Object.assign(h,{version:'guiyi_futures_historical_path_v1',reference_policy:version,page_parity:parity,status:'unavailable',reason:'PATH_SAMPLES_MISSING',holding:false,current:null,target:null,cost:null,buys:[],sells:[],background:[],eta:null});delete h.source
  raw.meta.identity.strategy=strategy
  if(strategy==='oscillation'){raw.meta.identity.profile_id='newow_product_oscillation_1d_v2';raw.meta.identity.formula_versions=['newow_hhv_llv_channel_page_v1','newow_oscillation_trueup_kernel111_v1'];raw.meta.reference_model_version='newow_trueup_reference_zero_cost_v1'}
  const request={...pathRequest,strategy};normalizeNewowProductResponse(raw,request)
  const wrong=structuredClone(raw);wrong.explanation.value.decision_v2.daily_weekly_path.history.page_parity=!parity;assert.throws(()=>normalizeNewowProductResponse(wrong,request),/path.history.parity/)
  const unknown=structuredClone(raw);unknown.explanation.value.decision_v2.daily_weekly_path.history.version='unknown';assert.throws(()=>normalizeNewowProductResponse(unknown,request),/path.history.version/)
  const ready=structuredClone(raw);ready.explanation.value.decision_v2.daily_weekly_path.history.status='ready';assert.throws(()=>normalizeNewowProductResponse(ready,request))
 }
})

test('duration without proved date has a price reference but no forecast endpoint or extension',()=>{
 const h=historyWire().explanation.value.decision_v2.daily_weekly_path.history
 h.holding=false;h.cost='90';h.target='130';h.eta={status:'unavailable',reason:'SAMPLES_MISSING'}
 const g=historicalPathGeometry(h,900)
 assert.equal(g.forecast,null);assert.equal(g.reference!.price,'90')
 h.holding=true;assert.equal(historicalPathGeometry(h,900).reference!.price,'130')
})

test('ready ETA duration permits null date, but future date requires matching calendar provenance',()=>{
 const raw=historyWire(),h=raw.explanation.value.decision_v2.daily_weekly_path.history
 h.source.frequency='1d';h.source.snapshot_trading_day=NEWOW_AS_OF.slice(0,10);h.source.calendar_identity='a'.repeat(64)
 h.eta={status:'ready',reason:null,base:5,remain:.83,elapsed:2,ratio:.166,samples:3,overdue:false,unit:'个交易日',date:null,date_status:'unavailable',date_reason:'CALENDAR_INCOMPLETE',date_source:null}
 normalizeNewowProductResponse(structuredClone(raw),pathRequest)
 assert.equal(historicalPathGeometry(h).forecast,null)
 const future=new Date(Date.parse(NEWOW_AS_OF)+86400000).toISOString().slice(0,10)
 Object.assign(h.eta,{date:future,date_status:'ready',date_reason:null,date_source:{identity:'a'.repeat(64),origin_trading_day:h.source.snapshot_trading_day,policy:'futures_calendar_ceil_v1'}})
 normalizeNewowProductResponse(structuredClone(raw),pathRequest);assert.ok(historicalPathGeometry(h).forecast)
 for(const mutate of [(v:any)=>v.eta.date_source.identity='b'.repeat(64),(v:any)=>v.eta.date=v.source.snapshot_trading_day,(v:any)=>v.version='newow_historical_path_v3402_v1']){
  const bad=structuredClone(raw);mutate(bad.explanation.value.decision_v2.daily_weekly_path.history);assert.throws(()=>normalizeNewowProductResponse(bad,pathRequest))
 }
})

test('unknown path status is rejected under the new display identity',()=>{
 const raw=historyWire();raw.explanation.value.decision_v2.daily_weekly_path.history.status='guessed'
 assert.throws(()=>normalizeNewowProductResponse(raw,pathRequest),/path.history.status/)
})
