// Historical IDs can still occur in bookmarks, pending submissions and archived evidence.
const retiredStrategies = new Set([
  'bd_dual_tranche', 'luyao_price_action', 'luyao_mechanical', 'bd_luyao', 'subing_v5', 'subing_portfolio_16',
])

export function isRetiredStrategy(id: unknown): boolean {
  return typeof id === 'string' && retiredStrategies.has(id.trim().toLowerCase())
}
