const key = 'guiyi.workstation.desk.v1.favorites'

export function readProductFavorites(): string[] {
  try {
    const value: unknown = JSON.parse(globalThis.localStorage.getItem(key) ?? '[]')
    return Array.isArray(value) ? [...new Set(value.filter((item): item is string => typeof item === 'string' && /^[a-z]+$/.test(item)))] : []
  } catch { return [] }
}

export function saveProductFavorites(symbols: string[]) {
  try { globalThis.localStorage.setItem(key, JSON.stringify(symbols)) } catch { /* Keep the session selection. */ }
}
