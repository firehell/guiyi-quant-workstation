<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { readTradeEndpoint, type ArchivedTradeEndpoint } from '@/api/referenceTrading'
import type { MarketDetailIdentity } from '@/types/marketDetail'
import type { BarData } from '@/types/market'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const props = defineProps<{ query: Record<string, unknown>; identity: MarketDetailIdentity; bars?: BarData[]; loading?: boolean; receiptOnly?: boolean }>()
const emit = defineEmits<{ verified: [value: ArchivedTradeEndpoint | null] }>()
const proof = ref<ArchivedTradeEndpoint | null>(null)
const issue = ref('')
watch(() => props.query, async (query, _, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  proof.value = null
  issue.value = ''
  const params: Record<string, string> = {}
  for (const [key, field] of Object.entries({ stream_id: 'ref_stream', trade_id: 'ref_trade', leg: 'ref_leg',
    through: 'ref_through', cutoff: 'ref_cutoff', snapshot: 'ref_snapshot' })) {
    const value = query[field]
    if (typeof value !== 'string' || !value) { issue.value = '参考交易定位信息不完整'; return }
    params[key] = value
  }
  for (const [key, field] of Object.entries({ since: 'ref_since', cursor: 'ref_cursor' })) {
    const value = query[field]
    if (value !== undefined) {
      if (typeof value !== 'string' || !value) { issue.value = '参考交易定位信息不完整'; return }
      params[key] = value
    }
  }
  try {
    const value = await readTradeEndpoint(params, controller.signal, props.receiptOnly ? props.identity.symbol : undefined)
    if (!controller.signal.aborted) proof.value = value
  } catch {
    if (!controller.signal.aborted) issue.value = '无法核验该修订的归档动作与图表记录'
  }
}, { immediate: true })
const matchedReceipt = computed(() => {
  const p = proof.value, id = props.identity
  if (!p || typeof p.source_bar_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(p.source_bar_sha256)
    || id.seriesKind !== 'contract' || p.contract !== id.contract || p.product !== id.symbol
    || p.frequency !== id.frequency || p.leg !== props.query.ref_leg || p.trade_id !== props.query.ref_trade
    || (props.receiptOnly && props.query.ref_day !== undefined && props.query.ref_day !== p.trading_day)
    || Date.parse(p.bar_end) !== Date.parse(id.focusBarEnd ?? '')) return null
  return p
})
const matched = computed(() => {
  const p = matchedReceipt.value
  return Boolean(p && props.bars?.some(bar => Date.parse(bar.time) === Date.parse(p.bar_end) && bar.trading_day === p.trading_day
    && bar.sourceBarSha256 === p.source_bar_sha256 && bar.physicalContract === p.contract))
})
watch([matched, proof], () => emit('verified', matched.value ? proof.value : null), { immediate: true, flush: 'sync' })
const qualityLink = computed(() => {
  const id = props.identity
  if (!id.contract || !id.focusBarEnd) return { name: 'system', hash: '#quality' }
  return { name: 'system', hash: '#quality', query: { symbol: id.symbol, contract: id.contract,
    frequency: id.frequency, trading_day: proof.value?.trading_day ?? String(props.query.ref_day ?? ''), endpoint: id.focusBarEnd } }
})
</script>

<template>
  <section aria-label="参考交易原始端点" role="status">
    <template v-if="proof && (matched || receiptOnly && matchedReceipt)">
      <span v-if="receiptOnly">历史归档 · </span>
      <strong>{{ proof.leg === 'entry' ? '建仓' : '清仓' }}参考价 {{ proof.reference_price }}</strong>
      · {{ proof.contract }} · {{ formatBeijingInstant(proof.bar_end) }}
      <details><summary>归档证据</summary><p>动作 {{ proof.action_id }} · 计算段 {{ proof.segment_id }} · 修订 {{ proof.revision_id }} · 序号 {{ proof.seq }}</p></details>
    </template>
    <span v-else-if="!issue && (!proof || loading)">{{ receiptOnly ? '正在核对历史归档…' : '正在核对归档与历史 K 线…' }}</span>
    <span v-else-if="receiptOnly">{{ issue || '归档动作与地址身份无法核对' }}</span>
    <template v-else>{{ issue || '历史 K 线与归档输入无法核对' }} · <RouterLink :to="qualityLink">查看历史数据质量</RouterLink></template>
  </section>
</template>
