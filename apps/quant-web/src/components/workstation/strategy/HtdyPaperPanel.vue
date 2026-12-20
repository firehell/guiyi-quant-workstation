<script setup lang="ts">
import { shallowRef, watch } from 'vue'
import { readHtdyPaper } from '@/api/simulationCenter'
import { formatBeijingInstant, formatDecimalText } from '@/utils/marketDisplay'
import PaperTradeChart from './PaperTradeChart.vue'

const props = defineProps<{ diagram: boolean }>()
const current = shallowRef<Awaited<ReturnType<typeof readHtdyPaper>> | null>()
const labels = { INITIAL: '初始资金', SETTLEMENT: '账本日结', LEDGER: '账本余额', MINUTE: '分钟估算', MISSING: '估值待核验' }
const links = { positions: '持仓', fills: '成交', performance: '绩效', comparison: '同期对比' }
const money = (value?: string, signed = false) => formatDecimalText(value, { grouping: true, signed })
watch(() => props.diagram, (diagram, _, cleanup) => {
  const controller = new AbortController()
  cleanup(() => controller.abort())
  current.value = undefined
  void readHtdyPaper('FOUR644', controller.signal, undefined, diagram).then(snapshot => {
    if (controller.signal.aborted) return
    if (snapshot.source !== 'HTDY_LOCAL_PAPER' || snapshot.account !== 'FOUR644' || !snapshot.run_id
      || (diagram && snapshot.example === undefined)) throw Error()
    current.value = snapshot
  }).catch(() => {
    if (!controller.signal.aborted) current.value = null
  })
}, { immediate: true })
</script>

<template>
  <section aria-label="火天大有本地模拟">
    <header>
      <h2>四品种 6/4/4 · {{ diagram ? '最近一笔日内平仓' : '独立前向模拟' }}</h2>
      <small v-if="current">交易日 {{ current.trading_day ?? '尚未开始' }} · 初始 {{ money(current.capital) }} 元</small>
    </header>
    <p v-if="current === null" role="alert">FOUR644 账本读取或核验失败，请刷新重试。</p>
    <p v-else-if="!current">正在读取四品种账户…</p>
    <template v-else-if="diagram">
      <PaperTradeChart v-if="current.example" :trade="current.example" />
      <p v-else>该账户还没有日内完整开平仓，跨交易日成交可在模拟交易中心核对。</p>
    </template>
    <template v-else>
      <p>净收益已计手续费和滑点。{{ current.partial_day ? '启动日未覆盖全天。' : '' }}</p>
      <div class="scroll">
        <table><thead><tr><th>权益口径</th><th>权益（元）</th><th>净收益（元）</th><th>收益率</th><th>累计成交</th></tr></thead>
          <tbody><tr>
            <td>{{ labels[current.valuation] }}</td><td>{{ money(current.metrics?.equity) }}</td>
            <td>{{ money(current.metrics?.net, true) }}</td>
            <td>{{ current.metrics ? formatDecimalText(current.metrics.return_pct, { signed:true, minimumFractionDigits:4, maximumFractionDigits:4 }) + '%' : '—' }}</td>
            <td>{{ current.fill_count }} 笔</td>
          </tr></tbody>
        </table>
      </div>
      <div class="positions">
        <header><strong>{{ current.valuation === 'SETTLEMENT' ? '日结持仓' : '当前持仓' }}</strong><small>读取于 {{ formatBeijingInstant(current.observed_at, true) }}</small></header>
        <p v-if="!current.positions.length">空仓</p>
        <span v-for="lot in current.positions" :key="lot.contract">{{ lot.contract }}　{{ lot.signed_quantity > 0 ? '多' : '空' }} {{ Math.abs(lot.signed_quantity) }} 手</span>
      </div>
    </template>
    <footer>在模拟交易中心查看
      <RouterLink v-for="(name, view) in links" :key="view" :to="{ name: 'simulations', query: { source: 'htdy-paper', account: 'FOUR644', view } }">{{ name }} ↗</RouterLink>
    </footer>
  </section>
</template>

<style scoped>
header,footer { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px; }
h2 { font-size:17px; margin:0; }
p,footer,small { color:var(--gy-text-secondary); }
footer { justify-content:flex-start; margin-top:16px; }
.scroll { overflow:auto; }
table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; white-space:nowrap; }
th,td { text-align:right; padding:10px; border-bottom:1px solid var(--gy-border-subtle); }
tr > :nth-child(-n+3) { text-align:left; }
td small { display:block; }
thead, .positions { background:var(--gy-table-header); }
.positions { padding:14px; margin-top:12px; border-radius:6px; }
.positions span { display:inline-block; margin:8px 20px 0 0; }
a { color:var(--gy-link); }
</style>
