<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import request from '@/api/request'
import { backtestDiagnostic } from '@/api/backtestCenter'
import { diagnosticLabel, displayValue, formatBacktestDiagnostic } from './backtestDisplay'

type DecimalValue = number | string
type Positions = Record<string, DecimalValue>

interface RolloverFill {
  role?: string
  contract?: string
  side?: string
  trading_day?: string
  signal_bar_end?: string
  signal_available_at?: string
  modeled_fill_at?: string
  native_fill_at?: string
  price?: DecimalValue
  fee?: DecimalValue
  positions_before?: Positions
  positions_after?: Positions
  native_trade_id?: string
}

interface RolloverMark {
  contract?: string
  settlement?: DecimalValue
  previous_settlement?: DecimalValue
  quantity?: DecimalValue
  net?: DecimalValue
  fees?: DecimalValue
}

interface RolloverSettlement {
  trading_day?: string
  at?: string
  equity?: DecimalValue
  fees?: DecimalValue
  contract?: string
  positions?: Positions
  settlement_price?: DecimalValue
  previous_equity?: DecimalValue
  native?: { native_equity?: { repr?: DecimalValue } }
  marks?: RolloverMark[]
}

interface RolloverEvidence {
  status: string
  qualification?: string
  strategy?: string
  product?: string
  start?: string
  end?: string
  old_contract?: string
  new_contract?: string
  switch_at?: string
  source_policy?: string
  fills?: RolloverFill[]
  settlements?: RolloverSettlement[]
  input_sha256?: string | Record<string, string>
  rank1_proof?: unknown
  key_signals?: unknown[]
  diagnosis?: string | { code: string; trading_day?: string; contract?: string }
}

const roleLabels: Record<string, string> = {
  STRATEGY_OPEN_OLD: '策略建仓 · 旧合约',
  NATURAL_OPEN_OLD: '策略建仓 · 旧合约',
  OLD_ENTRY: '策略建仓 · 旧合约',
  ROLL_CLOSE_OLD: '换月平仓 · 旧合约',
  ROLL_OPEN_NEW: '策略接续 · 新合约',
  STRATEGY_OPEN_NEW: '策略建仓 · 新合约',
  NEW_ENTRY: '策略接续 · 新合约',
  STRATEGY_OPEN: '策略建仓',
  STRATEGY_CLOSE: '策略平仓',
}

const evidence = shallowRef<RolloverEvidence>()
const refreshing = ref(0)
const loading = ref(false)
const error = ref('')
const fills = computed(() => evidence.value?.fills ?? [])
const showAll = ref(false)
const acceptanceFills = computed(() => fills.value.filter(fill =>
  ['NATURAL_OPEN_OLD', 'ROLL_CLOSE_OLD', 'ROLL_OPEN_NEW'].includes(fill.role ?? '')))
const visibleFills = computed(() => acceptanceFills.value.length === 3 && !showAll.value
  ? acceptanceFills.value : fills.value)
const settlements = computed(() => evidence.value?.settlements ?? [])
const passed = computed(() => evidence.value?.status === 'PASSED' || evidence.value?.status === 'SUCCEEDED')
const diagnosis = computed(() => {
  const value = evidence.value?.diagnosis
  if (!value) return '换月验收证据尚未通过核验。'
  return typeof value === 'string' ? diagnosticLabel(value) : formatBacktestDiagnostic(value)
})

const beijingTime = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})

function showInstant(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isFinite(date.getTime()) ? beijingTime.format(date) : '—'
}

function showPositions(value?: Positions) {
  if (!value) return '—'
  return Object.entries(value)
    .filter(([, quantity]) => Number(quantity) !== 0)
    .map(([contract, quantity]) => `${contract} · ${quantity} 手`).join('，') || '空仓'
}

watch(refreshing, async (_, __, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loading.value = true
  error.value = ''
  try {
    const result = await request.get<unknown, RolloverEvidence>('/backtests/rollover-evidence', { signal: controller.signal })
    if (controller.signal.aborted) return
    if (!result || typeof result.status !== 'string'
      || (result.fills != null && !Array.isArray(result.fills))
      || (result.settlements != null && !Array.isArray(result.settlements))) {
      error.value = '换月证据格式异常。'
      evidence.value = undefined
      return
    }
    evidence.value = result
  } catch (reason) {
    if (controller.signal.aborted) return
    const diagnostic = backtestDiagnostic(reason)
    error.value = diagnostic ? formatBacktestDiagnostic(diagnostic) : '目前无法读取换月验收证据。'
    evidence.value = undefined
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <div :aria-busy="loading">
    <section aria-labelledby="bt-rollover-title">
      <div class="bt-panel-header">
        <div class="bt-actions">
          <h2 id="bt-rollover-title">换月验收 · 历史试验</h2>
          <span v-if="evidence" class="bt-status" :data-status="passed ? 'SUCCEEDED' : 'BLOCKED'">
            {{ passed ? '试验通过' : '证据待核验' }}
          </span>
        </div>
        <button class="bt-button" type="button" :disabled="loading" @click="refreshing += 1">刷新证据</button>
      </div>
      <p v-if="error" class="bt-alert" role="alert">{{ error }}</p>
      <p v-else-if="loading" class="bt-note" role="status">正在读取原生换月证据。</p>
      <p v-else-if="evidence && !passed" class="bt-alert" role="status">{{ diagnosis }}</p>
      <dl v-if="evidence" class="bt-facts">
        <template v-if="evidence.product || evidence.strategy">
          <dt>品种与策略</dt>
          <dd>{{ [evidence.product?.toUpperCase(), evidence.strategy === 'newow_trend' ? '牛哇趋势' : evidence.strategy].filter(Boolean).join(' · ') }}</dd>
        </template>
        <template v-if="evidence.old_contract && evidence.new_contract">
          <dt>物理合约</dt><dd>{{ evidence.old_contract }} → {{ evidence.new_contract }}</dd>
        </template>
        <template v-if="evidence.start && evidence.end">
          <dt>试验区间</dt><dd>{{ evidence.start }} 至 {{ evidence.end }}</dd>
        </template>
        <template v-if="evidence.switch_at">
          <dt>切换时点</dt><dd><time :datetime="evidence.switch_at">{{ showInstant(evidence.switch_at) }}</time></dd>
        </template>
        <template v-if="evidence.source_policy">
          <dt>主力依据</dt><dd>{{ evidence.source_policy }}</dd>
        </template>
      </dl>
      <details v-if="evidence?.input_sha256 || evidence?.rank1_proof || evidence?.qualification" class="bt-evidence">
        <summary>输入与资格证据</summary>
        <pre>{{ JSON.stringify({
          qualification: evidence.qualification,
          input_sha256: evidence.input_sha256,
          rank1_proof: evidence.rank1_proof,
          key_signals: evidence.key_signals,
        }, null, 2) }}</pre>
      </details>
    </section>

    <section v-if="evidence && (fills.length || passed)" aria-labelledby="bt-rollover-fills">
      <h3 id="bt-rollover-fills">原生成交与持仓顺序</h3>
      <p class="bt-note">时间为北京时间。成交价按对应合约报价单位显示。</p>
      <div v-if="acceptanceFills.length === 3 && fills.length > 3" class="bt-actions">
        <button type="button" class="bt-button" :aria-pressed="showAll" @click="showAll = !showAll">
          {{ showAll ? '只看三笔换月关键成交' : `查看全部 ${fills.length} 笔原生成交` }}
        </button>
      </div>
      <p v-if="!fills.length" class="bt-note">该证据包未返回原生成交。</p>
      <div v-else class="bt-table-scroll" tabindex="0" role="region" aria-label="换月原生成交表">
        <table class="bt-table">
          <thead>
            <tr><th scope="col">步骤 / 原生成交 ID</th><th scope="col">合约 / 交易日</th><th scope="col">信号可用</th><th scope="col">建模成交</th><th scope="col">原生成交回调</th><th scope="col">成交价 / 手续费（元）</th><th scope="col">持仓变化</th></tr>
          </thead>
          <tbody>
            <tr v-for="(fill, index) in visibleFills" :key="fill.native_trade_id ?? index">
              <td class="bt-nowrap">{{ roleLabels[fill.role ?? ''] ?? fill.role ?? '—' }}<small v-if="fill.native_trade_id" class="bt-id">{{ fill.native_trade_id }}</small></td>
              <td class="bt-nowrap">{{ displayValue(fill.contract) }} · {{ fill.side === 'BUY' ? '买' : fill.side === 'SELL' ? '卖' : displayValue(fill.side) }}<small>{{ displayValue(fill.trading_day) }}</small></td>
              <td class="bt-nowrap">
                <time v-if="fill.signal_available_at" :datetime="fill.signal_available_at">{{ showInstant(fill.signal_available_at) }}</time>
                <span v-else>—</span>
                <small v-if="fill.signal_bar_end">收线 {{ showInstant(fill.signal_bar_end) }}</small>
              </td>
              <td class="bt-nowrap"><time :datetime="fill.modeled_fill_at">{{ showInstant(fill.modeled_fill_at) }}</time></td>
              <td class="bt-nowrap"><time :datetime="fill.native_fill_at">{{ showInstant(fill.native_fill_at) }}</time></td>
              <td class="bt-nowrap">{{ displayValue(fill.price) }} / {{ displayValue(fill.fee) }}</td>
              <td class="bt-nowrap">{{ showPositions(fill.positions_before) }} → {{ showPositions(fill.positions_after) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-if="evidence && (settlements.length || passed)" aria-labelledby="bt-rollover-settlements">
      <h3 id="bt-rollover-settlements">同一账户逐日结算</h3>
      <p v-if="!settlements.length" class="bt-note">该证据包未返回原生结算。</p>
      <div v-else class="bt-table-scroll" tabindex="0" role="region" aria-label="换月账户结算表">
        <table class="bt-table">
          <thead>
            <tr><th scope="col">交易日</th><th scope="col">期末持仓</th><th scope="col">各合约结算与净变动</th><th scope="col">费用（元）</th><th scope="col">账户权益（元）</th><th scope="col">原生权益（元）</th></tr>
          </thead>
          <tbody>
            <tr v-for="(day, index) in settlements" :key="day.trading_day ?? index">
              <td class="bt-nowrap">{{ displayValue(day.trading_day) }}<small v-if="day.at">{{ showInstant(day.at) }}</small></td>
              <td class="bt-nowrap">{{ showPositions(day.positions) }}</td>
              <td class="bt-nowrap">
                <template v-if="day.marks?.length">
                  <div v-for="mark in day.marks" :key="mark.contract">
                    {{ displayValue(mark.contract) }} · {{ displayValue(mark.previous_settlement) }} → {{ displayValue(mark.settlement) }}
                    <template v-if="mark.quantity != null"> · {{ mark.quantity }} 手</template>
                    <small v-if="mark.net != null">净变动 {{ displayValue(mark.net) }} 元 · 费用 {{ displayValue(mark.fees) }} 元</small>
                  </div>
                </template>
                <span v-else>{{ [day.contract, day.settlement_price].filter(value => value != null).join(' · ') || '—' }}</span>
              </td>
              <td class="bt-nowrap">{{ displayValue(day.fees) }}</td>
              <td class="bt-nowrap">{{ displayValue(day.previous_equity) }} → {{ displayValue(day.equity) }}</td>
              <td class="bt-nowrap">{{ displayValue(day.native?.native_equity?.repr) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
