<script setup lang="ts">
import { ref, shallowRef, watch } from 'vue'
import { diagnosticCode, readSettlementDay, type SettlementDay, type Trade } from '@/api/backtestCenter'
import BacktestChart from './BacktestChart.vue'

const emit = defineEmits<{ replay: [trade: Trade] }>()
const props = defineProps<{ runId: string; contract: string; day: string }>()
const result = shallowRef<SettlementDay>()
const error = ref('')
watch(() => [props.runId, props.contract, props.day] as const, async ([id, contract, day], _, onCleanup) => {
  const request = new AbortController()
  onCleanup(() => request.abort())
  result.value = undefined
  error.value = ''
  try {
    const value = await readSettlementDay(id, day, request.signal)
    if (request.signal.aborted) return
    if (value.run_id === id && value.trading_day === day && value.contract === contract) result.value = value
    else error.value = '结算证据身份不一致'
  } catch (reason) {
    if (!request.signal.aborted) error.value = diagnosticCode(reason) ?? '无法读取原生结算'
  }
}, { immediate: true })
</script>

<template>
  <section aria-label="原生结算详情">
    <h3>{{ day }} · {{ contract }} 原生结算</h3>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!result" role="status">正在读取 Run 归档</p>
    <template v-else>
      <dl class="bt-facts">
        <dt>前期权益 → 本日权益</dt><dd>{{ result.previous_equity }} → {{ result.equity }}</dd>
        <dt>当日权益变动</dt><dd>{{ result.change }}</dd>
        <dt>当日成交费用</dt><dd>{{ result.fees }}</dd>
        <dt>结算价</dt><dd>{{ result.settlement.settlement_price }}</dd>
        <dt>期末持仓</dt><dd>{{ result.settlement.after.native_position === null ? '空仓' : '持仓按结算价估值' }}</dd>
      </dl>
      <details><summary>结算前后原生数值</summary><pre>{{ JSON.stringify(result.settlement, null, 2) }}</pre></details>
      <p v-if="!result.fills.length">本交易日的原生成交记录为零。</p>
      <ul v-else><li v-for="fill in result.fills" :key="fill.native_trade_id">
        成交 {{ fill.native_trade_id }} · 委托 {{ fill.native_order_id }} · {{ fill.position_effect }} · {{ fill.quantity }} 手 × {{ fill.price }} · 费用 {{ fill.fee }}
        <button v-if="result.trade_links[fill.native_trade_id]" type="button" class="bt-link"
          @click="emit('replay', result.trade_links[fill.native_trade_id]!)">打开逐笔图窗</button>
        <span v-else>配对记录未证实</span>
      </li></ul>
      <p>Run 图窗 · 数据修订 {{ result.data_revision }}</p>
      <BacktestChart v-if="result.bars.length" :series="{ kind: 'trades', bars: result.bars, markers: [] }" />
      <p v-else>原修订未保存本交易日的图窗。</p>
    </template>
  </section>
</template>
