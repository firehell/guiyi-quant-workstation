import test from 'node:test'
import assert from 'node:assert/strict'
import { effectScope, shallowRef } from 'vue'
import { applySignalGuard, checkedStudy, guardedDecision, verifyDecision } from '../src/utils/newowChartStudy.ts'
import { newowPublicTradeCard } from '../src/utils/newowPublicTradeState.ts'
import { projectNewowPublicTradeFacts, useNewowPublicTradeFacts } from '../src/composables/useNewowPublicTradeFacts.ts'
import { newowLevelTimeframes } from '../src/utils/newowLevelCard.ts'

const tick = () => new Promise(resolve => setImmediate(resolve))
const hit = (label, ago) => ({ label, ago, day: '2026-12-18', end: '2026-12-18T07:00:00Z' })

test('v3.5.32 guard gates only a build and uses the inclusive 5/5/3 windows', () => {
  const care = hit('小心', 5), j = hit('J减仓', 3), escape = hit('逃顶', 5)
  for (let mask = 0; mask < 8; mask++) {
    const hits = [care, j, escape].filter((_, i) => mask & (1 << i))
    for (const action of ['建仓', '等待', '空仓', '减仓', '持有']) {
      const input = Object.freeze({ action, strength: 'ok', row: 'UU', score: 89 })
      const out = applySignalGuard(input, hits)
      if (action !== '建仓' || mask < 3) assert.equal(out, input)
      else {
        assert.equal(out.action, '等待')
        assert.equal(out.strength, 'tip')
        assert.equal(out.score, 89)
        assert.deepEqual(out.guard.reasons, mask >= 4 ? [escape] : [care, j])
        assert.equal(out.guard.guardBarsAgo, 5)
        assert.equal(out.guard.executable, false)
      }
    }
  }
  const build = { action: '建仓' }
  for (const hits of [[hit('逃顶', 6)], [hit('逃顶', -1)], [care, hit('J减仓', 4)], [hit('小心', 6), j]]) {
    assert.equal(applySignalGuard(build, hits), build)
  }
  assert.equal(applySignalGuard(build, [escape, hit('逃顶', 0)]).guard.guardBarsAgo, 0)
})

const owner = { physical_contract: 'AG2706', segment_id: 's', calculation_segment_id: 'c' }
const gap = 'newow_gap_fill_price_v1'
function sample() {
  const bars = Array.from({ length: 23 }, (_, i) => ({
    ...owner, completed: true, observation_eligible: true, trading_day: '2026-12-14',
    bar_end: new Date(Date.UTC(2026,11,11,13,i+1)).toISOString(),
    open: '100', high: '120', low: '70', close: i === 19 ? '110' : '100',
  }))
  const as_of = bars.at(-1).bar_end
  const facts = ['trend', 'oscillation'].flatMap(axis => ['week', 'day', 'm60'].map((role,i) => ({
    ...owner, role: axis + '_' + role, frequency: ['1w','1d','60m'][i], status: 'ready',
    bar_end: as_of, formula_versions: axis === 'trend' ? [gap] : [], source_category: 'canonical_strategy_replay',
    state: 'hold', last_signal_trading_day: '2026-12-14',
    last_signal: { action_id: 'buy', kind: 'BUILD', price: '100', bar_end: bars[0].bar_end, calculation_segment_id: 'c' },
  })))
  const chart = { meta: { as_of, identity: { strategy: 'trend', frequency: '5m', formula_versions: [gap] } },
    value: { bars, frames: bars.map(({bar_end}) => ({bar_end})), actions: [], reduce_ends: [bars[20].bar_end] } }
  return { chart, decision: { cdv2: { as_of, facts } } }
}
test('same chart geometry and raw J hint on different bars suppress only the display build', () => {
  const {chart, decision} = sample()
  const original = JSON.stringify(decision)
  const read = () => guardedDecision(chart, decision, 'trend', 'week', null)
  assert.deepEqual(read().guard.reasons.map(h => [h.label, h.ago]), [['小心',3],['J减仓',2]])
  assert.equal(JSON.stringify(decision), original)
  chart.value.reduce_ends = []
  assert.equal(read().action, '建仓')
  chart.value.reduce_ends = [chart.value.bars[20].bar_end]
  chart.value.bars[19].calculation_segment_id = 'old'
  assert.equal(read().action, '建仓')
  chart.value.bars.at(-1).completed = false
  assert.equal(read(), null)
})

test('cross-period levels use the trading day of the physical contract and reject stale inputs', () => {
  const {chart, decision} = sample()
  const asOf = chart.meta.as_of
  assert.equal(verifyDecision(chart, decision), decision)
  decision.main_rise_facts = decision.cdv2.facts.slice(0,3).map(f => ({ ...f, role: f.role.replace('trend', 'main_rise') }))
  const levels = newowLevelTimeframes({ strategy: 'main_rise', decision, asOf,
    owner: { physicalContract: 'AG2706', segmentId: 's', calculationSegmentId: 'c', frequency: '5m' } })
  assert.equal(levels.week.date, '2026-12-14')
  decision.cdv2.facts[2].physical_contract = 'AG2701'
  assert.throws(() => verifyDecision(chart, decision), /来源冲突/)
  const study = { ...owner, account:null, risk_hits: [], guard_version:'newow_signal_guard_v3532_v1', version: 'newow_chart_study_v2', executable: false, strategy: 'dual_fusion',
    frequency: '5m', since: '2026-12-01', through: '2026-12-14', bar_end: asOf, first_end: asOf }
  assert.equal(checkedStudy(study, chart, true), study)
  for (const patch of [{ executable:true }, { through:'2026-12-15' }, { calculation_segment_id:'old' },
    { first_end:'2027-01-01T12:00:00Z' },{account:{status:'ready'}}]) {
    assert.throws(() => checkedStudy({ ...study, ...patch }, chart, true))
  }
})

test('W0-W4 distinguish unknown, waiting, holding, provisional and final, distance only on W1', () => {
  const week = { key:'2026-12-14', signal:'wait', distance:'2.04', triggered:false, closed:false }
  for (const [i, patch] of [{triggered:null}, {}, {signal:'hold'}, {triggered:true}, {triggered:true,closed:true}].entries()) {
    const out = newowPublicTradeCard({ kind:'trend', period:'1w', ready:true, trendLine:100, price:98, week:{ ...week, ...patch } })
    assert.equal(out.id, 'W' + i)
    assert.equal(!!out.scopeHint, i === 1)
  }
})

test('W4 retention belongs to a single live contract and week, never historical or incomplete inputs', async () => {
  const scope = effectScope()
  const bar_end = '2026-12-18T07:00:00Z', trading_day = '2026-12-18'
  const chart = shallowRef({ meta:{ identity:{ strategy:'trend', frequency:'1w', product:'ag' }, as_of:bar_end },
    value:{ bars:[{ ...owner, bar_end, trading_day, completed:true, observation_eligible:true, close:'98' }],
      frames:[{ bar_end, main_state:'FLAT', status:{ status:'ready' } }], actions:[] } })
  const at = shallowRef('2026-12-18T07:01:00Z')
  const live = shallowRef(true)
  let closed = true, trigger = true
  const facts = scope.run(() => useNewowPublicTradeFacts({ chart:() => chart.value, kind:() => 'trend',
    observationAt:() => at.value, liveObservation:() => live.value, decision:() => null,
    fetch: async q => ({ version:'guiyi_futures_completed_minute_cross_v1', symbol:q.symbol, chartDay:trading_day,
      tradingDay:trading_day, contract:q.status_contract, phase:'post', asOf:q.status_at, buyToday:null,
      weekVersion:'newow_week_cross_futures_v1', weekKey:'2026-12-14', weekClosed:closed, buyThisWeek:trigger,
      weekTriggeredAt:'2026-12-11T13:01:00Z', baseBarEnd:'2026-12-11T07:00:00Z', trendLine:'100', reason:null }) }))
  const state = async () => { await tick(); return newowPublicTradeCard(facts.value).id }
  try {
    assert.equal(await state(), 'W4')
    closed = false
    at.value = '2026-12-18T07:02:00Z'
    assert.equal(await state(), 'W4')
    live.value = false
    assert.equal(await state(), 'W0')
    live.value = true
    trigger = null
    at.value = '2026-12-18T07:03:00Z'
    assert.equal(await state(), 'W0')
    trigger = true
    chart.value = { ...chart.value, value:{ ...chart.value.value, bars:[{...chart.value.value.bars[0], segment_id:'new'}] } }
    assert.equal(await state(), 'W0')
  } finally { scope.stop() }
})

test('an explicit empty signal stays idle despite warmup holding, and an earlier weekly close remains readable midweek', () => {
  const { chart, decision } = sample()
  decision.cdv2.facts[0].last_signal = null
  decision.cdv2.facts[0].age = -1
  assert.equal(guardedDecision(chart, decision, 'trend', 'week', null).row, 'N')
  const bar_end = '2026-12-11T07:00:00Z', trading_day = '2026-12-11', asOf = '2026-12-14T07:05:00Z'
  const week = {meta:{identity:{strategy:'oscillation', product:'ag', frequency:'1w'},as_of:bar_end},
    value:{bars:[{...owner,bar_end,trading_day,completed:true,observation_eligible:true,close:'100'}],
      frames:[{bar_end, main_state:'FLAT', status:{status:'ready'}, main_values:{lower:'90'}}],actions:[]}}
  const observation = { version:'guiyi_futures_completed_minute_cross_v1', symbol:'ag', chartDay:trading_day,
    contract:'AG2706', asOf, tradingDay:'2026-12-14', phase:'post', buyToday:null, reason:null }
  const facts = projectNewowPublicTradeFacts(week, null, 'osc', observation, undefined, asOf)
  assert.equal(newowPublicTradeCard(facts).id, 'OSC_POST_FLAT')
  assert.match(newowPublicTradeCard(facts).line, /最近已完成周线/)
})


import { changeCondition, decisionAnchor, decisionEvidence } from '../src/utils/newowDecisionInsight.ts'

test('weekly status uses guarded day target before weekly HHV, weekly support stays independent', () => {
  const { chart, decision } = sample()
  chart.meta.identity = { product: 'ag', strategy:'oscillation', frequency:'1w' }
  Object.assign(chart.value.frames.at(-1), {status:{status:'ready'},main_values:{lower:'95'}})
  const as_of = chart.meta.as_of
  const current_price = { ...owner, frequency:'1d', bar_end:as_of, raw:'100', source_category:'canonical_completed_close' }
  const target = { ...current_price, raw:'120.333', display_value:'120.33', source_category:'canonical_channel', branch:'target_daily_flat' }
  const absorb = { ...target, raw:'110', display_value:'100.00', branch:'absorb_daily_first', support_cap_applied:true }
  const weekly = { ...absorb, frequency:'1w', display_value:'110.00', support_cap_applied:false }
  decision.prices = { as_of, current_price, shared:{ target, absorb }, status_card:{ target, absorb:weekly } }
  decision.daily_weekly_path = { as_of, periods:[{ status:'ready', frequency:'1w', target:{...weekly, raw:'170'} }] }
  const study = { ...owner, frequency:'1w', account:{ status:'ready', opened:null } }
  assert.equal(verifyDecision(chart, decision), decision)
  const facts = projectNewowPublicTradeFacts(chart, decision, 'osc', null, () => ({ holding:true, buyPrice:90 }))
  assert.equal(facts.weeklyTarget, 120.33)
  assert.equal(facts.weeklyCost, 110)
  assert.equal(decisionAnchor(study, decision).source.display_value, '100.00')
  assert.equal(decisionAnchor({...study, account:{status:'ready',opened:{}}}, decision).label, '目标')
  assert.equal(decisionAnchor({...study, segment_id:'other'}, decision), null)
  assert.equal(decisionAnchor({...study, account:{status:'outside_window'}}, decision), null)
  assert.equal(decisionAnchor({...study, account:null}, decision), null)
  target.segment_id = 'old'
  assert.throws(() => verifyDecision(chart, decision), /参考价来源冲突/)
})

test('decision change conditions, risk and volume evidence do not bridge owners', () => {
  const {chart, decision} = sample()
  const r = guardedDecision(chart, decision, 'trend', 'week', null)
  assert.match(changeCondition(r), /风险否决解除/)
  const unguarded = guardedDecision(chart, decision, 'trend', 'day', null, { risk_hits:[] })
  assert.match(changeCondition(unguarded), /日线或60分/)
  for (const row of ['DD','DN','DU','UD','UN','N']) assert.ok(changeCondition({...r,row}).length)
  for (const bar of chart.value.bars) bar.volume = 10
  chart.value.bars.at(-1).volume = 20
  chart.value.caution_events = ['tentative','confirmed','invalidated'].map(display_state =>
    ({...owner, frequency:'5m', detail_visible:display_state !== 'invalidated', display_state, peak_bar_end:chart.meta.as_of}))
  chart.value.caution_events.push({...owner,frequency:'5m',calculation_segment_id:'old'})
  assert.deepEqual(decisionEvidence(chart).caution.map(e=>e.display_state), ['tentative','confirmed','invalidated'])
  assert.equal(decisionEvidence(chart).volumeRatio, '2.00')
  chart.value.bars.at(-6).calculation_segment_id = 'old'
  assert.equal(decisionEvidence(chart).volumeRatio, null)
})

test('only the selected path and reference policy can supply a short chart', () => {
  const { chart, decision } = sample()
  const source = { ...owner, bar_end: chart.meta.as_of, strategy:'trend', frequency:'60m', reference_price_policy:gap }
  decision.daily_weekly_path = { as_of:chart.meta.as_of, periods:[], history:{source} }
  assert.equal(verifyDecision(chart, decision), decision)
  for (const change of [{ physical_contract:'AG2705' }, { reference_price_policy:null }, { strategy:'fusion' }, { frequency:'1d' }]) {
    decision.daily_weekly_path.history.source = { ...source,...change }
    assert.throws(() => verifyDecision(chart, decision), /路径与主图不一致/)
  }
})


test('a pinned account clips by native execution time and keeps short-period ownership at strict cutoff', () => {
  const { chart, decision } = sample()
  chart.meta.identity.product = 'ag'
  const bar_end = chart.meta.as_of
  const cutoff = bar_end.replace('.000Z', '.000001Z')
  chart.meta.as_of = decision.cdv2.as_of = cutoff
  const run = { runId:'one', source:'published', resultDigest:'a'.repeat(64), since:'2026-12-14', through:'2026-12-14',
    contracts:['AG2706'], product:'ag', strategy:'trend',frequency:'5m' }
  const row = { trade_id:'t', quantity:1, contract:'AG2706', fees:'2', net_pnl:null, exit:null,
    entry:{id:'leg',at:bar_end,day:run.since,price:'201',fee:'2'} }
  const account = { ...run, run_id:run.runId, result_digest:run.resultDigest, status:'ready', formula_version:'v',
    profile_id:'native', input_sha256:'i', data_revision:'r', opened:row, closed:[], summary:null }
  const study = { ...owner, account, risk_hits:[], guard_version:'newow_signal_guard_v3532_v1',
    version:'newow_chart_study_v2', executable:false, strategy:'trend', frequency:'5m',
    since:run.since, through:run.through, bar_end, first_end:chart.value.bars[0].bar_end }
  assert.equal(checkedStudy(study,chart,false,run),study)
  for (const patch of [{source:'local'}, {run_id:'wrong'}, {result_digest:'b'.repeat(64)},
    {opened:{...row,entry:{...row.entry,at:cutoff}}}, {opened:{...row,contract:'AG2705'}}]) {
    assert.throws(() => checkedStudy({...study,account:{...account,...patch}},chart,false,run))
  }
  const source = { ...owner, run_id:'one', source:'published', result_digest:run.resultDigest,
    strategy:'trend', frequency:'5m', bar_end }
  const history = { version:'guiyi_backtest_path_v1', holding:true, source }
  decision.daily_weekly_path = { as_of:cutoff, periods:[], history }
  assert.equal(verifyDecision(chart,decision,false,study),decision)
  for (const patch of [{frequency:'60m'}, {source:'local'}, {bar_end:cutoff}, {result_digest:'d'.repeat(64)}]) {
    history.source = {...source,...patch}
    assert.throws(() => verifyDecision(chart,decision,false,study))
  }
})
