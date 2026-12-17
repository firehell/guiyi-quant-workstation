<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { readComparisons } from '@/api/tradeJournal'
import { diagnosticCode, readReplay, type Replay, type Run, type Trade } from '@/api/backtestCenter'
import { classicPatternNames, classicPatternStates } from '@/utils/classicPatterns'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import BacktestChart from './BacktestChart.vue'
import { diagnosticLabel, displayValue, replayMarkerLabel, statusLabel } from './backtestDisplay'

const decisionLabels: Record<string, string> = {
  ...classicPatternNames, ...classicPatternStates, TOUCH: '触线', RANGE_BREAK: '区间突破',
  CROSS_LOWER: '穿越下轨', CROSS_UPPER: '穿越上轨', GAP_UP: '向上跳空', BD_FLIP: 'BD 翻色加仓',
  BAND_EXIT: '离带平仓', SPECIAL_BAND_EXIT: '特殊离带平仓', RSI_TRIM: 'RSI 减仓', BOLL_DIVERGENCE: '布林背离减仓',
  REFILL: '回补', TWO_R_TRIM: '2R 止盈', BREAKEVEN_STOP: '开仓价保护', STRUCTURE_STOP: '结构止损',
}
function decisionLabel(value: unknown) {
  return decisionLabels[String(value)] ?? displayValue(value)
}

const props = defineProps<{ run: Run; trade?: Trade; tradeId?: string }>()
const emit = defineEmits<{ close: [] }>()
const replay = shallowRef<Replay>()
const error = ref('')
const comparisons = shallowRef<Awaited<ReturnType<typeof readComparisons>>['items']>()
const comparisonError = ref('')
watch(replay, async (value, _, cleanup) => {
  comparisons.value = undefined
  comparisonError.value = ''
  if (!value?.trade) return
  const item = value.trade
  const entry = value.native_fills?.find(f => f.native_trade_id === item.native_entry_id
    && f.contract === item.contract && f.position_effect === 'OPEN')
  if (!entry?.trading_day) {
    comparisonError.value = '缺少原始开仓交易日，无法核对关联复盘。'
    return
  }
  const abort = new AbortController()
  cleanup(() => abort.abort())
  try {
    const response = await readComparisons({ run_id: value.run_id, trade_id: value.trade.trade_id,
      contract: value.trade.contract, trading_day: entry.trading_day }, abort.signal)
    if (!abort.signal.aborted) comparisons.value = response.items
  } catch {
    if (!abort.signal.aborted) comparisonError.value = '复盘关联暂不可读。'
  }
})
const trade = computed(() => replay.value?.trade ?? props.trade)
const markedAt = computed(() => trade.value?.marked_at ?? trade.value?.valuation_at)
const legs = computed(() => (replay.value?.native_fills ?? []).map(fill => ({
  fill, attempt: replay.value?.attempts?.find(attempt => attempt.signal_id === fill.signal_id),
})))
const fillsById = computed(() => new Map(legs.value.map(({ fill }) => [fill.native_trade_id, fill])))
const nativeIds = computed(() => new Set([
  trade.value?.native_entry_id, trade.value?.native_exit_id, ...(trade.value?.native_entry_ids ?? []),
  ...(trade.value?.native_exit_ids ?? []), ...fillsById.value.keys(),
]))
const signals = computed(() => new Set([
  trade.value?.entry_signal_id, trade.value?.exit_signal_id, ...legs.value.map(({ fill }) => fill.signal_id),
]))
const markers = computed(() => (replay.value?.markers ?? []).map(marker => ({
  ...marker,
  quantity: marker.quantity ?? (marker.native_trade_id ? fillsById.value.get(marker.native_trade_id)?.quantity : undefined),
  selected: marker.trade_id === trade.value?.trade_id || (marker.native_trade_id
    ? nativeIds.value.has(marker.native_trade_id) : Boolean(marker.signal_id && signals.value.has(marker.signal_id))),
})))
const fillMarkers = computed(() => markers.value.filter(marker => marker.selected && ['ENTRY', 'EXIT', 'VALUATION'].includes(marker.kind)))
const positionEffects: Record<string, string> = { OPEN: '开仓', CLOSE: '平仓', CLOSE_TODAY: '平今' }
const rolloverRoles: Record<string, string> = { ROLL_CLOSE_OLD: '换月平旧', ROLL_OPEN_NEW: '切换后首次建仓' }

watch([() => props.run.run_id, () => props.trade?.trade_id ?? props.tradeId], async ([, id], __, onCleanup) => {
  replay.value = undefined
  error.value = ''
  const { run, trade: selected } = props
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    if (!id) throw new Error('BACKTEST_TRADE_NOT_FOUND')
    const value = await readReplay(run.run_id, id, controller.signal)
    if (controller.signal.aborted) return
    const snapshotRevision = run.snapshot?.data_revision
    const inputHash = run.snapshot?.input_sha256
    const contracts = run.snapshot?.physical_contracts ?? [run.config.contract]
    if (value.run_id !== run.run_id || value.trade?.trade_id !== id
      || !contracts.includes(value.trade.contract) || (selected && value.trade.contract !== selected.contract)
      || value.contract !== value.trade.contract
      || value.frequency !== run.config.signal_frequency
      || (value.available && !value.revision) || (snapshotRevision && value.revision !== snapshotRevision)
      || (inputHash && value.input_sha256 !== inputHash)) {
      error.value = '归档图窗的 Run、交易或修订身份不一致。'
      return
    }
    replay.value = value
  } catch (reason) {
    if (!controller.signal.aborted) error.value = diagnosticCode(reason) ?? '图窗读取失败'
  }
}, { immediate: true })
</script>

<template>
  <section class="bt-replay" aria-labelledby="trade-replay-heading">
    <div class="bt-panel-header">
      <h3 id="trade-replay-heading">逐笔回放 · {{ trade?.contract ?? run.config.contract }} · {{ trade?.direction }}</h3>
      <button type="button" class="bt-button" @click="emit('close')">关闭回放</button>
    </div>
    <p v-if="error" class="bt-alert" role="alert">{{ diagnosticLabel(error) }}</p>
    <p v-else-if="!replay" class="bt-note" role="status">正在读取同 Run 图窗</p>
    <template v-else>
      <p class="bt-note">研究对照 ·
        <span v-if="comparisonError">{{ comparisonError }}</span>
        <span v-else-if="!comparisons">核对复盘关联中…</span>
        <span v-else-if="!comparisons.length">尚未关联复盘案例</span>
        <RouterLink v-for="item in comparisons" :key="item.id" :to="{ name: 'trade-journal', params: { caseId: item.id },
          query: { day: item.trading_day, caseView: 'research' } }">{{ item.trading_day }} · {{ item.title }}</RouterLink>
      </p>
      <p v-if="replay.revision" class="bt-note">{{ replay.contract }} · {{ replay.frequency }} · 数据修订 <code>{{ replay.revision }}</code></p>
      <p v-if="replay.input_sha256" class="bt-note bt-id">输入 SHA-256 <code>{{ replay.input_sha256 }}</code></p>
      <template v-if="replay.available && replay.bars?.length">
        <BacktestChart :series="{ kind: 'trades', bars: replay.bars, markers }" />
        <ul v-if="fillMarkers.length" class="bt-replay-key" aria-label="图上成交与估值标记">
          <li v-for="marker in fillMarkers" :key="marker.native_trade_id ?? [marker.kind, marker.event_at ?? marker.at].join('/')">
            <strong>{{ replayMarkerLabel(marker) }}</strong>
            <time :datetime="marker.event_at ?? marker.at">{{ marker.event_at ?? marker.at }}</time>
          </li>
        </ul>
      </template>
      <p v-else role="status" class="bt-note">{{ replay.reason ? diagnosticLabel(replay.reason) : '原修订的归档图窗不可重建' }}</p>
    </template>
    <dl v-if="trade" class="bt-facts">
      <dt>交易身份</dt><dd>{{ trade.trade_id }}</dd>
      <dt>状态</dt><dd>{{ statusLabel(trade.status) }}</dd>
      <dt>交易手数</dt><dd>{{ trade.quantity }} 手</dd>
      <dt>建模进场</dt><dd>{{ formatBeijingInstant(trade.entry_at) }} · {{ trade.entry_price ?? '—' }}</dd>
      <dt>建模出场</dt><dd>{{ formatBeijingInstant(trade.exit_at) }} · {{ trade.exit_price ?? '—' }}</dd>
      <template v-if="markedAt || trade.mark_price != null">
        <dt>估值合约</dt><dd>{{ trade.contract }}</dd>
        <dt>估值时点</dt><dd>{{ formatBeijingInstant(markedAt) }}</dd>
        <dt>结算估值价</dt><dd>{{ trade.mark_price ?? '—' }}</dd>
      </template>
      <dt>费用</dt><dd>{{ trade.fees ?? '—' }}</dd>
      <template v-if="trade.net_pnl != null || trade.status === 'CLOSED'">
        <dt>已实现净盈亏</dt><dd>{{ trade.net_pnl ?? '—' }}</dd>
      </template>
      <template v-if="trade.unrealized_pnl != null || trade.status === 'OPEN' || trade.status === 'ROLLOVER_INTERRUPTED'">
        <dt>未实现盈亏</dt><dd>{{ trade.unrealized_pnl ?? '缺结算估值' }}</dd>
      </template>
    </dl>
    <template v-for="{ fill, attempt } in legs" :key="fill.native_trade_id">
      <section v-if="attempt && (attempt.anchor_price != null || attempt.initial_stop != null)" class="bt-evidence" aria-label="BD 路遥决策依据">
        <h4>{{ fill.sleeve === 'core' ? '核心仓' : fill.sleeve === 'tactical' ? '机动仓' : '双仓' }} · {{ decisionLabel(attempt.action) }}</h4>
        <dl class="bt-facts">
          <dt>形态 / 触发</dt><dd>{{ decisionLabel(attempt.pattern_kind) }} · {{ decisionLabel(attempt.trigger) }} · {{ decisionLabel(attempt.bd_signal) }}</dd>
          <dt>锚线 / 观察时点</dt><dd>{{ displayValue(attempt.anchor_price) }} · {{ formatBeijingInstant(typeof attempt.anchor_at === 'string' ? attempt.anchor_at : null) }}</dd>
          <dt>前方阻挡</dt><dd>{{ displayValue(attempt.reference_obstacle) }}</dd>
          <dt>风险预算 / 每手风险</dt><dd>{{ displayValue(attempt.risk_budget) }} / {{ displayValue(attempt.risk_per_lot) }}</dd>
          <dt>开仓均价 / 初始止损</dt><dd>{{ displayValue(attempt.entry_price) }} / {{ displayValue(attempt.initial_stop) }}</dd>
          <dt>1R / 2R 触发价</dt><dd>{{ displayValue(attempt.one_r) }} / {{ displayValue(attempt.two_r) }}</dd>
          <dt>当前保护价</dt><dd>{{ displayValue(attempt.stop) }}{{ attempt.breakeven ? ' · 已移至开仓价' : '' }}{{ attempt.target_reached ? ' · 已达 2R' : '' }}</dd>
        </dl>
      </section>
    </template>
    <div v-if="legs.length" class="bt-table-scroll">
      <table class="bt-table" aria-label="成交时钟与对账">
        <thead><tr><th>原生成交</th><th>原生委托身份</th><th>合约</th><th class="bt-nowrap">手数</th><th>信号收线</th><th>信号可用</th><th>原生委托</th><th>建模成交</th><th>原生成交回调</th><th>价格 / 费用</th></tr></thead>
        <tbody><tr v-for="{ fill, attempt } in legs" :key="fill.native_trade_id">
          <td>{{ fill.native_trade_id }} · {{ rolloverRoles[fill.role ?? ''] ?? positionEffects[fill.position_effect ?? ''] ?? displayValue(fill.position_effect) }}</td>
          <td>{{ displayValue(fill.native_order_id) }}</td><td>{{ fill.contract ?? trade?.contract }}</td>
          <td class="bt-nowrap">{{ fill.quantity == null ? '—' : `${fill.quantity} 手` }}</td>
          <td>{{ displayValue(attempt?.signal_bar_end) }}</td><td>{{ displayValue(attempt?.signal_available_at) }}</td>
          <td>{{ displayValue(fill.native_order_at) }}</td><td>{{ displayValue(fill.modeled_fill_at) }}</td>
          <td>{{ displayValue(fill.native_fill_at) }}</td><td>{{ displayValue(fill.price) }} / {{ displayValue(fill.fee) }}</td>
        </tr></tbody>
      </table>
    </div>
    <details class="bt-evidence">
      <summary>原生成交、信号与配对证据</summary>
      <pre>{{ JSON.stringify({ trade, native_fills: replay?.native_fills, attempts: replay?.attempts }, null, 2) }}</pre>
    </details>
  </section>
</template>
