import { strict as assert } from 'node:assert'
import test from 'node:test'
import { effectScope, ref } from 'vue'
import { minutePoints, minuteSessionGrid, checkMinutePage, type MinuteSession } from '../src/utils/newowMinuteMarket.ts'
import { useNewowMinuteMarket } from '../src/composables/useNewowMinuteMarket.ts'
import type { BarData, MarketBarsPageResponse, MarketBarsPageRequest, CanonicalBarDto } from '../src/types/market.ts'
import type { MarketDetailIdentity } from '../src/types/marketDetail.ts'

const day = '2026-11-30', previous = '2026-11-27'
const session: MinuteSession = { symbol: 'ag', trading_day: day, previous_trading_day: previous,
  windows: [{start: previous+'T21:00:00+08:00', end: '2026-11-28T02:30:00+08:00'},
    {start: day+'T09:00:00+08:00', end: day+'T10:15:00+08:00'},
    {start: day+'T10:30:00+08:00', end: day+'T11:30:00+08:00'}] }
const grid = minuteSessionGrid(session, 'ag', day)
const id: MarketDetailIdentity = {view: 'newow', symbol: 'ag', seriesKind: 'actual_dominant', frequency: '1d'}

function row(end: string, tradeDay = day, price = 100): CanonicalBarDto {
  return {trading_day: tradeDay, bar_end: end, close: price, open: price, high: price, low: price,
    volume: 2, turnover: null, open_interest: null}
}
function bar(slot: number, changes: Partial<BarData> = {}): BarData {
  return {time: grid.times[slot], trading_day: day, physicalContract: 'AG2612', marketSource: 'canonical',
    open: 100, high: 100, low: 100, close: 100, volume: 2, ...changes}
}
function page(request: MarketBarsPageRequest, rows: CanonicalBarDto[], more = false): MarketBarsPageResponse {
  return {request: {...request, contract: request.contract ?? null, before: request.before ?? null, limit: request.limit!},
    canonical_coverage: rows.length ? {start: rows[0].bar_end,end: rows.at(-1)!.bar_end} : null,
    bars: rows, resolved_contract_segments: [{contract:'AG2612',start_trading_day: day,end_trading_day: day}],
    page: {has_more_before: more, next_before: more ? rows[0].bar_end : null}}
}
async function settle() { await new Promise(resolve => setImmediate(resolve)) }

test('night retains Friday and Saturday timestamps on the Monday grid with breaks compressed', () => {
  assert.equal(grid.times.length, 465)
  assert.equal(grid.times[329], '2026-11-27T18:30:00.000Z')
  assert.equal(grid.times[330], '2026-11-30T01:01:00.000Z')
  assert.equal(grid.times[405], '2026-11-30T02:31:00.000Z')
  assert.throws(() => minuteSessionGrid({...session, windows: [...session.windows].reverse()}, 'ag', day))
})
test('only completed same-owner minutes enter the point sequence; gaps and verified no-trade are distinct', () => {
  const zero = {open:0,high:0,low:0,close:0,volume:0}
  const bars = [bar(0),bar(1, zero),bar(2,{marketSource:'active_preview'}),bar(3,{marketSource:'completed_live'}),bar(4)]
  const value = minutePoints(bars, session, 'AG2612', grid.slots, Date.parse(grid.times[3]))
  assert.deepEqual(value.points.map(p => p.slot), [0,3])
  assert.equal(value.noTrade, 1)
  assert.equal(value.missing, 1)
  assert.throws(() => minutePoints([bar(0,{physicalContract:'AG2702'})], session, 'AG2612', grid.slots, Infinity))
  assert.throws(() => minutePoints([bar(0,{time: day+'T10:20:00+08:00'})], session, 'AG2612', grid.slots, Infinity))
})
test('rejects nonadvancing cursor, foreign request echo and mismatched physical segment', () => {
  const request: MarketBarsPageRequest = {symbol:'ag',series_kind:'actual_dominant',frequency:'1m',limit:300}
  const response = page(request, [row(grid.times[0])], true)
  assert.equal(checkMinutePage(response, request), response)
  assert.throws(() => checkMinutePage({...response, page:{has_more_before:true,next_before:grid.times[1]}}, request))
  assert.throws(() => checkMinutePage(response, {...request, symbol:'au'}))
  assert.throws(() => checkMinutePage({...response,resolved_contract_segments:[]}, request))
})
test('frozen cutoff counts missing tail slots; the moving feed stops at its actual latest minute', () => {
  const rows = [bar(0),bar(1)]
  const frozen = minutePoints(rows, session, 'AG2612', grid.slots, Date.parse(grid.times[4]))
  assert.equal(frozen.missing,3)
  assert.equal(frozen.observedEnd,1)
  assert.equal(minutePoints(rows, session, 'AG2612', grid.slots, Infinity).missing,0)
})

test('an exclusive close plus one microsecond admits the closing bar', () => {
  const request: MarketBarsPageRequest = { symbol:'ag', series_kind:'contract', contract:'AG2612',
    frequency:'1d', limit:1, before:'2026-11-30T03:30:00.000001Z' }
  const close = page(request, [row('2026-11-30T03:30:00Z')])
  assert.equal(checkMinutePage(close, request), close)
  const future = page(request, [row(request.before!)])
  assert.throws(() => checkMinutePage(future, request), /MINUTE_PAGE_BAR_INVALID/)
})
test('reads the complete trading day across pages and exact prior physical D1; frozen mode never opens Live', async () => {
  const queries: MarketBarsPageRequest[] = []
  let states = 0
  const scope = effectScope()
  const result = scope.run(() => useNewowMinuteMarket(ref(id), ref(grid.times[349]), {
    fetchState: async () => { states++; throw new Error() }, fetchSession: async () => session,
    fetchPage: async request => {
      queries.push(request)
      if (request.frequency === '1d') return page(request, [row(previous+'T15:00:00+08:00', previous, 95)])
      if (request.before === grid.times[50]) return page(request, grid.times.slice(0,50).map(t => row(t)))
      return page(request, grid.times.slice(50,350).map(t => row(t)), true)
    },
  }))!
  try {
    await settle()
    assert.equal(result.message.value, '')
    assert.equal(result.result.value?.baseline,95)
    assert.equal(result.result.value?.points.length,350)
    assert.equal(result.result.value?.missing,0)
    assert.equal(states,0)
    assert.equal(queries.at(-1)?.contract,'AG2612')
    assert.equal(queries.at(-1)?.before,session.windows[0].start)
    assert.equal(queries[0].before, new Date(Date.parse(grid.times[349])+1).toISOString())
  } finally { scope.stop() }
})
test('bad baseline identity stays unavailable; verified absence falls back to the first minute', async () => {
  let corrupt = true
  const scope = effectScope()
  const result = scope.run(() => useNewowMinuteMarket(ref(id),ref(grid.times[2]), {
    fetchSession: async () => session,
    fetchPage: async request => request.frequency === '1d' ? page({...request,symbol: corrupt ? 'au' : 'ag'},[])
      : page(request,[row(grid.times[0])]),
  }))!
  try {
    await settle()
    assert.equal(result.result.value,null)
    assert.match(result.message.value,/未能核实/)
    corrupt = false; result.refresh(); await settle()
    assert.equal(result.result.value?.fallback,true)
    assert.equal(result.result.value?.baseline,100)
  } finally { scope.stop() }
})

test('shows limits only from the completed daily bar of the minute owner', async () => {
  const scope = effectScope()
  const cutoff = ref(grid.times[2])
  const close = grid.times.at(-1)!
  const completedDaily = {...row(close), limit_up: 120, limit_down: 80}
  const value = scope.run(() => useNewowMinuteMarket(ref(id), cutoff, {
    fetchSession: async () => session,
    fetchPage: async request => {
      if (request.frequency === '1m') return page(request, [row(grid.times[0])])
      assert.equal(request.contract, 'AG2612')
      return request.before === session.windows[0].start
        ? page(request, [row(previous+'T15:00:00+08:00', previous, 95)])
        : page(request, [completedDaily])
    },
  }))!
  try {
    await settle()
    assert.equal(value.result.value?.priceLimits, null)
    cutoff.value = close
    await settle()
    assert.deepEqual(value.result.value?.priceLimits, {upper:120, lower:80})
    assert.equal(value.result.value?.baseline, 95)
  } finally { scope.stop() }
})
test('changing product during a pending metadata read drops that response on return', async () => {
  let resume: (s:MinuteSession) => void = () => {}
  const oldSession = new Promise<MinuteSession>(r => { resume = r })
  const scope = effectScope()
  const selected = ref({...id})
  const result = scope.run(() => useNewowMinuteMarket(selected, ref(grid.times[0]), {
    fetchSession: async () => oldSession, fetchPage: async request => page(request,request.symbol === 'ag' ? [row(grid.times[0])] : []),
  }))!
  try {
    await settle(); selected.value = {...id, symbol:'au'}; await settle()
    resume(session); await settle()
    assert.equal(result.result.value, null)
    assert.match(result.message.value, /暂无/)
  } finally { scope.stop() }
})

test('fresh tick preview is separate from completed points, disappears on rollover and never enters volume', async () => {
  const base = Math.floor(Date.now() / 60_000) * 60_000
  const now = new Date(base + 20_000).toISOString()
  const window: MinuteSession = {...session, windows: [{start: new Date(base - 60_000).toISOString(), end: new Date(base + 120_000).toISOString()}]}
  const scope = effectScope()
  const clock = Date.now
  Date.now = () => base + 21_000
  const state = {symbol:'ag', series_kind:'actual_dominant', frequency:'1m', operational:true, phase:'TRADING',
    trading_day:day, live_eligible:true,live_available:true,live_contract:'AG2612',canonical_end:null,after_market:{},display_preview:true} as const
  const socket = {onopen:null, onclose:null, onmessage:null as ((event: {data:string}) => void) | null,close() {}}
  const result = scope.run(() => useNewowMinuteMarket(ref(id),ref(null), {
    fetchSession: async () => window,
    fetchPage: async r => page(r, r.frequency === '1d' ? [] : [row(new Date(base).toISOString())]),
    fetchState: async () => state, createWebSocket: () => socket, resolveWsURL: () => 'ws://127.0.0.1/ws',
  }))!
  try {
    await settle()
    const quote = {stale:false, observed_at:now,received_at:now,contract:'AG2612',trading_day:day,
      generation:'1',last_price:'103',bids:[],asks:[]}
    const send = (value: unknown) => socket.onmessage!({data:JSON.stringify(value)})
    send({type:'preview',quote,activity:null})
    assert.deepEqual(result.preview.value,{price:103,time:now})
    assert.deepEqual(result.result.value?.points.map(p => [p.price,p.volume]),[[100,2]])
    send({type:'preview',quote:{...quote,stale:true},activity:null})
    assert.equal(result.preview.value,null)
    send({type:'preview',quote,activity:null})
    send({type:'state',state:{...state,live_contract:'AG2701'}})
    assert.equal(result.preview.value,null)
  } finally { scope.stop(); Date.now = clock }
})
