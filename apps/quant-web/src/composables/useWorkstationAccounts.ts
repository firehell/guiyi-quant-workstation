import { computed, onMounted, shallowRef, watch } from 'vue'
import { readSubingPortfolioStatus } from '@/api/subingPortfolio'
import { projectSubingAccount } from '@/utils/workstationAccounts'

function useAccountRead<T>(read: (signal: AbortSignal) => Promise<T>, enabled: () => boolean) {
  const value = shallowRef<T | null>(null)
  const status = shallowRef<'loading' | 'ready' | 'error'>('loading')
  let controller: AbortController | null = null
  let timer: ReturnType<typeof setTimeout> | undefined
  let pending: Promise<void> | undefined
  async function load(signal: AbortSignal) {
    try {
      const next = await read(signal)
      if (signal.aborted) return
      value.value = next
      status.value = 'ready'
    } catch {
      if (!signal.aborted) status.value = 'error'
    } finally {
      if (!signal.aborted) timer = setTimeout(refresh, 10_000)
    }
  }
  function refresh() {
    if (!controller) return Promise.resolve()
    clearTimeout(timer)
    const signal = controller.signal
    pending ??= load(signal).finally(() => { if (!signal.aborted) pending = undefined })
    return pending
  }
  onMounted(() => watch(enabled, (active, _, cleanup) => {
    if (!active) return
    const abort = new AbortController()
    controller = abort
    cleanup(() => {
      abort.abort()
      clearTimeout(timer)
      controller = null
      pending = undefined
      value.value = null
      status.value = 'loading'
    })
    void refresh()
  }, { immediate: true, flush: 'sync' }))
  return { value, status, refresh }
}

export function useWorkstationAccounts(enabled: () => boolean = () => true) {
  const subing = useAccountRead(readSubingPortfolioStatus, enabled)
  const subingAccount = computed(() => projectSubingAccount(subing.value.value))
  const rows = computed(() => subingAccount.value.rows)
  return { subing, subingAccount, rows }
}
