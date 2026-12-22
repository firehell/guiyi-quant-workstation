<script setup lang="ts">
import { computed } from 'vue'
import type { SubingPortfolioStatus } from '@/api/subingPortfolio'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { color, money, subingReview, type AccountView } from '@/pages/workstation/paperSnapshot'
import { label } from './labels'

const props = defineProps<{ data: SubingPortfolioStatus; view: AccountView }>()
const simulation = computed(() => props.data.simulation)
const fills = computed(() => simulation.value?.fills.map(fill => ({
  ...fill, review: subingReview(props.data, fill, fill.contract),
})))
const days = computed(() => Object.entries(props.data.account.daily ?? {}).sort(([a], [b]) => b.localeCompare(a)))
const unproven = (contract: string) => props.data.account.valuation_unproven?.includes(contract)
</script>

<template>
  <section v-if="view === 'performance'" class="sim-panel">
    <h2>组合账目</h2>
    <p>初始资金 {{ money(data.account.policy?.initial_cash) }} · 按交易日列出账本最近快照，历史估值尚未逐日核验。</p>
    <div v-if="days.length" class="sim-table" tabindex="0" role="region" aria-label="苏冰组合账目">
      <table>
        <thead><tr><th>交易日</th><th>日初权益</th><th>账本权益</th><th>保证金</th><th>日亏限制</th></tr></thead>
        <tbody>
          <tr v-for="[day, row] in days" :key="day">
            <td>{{ day }}</td><td>{{ money(row.day_start) }}</td>
            <template v-if="day === data.trading_day && data.account.valuation_unproven?.length">
              <td colspan="2">估值待核验</td>
            </template>
            <template v-else><td>{{ money(row.equity) }}</td><td>{{ money(row.margin) }}</td></template>
            <td>{{ row.halted == null ? '—' : row.halted ? '已触发' : '未触发' }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else>暂无可核验的交易日账目。</p>
  </section>
  <p v-else-if="!simulation" role="status" class="sim-warning">尚无可核验的账户明细。</p>
  <section v-else-if="view === 'fills'" class="sim-panel">
    <div class="sim-panel-head">
      <h2>模拟成交</h2>
      <small>最近 100 笔 · 当日已实现净损益 {{ money(simulation.realized) }}</small>
    </div>
    <div v-if="fills?.length" class="sim-table" tabindex="0" role="region" aria-label="苏冰成交">
      <table>
        <thead><tr><th>成交时间（北京）</th><th>交易日</th><th>合约</th><th>买卖 · 开平</th><th>手数</th><th>成交价</th><th>费用</th><th>成交依据</th><th>复盘</th></tr></thead>
        <tbody>
          <tr v-for="fill in fills" :key="fill.fill_id">
            <td>{{ formatBeijingInstant(fill.fill_at, true).slice(0, 19) }}</td>
            <td>{{ fill.trading_day ?? '—' }}</td><td>{{ fill.contract }}</td>
            <td>{{ label(fill.order_side) }} · {{ label(fill.action) }}</td>
            <td>{{ fill.quantity }}</td><td>{{ fill.price }}</td><td>{{ money(fill.fee) }}</td>
            <td><details><summary>查看决策</summary>
              <p>方向 {{ label(fill.side) }}</p>
              <p>决策时间 {{ formatBeijingInstant(fill.decision_at, true) }}</p>
              <p v-if="fill.reasons?.length">{{ fill.reasons.map(label).join('、') }}</p>
              <p>决策编号 {{ fill.decision_id ?? '—' }}</p>
              <p>成交编号 {{ fill.fill_id ?? '—' }}</p>
            </details></td>
            <td><RouterLink v-if="fill.review" :to="fill.review">逐笔复盘</RouterLink><span v-else>身份待核验</span></td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-else>账本暂无模拟成交。</p>
  </section>
  <template v-else-if="view === 'positions'">
    <section class="sim-panel">
      <div class="sim-panel-head">
        <h2>账本持仓</h2>
        <small>浮动盈亏 {{ money(data.account.valuation_unproven?.length ? null : simulation.floating) }}</small>
      </div>
      <div v-if="simulation.positions.length" class="sim-table" tabindex="0" role="region" aria-label="苏冰持仓">
        <table>
          <thead><tr><th>合约</th><th>方向</th><th>手数</th><th>今仓 / 昨仓</th><th>均价</th><th>估值价</th><th>浮动盈亏</th><th>估值时点</th></tr></thead>
          <tbody>
            <tr v-for="row in simulation.positions" :key="row.contract">
              <td>{{ row.contract }}</td><td>{{ label(row.direction) }}</td><td>{{ row.quantity }}</td>
              <td>{{ row.today ?? '—' }} / {{ row.yesterday ?? '—' }}</td><td>{{ row.average ?? '—' }}</td>
              <td v-if="unproven(row.contract)" colspan="3">估值待核验</td>
              <template v-else>
                <td>{{ row.mark ?? '—' }}</td><td :class="color(row.floating)">{{ money(row.floating) }}</td>
                <td>{{ formatBeijingInstant(row.valuation_at, true) }}</td>
              </template>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else>账本快照为空仓。</p>
    </section>
    <section class="sim-panel">
      <h2>未决动作与退出义务</h2>
      <p v-for="row in simulation.intents" :key="row.contract">
        {{ row.contract }} · {{ label(row.kind) }} · {{ label(row.side) }} · {{ formatBeijingInstant(row.at, true) }}
        <strong v-if="row.cancel_requested"> · 已请求取消</strong>
      </p>
      <p v-if="data.account.pending_exit_contracts?.length">待退出 {{ data.account.pending_exit_contracts.join('、') }}</p>
      <p v-else-if="!simulation.intents.length">暂无未决动作。</p>
      <details class="paper-context">
        <summary>风控记录 · 最近 50 条</summary>
        <p v-for="(record, i) in simulation.risk_records" :key="i">
          {{ formatBeijingInstant(record.at, true) }} · {{ record.contract ?? '组合' }} · {{ label(record.reason) }}
        </p>
        <p v-if="!simulation.risk_records.length">该快照暂无风控记录。</p>
      </details>
    </section>
  </template>
</template>
