const formalOrigin = 'http://localhost:5173'
const systemSections = new Set(['#runtime', '#quality', '#versions'])

export function formalOperationsUrl(mode: string, name: unknown, hash = '', query: Record<string, unknown> = {}): string | undefined {
  if (mode !== 'develop') return undefined
  if (name === 'operations') return `${formalOrigin}/workstation`
  if (name === 'system' && hash === '#quality') {
    if (query.night_repair === '1') return undefined
    const url = new URL('/system', formalOrigin)
    for (const key of ['symbol', 'contract', 'frequency', 'trading_day', 'endpoint', 'endpoint_kind', 'observed_at']) {
      if (typeof query[key] === 'string' && query[key].length <= 64) url.searchParams.set(key, query[key])
    }
    url.hash = hash
    return url.href
  }
  if (name === 'system') return `${formalOrigin}/system${systemSections.has(hash) ? hash : ''}`
  return undefined
}
