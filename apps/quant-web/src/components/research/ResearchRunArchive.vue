<script setup lang="ts">
import { isRetiredStrategy } from '@/utils/retiredStrategies'
import { ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import request from '@/api/request'
import { statusLabel } from '@/components/backtest/backtestDisplay'
import BacktestSettlementDay from '@/components/backtest/BacktestSettlementDay.vue'

type Leg = { role: 'ENTRY' | 'EXIT'; native_id: string; trading_day: string }
type Archive = {
  run_id: string; result_digest: string; strategy_id: string; formula_version: string
  contracts: string[]; rollover: boolean; offset: number; total: number
  groups: Array<{ contract: string; direction: string; closed: number; other_statuses: Record<string, number>; net_closed_pnl: string }>
  items: Array<{ contract: string; trade_id: string; direction: string; status: string; net_pnl: string | null; legs: Leg[]; complete: boolean }>
}
const props = defineProps<{ runId: string; digest?: string }>()
const router = useRouter()
const offset = ref(0)
const limit = 30
const result = shallowRef<Archive>()
const error = ref('')
const day = ref('')
const others = (states: Record<string, number>) => Object.entries(states).map(([key, count]) => statusLabel(key) + ' ' + count).join('、') || '—'
const side = (direction: string) => direction === 'LONG' ? '多' : direction === 'SHORT' ? '空' : direction
watch(offset, async (start, _, cleanup) => {
  const abort = new AbortController()
  cleanup(() => abort.abort())
  const expected = props.digest || result.value?.result_digest
  day.value = error.value = ''
  result.value = undefined
  try {
    if (!/^[a-zA-Z0-9_-]{1,100}$/.test(props.runId)) throw Error()
    const page = await request.get<unknown, Archive>('/statistics-research/backtests/' + props.runId + '/archive',
      { signal: abort.signal, params: { offset: start, limit } })
    if (abort.signal.aborted) return
    if (isRetiredStrategy(page.strategy_id) || page.run_id !== props.runId || page.offset !== start || !page.contracts.length || !page.result_digest ||
      (expected && page.result_digest !== expected)) throw Error()
    result.value = page
  } catch {
    if (!abort.signal.aborted) error.value = '无法核实该 Run 的归档身份、合约或原始成交。'
  }
}, { immediate: true })
</script>

<template>
  <section class="research-card">
    <header class="research-card-header">
      <h2>回测成交与结算</h2>
      <RouterLink :to="{ name: 'statistics-research', query: { view: 'backtest' } }">返回回测统计</RouterLink>
    </header>
    <div class="research-card-body">
      <p v-if="!result" role="status">{{ error || '正在核验原始 Run…' }}</p>
      <template v-else>
        <p>{{ result.strategy_id }} · {{ result.formula_version }} ·
          <RouterLink :to="{ name: 'backtests', params: { runId } }">原始 Run {{ runId }}</RouterLink>
        </p>
        <p>{{ result.contracts.join(' → ') }}</p>
        <p v-if="result.rollover" class="research-muted">按物理合约列示已平仓交易。换月 Run 不进入单合约统计，日结权益以原始账户为准。</p>
        <p v-else><RouterLink :to="{ name: 'statistics-research', query: { mode: 'backtest', run: runId } }">查看回测统计</RouterLink></p>
        <table class="research-table" aria-label="实月合约交易汇总">
          <thead><tr><th>合约</th><th>方向</th><th>已平仓</th><th>其他状态</th><th>已平仓净盈亏（元）</th></tr></thead>
          <tbody><tr v-for="g in result.groups" :key="g.contract + g.direction">
            <td>{{ g.contract }}</td><td>{{ side(g.direction) }}</td><td>{{ g.closed }}</td><td>{{ others(g.other_statuses) }}</td><td>{{ g.net_closed_pnl }}</td>
          </tr></tbody>
        </table>
        <h3>逐笔记录 · 共 {{ result.total }} 笔</h3>
        <div class="archive-scroll">
          <table class="research-table" aria-label="逐笔原生成交">
            <thead><tr><th>合约</th><th>交易回放与复盘</th><th>原生成交 · 查看交易日结算</th><th>净盈亏（元）</th></tr></thead>
            <tbody><tr v-for="row in result.items" :key="row.trade_id">
              <td>{{ row.contract }} · {{ side(row.direction) }} · {{ statusLabel(row.status) }}</td>
              <td><RouterLink :to="{ name: 'backtests', params: { runId }, query: { trade: row.trade_id } }">{{ row.trade_id }}</RouterLink></td>
              <td>
                <button v-for="leg in row.legs" :key="leg.native_id" class="research-button" :aria-pressed="day === leg.trading_day"
                  @click="day = leg.trading_day">{{ leg.role === 'ENTRY' ? '开' : '平' }} · {{ leg.native_id }} · {{ leg.trading_day }}</button>
                <span v-if="!row.complete">原生成交关联不完整</span>
              </td>
              <td>{{ row.net_pnl ?? '—' }}</td>
            </tr></tbody>
          </table>
        </div>
        <div v-if="result.total > limit" class="controls">
          <button :disabled="!offset" @click="offset -= limit">上一页</button>
          <button :disabled="offset + limit >= result.total" @click="offset += limit">下一页</button>
        </div>
        <BacktestSettlementDay v-if="day" :run-id="runId" :contract="result.contracts[0]!" :contracts="result.contracts"
          :day="day" :digest="result.result_digest"
          @replay="router.push({ name: 'backtests', params: { runId }, query: { trade: $event.trade_id } })" />
      </template>
    </div>
  </section>
</template>

<style scoped>
.archive-scroll { overflow-x: auto; }
button { margin: 2px 6px 2px 0; }
table { width: 100%; }
</style>
