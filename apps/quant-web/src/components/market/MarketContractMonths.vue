<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import type { PhysicalContractMonth } from '@/api/market'
import { readMarketWatchContracts } from '@/api/marketWatchOwners'
import type { DominantContractItem } from '@/types/market'
import { marketFrequencyLabel } from '@/utils/marketDisplay'

const props = defineProps<{
  owners: DominantContractItem[]
  product: string
  activeProduct?: string
  activeContract?: string | null
  seriesKind?: string
}>()
const emit = defineEmits<{ select: [product: string, contract?: string]; product: [symbol: string] }>()
const state = ref<'loading' | 'ready' | 'error'>('loading')
const months = shallowRef<PhysicalContractMonth[]>([])
const refresh = ref(0)
const owner = computed(() => props.owners.find(item => item.product === props.product))
const selectedDominant = computed(() => props.activeProduct === props.product && props.seriesKind === 'actual_dominant')
const currentPhysical = (contract: string) => props.activeProduct === props.product && props.seriesKind === 'contract' && props.activeContract === contract
watch([() => props.product, refresh], async ([symbol, attempt], [previous, lastAttempt], cleanup) => {
  if (symbol !== previous) months.value = []
  state.value = 'loading'
  if (!symbol) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const result = await readMarketWatchContracts(symbol, controller.signal, attempt !== lastAttempt && lastAttempt !== undefined)
    if (!controller.signal.aborted) { months.value = result; state.value = 'ready' }
  } catch { if (!controller.signal.aborted) state.value = 'error' }
}, { immediate: true })
</script>
<template>
  <section class="market-months" aria-label="指定月份目录">
    <header><h3>切换品种或合约</h3>
      <select aria-label="合约所属品种" :value="product" @change="emit('product',($event.target as HTMLSelectElement).value)">
        <option v-for="item in owners" :key="item.product" :value="item.product">{{ item.product_name }} · {{ item.product.toUpperCase() }}</option>
      </select>
    </header>
    <div v-if="owner" class="month-owner"><strong>{{ owner.actual_contract }}</strong><span>真实主力 · 映射 {{ owner.dominant_mapping_date }}</span>
      <button type="button" :aria-pressed="selectedDominant" @click="emit('select',product)">{{ selectedDominant ? '当前 · 真实主力' : '选择真实主力' }}</button>
    </div>
    <p v-else role="status">当前品种缺少主力映射。</p>
    <p v-if="state === 'loading'" role="status">{{ product ? '正在读取物理合约目录…' : '等待品种目录' }}</p>
    <p v-else-if="state === 'error'" role="status">物理合约目录暂不可用。 <button type="button" @click="refresh++">重新读取</button></p>
    <template v-else>
      <p v-if="!months.length" role="status">该品种暂无已登记价格覆盖的物理合约。</p>
      <p v-if="activeProduct === product && seriesKind === 'contract' && activeContract && !months.some(item => item.contract === activeContract)" role="status">当前指定合约 {{ activeContract }} 缺少价格覆盖记录。</p>
      <div v-if="months.length" class="month-list"><table><thead><tr><th>物理合约</th><th>已登记行情周期</th><th>行情序列</th></tr></thead>
        <tbody><tr v-for="item in months" :key="item.contract"><td>{{ item.contract }}</td><td>{{ item.frequencies.map(marketFrequencyLabel).join('、') }}</td><td>
          <button type="button" :aria-pressed="currentPhysical(item.contract)" :aria-label="'指定合约 ' + item.contract" @click="emit('select',product,item.contract)">{{ currentPhysical(item.contract) ? '当前 · 指定合约' : '指定合约' }}</button>
        </td></tr></tbody></table></div>
    </template>
  </section>
</template>
<style scoped>
.market-months{padding:10px 12px;border-bottom:1px solid var(--gy-border);color:var(--gy-text-primary);background:var(--gy-bg-panel)}
.market-months header,.month-owner{display:flex;align-items:center;flex-wrap:wrap;gap:8px}
.market-months h3{margin:0;font-size:14px}.market-months header{justify-content:space-between;margin-bottom:8px}
.month-owner{padding:8px 0}.market-months p,.month-owner span{color:var(--gy-text-secondary);font-size:12px}
.market-months :is(button,select){font:inherit;color:inherit;border:1px solid var(--gy-border);background:var(--gy-bg-panel);border-radius:4px;padding:4px 7px}
.market-months button{cursor:pointer}.market-months button[aria-pressed=true]{color:var(--gy-link);background:var(--gy-bg-selected)}
.month-list{max-height:30vh;overflow:auto}.month-list table{border-collapse:collapse;width:100%;text-align:left;font-size:12px}
.month-list :is(th,td){padding:5px 8px;border-bottom:1px solid var(--gy-border-subtle)}.month-list th{position:sticky;top:0;background:var(--gy-bg-header)}
</style>
