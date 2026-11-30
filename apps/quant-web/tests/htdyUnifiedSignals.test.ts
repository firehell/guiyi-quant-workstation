import assert from 'node:assert/strict'
import test from 'node:test'
import { htdyReplayMarkers } from '../src/utils/htdyUnifiedSignals.ts'
const action = {action_id:'a',reference_trade_id:'t',signal_id:'s',role:'BUILD' as const,side:'LONG' as const,bar_end:'2026-10-30T07:00:00Z',trading_day:'2026-10-30',physical_contract:'JM2701',segment_id:'s',calculation_segment_id:'c',reference_price:'1400',return_pct:null,status:'OPEN' as const,recording_mode:'historical_replay' as const}
const bars = [{time:action.bar_end,physicalContract:'JM2701',open:1400,high:1401,low:1399,close:1400,volume:1}]
test('frozen actions require exact physical ownership and never use final repaint signals',()=>{
 assert.equal(htdyReplayMarkers([action],bars,'snapshot').length,1)
 assert.equal(htdyReplayMarkers([action],[{...bars[0]!,physicalContract:'JM2609'}],'snapshot').length,0)
})
