import { getMarketContractDirectory, getMarketDominants } from './market'
import { createSessionResources } from '../utils/newowSessionResources'
import { verifiedBoardOwners } from '../utils/marketHomeBoard'
import type { DominantContractItem } from '../types/market.ts'
import { homeSnapshotCache } from './homeSnapshotCache'

const owners = createSessionResources({ maxEntries: 1, ttl: 60_000 })
const key = 'watch-owners'
const contracts = createSessionResources({ maxEntries: 12 })

export function readMarketWatchOwners(signal: AbortSignal, refresh = false) {
  return owners.load(key, async inner => {
    const rows = verifiedBoardOwners((await getMarketDominants(inner)).items)
    if (!inner.aborted) void homeSnapshotCache.put('owners-v1', rows).catch(() => undefined)
    return rows
  }, rows => JSON.stringify(rows.map(row => [row.product, row.actual_contract, row.dominant_mapping_date])), signal, refresh)
}

export async function restoreMarketWatchOwners(): Promise<DominantContractItem[]> {
  await homeSnapshotCache.restore()
  const rows = homeSnapshotCache.peek<DominantContractItem[]>('owners-v1')?.value
  if (!Array.isArray(rows) || rows.length > 120 || rows.some(row => !row
    || ![row.product, row.product_name, row.actual_contract, row.exchange, row.sector, row.dominant_mapping_date]
      .every(value => typeof value === 'string'))) return []
  try { return verifiedBoardOwners(rows) } catch { return [] }
}

export function invalidateMarketWatchOwners() {
  owners.invalidate(key)
  contracts.invalidate()
}

export function readMarketWatchContracts(symbol: string, signal: AbortSignal, refresh = false) {
  return contracts.load(symbol, inner => getMarketContractDirectory(symbol, inner), JSON.stringify, signal, refresh)
}
