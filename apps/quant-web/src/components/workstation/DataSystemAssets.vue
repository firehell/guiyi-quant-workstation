<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { getMarketDominants, getMarketProductDirectory, getMinuteSession } from '@/api/market'
import { useWorkstationRead } from '@/composables/useWorkstationRead'
import { MARKET_FREQUENCIES } from '@/types/market'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import type { MinuteSession } from '@/utils/newowMinuteMarket'

const { value: directory, state: directoryState, refresh: readDirectory } = useWorkstationRead(getMarketProductDirectory)
const { value: mappings, state: mappingState, refresh: readMappings } = useWorkstationRead(getMarketDominants)
const filter = ref('')
const symbol = ref('')
const tradingDay = ref('')
const session = shallowRef<MinuteSession>()
const sessionState = ref<'idle' | 'loading' | 'ready' | 'error'>('idle')
let pending: AbortController | undefined
onScopeDispose(() => pending?.abort())
defineExpose({ refresh() {
  void readDirectory()
  void readMappings()
} })

const products = computed(() => {
  const query = filter.value.trim().toLowerCase()
  const contracts = new Map(mappings.value?.items.map(row => [row.product, row.actual_contract]))
  return directory.value?.items.filter(row => [row.product, row.product_name, row.exchange, row.sector, contracts.get(row.product) ?? '']
    .some(field => field.toLowerCase().includes(query))) ?? []
})
const exchanges = computed(() => new Set(directory.value?.items.map(row => row.exchange)).size)
const currentMappings = computed(() => {
  const query = filter.value.trim().toLowerCase()
  return mappings.value?.items.filter(row => [row.product, row.product_name, row.actual_contract, row.exchange, row.sector]
    .some(field => field?.toLowerCase().includes(query))) ?? []
})
async function readSession() {
  pending?.abort()
  const controller = new AbortController()
  pending = controller
  session.value = undefined
  sessionState.value = 'loading'
  try {
    const result = await getMinuteSession(symbol.value.trim().toLowerCase(), tradingDay.value, controller.signal)
    if (controller.signal.aborted) return
    session.value = result
    sessionState.value = 'ready'
  } catch {
    if (!controller.signal.aborted) sessionState.value = 'error'
  }
}
</script>

<template>
  <div class="system-grid">
    <section class="ws-panel system-wide">
      <h2>数据资产总览</h2>
      <div class="ws-metrics">
        <div><small>目录品种</small><strong>{{ directory?.items.length ?? '—' }}</strong></div>
        <div><small>目录交易所</small><strong>{{ directory ? exchanges : '—' }}</strong></div>
        <div><small>已读回主力映射</small><strong>{{ mappings?.items.length ?? '—' }}</strong></div>
      </div>
      <ul class="system-periods" aria-label="正式行情周期来源">
        <li v-for="period in MARKET_FREQUENCIES" :key="period"><code>{{ period }}</code><span>{{ ['1m', '1d', '1w'].includes(period) ? 'RQData 直采' : 'Canonical 1m 聚合' }}</span></li>
      </ul>
      <p class="ws-subtle">历史窗口证据在数据质量中按合约、交易日和端点核对。</p>
      <RouterLink :to="{ name: 'system', hash: '#quality' }">查看行情与数据质量</RouterLink>
    </section>
    <section class="ws-panel system-wide">
      <h2>品种与合约</h2>
      <label class="system-search">筛选品种和主力映射 <input v-model="filter" type="search" placeholder="品种、交易所或合约代码"></label>
      <p v-if="!directory" :role="directoryState === 'error' ? 'alert' : 'status'">{{ directoryState === 'error' ? '品种目录读取失败' : '正在读取品种目录' }}</p>
      <p v-else-if="!products.length" role="status">目录中没有匹配的品种。</p>
      <div v-else class="system-scroll">
        <table aria-label="品种目录"><thead><tr><th>代码</th><th>品种</th><th>交易所</th><th>板块</th></tr></thead><tbody>
          <tr v-for="row in products" :key="row.product"><th scope="row"><code>{{ row.product.toUpperCase() }}</code></th><td>{{ row.product_name }}</td><td>{{ row.exchange }}</td><td>{{ row.sector }}</td></tr>
        </tbody></table>
      </div>
      <p class="ws-subtle">物理合约全目录与历史规格暂未接入页面读回。</p>
    </section>
    <section class="ws-panel system-wide">
      <h2>主力映射</h2>
      <p v-if="!mappings" :role="mappingState === 'error' ? 'alert' : 'status'">{{ mappingState === 'error' ? '主力映射读取失败' : '正在读取主力映射' }}</p>
      <p v-else-if="!currentMappings.length" role="status">没有读回匹配的 rank 1 映射。</p>
      <div v-else class="system-scroll">
        <table aria-label="最新主力映射"><thead><tr><th>品种</th><th>物理合约</th><th>映射交易日</th></tr></thead><tbody>
          <tr v-for="row in currentMappings" :key="row.product"><th scope="row">{{ row.product_name }} <code>{{ row.product.toUpperCase() }}</code></th><td><code>{{ row.actual_contract || '—' }}</code></td><td>{{ row.dominant_mapping_date || '—' }}</td></tr>
        </tbody></table>
      </div>
    </section>
    <section class="ws-panel">
      <h2>交易日历</h2>
      <form class="system-filters" @submit.prevent="readSession">
        <label>品种 <input v-model="symbol" required pattern="[A-Za-z]{1,8}" maxlength="8" placeholder="JM"></label>
        <label>交易日 <input v-model="tradingDay" required type="date"></label>
        <button class="ws-button" type="submit">查询时段</button>
      </form>
      <p v-if="sessionState === 'loading'" role="status">正在读取交易时段</p>
      <p v-else-if="sessionState === 'error'" role="alert">交易时段不可用。请核对品种、交易日和日历数据。</p>
      <template v-else-if="session">
        <p>{{ session.symbol.toUpperCase() }} · 交易日 {{ session.trading_day }} · 上一交易日 {{ session.previous_trading_day }}</p>
        <ul><li v-for="window in session.windows" :key="window.start">{{ formatBeijingInstant(window.start) }} → {{ formatBeijingInstant(window.end) }}</li></ul>
      </template>
    </section>
    <section class="ws-panel">
      <h2>回测数据</h2>
      <p class="ws-subtle">RQAlpha Plus 独立数据包。按策略、物理合约、预热区间和执行窗口在回测中心校验数据资格。</p>
      <RouterLink to="/backtests">前往回测中心</RouterLink>
    </section>
  </div>
</template>
