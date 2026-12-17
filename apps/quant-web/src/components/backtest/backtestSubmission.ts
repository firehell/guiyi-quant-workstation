import { isRetiredStrategy } from '@/utils/retiredStrategies'
import type { BacktestSelection } from '@/api/backtestCenter'

const storagePrefix = 'guiyi.backtest.pending.'
const pending = new Map<string, string>()

interface SelectionSubmission {
  selection: BacktestSelection
  preflight_id: string
  request_key: string
}

const selectionSlot = storagePrefix + 'simple'
let selectionSubmission: SelectionSubmission | undefined

export function readSelectionSubmission(): SelectionSubmission | undefined {
  if (selectionSubmission) return selectionSubmission
  try {
    const raw = sessionStorage.getItem(selectionSlot)
    if (!raw) return
    const request = JSON.parse(raw) as Partial<SelectionSubmission>
    const input = request.selection
    if (typeof request.request_key !== 'string' || !/^[a-f0-9-]{36}$/.test(request.request_key)
      || typeof request.preflight_id !== 'string' || !/^[a-f0-9]{64}$/.test(request.preflight_id)
      || !input || typeof input.product !== 'string' || !/^[a-zA-Z]{1,8}$/.test(input.product)
      || isRetiredStrategy(input.strategy_id) || typeof input.strategy_id !== 'string' || !/^[a-zA-Z0-9_-]{1,64}$/.test(input.strategy_id)
      || typeof input.signal_frequency !== 'string' || !/^[0-9]+[mdw]$/.test(input.signal_frequency)
      || typeof input.start !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(input.start)
      || typeof input.end !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(input.end) || input.start > input.end) return
    const { product, strategy_id, signal_frequency, start, end } = input
    selectionSubmission = {
      request_key: request.request_key, preflight_id: request.preflight_id,
      selection: { product, strategy_id, signal_frequency, start, end },
    }
    return selectionSubmission
  } catch {
    // A blocked session store still permits retrying until the page reloads.
    return
  }
}

export function rememberSelectionSubmission(selection: BacktestSelection, preflight_id: string, request_key: string) {
  const request = readSelectionSubmission() ?? { request_key, selection, preflight_id }
  selectionSubmission = request
  try {
    sessionStorage.setItem(selectionSlot, JSON.stringify(request))
  } catch {
    // The exact original request remains available in memory.
  }
  return request
}

export function clearSelectionSubmission(request_key: string) {
  if (readSelectionSubmission()?.request_key !== request_key) return
  selectionSubmission = undefined
  try {
    sessionStorage.removeItem(selectionSlot)
  } catch {
    // The resolved request has already been cleared from memory.
  }
}

function canonicalBody(body: unknown) {
  return JSON.stringify(body, (_, value: unknown) => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return value
    return Object.fromEntries(Object.entries(value).sort(([left], [right]) => left.localeCompare(right)))
  })
}

/** Store a digest of the submitted body and the key until the server acknowledges it. */
export async function pendingRunRequest(action: 'selection' | 'submit' | 'rerun' | 'extend' | 'holdout' | 'experiment', body: unknown) {
  const encoded = new TextEncoder().encode(canonicalBody(body))
  const digest = await crypto.subtle.digest('SHA-256', encoded)
  const hex = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
  const scope = `${storagePrefix}${action}.${hex}`
  let stored: string | null = null
  try {
    stored = sessionStorage.getItem(scope)
  } catch {
    // A blocked session store still permits retrying within the current page session.
  }
  const key = pending.get(scope) ?? (stored && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(stored) ? stored : crypto.randomUUID())
  pending.set(scope, key)
  try {
    sessionStorage.setItem(scope, key)
  } catch {
    // Keep the key in memory for the current page session.
  }
  return {
    key,
    accepted() {
      if (pending.get(scope) === key) pending.delete(scope)
      try {
        if (sessionStorage.getItem(scope) === key) sessionStorage.removeItem(scope)
      } catch {
        // The acknowledgement already resolved the request in the current page session.
      }
    },
  }
}
