import assert from 'node:assert/strict'
import { it } from 'node:test'
import { canonicalHistoryMarkers, type OwnedSignalMarker } from '../src/utils/historicalSignalMerge.ts'
const identity = { symbol: 'jm', strategy: 'htdy', frequency: '15m' }
function item(id: string, source: OwnedSignalMarker['source'], contract = 'JM2701', version: string | undefined = 'v1'): OwnedSignalMarker {
  return { ...identity, formulaVersion: version, barEnd: '2026-10-23T07:00:00Z', physicalContract: contract, source, marker: { id, time: '2026-10-23T07:00:00Z', label: id, tone: 'htdy', position: 'aboveBar', shape: 'circle' } }
}
it('Canonical history keeps only the exact strategy and frequency', () => {
  const historical = item('h', 'historical_replay')
  assert.deepEqual(canonicalHistoryMarkers([historical, { ...item('a', 'historical_replay'), frequency: '1d' }], identity).map(x => x.id), ['h'])
  assert.deepEqual(canonicalHistoryMarkers([item('wrong', 'historical_replay', '')], identity), [])
  assert.equal(historical.formulaVersion, 'v1')
})
