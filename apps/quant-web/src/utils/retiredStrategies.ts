// Offline-only IDs can still occur in bookmarks, pending submissions and old API responses.
const retiredStrategies = new Set(['bd_dual_tranche', 'luyao_price_action', 'luyao_mechanical', 'bd_luyao'])

export function isRetiredStrategy(id: unknown): boolean {
  return typeof id === 'string' && retiredStrategies.has(id.trim().toLowerCase())
}
