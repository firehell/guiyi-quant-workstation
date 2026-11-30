import { serializeMarketDetailIdentity } from './marketDetailRoute.ts'
import type { NewowFrequency } from '../types/marketDetail.ts'

export function marketHomeUnifiedProductChartQuery(symbol: string, frequency: NewowFrequency, strategy: 'trend' | 'oscillation' = 'trend') {
  return serializeMarketDetailIdentity({
    view: 'newow', symbol, strategy, seriesKind: 'actual_dominant', frequency,
  })
}

export function marketHomeViewChartQuery(view: 'newow' | 'htdy' | 'free', symbol: string, newowFrequency: NewowFrequency | null) {
  return serializeMarketDetailIdentity({
    view, symbol, ...(view === 'newow' ? { strategy: 'trend' as const } : {}),
    seriesKind: 'actual_dominant', frequency: view === 'newow' ? (newowFrequency ?? failMissingNewowFrequency()) : '1d',
  })
}

function failMissingNewowFrequency(): never {
  throw new Error('Newow frequency capability is required')
}
