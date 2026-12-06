<script setup lang="ts">
import { onMounted, onScopeDispose, ref, shallowRef } from 'vue'
import NewowMarketReferencePanel from '@/components/market/detail/newow/NewowMarketReferencePanel.vue'
import { getMarketProductDirectory } from '@/api/market'
import type { MarketProductDirectoryItem } from '@/types/market'
import { NEWOW_PRODUCT_FREQUENCIES } from '@/types/newowProduct'

const products = shallowRef<MarketProductDirectoryItem[]>([])
const product = ref('')
const frequency = ref<string>('60m')
const strategy = ref('trend')
const error = ref(false)
const controller = new AbortController()
onMounted(async () => {
  try {
    const result = await getMarketProductDirectory(controller.signal)
    products.value = result.items
    product.value = result.items[0]?.product ?? ''
  } catch { if (!controller.signal.aborted) error.value = true }
})
onScopeDispose(() => controller.abort())
</script>

<template>
  <section id="newow-reference" class="research-card" aria-labelledby="newow-research-heading">
    <header class="research-card-header"><h2 id="newow-research-heading">牛哇盘后参考</h2></header>
    <div class="research-card-body">
      <p v-if="error" role="alert">品种目录读取失败。</p>
      <div v-else class="research-controls">
        <label>品种 <select v-model="product"><option v-for="item in products" :key="item.product" :value="item.product">{{ item.product_name }} {{ item.product.toUpperCase() }}</option></select></label>
        <label>周期 <select v-model="frequency"><option v-for="period in NEWOW_PRODUCT_FREQUENCIES" :key="period">{{ period }}</option></select></label>
        <label>策略 <select v-model="strategy"><option value="trend">趋势</option><option value="oscillation">震荡</option><option value="main_rise">主升浪</option></select></label>
      </div>
      <NewowMarketReferencePanel v-if="product" :product="product" :strategy="strategy" :frequency="frequency" />
    </div>
  </section>
</template>
