import test from 'node:test'
import assert from 'node:assert/strict'
import { boardQualityText, boardRows, defaultScan, researchBoardItem, researchFailureLabel, scanBoardRows, sortBoardRows } from '../src/utils/marketHomeBoard.ts'
import { messageQueryIdentity } from '../src/api/marketMessages.ts'
import type { DominantContractItem, MarketHomeLiveItem, ProductResearchResponse } from '../src/types/market.ts'

const owner: DominantContractItem = { product: 'ag', product_name: '白银', exchange: 'SHFE', sector: 'precious', actual_contract: 'AG2702', dominant_mapping_date: '2026-12-04' }
const bar = { bar_end: '2026-12-03T07:00:00Z', trading_day: '2026-12-03', open: 102, high: 103, low: 100, close: 103, volume: 1234, open_interest: 500, turnover: 10000 }
const research: ProductResearchResponse = {
  symbol: 'ag', product_name: owner.product_name, exchange: owner.exchange, sector: owner.sector,
  series_kind: 'contract', contract: owner.actual_contract, current_dominant: owner.actual_contract, metric_contract: owner.actual_contract, dominant_mapping_date: owner.dominant_mapping_date,
  daily_trend: 'up', weekly_trend: 'down', as_of: bar.trading_day, volume_ratio20: 1.6, oi_change_1d: 0.05, ema21_slope_bps: 1.2,
  daily_range_break: 'above', hourly_trend: 'down', hourly_bar_end: bar.bar_end, hourly_trading_day: bar.trading_day,
  recent_daily: [{ ...bar, bar_end:'2026-12-02T07:00:00Z', trading_day:'2026-12-02', close:100 },bar],
  position20:null,distance_to_20d_high:null,distance_to_20d_low:null,turnover_change_5d:null,atr14_percentile252:null,
}
const read = (result = research) => boardRows([owner], [researchBoardItem(owner, result)], new Map())

test('scans the verified physical owner after the next mapping opens, preserving both dates', () => {
  const row = read()[0]!
  assert.equal(row.mappingDay,'2026-12-04'); assert.equal(row.dailyAsOf,'2026-12-03')
  assert.equal(row.volume,1234); assert.equal(row.interest,500)
  assert.equal(scanBoardRows([row],{ ...defaultScan, oiMin:5,volumeMin:1.6,slopeMin:1,breakout:true }).length,1)
  assert.equal(scanBoardRows([row],{ ...defaultScan,resonance:true }).length,0)
  assert.equal(scanBoardRows([row],{ ...defaultScan,period:'60m',direction:'down' }).length,1)
  assert.equal(scanBoardRows(read({...research,hourly_trading_day:'2026-12-02'}),{ ...defaultScan,period:'60m' }).length,0)
  assert.throws(()=>researchBoardItem(owner,{...research,metric_contract:'AG2701'}))
  assert.throws(()=>researchBoardItem(owner,{...research,as_of:'2026-12-06'}))
})
test('a new live owner with no comparison never inherits the previous physical contract metrics', () => {
  const next: MarketHomeLiveItem = { symbol:'ag',physicalContract:'AG2703',tradingDay:'2026-12-04',barEnd:'2026-12-03T13:01:00Z',price:105,previousClose:null,priceChange:null,source:'completed_1m',availability:'live',phase:'TRADING',reason:null }
  const row = boardRows([owner],[researchBoardItem(owner,research)],new Map([['ag',next]]))[0]!
  assert.equal(row.contract,'AG2703'); assert.equal(row.price,105); assert.equal(row.change,null)
  assert.equal(row.ratio,null); assert.equal(row.dailyAsOf,null); assert.equal(row.daily,'unavailable')
  assert.equal(scanBoardRows([row],defaultScan).length,0)
  assert.equal(sortBoardRows([row,...read()],'ratio',false)[0]?.ratio,1.6)
})
test('message cursor and cache identities include the requested action', () => {
  const q = { startDay:'2026-12-01',endDay:'2026-12-03',symbol:'',strategy:'',frequency:'',search:'' }
  assert.notEqual(messageQueryIdentity({...q,action:'BUILD'}),messageQueryIdentity({...q,action:'CLEAR'}))
  assert.equal(messageQueryIdentity(q),messageQueryIdentity({...q,action:''}))
})

test('scan distinguishes unknown inputs from a fully evaluated zero match', async () => {
  const { missingScanInputs } = await import('../src/utils/marketHomeBoard.ts')
  const row = read()[0]!
  const criteria = { ...defaultScan, volumeMin: 100, breakout:true, period:'60m' as const }
  assert.deepEqual(missingScanInputs(row, criteria),[])
  assert.equal(scanBoardRows([row],criteria).length,0)
  assert.deepEqual(missingScanInputs({...row, ratio:null, breakout:null, hourlyBarEnd:null}, criteria),['60分钟方向','量比','区间突破'])
  const weeklyScan = { ...defaultScan, period: '1w' as const }
  assert.deepEqual(missingScanInputs({ ...row, weekly: 'unavailable' }, weeklyScan), ['周线方向'])
  assert.equal(scanBoardRows([{ ...row, weekly: 'unavailable' }], weeklyScan).length, 0)
})

test('research failures distinguish historical price quality from mapping and transport errors', () => {
  const failure = (status: number, code: string) => ({ response: { status, data: { detail: { code } } } })
  assert.equal(researchFailureLabel(owner, failure(409, 'PRICE_UNAVAILABLE')), 'AG2702 部分历史价格不可用，无法更新指标')
  assert.equal(researchFailureLabel(owner, new Error('STALE_MAPPING')), 'AG2702 合约或日期待核验')
  assert.equal(researchFailureLabel(owner, failure(500, 'PRICE_UNAVAILABLE')), 'AG2702 指标读取失败')
  assert.equal(researchFailureLabel(owner, failure(409, 'INTERNAL')), 'AG2702 指标读取失败')
  assert.equal(researchFailureLabel(owner, null), 'AG2702 指标读取失败')
})

test('the board keeps verified metrics and reports source interruptions on the matching contract', () => {
  const row = read({ ...research, quality_reasons: ['daily_price_interrupted', 'weekly_price_interrupted'] })[0]!
  assert.equal(row.ratio, 1.6)
  assert.equal(boardQualityText(row), '日线从最后一次缺价后重算 · 周线从最后一次缺价后重算')
  assert.equal(boardQualityText(read()[0]!), '')
})
