<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { getReferencePoints, getReferenceSummary, getReferenceTrades } from '@/api/referenceTrading'
import type { MarketAfterCloseReference, ReferencePage, ReferencePoint, ReferenceSummary, ReferenceTradeView, ReferenceWindow } from '@/types/referenceTrading'
import { formatBeijingInstant, formatDecimalText } from '@/utils/marketDisplay'
import { isRecordingTradingDay, recordingPointLabel } from '@/utils/newowRecording'
import { archiveReadError } from '@/utils/workstationChartPanes'

const props = defineProps<{
  source: MarketAfterCloseReference
  mode: 'signals' | 'trades' | 'performance'
  states: Record<string, string>
}>()
const emit = defineEmits<{
  signal: [kind: 'action' | 'hint' | 'diagnostic', record: Record<string, unknown>]
  trade: [record: ReferenceTradeView, link: { since: string; through: string; snapshot: string; cursor?: string }]
}>()
const expanded = ref(props.mode === 'performance')
const since = ref('')
const through = ref('')
const activeWindow = shallowRef<ReferenceWindow>()
const busy = ref(false)
const error = ref('')
const summaryError = ref('')
const pageNumber = ref(1)
const cursors = ref<(string | undefined)[]>([undefined])
const page = shallowRef<ReferencePage<ReferencePoint | ReferenceTradeView>>()
const totals = shallowRef<ReferenceSummary>()
const filter = ref('')
let controller: AbortController | undefined
const dateValid = computed(() => isRecordingTradingDay(since.value) && isRecordingTradingDay(through.value) &&
  since.value <= through.value && through.value <= props.source.through)
const records = computed(() => (page.value?.items ?? []).filter(value => {
  if (!filter.value) return true
  return props.mode === 'signals' ? (value as ReferencePoint).kind === filter.value
    : (value as ReferenceTradeView).status === filter.value
}))
const periodChanged = computed(() => activeWindow.value &&
  (since.value !== activeWindow.value.since || through.value !== activeWindow.value.through))

function reset() {
  controller?.abort()
  expanded.value = props.mode === 'performance'
  const from = new Date(Date.parse(props.source.through) - 29 * 86400_000).toISOString().slice(0, 10)
  since.value = from
  through.value = props.source.through
  activeWindow.value = undefined
  error.value = ''
  summaryError.value = ''
  busy.value = false
  page.value = undefined
  totals.value = undefined
  filter.value = ''
  pageNumber.value = 1
  cursors.value = [undefined]
}

watch(() => [props.source.stream_id, props.source.revision_id, props.source.seq, props.source.cutoff, props.mode], reset, { immediate: true })
onScopeDispose(() => controller?.abort())

function search() {
  if (!dateValid.value) return
  activeWindow.value = { since: since.value, through: through.value, cutoff: props.source.cutoff }
  cursors.value = [undefined]
  pageNumber.value = 1
  filter.value = ''
  page.value = undefined
  totals.value = undefined
  summaryError.value = ''
  void read(1)
}

async function read(index: number) {
  const window = activeWindow.value
  if (!window) return
  controller?.abort()
  const request = new AbortController()
  controller = request
  busy.value = true
  error.value = ''
  const source = props.source
  const cursor = cursors.value[index - 1]
  const opts = { signal: request.signal, limit: 30, cursor }
  try {
    const snapshot = page.value?.snapshot
    const result = props.mode === 'signals'
      ? await getReferencePoints(source.stream_id, 'signals', window, snapshot, opts)
      : await getReferenceTrades(source.stream_id, window, { ...opts, snapshot })
    if (request.signal.aborted) return
    if (result.revision_id !== source.revision_id || result.seq !== source.seq || (snapshot && result.snapshot !== snapshot)) {
      throw new Error('REFERENCE_SNAPSHOT_CHANGED')
    }
    page.value = result
    pageNumber.value = index
    cursors.value[index] = result.next_cursor ?? undefined
    if (props.mode === 'performance' && !totals.value) {
      try {
        const value = await getReferenceSummary(source.stream_id, window, result.snapshot, opts)
        if (!request.signal.aborted) {
          if (value.snapshot !== result.snapshot) throw new Error('REFERENCE_SNAPSHOT_CHANGED')
          totals.value = value
        }
      } catch (failure) {
        if (!request.signal.aborted) summaryError.value = archiveReadError(failure)
      }
    }
  } catch (failure) {
    if (!request.signal.aborted) error.value = archiveReadError(failure)
  } finally {
    if (!request.signal.aborted) busy.value = false
  }
}

function showTrade(record: ReferenceTradeView) {
  if (!page.value) return
  emit('trade', record, { ...page.value.window, snapshot: page.value.snapshot, cursor: cursors.value[pageNumber.value - 1] })
}
function pointAt(record: ReferencePoint) {
  const value = record.value.bar_end
  return formatBeijingInstant(typeof value === 'string' ? value : null)
}
const pointKinds = { action: '策略动作', hint: '辅助提示', diagnostic: '诊断记录' } as const
function showSignal(point: ReferencePoint) {
  if (point.kind === 'action' || point.kind === 'hint' || point.kind === 'diagnostic') {
    emit('signal', point.kind, { ...point.value, archive_trading_day: point.trading_day, formula_versions: point.formula_versions })
  }
}
</script>

<template>
  <div class="history" :aria-busy="busy">
    <button v-if="mode !== 'performance'" type="button" :aria-expanded="expanded" @click="expanded = !expanded">
      {{ expanded ? '收起历史查询' : '查阅历史归档' }}
    </button>
    <template v-if="expanded">
      <form class="filters" @submit.prevent="search">
        <label>开始交易日 <input v-model="since" type="date" required :max="through"></label>
        <label>结束交易日 <input v-model="through" type="date" required :min="since" :max="source.through"></label>
        <button type="submit" :disabled="busy || !dateValid">{{ busy ? '正在读取…' : '查询归档' }}</button>
      </form>
      <small>最新归档交易日 {{ source.through }} · 截至 {{ formatBeijingInstant(source.cutoff) }}</small>
      <p v-if="periodChanged">日期已更改，点击「查询归档」应用。</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="summaryError" role="alert">统计读取失败 · {{ summaryError }}</p>
      <div v-if="totals && !periodChanged" class="metrics" aria-label="区间参考表现">
        <div><small>已关闭</small><strong>{{ totals.closed_count }} 笔</strong></div>
        <div><small>持有中 / 中断</small><strong>{{ totals.open_count }} / {{ totals.interrupted_count }}</strong></div>
        <div><small>胜率</small><strong>{{ totals.win_rate_pct == null ? '—' : formatDecimalText(totals.win_rate_pct, { maximumFractionDigits: 2 }) + '%' }}</strong></div>
        <div><small>平均参考收益</small><strong>{{ totals.mean_return_pct == null ? '—' : formatDecimalText(totals.mean_return_pct, { maximumFractionDigits: 2, signed: true }) + '%' }}</strong></div>
        <div><small>累计参考收益</small><strong>{{ totals.sum_return_percentage_points == null ? '—' : formatDecimalText(totals.sum_return_percentage_points, { maximumFractionDigits: 2, signed: true }) + ' pp' }}</strong></div>
      </div>
      <template v-if="page && !periodChanged">
        <p><small>{{ page.window.since }} 至 {{ page.window.through }} · 归档修订 <code>{{ page.revision_id }}</code> · 序号 {{ page.seq }}</small></p>
        <p v-if="page.coverage?.complete_window_proven === false"><small>归档读回尚无整个区间的覆盖证明。</small></p>
        <template v-if="mode !== 'performance'">
          <label v-if="mode === 'signals'">本页记录类别
            <select v-model="filter"><option value="">全部</option><option v-for="(name, key) in pointKinds" :key="key" :value="key">{{ name }}</option></select>
          </label>
          <label v-else>本页交易状态
            <select v-model="filter"><option value="">全部</option><option v-for="(name, key) in states" :key="key" :value="key">{{ name }}</option></select>
          </label>
          <div v-if="records.length" class="scroll">
            <table v-if="mode === 'signals'">
              <thead><tr><th>交易日</th><th>北京时间</th><th>类别</th><th>记录</th><th>证据</th></tr></thead>
              <tbody><tr v-for="(raw, i) in records" :key="i">
                <td>{{ (raw as ReferencePoint).trading_day }}</td><td>{{ pointAt(raw as ReferencePoint) }}</td>
                <td>{{ pointKinds[(raw as ReferencePoint).kind as keyof typeof pointKinds] }}</td><td>{{ recordingPointLabel(raw as ReferencePoint) }}</td>
                <td><button type="button" @click="showSignal(raw as ReferencePoint)">查看快照</button></td>
              </tr></tbody>
            </table>
            <table v-else>
              <thead><tr><th>物理合约</th><th>状态</th><th>参考建仓</th><th>参考清仓</th><th>参考收益</th><th>证据</th></tr></thead>
              <tbody><tr v-for="raw in records" :key="(raw as ReferenceTradeView).reference_trade_id">
                <td>{{ (raw as ReferenceTradeView).physical_contract }}</td><td>{{ states[(raw as ReferenceTradeView).status] ?? (raw as ReferenceTradeView).status }}</td>
                <td>{{ formatBeijingInstant((raw as ReferenceTradeView).entry_bar_end) }} · {{ (raw as ReferenceTradeView).entry_reference_price }}</td>
                <td>{{ formatBeijingInstant((raw as ReferenceTradeView).exit_bar_end) }} · {{ (raw as ReferenceTradeView).exit_reference_price ?? '—' }}</td>
                <td>{{ (raw as ReferenceTradeView).reference_return == null ? '—' : formatDecimalText((raw as ReferenceTradeView).reference_return, { maximumFractionDigits: 2, signed: true }) + '%' }}</td>
                <td><button type="button" @click="showTrade(raw as ReferenceTradeView)">查看归档配对</button></td>
              </tr></tbody>
            </table>
          </div>
          <p v-else>本页没有符合条件的归档记录。</p>
          <nav class="filters" aria-label="归档分页">
            <button type="button" :disabled="busy || pageNumber === 1" @click="read(pageNumber - 1)">上一页</button>
            <span>第 {{ pageNumber }} 页</span>
            <button type="button" :disabled="busy || !page.next_cursor" @click="read(pageNumber + 1)">下一页</button>
          </nav>
        </template>
        <small v-if="mode !== 'signals'">页面参考口径 · 零手续费、零滑点。累计值为逐笔收益百分点相加。</small>
      </template>
    </template>
  </div>
</template>

<style scoped>
.history { margin-block: 12px; }
.filters { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-block: 10px; }
label { display: inline-flex; align-items: center; gap: 6px; }
button, input, select { min-height: var(--gy-control-height); padding: 4px 9px; border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-sm); background: var(--gy-bg-canvas); color: inherit; font: inherit; }
button:not(:disabled) { cursor: pointer; }
button:disabled { color: var(--gy-text-disabled); }
small { color: var(--gy-text-secondary); }
.scroll { overflow: auto; }
table { width: 100%; border-collapse: collapse; margin-top: 10px; white-space: nowrap; }
td, th { padding: 8px; border-bottom: 1px solid var(--gy-border); text-align: left; }
th { background: var(--gy-table-header); }
.metrics { display: flex; flex-wrap: wrap; gap: 8px; margin-block: 12px; }
.metrics > div { min-width: 130px; padding: 8px 12px; border: 1px solid var(--gy-border); border-radius: var(--gy-radius-sm); }
.metrics strong { display: block; font-variant-numeric: tabular-nums; }
</style>
