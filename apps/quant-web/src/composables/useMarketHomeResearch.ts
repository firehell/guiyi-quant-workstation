import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { getMarketDominants, getProductResearch } from '@/api/market'
import type { DominantContractItem } from '@/types/market'
import { researchBoardItem, verifiedBoardOwners, type ResearchRow } from '@/utils/marketHomeBoard'

export function useMarketHomeResearch() {
  const owners = shallowRef<DominantContractItem[]>([])
  const reads = shallowRef(new Map<string, ResearchRow>())
  const running = ref(false), cancelled = ref(false), total = ref(0), done = ref(0)
  const failed = ref<string[]>([])
  const error = ref('')
  let request: AbortController | null = null
  let single: AbortController | null = null
  function cancel() {
    if (running.value) cancelled.value = true
    request?.abort()
    single?.abort()
    running.value = false
  }
  async function run(sector = '', includeHourly = false) {
    cancel()
    const controller = request = new AbortController()
    running.value = true; cancelled.value = false; error.value = ''; failed.value = []; done.value = 0; total.value = 0
    try {
      const result = await getMarketDominants(controller.signal)
      if (controller.signal.aborted) return
      const all = verifiedBoardOwners(result.items)
      owners.value = all
      const targetDay = all.reduce((max, item) => item.dominant_mapping_date > max ? item.dominant_mapping_date : max, '')
      const scope = all.filter(item => !sector || sector === item.sector)
      total.value = scope.length
      // Invalidate prior results before rereading the scope. Older mappings cannot survive a fresh owner read.
      const keep = new Map<string, ResearchRow>()
      for (const owner of all) {
        const previous = reads.value.get(owner.product.toLowerCase())
        if (previous && sector && sector !== owner.sector && owner.dominant_mapping_date === targetDay
          && previous.actual_contract === owner.actual_contract && previous.dominant_mapping_date === targetDay) keep.set(previous.symbol, previous)
      }
      reads.value = keep
      let next = 0
      const worker = async () => {
        while (!controller.signal.aborted && next < scope.length) {
          const owner = scope[next++]!
          try {
            if (owner.dominant_mapping_date !== targetDay) throw new Error('STALE_MAPPING')
            const result = await getProductResearch({ symbol: owner.product.toLowerCase(), seriesKind: 'contract', contract: owner.actual_contract, includeHourly }, controller.signal)
            if (controller.signal.aborted) return
            const item = researchBoardItem(owner, result)
            reads.value = new Map(reads.value).set(item.symbol, item)
            if (includeHourly && (!item.hourlyBarEnd || item.hourly === 'unavailable')) failed.value.push(item.symbol.toUpperCase() + '（60分钟）')
          } catch { if (!controller.signal.aborted) failed.value.push(owner.product.toUpperCase()) }
          if (!controller.signal.aborted) done.value++
        }
      }
      await Promise.all(Array.from({ length: Math.min(3, scope.length) }, worker))
    } catch { if (!controller.signal.aborted) error.value = '主力映射读取失败，当前扫描无法核对合约。' }
    finally { if (!controller.signal.aborted) running.value = false }
  }
  async function inspect(symbol: string) {
    single?.abort()
    if (running.value || !symbol || reads.value.has(symbol)) return
    const controller = single = new AbortController()
    try {
      const directory = owners.value.length ? owners.value : verifiedBoardOwners((await getMarketDominants(controller.signal)).items)
      if (controller.signal.aborted) return
      owners.value = directory
      const owner = directory.find(item => item.product.toLowerCase() === symbol)
      if (!owner) return
      const result = await getProductResearch({ symbol, seriesKind: 'contract', contract: owner.actual_contract }, controller.signal)
      if (!controller.signal.aborted && !running.value) reads.value = new Map(reads.value).set(symbol, researchBoardItem(owner, result))
    } catch { /* The quote card keeps the recorded coverage gap. */ }
  }
  function clearStatus() {
    cancel()
    total.value = 0
    done.value = 0
    failed.value = []
    error.value = ''
    cancelled.value = false
  }
  function invalidate() { clearStatus(); reads.value = new Map(); owners.value = [] }
  onScopeDispose(cancel)
  const status = computed(() => error.value || ((running.value || done.value || cancelled.value)
    ? (cancelled.value ? '已取消' : running.value ? '正在读取' : '已读取') + ' ' + done.value + ' / ' + total.value + (failed.value.length ? ' · 缺失 ' + failed.value.join('、') : '') : ''))
  return { run, cancel, clearStatus, inspect, invalidate, running, reads, owners, status }
}
