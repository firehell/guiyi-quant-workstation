<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, shallowRef } from 'vue'
import { readHtdyPaper, type HtdyPaperAccount } from '@/api/simulationCenter'
import { readSubingPortfolioStatus, type SubingPortfolioStatus } from '@/api/subingPortfolio'
import { portfolioStates, label } from '@/components/subing/labels'
import { isJournalDay } from '@/utils/journalRoutes'
import { formatBeijingInstant, formatMarketPercent } from '@/utils/marketDisplay'
import { htdyPaperLink } from '@/utils/workstationNavigation'
import { color, htdyCurrent, htdyStatus, htdyValuation, isFourAccount, money, runtimeLabels, subingCurrent, valuationLabels } from './paperSnapshot'

const props = defineProps<{ source: 'subing' | 'htdy' }>()
const subing = props.source === 'subing'
const title = subing ? '苏冰' : '火天大有'
const link = (view?: string) => subing ? { name: 'subing-decision', query: { view } } : htdyPaperLink(view)
const data = shallowRef<SubingPortfolioStatus | HtdyPaperAccount>()
const loading = ref(false)
const failed = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
const controller = new AbortController()

async function refresh() {
  if (loading.value || document.hidden) return
  clearTimeout(timer)
  loading.value = true
  const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(20_000)])
  try {
    if (subing) {
      data.value = await readSubingPortfolioStatus(signal, 20)
    } else {
      const account = await readHtdyPaper('FOUR644', signal)
      if (!isFourAccount(account)) throw Error()
      data.value = account
    }
    failed.value = false
  } catch {
    failed.value = true
    data.value = undefined
  } finally {
    loading.value = false
    if (!controller.signal.aborted) timer = setTimeout(refresh, 10_000)
  }
}
onMounted(() => {
  document.addEventListener('visibilitychange', refresh)
  void refresh()
})
onScopeDispose(() => {
  document.removeEventListener('visibilitychange', refresh)
  clearTimeout(timer)
  controller.abort()
})

const facts = computed(() => {
  const row = data.value
  if (!row) return
  const day = isJournalDay(row.trading_day) ? row.trading_day : null
  if ('auto_order' in row) {
    const current = subingCurrent(row)
    const active = row.run_id && row.status !== 'SCOPE_HANDOFF_PENDING'
    const account = active ? row.account : undefined
    const projection = active ? row.simulation : undefined
    const valued = money(account?.equity) !== '—' && !account?.valuation_unproven?.length
    const latest = projection?.fills[0]
    const risk = projection?.risk_records[0]
    return {
      day, current, valued, heartbeat: row.worker_at, gap: row.observation_gap,
      state: row.status === 'RUNNING' && !current ? '运行状态待核验' : portfolioStates[row.status] ?? '状态待核验',
      valuation: !account ? '等待现役账户' : valued ? '共享账本' : '估值待核验',
      equity: account?.equity, net: row.day_net, margin: account?.margin,
      positions: projection?.positions.length, pending: projection?.intents.length,
      fill: latest ? [latest.contract, label(latest.action), latest.quantity + ' 手', latest.trading_day].join(' · ')
        : projection ? '暂无成交' : '待核验',
      risk: account?.pending_exit_contracts?.length ? '待退出 ' + account.pending_exit_contracts.join('、')
        : risk ? '最近记录 · ' + label(risk.reason)
        : '日亏预算 ' + money(account?.policy?.daily_loss_budget),
    }
  }
  const status = htdyStatus(row)
  const metrics = htdyValuation(row)
  const latest = row.fills[0]
  return {
    day, current: htdyCurrent(status), valued: !!metrics?.equity, heartbeat: row.runtime?.heartbeat_at,
    state: runtimeLabels[status], valuation: metrics ? valuationLabels[row.valuation] : '估值待核验',
    equity: metrics?.equity, net: row.day_net, margin: metrics?.margin,
    positions: row.positions.length, pending: row.pending,
    fill: latest ? [latest.contract, latest.effect === 'open' ? '开仓' : '平仓', Math.abs(latest.signed_quantity) + ' 手', latest.trading_day].join(' · ')
      : row.fill_count === 0 ? '暂无成交' : '待核验',
    risk: '开仓保证金上限 ' + formatMarketPercent(row.margin_cap, 'ratio') + ' · 累计拒绝 ' + (row.rejected ?? '—'),
  }
})
</script>

<template>
  <section class="paper-card" :aria-label="title + '模拟账户'" :aria-busy="loading">
    <header class="sim-panel-head">
      <h2><RouterLink :to="link()">{{ title }} <span aria-hidden="true">→</span></RouterLink></h2>
      <span v-if="facts" class="state" :class="{ warning: !facts.current || !facts.valued }">{{ facts.state }}</span>
      <button type="button" class="sim-link" :aria-label="'刷新' + title" :disabled="loading" @click="refresh">刷新</button>
    </header>
    <p v-if="failed" role="alert" class="sim-warning">账户读取或核验失败，请刷新重试。</p>
    <p v-else-if="!facts" role="status">正在读取账户…</p>
    <template v-else>
      <p class="context">
        交易日 {{ facts.day ?? '—' }} · {{ facts.valuation }}
        <strong v-if="!facts.current" class="warning"> · {{ data?.run_id ? '仅看最近快照' : '尚未建账' }}</strong>
      </p>
      <p v-if="facts.gap" class="warning">{{ facts.gap.day }} 观察断档 · {{ facts.gap.count }} 个分钟批次未交易</p>
      <dl>
        <div class="primary"><dt>账户权益</dt><dd>{{ money(facts.valued ? facts.equity : null) }}</dd></div>
        <div><dt>日内净损益</dt><dd :class="facts.valued && facts.day ? color(facts.net) : ''">{{ money(facts.valued && facts.day ? facts.net : null) }}</dd></div>
        <div><dt>保证金占用</dt><dd>{{ money(facts.valued ? facts.margin : null) }}</dd></div>
        <div><dt>持仓合约 / 未决动作</dt>
          <dd><RouterLink :to="link('positions')">{{ facts.positions ?? '—' }} / {{ facts.pending ?? '—' }}</RouterLink></dd>
        </div>
      </dl>
      <div class="activity">
        <span>最近成交</span><RouterLink :to="link('fills')">{{ facts.fill }}</RouterLink>
        <span>风险</span><span>{{ facts.risk }}</span>
        <span>最近心跳</span><time :datetime="facts.heartbeat ?? undefined">{{ formatBeijingInstant(facts.heartbeat, true) }}</time>
      </div>
    </template>
    <footer>
      <small>{{ subing ? '共享资金 · 苏冰 Paper' : '四品种 6/4/4 · FOUR644' }}</small>
      <RouterLink :to="link()" :aria-label="title + '账户详情'">账户详情 →</RouterLink>
    </footer>
  </section>
</template>

<style scoped>
.paper-card {
  display: flex; flex-direction: column; min-width: 0; padding: clamp(14px, 2vw, 24px);
  border: 1px solid var(--gy-border); border-radius: var(--gy-radius-md); background: var(--gy-bg-panel);
  font-variant-numeric: tabular-nums;
}
.paper-card h2 a { font-size: 20px; color: var(--gy-text-primary); }
.paper-card h2 span { color: var(--gy-link); }
.paper-card a:hover { text-decoration: underline; }
.state { color: var(--gy-status-ok); margin-right: auto; }
.state::before { content: ''; display: inline-block; height: 7px; width: 7px; border-radius: 50%; background: currentColor; margin: 0 6px 1px 0; }
.warning { color: var(--gy-status-warning); }
.paper-card .context { margin: 4px 0 0; font-size: 13px; }
dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px 10px; align-items: baseline; margin: 18px 0; }
dt, .activity > span:nth-child(odd) { color: var(--gy-text-secondary); font-size: 13px; }
dd { margin: 3px 0 0; font: 600 clamp(15px, 1.45vw, 21px)/1.3 var(--gy-font-mono); overflow-wrap: anywhere; }
.primary dd { font-size: clamp(18px, 1.85vw, 27px); }
.activity { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 10px 18px; font-size: 13px;
  padding: 15px 0; border-top: 1px solid var(--gy-border); overflow-wrap: anywhere; }
footer { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; justify-content: space-between;
  border-top: 1px solid var(--gy-border); margin-top: auto; padding-top: 14px; }
</style>
