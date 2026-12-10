<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, shallowRef } from 'vue'
import MarketContractMonths from '@/components/market/MarketContractMonths.vue'
import { readMarketWatchOwners } from '@/api/marketWatchOwners'
import type { DominantContractItem } from '@/types/market'
import { physicalContract, type WorkstationAccountSource, type WorkstationContractActivity } from '@/utils/workstationAccounts'
import { isRetiredProduct } from '@/utils/retiredProducts'

const props = defineProps<{ activeContract?: string | null; activeProduct: string; seriesKind?: string; activity: WorkstationContractActivity[]; verifiedSources: Record<WorkstationAccountSource, boolean> }>()
const emit = defineEmits<{ select: [item: ContractChoice]; dominant: [product: string] }>()
interface ContractChoice { product: string; contract: string; name: string }
const storageKey = 'guiyi.workstation.watchlist.v1'
function readWatched(): ContractChoice[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(storageKey) ?? '[]')
    if (!Array.isArray(value)) return []
    return value.filter(item => item && typeof item.product === 'string' && typeof item.contract === 'string'
      && typeof item.name === 'string' && !isRetiredProduct(item.product)
      && physicalContract(item.product, item.contract) === item.contract)
  } catch { return [] }
}
const monthProduct = ref(props.activeProduct)
function openMonth(product: string, contract?: string) {
  if (!contract) { emit('dominant', product); return }
  emit('select', { product, contract, name: productNames.value.get(product) ?? product.toUpperCase() })
}
const watched = shallowRef(readWatched())
const dominants = shallowRef<DominantContractItem[]>([])
const directoryStatus = ref<'loading' | 'ready' | 'error'>('loading')
const filter = ref<'active' | 'watched' | 'all'>('all')
const search = ref('')
const controller = new AbortController()
onMounted(async () => {
  try {
    const result = await readMarketWatchOwners(controller.signal)
    if (controller.signal.aborted) return
    dominants.value = result
    directoryStatus.value = 'ready'
  } catch { if (!controller.signal.aborted) directoryStatus.value = 'error' }
})
onScopeDispose(() => controller.abort())
const productNames = computed(() => new Map(dominants.value.map(item => [item.product.toLowerCase(), item.product_name])))
const active = computed(() => props.activity.filter(row => !isRetiredProduct(row.product)).map(row => ({
  product: row.product, contract: row.contract, name: productNames.value.get(row.product) ?? row.product.toUpperCase(),
})))
const defaultContracts = computed(() => dominants.value.flatMap(item => {
  const contract = typeof item.actual_contract === 'string' ? physicalContract(item.product, item.actual_contract) : null
  return contract ? [{ product: item.product.toLowerCase(), contract, name: item.product_name }] : []
}))
const mappingByContract = computed(() => new Map(dominants.value.map(item => [item.actual_contract.toUpperCase(), item])))
const shown = computed(() => {
  const items = filter.value === 'active' ? active.value : filter.value === 'watched' ? watched.value
    : [...defaultContracts.value, ...active.value, ...watched.value]
  const query = search.value.trim().toLowerCase()
  return [...new Map(items.map(item => [item.contract, item])).values()]
    .filter(item => `${item.contract} ${item.product} ${item.name}`.toLowerCase().includes(query))
})
const activeChoice = computed<ContractChoice | null>(() => {
  const contract = props.activeContract && physicalContract(props.activeProduct, props.activeContract)
  return contract ? { product: props.activeProduct, contract, name: productNames.value.get(props.activeProduct) ?? props.activeProduct.toUpperCase() } : null
})
const activeActivity = computed(() => props.activity.filter(row => row.contract === activeChoice.value?.contract))
const isWatched = (contract: string) => watched.value.some(item => item.contract === contract)
function toggle(item: ContractChoice) {
  watched.value = isWatched(item.contract) ? watched.value.filter(row => row.contract !== item.contract)
    : [...watched.value, item]
  try { localStorage.setItem(storageKey, JSON.stringify(watched.value)) } catch { /* The list stays usable for this session. */ }
}
const filters = [{ id: 'active', label: '持仓/挂单' }, { id: 'watched', label: '重点关注' }, { id: 'all', label: '全部' }] as const
</script>

<template>
  <section class="contract-strip" aria-label="合约列表">
    <MarketContractMonths :owners="dominants" :product="monthProduct" :active-product="activeProduct" :active-contract="activeContract" :series-kind="seriesKind"
      @product="monthProduct = $event" @select="openMonth"/>
    <div class="contract-strip__controls">
      <div role="group" aria-label="合约筛选">
        <button v-for="option in filters" :key="option.id" type="button" :aria-pressed="filter === option.id" @click="filter = option.id">{{ option.label }}</button>
      </div>
      <input v-model="search" type="search" aria-label="搜索合约" placeholder="搜索合约或品种">
      <button v-if="activeChoice" type="button" :aria-pressed="isWatched(activeChoice.contract)" @click="toggle(activeChoice)">{{ isWatched(activeChoice.contract) ? '移出重点关注' : '加入重点关注' }}</button>
    </div>
    <ul v-if="activeActivity.length" class="active-activity" aria-label="当前合约账户记录">
      <li v-for="row in activeActivity" :key="row.source">
        {{ row.account }} · {{ verifiedSources[row.source] ? '已读取' : '最近快照待核验' }} {{ [...row.positions, ...row.actions.map(action => action.label)].join(' / ') }}
      </li>
    </ul>
    <p v-if="filter === 'active'" class="note">已读取的账户持仓与待处理记录 · 账户核验与覆盖见运行台</p>
    <p v-if="filter === 'all' && directoryStatus === 'error'" role="status">当前主力合约目录读取失败。</p>
    <div v-if="shown.length" class="contract-strip__list">
      <table>
        <thead><tr><th>品种 / 合约</th><th>主力映射日</th><th>行情序列</th><th>关注</th></tr></thead>
        <tbody><tr v-for="item in shown" :key="item.contract">
          <td><strong>{{ item.name }}</strong><small>{{ item.contract }}</small></td>
          <td>{{ mappingByContract.get(item.contract)?.dominant_mapping_date ?? '—' }}</td>
          <td><div class="contract-strip__series">
            <button v-if="mappingByContract.get(item.contract)?.product.toLowerCase() === item.product" type="button"
              :aria-pressed="seriesKind === 'actual_dominant' && item.product === activeProduct" @click="emit('dominant', item.product)">真实主力</button>
            <button type="button" :aria-pressed="seriesKind === 'contract' && item.contract === activeContract" @click="emit('select', item)">指定合约</button>
          </div></td>
          <td><button type="button" :aria-label="`${isWatched(item.contract) ? '取消关注' : '关注'} ${item.contract}`" :aria-pressed="isWatched(item.contract)" @click="toggle(item)">{{ isWatched(item.contract) ? '★' : '☆' }}</button></td>
        </tr></tbody>
      </table>
    </div>
    <p v-else-if="filter === 'all' && directoryStatus === 'loading'" role="status">正在读取合约目录…</p>
    <p v-else class="note">{{ search ? '没有匹配的合约' : filter === 'watched' ? '尚未添加关注合约' : '当前列表没有已读取的合约' }}</p>
  </section>
</template>

<style scoped>
.contract-strip { border-bottom: 1px solid var(--gy-border-subtle); padding-block: 8px; }
.active-activity { list-style: none; margin: 8px 0; padding: 0; color: var(--gy-text-secondary); font-size: 12px; }
.contract-strip__controls, .contract-strip__controls > div, .contract-strip__series { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
input, button { font: inherit; color: inherit; border: 1px solid var(--gy-border-strong); background: var(--gy-bg-panel); border-radius: var(--gy-radius-md); padding: 4px 8px; min-height: 30px; }
button { cursor: pointer; white-space: nowrap; }
button:hover { background: var(--gy-bg-hover); }
button[aria-pressed=true] { color: var(--gy-link); background: var(--gy-bg-selected); border-color: var(--gy-border-focus); }
.contract-strip__list { max-height: 52vh; overflow: auto; margin-top: 12px; }
table { width:100%; text-align:left; border-collapse:separate; border-spacing:0; }
th,td { padding: 7px 5px; border-bottom: 1px solid var(--gy-border-subtle); }
th { position:sticky; top:0; background:var(--gy-bg-panel); color:var(--gy-text-secondary); font-weight:500; white-space:nowrap; }
td small { display:block; color:var(--gy-text-muted); font: 12px var(--gy-font-mono); }
.note { font-size: 12px; color: var(--gy-text-secondary); margin: 5px 0 0; }
</style>
