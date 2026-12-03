<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import type { Detail, TimelineRow } from '@/api/tradeJournal'
import { getMarketBarsPage } from '@/api/market'
import type { MarketBarsPageResponse } from '@/types/market'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import BacktestChart from '@/components/backtest/BacktestChart.vue'

const props = defineProps<{ detail: Detail; at: string; events: TimelineRow[] }>()
const page = shallowRef<MarketBarsPageResponse>()
const loading = ref(false)
const failed = ref(false)
const retry = ref(0)
const rows = computed(() => {
  const cutoff = Date.parse(props.at)
  return (page.value?.bars ?? []).filter(bar => Date.parse(bar.bar_end) <= cutoff)
})
const markers = computed(() => props.events.flatMap(event => {
  const action = event.evidence?.action ?? event.kind
  const price = event.evidence?.price ?? event.manual?.price
  if (!price) return []
  const occurred = Date.parse(event.occurred_at)
  const bar = rows.value.find(row => row.trading_day === event.trading_day &&
    Date.parse(row.bar_end) === Math.ceil(occurred / 60_000) * 60_000)
  if (!bar) return []
  const entry = ['OPEN', 'ADD', 'ENTER'].includes(action)
  return [{
    at: bar.bar_end, kind: entry ? 'OPEN' : 'CLOSE', selected: true, price,
    label: [action === 'ADD' ? '加仓' : action === 'REDUCE' ? '减仓' : entry ? '开仓' : '平仓', price].join(' '),
    native_trade_id: event.id,
  }]
}))
const levels = computed(() => {
  // Free text can contain multiple scenarios or prices. Draw only an explicit single number.
  const plan = props.detail.plan
  if (!plan || !props.at || !plan.recorded_at || Date.parse(plan.recorded_at) > Date.parse(props.at)) return []
  return ([['计划止损', plan.content.stop], ['计划止盈', plan.content.target]] as const)
    .filter(([, raw]) => /^\d+(\.\d+)?$/.test(raw.trim()) && Number(raw) > 0 && Number.isFinite(Number(raw)))
    .map(([label, raw]) => ({ label, price: Number(raw) }))
})

watch(() => [props.detail.case.contract, props.at, retry.value], async (_, __, cleanup) => {
  const abort = new AbortController()
  cleanup(() => abort.abort())
  page.value = undefined
  failed.value = loading.value = false
  if (!props.at || !Number.isFinite(Date.parse(props.at))) return
  const owner = props.detail.case
  loading.value = true
  try {
    const response = await getMarketBarsPage({
      symbol: owner.product.toLowerCase(), contract: owner.contract, series_kind: 'contract',
      frequency: '1m', before: new Date(Math.floor(Date.parse(props.at) / 60_000) * 60_000).toISOString(),
      inclusive_before: true, limit: 480,
    }, abort.signal)
    if (abort.signal.aborted) return
    const identity = response.request
    if (identity.contract?.toUpperCase() !== owner.contract || identity.frequency !== '1m'
      || identity.series_kind !== 'contract') throw new Error('REPLAY_SERIES_MISMATCH')
    page.value = response
  } catch {
    if (!abort.signal.aborted) failed.value = true
  } finally {
    if (!abort.signal.aborted) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <div class="replay">
    <p>{{ detail.case.contract }} · 1 分钟<span v-if="at"> · 截至 {{ formatBeijingInstant(at) }}</span></p>
    <p v-if="!at">添加开仓记录或关联成交后可回放。</p>
    <p v-else-if="loading" role="status">正在读取历史 K 线…</p>
    <p v-else-if="failed" role="alert">此时点的历史行情暂时无法读取。 <button type="button" @click="retry++">重试</button></p>
    <p v-else-if="!rows.length">所选时点之前没有可核验的 K 线。</p>
    <template v-else>
      <BacktestChart :label="detail.case.contract + ' 分钟成交回放'" :series="{ kind: 'trades', bars: rows.map(row => ({ ...row, at: row.bar_end })), markers, levels }" />
      <small>显示最近 {{ rows.length }} 根已完成 K 线。缺少对应分钟 K 线的操作可在时间线查看。</small>
    </template>
  </div>
</template>

<style scoped>
.replay :deep(.backtest-chart) { height: clamp(280px, 38vh, 420px); min-width: 0; }
p, small { color: var(--gy-text-secondary); font-size: 13px; }
</style>
