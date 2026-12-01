const formalOrigin = 'http://localhost:5173'
const systemSections = new Set(['#runtime', '#quality', '#versions'])

export function formalOperationsUrl(mode: string, name: unknown, hash = ''): string | undefined {
  if (mode !== 'develop') return undefined
  if (name === 'operations') return `${formalOrigin}/workstation`
  if (name === 'system') return `${formalOrigin}/system${systemSections.has(hash) ? hash : ''}`
  return undefined
}
