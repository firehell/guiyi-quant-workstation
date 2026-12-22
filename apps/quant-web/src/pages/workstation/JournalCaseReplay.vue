<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import type { Plan, TimelineRow } from '@/api/tradeJournal'
import { getMarketBarsPage } from '@/api/market'
import type { MarketBarsPageResponse } from '@/types/market'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import BacktestChart from '@/components/backtest/BacktestChart.vue'

type ReplayEvent = Pick<TimelineRow, 'id' | 'kind' | 'occurred_at' | 'trading_day' | 'evidence' | 'manual'>
const props = defineProps<{ contract: string; plan?: Plan | null; at: string; events: ReplayEvent[] }>()
const page = shallowRef<MarketBarsPageResponse>()
const loading = ref(false)
const failure = ref('')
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
  const plan = props.plan
  if (!plan || !props.at || !plan.recorded_at || Date.parse(plan.recorded_at) > Date.parse(props.at)) return []
  return ([['计划止损', plan.content.stop], ['计划止盈', plan.content.target]] as const)
    .filter(([, raw]) => /^\d+(\.\d+)?$/.test(raw.trim()) && Number(raw) > 0 && Number.isFinite(Number(raw)))
    .map(([label, raw]) => ({ label, price: Number(raw) }))
})

watch(() => [props.contract, props.at, retry.value], async (_, __, cleanup) => {
  const abort = new AbortController()
  cleanup(() => abort.abort())
  page.value = undefined
  failure.value = ''
  loading.value = false
  if (!props.at || !Number.isFinite(Date.parse(props.at))) return
  const contract = props.contract
  const symbol = contract.replace(/[0-9]+$/, '').toLowerCase()
  loading.value = true
  try {
    const response = await getMarketBarsPage({
      symbol, contract, series_kind: 'contract',
      frequency: '1m', before: new Date(Math.floor(Date.parse(props.at) / 60_000) * 60_000).toISOString(),
      inclusive_before: true, limit: 480,
    }, abort.signal)
    if (abort.signal.aborted) return
    const identity = response.request
    if (identity.contract?.toUpperCase() !== contract || identity.symbol?.toLowerCase() !== symbol || identity.frequency !== '1m'
      || identity.series_kind !== 'contract') throw new Error('REPLAY_SERIES_MISMATCH')
    page.value = response
  } catch (error) {
    if (abort.signal.aborted) return
    const response = (error as { response?: { status?: number; data?: { detail?: { code?: string } } } })?.response
    failure.value = response?.status === 409 && response.data?.detail?.code === 'DATASET_OR_PARTITION_MISSING'
      ? '此时点的实月分钟行情尚未入库或分区缺失，可在盘后归档后重试。'
      : '此时点的历史行情暂时无法读取。'
  } finally {
    if (!abort.signal.aborted) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <div class="replay">
    <p>{{ contract }} · 1 分钟<span v-if="at"> · 截至 {{ formatBeijingInstant(at, true) }}</span></p>
    <p v-if="!at">添加开仓记录或关联成交后可回放。</p>
    <p v-else-if="loading" role="status">正在读取历史 K 线…</p>
    <p v-else-if="failure" role="alert">{{ failure }} <button type="button" @click="retry++">重试</button></p>
    <p v-else-if="!rows.length">所选时点之前没有可核验的 K 线。</p>
    <template v-else>
      <BacktestChart :label="contract + ' 分钟成交回放'" :series="{ kind: 'trades', bars: rows.map(row => ({ ...row, at: row.bar_end })), markers, levels }" />
      <small>显示最近 {{ rows.length }} 根已完成 K 线。缺少对应分钟 K 线的操作可在时间线查看。</small>
    </template>
  </div>
</template>

<style scoped>
.replay :deep(.backtest-chart) { height: clamp(280px, 38vh, 420px); min-width: 0; }
p, small { color: var(--gy-text-secondary); font-size: 13px; }
</style>
