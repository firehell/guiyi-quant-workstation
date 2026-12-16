import assert from 'node:assert/strict'
import test from 'node:test'
import { homeCardPresentation, homeRowHints, homeCautionNotice, homeCardSpace, homeControlLabel, homePagePerformance, homeCompositeDisplay, homeTrendDisplay, homeReferenceDisplay, homeDirectionDisplay, homePeriodDisplay, homePeriodReason, homeDeliveryNotice, type HomePeriodFact, type HomeState } from '../src/utils/newowHomeCards.ts'

function cautionHint() { return {kind:'caution' as const,event_day:'2026-10-08',event_bar_end:'2026-10-08T00:00:00Z',confirmed_day:'2026-10-09',event_id:'a'.repeat(64),frequency:'1d' as const,bar_end:'2026-10-08T00:00:00Z',peak_day:'2026-10-09',peak_bar_end:'2026-10-09T00:00:00Z',first_visible_at:'2026-10-08T00:00:00Z',confirmed_at:'2026-10-09T00:00:00Z',as_of:'2026-10-09T00:00:00Z',tentative:false,invalidated_at:null,invalidation_reason:null,display_state:'confirmed' as const,age_bars:1,home_visible:true,detail_visible:true,max_tentative_age_bars:10 as const,visibility_basis:'completed_bar' as const,display_policy_version:'guiyi_caution_completed_state_v2' as const,physical_contract:'RB2701',segment_id:'s',calculation_segment_id:'c',formula_version:'newow_zhaoyao_mirror_repainting_page_v2',repainting:true as const,page_parity:false as const,executable:false as const} }
const ready = (state: HomeState): HomePeriodFact => ({ status: 'ready', state, physical_contract: 'RB2701', segment_id: 's', calculation_segment_id: 'c', input_sha256: 'hash', formula_versions: ['v1'], as_of: '2026-10-09T00:00:00Z', bar_end: '2026-10-09T00:00:00Z', page_parity: true, executable: false, target: '9007199254740993.125', absorb: '2999.995', display_as_of: '2026-10-11T00:00:00Z', display_projection_version: 'newow_home_display_v1', current_event: null, guard_ma10: null })


test('home card wording follows identified composite facts without inventing prices or confirmations', () => {
  const day = {...ready('BUILD'), reference_cost:'50.47', target:'53.75', current_event:{kind:'BUILD' as const, bar_end:ready('BUILD').bar_end!, signal_id:'buy'}, reference_current:'53.5', guard_ma10:'50'}
  const week = ready('FLAT')
  const buy = homeCardPresentation(day, week)
  assert.equal(buy.price, '50.47')
  assert.equal(buy.prefix, '预估当前')
  assert.equal(buy.suffix, '附近可以买入')
  assert.equal(buy.signal, '买入信号')
  assert.equal(buy.context, '日线买入（周线未确认），先反弹到53.75（日线目标价）')
  assert.equal(buy.stageIndex, 1)
  assert.match(homeCardPresentation(day, ready('HOLD')).context, /日周共振买入/)
  assert.equal(homeCardPresentation(ready('HOLD'), ready('HOLD')).signal, '持股信号')
  assert.match(homeCardPresentation(ready('FLAT'), ready('BUILD')).context, /周线买入（日线未确认）/)
  assert.doesNotMatch(homeCardPresentation(ready('FLAT'), ready('BUILD')).context, /日周共振/)
  const sell = homeCardPresentation(ready('HOLD'), ready('CLEAR'))
  assert.match(sell.context, /周线卖出/)
  assert.equal(sell.stageIndex, 3)
  const flat = homeCardPresentation(ready('FLAT'), ready('FLAT'))
  assert.equal(flat.signal, '空仓信号')
  assert.match(flat.context, /等待买入信号/)
  const missing = homeCardPresentation(day, {status:'warming',state:null})
  assert.equal(missing.state, null)
  assert.equal(missing.stageIndex, -1)
  assert.doesNotMatch(missing.context, /日周共振|附近可以买入/)
  assert.equal(homeCardPresentation({...day, reference_cost:null, absorb:null}, week).price, '--')
})

test('daily target/absorb follows only the ready state and uses Decimal rounding', () => {
  for (const state of ['BUILD', 'HOLD'] as const) assert.deepEqual(homeReferenceDisplay(ready(state)), { label: '目标', text: '9007199254740993.13' })
  for (const state of ['CLEAR', 'FLAT'] as const) assert.deepEqual(homeReferenceDisplay(ready(state)), { label: '吸筹', text: '3000.00' })
  assert.equal(homeReferenceDisplay({ ...ready('HOLD'), target: null }).text, '--')
  assert.equal(homeReferenceDisplay({ ...ready('HOLD'), status: 'unavailable', state: null }).text, '--')
})

test('direction is an identity-bound day/week state summary and unavailable does not become bearish', () => {
  assert.deepEqual(homeDirectionDisplay(ready('BUILD'), ready('HOLD')), { label: '日周向上', tone: 'up' })
  assert.deepEqual(homeDirectionDisplay(ready('FLAT'), ready('CLEAR')), { label: '日周向下', tone: 'down' })
  assert.equal(homeDirectionDisplay(ready('HOLD'), ready('FLAT')).label, '日周分歧')
  assert.equal(homeDirectionDisplay(ready('HOLD'), { status: 'warming', state: null }).label, '待确认')
  assert.equal(homeDirectionDisplay(ready('HOLD'), { ...ready('HOLD'), input_sha256: undefined }).label, '待确认')
  assert.equal(homePeriodDisplay({ status: 'unavailable', state: null }).tone, 'pending')
  assert.equal(homeDeliveryNotice({ card: null, failed: true, loading: false, stale: false }), '策略读取失败，可刷新重试')
})

test('composite covers all stage pairs without changing daily reference selection', () => {
  const states: HomeState[] = ['BUILD', 'HOLD', 'CLEAR', 'FLAT']
  for (const day of states) for (const week of states) {
    const expected = day === 'CLEAR' || week === 'CLEAR' ? 'CLEAR' : week === 'BUILD' || week === 'HOLD' ? week : day === 'BUILD' || day === 'HOLD' ? day : 'FLAT'
    const value = homeCompositeDisplay(ready(day), ready(week))
    assert.equal(value.state, expected, `${day}/${week}`)
    assert.deepEqual(value.reference, homeReferenceDisplay(ready(day)))
  }
  assert.equal(homeCompositeDisplay(ready('HOLD'), { ...ready('HOLD'), display_as_of: '2026-10-11T00:00:00.000001Z' }).state, null)
  assert.equal(homeCompositeDisplay(ready('HOLD'), { ...ready('HOLD'), physical_contract: 'RB2705' }).state, null)
  assert.equal(homeCompositeDisplay(ready('HOLD'), { ...ready('HOLD'), display_projection_version: undefined }).state, null)
  assert.equal(homeTrendDisplay().label, '趋势来源待确认')
})

test('current events are exact-bar owned, price guarded and historical recent actions never override', () => {
  const day = { ...ready('HOLD'), reference_current: '99', guard_ma10: '100', current_event: { kind: 'BUILD' as const, bar_end: ready('HOLD').bar_end!, signal_id: 'build' } }
  assert.equal(homeCompositeDisplay(day, ready('FLAT')).state, 'HOLD')
  assert.equal(homeCompositeDisplay({ ...day, reference_current: '100' }, ready('FLAT')).state, 'BUILD')
  assert.equal(homeCompositeDisplay({ ...day, reference_current: '100', current_event: { ...day.current_event, bar_end: '2026-10-08T00:00:00Z' } }, ready('FLAT')).state, null)
  assert.equal(homeCompositeDisplay({ ...day, current_event: null, recent_action: day.current_event }, ready('FLAT')).state, 'HOLD')
  const clear = { ...day, current_event: { ...day.current_event, kind: 'CLEAR' as const }, reference_current: '101' }
  assert.equal(homeCompositeDisplay(clear, ready('HOLD')).state, 'HOLD')
  assert.equal(homeCompositeDisplay({ ...clear, reference_current: '99' }, ready('HOLD')).state, 'CLEAR')
})

test('MA10 guard preserves Decimal scientific notation, plus signs and sub-cent boundaries', () => {
  const day = { ...ready('HOLD'), reference_current: '99', current_event: { kind: 'BUILD' as const, bar_end: ready('HOLD').bar_end!, signal_id: 'build' } }
  for (const guard_ma10 of ['100', '1E+2', '+100.00', ' .1e3 ']) assert.equal(homeCompositeDisplay({ ...day, guard_ma10 }, ready('FLAT')).state, 'HOLD')
  assert.equal(homeCompositeDisplay({ ...day, reference_current: '9007199254740993.124999', guard_ma10: '9007199254740993.125' }, ready('FLAT')).state, 'HOLD')
  assert.equal(homeCompositeDisplay({ ...day, reference_current: '9007199254740993.125', guard_ma10: '9007199254740993.125' }, ready('FLAT')).state, 'BUILD')
})

test('completed D1 and W1 cutoffs can differ under one exact display owner', () => {
  const day = ready('HOLD'), week = { ...ready('FLAT'), as_of: '2026-10-02T07:00:00Z', bar_end: '2026-10-02T07:00:00Z' }
  assert.equal(homeCompositeDisplay(day, week).state, 'HOLD')
  assert.equal(homeCompositeDisplay(day, { ...week, bar_end: '2026-10-03T07:00:00Z' }).state, null)
  assert.equal(homeCompositeDisplay(day, { ...week, display_as_of: undefined }).state, null)
})

test('home supplemental facts keep daily ownership and ordinary page return', () => {
  const day = { ...ready('FLAT'), absorb_space_percent: '-1.1717085641244141457', target_space_percent: '4.1755',
    main_force_control: { status: 'ready', label: '无庄控盘', formula_version: 'newow_main_force_control_page_v1', bar_end: ready('FLAT').bar_end!, physical_contract: 'RB2701', calculation_segment_id: 'c', page_parity: true, executable: false },
    page_performance: { status: 'ready', strategy: 'trend' as const, frequency: '1d' as const, as_of: ready('FLAT').as_of!, version: 'newow_page_performance_v3379_v2', input_sha256: 'hash', source_evidence_sha256: null, cum_return_percent: '20.59', trade_count: 55, page_parity: true, executable: false },
  }
  assert.equal(homeCardSpace(day).value, day.absorb_space_percent)
  assert.equal(homeControlLabel(day), '无庄控盘')
  assert.equal(homeControlLabel({ ...day, main_force_control: { ...day.main_force_control, physical_contract: 'RB2705' } }), '控盘待确认')
  assert.equal(homePagePerformance(day, 'trend')?.cum_return_percent, '20.59')
  assert.equal(homePagePerformance(day, 'oscillation'), null)
  assert.equal(homePagePerformance({ ...day, page_performance: { ...day.page_performance, executable: true } }, 'trend'), null)
  assert.equal(homePagePerformance({ ...day, page_performance: { ...day.page_performance, status: 'warming' } }, 'trend'), null)
  assert.equal(homeCardSpace({ ...day, status: 'warming', state: null }).value, null)
})

test('row hints require exact daily ownership and do not create a trend source', () => {
  const day = { ...ready('FLAT'), row_hints: { display_policy_version: 'guiyi_caution_completed_state_v2', status: 'ready', bar_end: ready('FLAT').bar_end!, physical_contract: 'RB2701', calculation_segment_id: 'c', page_parity: false, executable: false, items: [cautionHint(), {kind: 'reduce' as const, event_day: '2026-10-09', j_value: '98.1', reference_price: '3000', formula_version: 'j'}] } }
  assert.deepEqual(homeRowHints(day).map(hint => hint.label), ['小心', '减仓'])
  assert.match(homeRowHints(day)[0].title, /2026-10-08.*2026-10-09/)
  assert.deepEqual(homeRowHints({...day, row_hints: {...day.row_hints, physical_contract: 'RB2601'}}), [])
  assert.deepEqual(homeRowHints({...day, row_hints: {...day.row_hints, executable: true}}), [])
  assert.equal(homeTrendDisplay().tone, 'pending')
})


test('period disclosure distinguishes a data conflict from an unconfirmed private source', () => {
  assert.match(homePeriodReason({ status: 'unavailable', state: null, reason_code: 'REFERENCE_CANONICAL_MISMATCH' })!, /身份冲突/)
  assert.equal(homePeriodReason({ status: 'ready', state: 'HOLD' }), null)
  assert.equal(homeTrendDisplay().label, '趋势来源待确认')
})

test('MA60 approximate trend uses precomputed D1 identity and preserves stale direction', () => {
  const fact = ready('HOLD')
  fact.independent_trend = {status:'ready',direction:'bull',frequency:'1d',formula_version:'guiyi_home_close_ma60_v1',bar_end:fact.bar_end!,physical_contract:fact.physical_contract!,segment_id:fact.segment_id!,calculation_segment_id:fact.calculation_segment_id!,parent_input_sha256:fact.input_sha256!,input_sha256:'window',close:'101',ma60:'100',sample_count:60,approximate:true,page_parity:false,executable:false}
  assert.equal(homeTrendDisplay(fact).tone, 'up')
  assert.match(homeTrendDisplay(fact).label, /MA60近似/)
  assert.equal(homeTrendDisplay({...fact,independent_trend:{...fact.independent_trend,direction:'bear'}}).tone,'down')
  assert.match(homeTrendDisplay(fact, {stale:true} as any).title, /历史/)
  assert.equal(homeTrendDisplay({...fact,independent_trend:{...fact.independent_trend,physical_contract:'OTHER'}}).tone,'pending')
  assert.equal(homeTrendDisplay({...fact,independent_trend:{...fact.independent_trend,parent_input_sha256:'other'}}).tone,'pending')
  assert.equal(homeTrendDisplay({...fact,independent_trend:{...fact.independent_trend,formula_version:'unrecognized'}}).tone,'pending')
  assert.match(homeTrendDisplay({...fact,independent_trend:{...fact.independent_trend,status:'warming',direction:null,sample_count:59}}).label,/预热/)
  assert.equal(homeTrendDisplay(fact).tone, 'up') // No quote input is accepted.
})


test('unknown caution input has a neutral reason while accepted absence stays quiet', () => {
  assert.match(homeCautionNotice(ready('FLAT'))!,/待确认.*缺少/)
  const day={...ready('FLAT'),row_hints:{display_policy_version:'guiyi_caution_completed_state_v2',status:'ready',bar_end:ready('FLAT').bar_end!,physical_contract:'RB2701',calculation_segment_id:'c',page_parity:false,executable:false,items:[]}}
  assert.equal(homeCautionNotice(day),null)
  assert.match(homeCautionNotice({...day,row_hints:{...day.row_hints,items:[{...cautionHint(),confirmed_at:null}]}})!,/尚未通过核验/)
  assert.equal(homeRowHints({...day,row_hints:{...day.row_hints,items:[{...cautionHint(),confirmed_at:null}]}}).length,0)
})
