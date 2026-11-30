import { computed, onMounted, onScopeDispose, shallowRef } from 'vue'
import { readSubingPortfolioStatus } from '@/api/subingPortfolio'
import { projectSubingAccount } from '@/utils/workstationAccounts'

function useAccountRead<T>(read: (signal: AbortSignal) => Promise<T>) {
  const value = shallowRef<T | null>(null)
  const status = shallowRef<'loading' | 'ready' | 'error'>('loading')
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  let pending: Promise<void> | undefined
  async function load() {
    try {
      const next = await read(controller.signal)
      if (controller.signal.aborted) return
      value.value = next
      status.value = 'ready'
    } catch {
      if (!controller.signal.aborted) status.value = 'error'
    } finally {
      if (!controller.signal.aborted) timer = setTimeout(refresh, 10_000)
    }
  }
  function refresh() {
    clearTimeout(timer)
    pending ??= load().finally(() => { pending = undefined })
    return pending
  }
  onMounted(refresh)
  onScopeDispose(() => {
    controller.abort()
    clearTimeout(timer)
  })
  return { value, status, refresh }
}

export function useWorkstationAccounts() {
  const subing = useAccountRead(readSubingPortfolioStatus)
  const subingAccount = computed(() => projectSubingAccount(subing.value.value))
  const rows = computed(() => subingAccount.value.rows)
  return { subing, subingAccount, rows }
}
