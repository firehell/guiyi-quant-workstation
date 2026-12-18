<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { paperGroups, readHtdyPaper, type PaperGroup } from '@/api/simulationCenter'
import { formatBeijingInstant, formatDecimalText } from '@/utils/marketDisplay'
import PaperTradeChart from './PaperTradeChart.vue'

const props = defineProps<{ diagram: boolean }>()
type Snapshot = Awaited<ReturnType<typeof readHtdyPaper>>
const accounts = shallowRef<Partial<Record<PaperGroup, Snapshot | null>>>({})
const selected = ref<PaperGroup>('B')
const current = computed(() => accounts.value[selected.value])
const labels = { INITIAL: '初始资金', SETTLEMENT: '账本日结', LEDGER: '账本余额', MINUTE: '分钟估算', MISSING: '估值待核验' }
const links = { positions: '持仓', fills: '成交', performance: '绩效' }
const snapshots = computed(() => Object.values(accounts.value).filter((a): a is Snapshot => !!a))
const mismatch = computed(() => new Set(snapshots.value.map(a => JSON.stringify([a.run_id, a.trading_day, a.capital]))).size > 1)
const money = (value?: string, signed = false) => formatDecimalText(value, { grouping: true, signed })
const tone = (value?: string) => Number(value) > 0 ? 'gain' : Number(value) < 0 ? 'loss' : ''
const requested = computed(() => props.diagram ? selected.value : 'all')
watch(requested, (request, _, cleanup) => {
  const controller = new AbortController()
  cleanup(() => controller.abort())
  accounts.value = {}
  for (const group of request === 'all' ? paperGroups : [request]) {
    void readHtdyPaper(group, controller.signal, undefined, request !== 'all').then(snapshot => {
      if (controller.signal.aborted) return
      if (snapshot.source !== 'HTDY_LOCAL_PAPER' || snapshot.account !== group || !snapshot.run_id
        || (request !== 'all' && snapshot.example === undefined)) throw Error()
      accounts.value = { ...accounts.value, [group]: snapshot }
    }).catch(() => {
      if (!controller.signal.aborted) accounts.value = { ...accounts.value, [group]: null }
    })
  }
}, { immediate: true })
</script>

<template>
  <section aria-label="火天大有本地模拟">
    <header>
      <h2>本地 Paper · {{ diagram ? '最近一笔日内平仓' : '三账户对照' }}</h2>
      <div v-if="diagram"><button v-for="id in paperGroups" :key="id" :aria-pressed="selected === id" @click="selected = id">{{ id }}</button></div>
      <small v-else-if="snapshots.length && !mismatch">交易日 {{ snapshots[0].trading_day ?? '尚未开始' }} · 每户初始 {{ money(snapshots[0].capital) }} 元</small>
    </header>
    <template v-if="diagram">
      <PaperTradeChart v-if="current?.example" :trade="current.example" />
      <p v-else-if="current">该账户还没有日内完整开平仓，跨交易日成交可在模拟交易中心核对。</p>
    </template>
    <p v-else-if="mismatch" role="alert">账户所处交易日、运行身份或初始资金不一致，暂停对照，请刷新后重试。</p>
    <template v-else>
      <p>各账户独立核算，累计净收益已计手续费和滑点。{{ snapshots.some(a => a.partial_day) ? '启动日未覆盖全天。' : '' }}</p>
      <div class="scroll">
        <table>
          <thead><tr><th>账户</th><th>周期设置</th><th>权益口径</th><th>权益（元）</th><th>净收益（元）</th><th>收益率</th><th>累计成交</th></tr></thead>
          <tbody>
            <tr v-for="id in paperGroups" :key="id" :class="{ active: selected === id }">
              <th><button :aria-pressed="selected === id" @click="selected = id">{{ id }}</button></th>
              <template v-if="accounts[id]">
                <td>{{ accounts[id].frequencies.zn === '5m' ? '沪锌 5 分钟，其余 60 分钟' : '全部 60 分钟' }}<small v-if="id === 'B_SECTOR'">同板块限一个品种</small></td>
                <td>{{ labels[accounts[id].valuation] }}</td>
                <td>{{ money(accounts[id].metrics?.equity) }}</td>
                <td :class="tone(accounts[id].metrics?.net)">{{ money(accounts[id].metrics?.net, true) }}</td>
                <td :class="tone(accounts[id].metrics?.return_pct)">{{ accounts[id].metrics ? formatDecimalText(accounts[id].metrics.return_pct, { signed:true, minimumFractionDigits:4, maximumFractionDigits:4 }) + '%' : '—' }}</td>
                <td>{{ accounts[id].fill_count }} 笔</td>
              </template>
              <td v-else colspan="6">{{ accounts[id] === null ? '账本读取或核验失败' : '读取中…' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="current" class="positions">
        <header><strong>{{ selected }} · {{ current.valuation === 'SETTLEMENT' ? '日结持仓' : '当前持仓' }}</strong><small>读取于 {{ formatBeijingInstant(current.observed_at, true) }}</small></header>
        <p v-if="!current.positions.length">空仓</p>
        <span v-for="lot in current.positions" :key="lot.contract">{{ lot.contract }}　{{ lot.signed_quantity > 0 ? '多' : '空' }} {{ Math.abs(lot.signed_quantity) }} 手</span>
      </div>
    </template>
    <p v-if="current === null" role="alert">账户 {{ selected }} 读取或核验失败，请刷新重试。</p>
    <p v-else-if="!current">正在读取账户 {{ selected }}…</p>
    <footer>在模拟交易中心查看 {{ selected }}
      <RouterLink v-for="(name, view) in links" :key="view" :to="{ name: 'simulations', query: { source: 'htdy-paper', account: selected, view } }">{{ name }} ↗</RouterLink>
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
button { color:var(--gy-link); background:transparent; border:1px solid transparent; padding:5px 10px; border-radius:5px; cursor:pointer; }
.active, button[aria-pressed="true"] { background:var(--gy-bg-selected); }
button[aria-pressed="true"] { border-color:var(--gy-link); }
a { color:var(--gy-link); }
.gain { color:var(--gy-up); }
.loss { color:var(--gy-down); }
</style>
