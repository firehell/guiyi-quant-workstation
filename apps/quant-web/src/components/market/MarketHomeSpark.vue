<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import { peekDetailPrice, readWatchPrice, restoreDetailPrice } from '@/api/detailPriceCache'
import type { MarketBarsPageResponse } from '@/types/market'
import type { BoardRow } from '@/utils/marketHomeBoard'

const props = defineProps<{ row: BoardRow }>()
const values = shallowRef<number[]>([])
const state = shallowRef('读取中')
watch(() => [props.row.symbol, props.row.contract, props.row.quoteDay, props.row.history] as const, async ([symbol, contract, day, history], _, cleanup) => {
  values.value = []
  if (history?.length) { values.value = history; state.value = '最近 ' + history.length + ' 根日线 · 截至 ' + (props.row.dailyAsOf ?? day); return }
  if (!contract || !day) { state.value = '暂无已核验报价'; return }
  const controller = new AbortController()
  cleanup(() => controller.abort())
  const query = { symbol, contract, frequency: '1d', series_kind: 'contract', limit: 32 } as const
  state.value = '正在读取日线'
  function show(page: MarketBarsPageResponse, cached = false) {
    const bars = page.bars.filter(bar => bar.trading_day <= day!)
    values.value = bars.map(bar => bar.close)
    state.value = values.value.length > 1
      ? `最近 ${values.value.length} 根日线 · 截至 ${bars.at(-1)?.trading_day}${cached ? ' · 待核验' : ''}`
      : '日线样本不足'
  }
  let verified = false
  const cached = peekDetailPrice(query)
  if (cached) show(cached, true)
  else void restoreDetailPrice(query).then(page => { if (page && !verified && !controller.signal.aborted) show(page, true) }).catch(() => undefined)
  try {
    const page = await readWatchPrice(query, controller.signal)
    if (controller.signal.aborted) return
    verified = true
    show(page)
  } catch { if (!controller.signal.aborted && !values.value.length) state.value = '日线价格暂不可用' }
}, { immediate: true })
const points = computed(() => {
  const low = Math.min(...values.value), range = Math.max(...values.value) - low
  return values.value.map((price, i) => (i * 200 / (values.value.length - 1)).toFixed(1) + ',' + (range ? 53 - 50 * (price - low) / range : 28).toFixed(1)).join(' ')
})
const rising = computed(() => (values.value.at(-1) ?? 0) >= (values.value[0] ?? 0))
</script>
<template>
  <figure class="board-spark">
    <svg v-if="values.length > 1" viewBox="0 0 200 58" preserveAspectRatio="none" role="img" :aria-label="row.name + '日线收盘价走势'" :class="rising ? 'positive' : 'negative'">
      <polygon :points="'0,58 ' + points + ' 200,58'" fill="currentColor" opacity=".09"/>
      <polyline :points="points" stroke="currentColor" stroke-width="1.5" fill="none" vector-effect="non-scaling-stroke"/>
    </svg>
    <figcaption>{{ state }}</figcaption>
  </figure>
</template>
