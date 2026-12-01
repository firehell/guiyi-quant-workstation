import type { KlineMarker } from '../types/market.ts'
export interface OwnedSignalMarker {
  strategy: string; frequency: string; barEnd: string; physicalContract: string
  formulaVersion?: string
  source: 'historical_replay'; marker: KlineMarker
}
function key(signal: OwnedSignalMarker): string {
  return [signal.strategy, signal.frequency, Date.parse(signal.barEnd), signal.physicalContract.toUpperCase()].join('|')
}
/** Returns the Canonical replay markers for the requested identity. */
export function canonicalHistoryMarkers(historical: readonly OwnedSignalMarker[], identity: { strategy: string; frequency: string }): KlineMarker[] {
  const unique = new Map<string, OwnedSignalMarker>()
  for (const item of historical) {
    if (item.source === 'historical_replay' && item.strategy === identity.strategy && item.frequency === identity.frequency
      && Number.isFinite(Date.parse(item.barEnd)) && Boolean(item.physicalContract)) unique.set(`${key(item)}|${item.marker.id}`, item)
  }
  return [...unique.values()].sort((a, b) => Date.parse(a.barEnd) - Date.parse(b.barEnd)).map(item => item.marker)
}
