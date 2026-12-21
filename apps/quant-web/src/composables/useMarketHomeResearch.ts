import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { homeSnapshotCache } from '@/api/homeSnapshotCache'
import { getProductResearch } from '@/api/market'
import { invalidateMarketWatchOwners, readMarketWatchOwners } from '@/api/marketWatchOwners'
import { researchBoardItem, researchFailureLabel, validateCachedResearchRow, type ResearchRow } from '@/utils/marketHomeBoard'
import { createSessionResources } from '@/utils/newowSessionResources'
import type { DominantContractItem } from '@/types/market'

const resources = createSessionResources({ maxEntries: 240, immutable: true })
const MAX_AGE_MS = 7 * 86_400_000
type AcceptedRow = { row: ResearchRow; acceptedAt: number }
const daily = shallowRef(new Map<string, AcceptedRow>())
const hourly = shallowRef(new Map<string, AcceptedRow>())
const owners = shallowRef(new Map<string, DominantContractItem>())
const stale = ref(true)
const scanStale = ref(true)
let restoration: Promise<void> | undefined
let persistTimer: ReturnType<typeof setTimeout> | undefined

function withinRetention(at: number) {
  const now = Date.now()
  return Number.isFinite(at) && at <= now && now - at < MAX_AGE_MS
}

async function restore() {
  await (restoration ??= homeSnapshotCache.restore().then(() => {
    const stored = homeSnapshotCache.peek<unknown>('research-v1')?.value
    const snapshot = Array.isArray(stored) ? { daily: stored } : stored as { daily?: unknown; hourly?: unknown } | null
    for (const [list, value] of [[daily, snapshot?.daily], [hourly, snapshot?.hourly]] as const) {
      if (!Array.isArray(value)) continue
      const rows = new Map<string, AcceptedRow>()
      for (const item of value.slice(0, 120)) {
        const entry = item as Partial<AcceptedRow> | null
        const row = validateCachedResearchRow(entry?.row ?? item, list === hourly)
        if (!row) continue
        const acceptedAt = entry?.acceptedAt ?? Date.parse(`${row.data_as_of}T15:00:00+08:00`)
        if (withinRetention(acceptedAt)) rows.set(row.symbol, { row, acceptedAt })
      }
      list.value = rows
    }
  }))
  discardRows((_, entry) => withinRetention(entry.acceptedAt))
}

function discardRows(keep: (symbol: string, entry: AcceptedRow) => boolean) {
  for (const list of [daily, hourly]) {
    const retained = new Map([...list.value].filter(([symbol, entry]) => keep(symbol, entry)))
    if (retained.size === list.value.size) continue
    list.value = retained
    persist()
  }
}

function accept(list: typeof daily, entry: AcceptedRow) {
  if (list.value.get(entry.row.symbol) === entry) return
  list.value = new Map(list.value).set(entry.row.symbol, entry)
  persist()
}

function persist() {
  if (persistTimer !== undefined) clearTimeout(persistTimer)
  persistTimer = setTimeout(() => {
    persistTimer = undefined
    void homeSnapshotCache.put('research-v1', { daily: [...daily.value.values()], hourly: [...hourly.value.values()] }).catch(() => undefined)
  }, 200)
}

export function useMarketHomeResearch() {
  const running = ref(false), cancelled = ref(false), total = ref(0), done = ref(0)
  const failed = ref<string[]>([])
  const error = ref('')
  const reads = computed(() => new Map([...daily.value].map(([symbol, entry]) => [symbol, entry.row])))
  const scanReads = computed(() => new Map([...hourly.value].map(([symbol, entry]) => [symbol, entry.row])))
  let request: AbortController | null = null
  let activeScope = ''
  function cancel() {
    if (running.value) cancelled.value = true
    request?.abort()
    running.value = false
  }

  async function run(sector = '', includeHourly = false) {
    const scopeKey = JSON.stringify([sector, includeHourly])
    if (running.value && activeScope === scopeKey) return
    cancel()
    const controller = request = new AbortController()
    const { signal } = controller
    activeScope = scopeKey
    running.value = true
    cancelled.value = false
    error.value = ''
    failed.value = []
    done.value = 0
    total.value = 0
    try {
      await restore()
      if (signal.aborted) return
      const all = await readMarketWatchOwners(signal)
      if (signal.aborted) return
      const targetDay = all.reduce((max, item) => item.dominant_mapping_date > max ? item.dominant_mapping_date : max, '')
      const current = new Map(all.filter(item => item.dominant_mapping_date === targetDay)
        .map(item => [item.product.toLowerCase(), item]))
      owners.value = current
      // A failed re-read may retain the old date for the same contract. A changed
      // physical owner invalidates the old row before any new request is admitted.
      discardRows((symbol, entry) => current.get(symbol)?.actual_contract === entry.row.actual_contract)
      const scope = all.filter(item => !sector || sector === item.sector)
      total.value = scope.length
      const keyOf = (owner: typeof all[number], hour = false) =>
        JSON.stringify([owner.product.toLowerCase(), owner.actual_contract, owner.dominant_mapping_date, hour])
      if (!sector && !includeHourly && scope.some(owner => !resources.peek(keyOf(owner)))) stale.value = true
      if (includeHourly && scope.some(owner => !resources.peek(keyOf(owner, true)))) scanStale.value = true
      let next = 0
      const worker = async () => {
        while (!signal.aborted && next < scope.length) {
          const owner = scope[next++]!
          try {
            if (owner.dominant_mapping_date !== targetDay) throw new Error('STALE_MAPPING')
            const fetchRow = (hour: boolean) => resources.load(keyOf(owner, hour), async inner => {
              const result = await getProductResearch({ symbol: owner.product.toLowerCase(), seriesKind: 'contract',
                contract: owner.actual_contract, includeHourly: hour, boardQuality: true }, inner)
              return { row: researchBoardItem(owner, result), acceptedAt: Date.now() }
            }, entry => entry.row.data_as_of, signal)
            const entry = await fetchRow(includeHourly)
            if (signal.aborted) return
            const { row } = entry
            if (includeHourly) {
              accept(hourly, entry)
              const previous = daily.value.get(row.symbol)?.row
              if (!previous || previous.data_as_of < row.data_as_of) {
                accept(daily, entry)
              }
              if (!row.hourlyBarEnd) failed.value.push(owner.actual_contract + ' 60 分钟指标不可用')
            } else accept(daily, entry)
          } catch (cause) {
            if (!signal.aborted) failed.value.push(researchFailureLabel(owner, cause))
          }
          if (!signal.aborted) done.value++
        }
      }
      await Promise.all(Array.from({ length: Math.min(3, scope.length) }, worker))
      if (!signal.aborted && !sector && !includeHourly) stale.value = failed.value.length > 0
      if (!signal.aborted && includeHourly) scanStale.value = failed.value.length > 0
    } catch {
      if (!signal.aborted) {
        stale.value = true
        scanStale.value = true
        error.value = '主力映射读取失败，当前扫描无法核对合约。'
      }
    } finally {
      if (!signal.aborted) running.value = false
    }
  }

  function clearStatus() {
    cancel()
    total.value = 0
    done.value = 0
    failed.value = []
    error.value = ''
    cancelled.value = false
  }
  function invalidate(authorityChanged = false) {
    clearStatus()
    if (authorityChanged) owners.value = new Map()
    stale.value = true
    scanStale.value = true
    resources.invalidate()
    invalidateMarketWatchOwners()
  }
  onScopeDispose(cancel)
  const status = computed(() => error.value || ((running.value || done.value || cancelled.value)
    ? (cancelled.value ? '已取消' : running.value ? '正在读取' : '已检查') + ' ' + done.value + ' / ' + total.value + (failed.value.length ? ' · ' + failed.value.join(' · ') : '') : ''))
  return { restore, run, cancel, clearStatus, invalidate, running, reads, scanReads, owners, stale, scanStale, status }
}
