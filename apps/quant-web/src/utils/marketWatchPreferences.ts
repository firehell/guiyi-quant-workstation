import { ref, watch } from 'vue'

export function readMarketWatchPreference<T>(name: string, decode: (value: unknown) => T, fallback: T): T {
  try {
    const value = localStorage.getItem(`guiyi.watch.v1:${name}`)
    return value === null ? fallback : decode(JSON.parse(value))
  } catch { return fallback }
}

export function saveMarketWatchPreference(name: string, value: unknown) {
  try { localStorage.setItem(`guiyi.watch.v1:${name}`, JSON.stringify(value)) } catch { /* Optional display preference. */ }
}

export function useMarketWatchPreference<T>(name: string, fallback: T, decode: (value: unknown) => T) {
  const value = ref(readMarketWatchPreference(name, decode, fallback))
  watch(value, snapshot => saveMarketWatchPreference(name, snapshot), { deep: true, flush: 'sync' })
  return value
}

export function watchText(value: unknown, limit = 80): string {
  return typeof value === 'string' ? value.slice(0, limit) : ''
}
