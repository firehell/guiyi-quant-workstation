<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { diagnosticCode, readSettlementDay, type SettlementDay, type Trade } from '@/api/backtestCenter'
import BacktestChart from './BacktestChart.vue'
import { diagnosticLabel } from './backtestDisplay'

const emit = defineEmits<{ replay: [trade: Trade] }>()
const props = defineProps<{ runId: string; contract: string; contracts?: string[]; day: string; digest?: string }>()
const result = shallowRef<SettlementDay>()
const error = ref('')
const chartContract = ref('')
const charts = computed(() => Object.keys(result.value?.bars_by_contract ?? {}))
const bars = computed(() => result.value?.bars_by_contract?.[chartContract.value] ?? result.value?.bars ?? [])
watch(() => [props.runId, props.contracts ?? [props.contract], props.day] as const, async ([id, contracts, day], _, onCleanup) => {
  const request = new AbortController()
  onCleanup(() => request.abort())
  result.value = undefined
  error.value = ''
  try {
    const value = await readSettlementDay(id, day, request.signal)
    if (request.signal.aborted) return
    if (value.run_id !== id || (props.digest && value.result_digest !== props.digest) || value.trading_day !== day || !contracts.includes(value.contract)
      || Object.keys(value.bars_by_contract ?? {}).some(contract => !contracts.includes(contract))) {
      error.value = '结算证据身份不一致'
      return
    }
    result.value = value
    chartContract.value = value.contract
  } catch (reason) {
    if (!request.signal.aborted) error.value = diagnosticCode(reason) ?? '无法读取原生结算'
  }
}, { immediate: true })
</script>

<template>
  <section aria-label="原生结算详情">
    <h3>{{ day }} · {{ result?.settlement.marks?.map(mark => mark.contract).join(' / ') ?? result?.contract ?? contract }} 原生结算</h3>
    <p v-if="error" class="bt-alert" role="alert">{{ diagnosticLabel(error) }}</p>
    <p v-else-if="!result" role="status">正在读取 Run 归档</p>
    <template v-else>
      <dl class="bt-facts">
        <dt>前期权益 → 本日权益</dt><dd>{{ result.previous_equity }} → {{ result.equity }}</dd>
        <dt>当日权益变动</dt><dd>{{ result.change }}</dd>
        <dt>当日成交费用</dt><dd>{{ result.fees }}</dd>
        <template v-if="!result.settlement.marks"><dt>结算价</dt><dd>{{ result.settlement.settlement_price }}</dd></template>
        <dt>期末持仓</dt><dd>{{ result.settlement.after.native_position === null ? '空仓' : '持仓按结算价估值' }}</dd>
      </dl>
      <div v-if="result.settlement.marks?.length" class="bt-table-scroll">
        <table class="bt-table" aria-label="物理合约结算明细">
          <thead><tr><th>物理合约</th><th>前结算</th><th>本日结算</th><th>期初 → 期末持仓</th><th>毛盈亏</th><th>费用</th><th>净变动</th></tr></thead>
          <tbody><tr v-for="mark in result.settlement.marks" :key="mark.contract">
            <td>{{ mark.contract }}</td><td>{{ mark.previous_settlement }}</td><td>{{ mark.settlement }}</td>
            <td>{{ mark.previous_quantity }} → {{ mark.quantity }} 手</td><td>{{ mark.gross }}</td><td>{{ mark.fees }}</td><td>{{ mark.net }}</td>
          </tr></tbody>
        </table>
      </div>
      <details><summary>结算前后原生数值</summary><pre>{{ JSON.stringify(result.settlement, null, 2) }}</pre></details>
      <p v-if="!result.fills.length">本交易日的原生成交记录为零。</p>
      <ul v-else><li v-for="fill in result.fills" :key="fill.native_trade_id">
        {{ fill.contract }} · 成交 {{ fill.native_trade_id }} · 委托 {{ fill.native_order_id }} · {{ fill.position_effect }} · {{ fill.quantity }} 手 × {{ fill.price }} · 费用 {{ fill.fee }}
        <button v-if="result.trade_links[fill.native_trade_id]" type="button" class="bt-link"
          @click="emit('replay', result.trade_links[fill.native_trade_id]!)">打开逐笔图窗</button>
        <span v-else>配对记录未证实</span>
      </li></ul>
      <p>Run 图窗 · {{ chartContract }} · 数据修订 {{ result.data_revision }}</p>
      <nav v-if="charts.length > 1" class="bt-tabs" aria-label="结算图窗物理合约">
        <button v-for="code in charts" :key="code" type="button" :aria-pressed="code === chartContract" @click="chartContract = code">{{ code }}</button>
      </nav>
      <BacktestChart v-if="bars.length" :series="{ kind: 'trades', bars, markers: [] }" />
      <p v-else>原修订未保存本交易日的图窗。</p>
    </template>
  </section>
</template>
