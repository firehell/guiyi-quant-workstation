<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, shallowRef, watch } from 'vue'
import MarketContractMonths from './MarketContractMonths.vue'
import type { DominantContractItem } from '@/types/market'
import { readMarketWatchOwners, restoreMarketWatchOwners } from '@/api/marketWatchOwners'
import { useMarketWatchPreference, watchText } from '@/utils/marketWatchPreferences'
import { lastWorkstationChartIdentity } from '@/utils/workstationRoutes'
import { productSectorLabel } from '@/utils/productDirectory'

const props = defineProps<{ reloadSequence: number }>()
const emit = defineEmits<{ chart: [symbol: string, contract?: string] }>()
const owners = shallowRef<DominantContractItem[]>([])
const state = ref<'loading' | 'ready' | 'error'>('loading')
const search = useMarketWatchPreference('contracts:search', '', value => watchText(value))
const lastChart = lastWorkstationChartIdentity()
const product = useMarketWatchPreference('contracts:product', lastChart?.symbol ?? '', value => watchText(value, 12))
let controller: AbortController | null = null
async function read(refresh = false) {
  controller?.abort()
  const owner = controller = new AbortController()
  state.value = 'loading'
  if (!owners.value.length) void restoreMarketWatchOwners().then(rows => {
    if (!owner.signal.aborted && state.value !== 'ready' && !owners.value.length) accept(rows)
  }).catch(() => undefined)
  try {
    const response = await readMarketWatchOwners(owner.signal, refresh)
    if (owner.signal.aborted) return
    accept(response)
    state.value = 'ready'
  } catch { if (!owner.signal.aborted) state.value = 'error' }
}
function accept(rows: DominantContractItem[]) {
  owners.value = rows
  if (!rows.some(item => item.product === product.value)) product.value = rows[0]?.product ?? ''
}
onMounted(() => { void read() })
watch(() => props.reloadSequence, () => { void read(true) })
onScopeDispose(() => controller?.abort())
const shown = computed(() => {
  const query = search.value.trim().toLowerCase()
  return owners.value.filter(item => [item.product_name, item.product, item.actual_contract, item.exchange].some(text => text.toLowerCase().includes(query)))
})
</script>
<template>
  <div class="board-heading"><div><h1>合约列表</h1><p>最近有效的真实主力映射与物理合约</p></div><button @click="read(true)" :disabled="state === 'loading'">刷新</button></div>
  <section class="board-panel"><header class="board-panel-head"><h2>行情序列</h2><small>{{ shown.length }} 个合约</small></header>
    <MarketContractMonths v-if="owners.length" :product="product" :owners="owners" :active-product="lastChart?.symbol" :active-contract="lastChart?.contract" :series-kind="lastChart?.seriesKind" @product="product = $event" @select="(symbol, contract) => emit('chart',symbol,contract)" />
    <div class="board-toolbar"><input v-model="search" type="search" placeholder="搜索品种 / 合约 / 交易所" aria-label="搜索合约"></div>
    <p v-if="state === 'loading' && owners.length" role="status" class="board-warning">保留上次映射日期，正在核验。</p>
    <p v-if="state === 'error'" role="alert" class="board-warning">主力映射读取失败{{ owners.length ? '，下方保留上次的映射日期。' : '，暂无已核验合约。' }}</p>
    <div class="board-table-wrap"><table><thead><tr><th>品种</th><th>物理合约</th><th>交易所</th><th>板块</th><th>映射交易日</th><th>打开看盘</th></tr></thead><tbody>
      <tr v-for="item in shown" :key="item.product"><td><strong>{{ item.product_name }}</strong><small>{{ item.product.toUpperCase() }}</small></td><td class="mono">{{ item.actual_contract }}</td><td>{{ item.exchange }}</td><td>{{ productSectorLabel(item.sector) }}</td><td>{{ item.dominant_mapping_date }}</td><td><div class="board-actions"><button :aria-pressed="product === item.product" @click="product = item.product">合约月份</button><button @click="emit('chart',item.product.toLowerCase())">真实主力</button><button @click="emit('chart',item.product.toLowerCase(),item.actual_contract.toUpperCase())">指定合约</button></div></td></tr>
      <tr v-if="!shown.length"><td colspan="6" class="board-empty">{{ state === 'loading' ? '正在读取主力映射…' : state === 'error' ? '合约目录不可用' : '没有匹配合约' }}</td></tr>
    </tbody></table></div><footer>真实主力随有效映射切换，指定合约固定到所选月份。</footer>
  </section>
</template>
