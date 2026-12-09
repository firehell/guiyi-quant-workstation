import { isRetiredProduct } from './retiredProducts.ts'

const key = 'guiyi.workstation.desk.v1.favorites'

export function readProductFavorites(): string[] {
  try {
    const value: unknown = JSON.parse(globalThis.localStorage.getItem(key) ?? '[]')
    return Array.isArray(value) ? [...new Set(value.filter((item): item is string =>
      typeof item === 'string' && /^[a-z]+$/.test(item) && !isRetiredProduct(item)))] : []
  } catch { return [] }
}

export function saveProductFavorites(symbols: string[]) {
  try { globalThis.localStorage.setItem(key, JSON.stringify(symbols.filter(symbol => !isRetiredProduct(symbol)))) } catch { /* Keep the session selection. */ }
}
