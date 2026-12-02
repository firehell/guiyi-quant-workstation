<script setup lang="ts">
import { computed } from 'vue'
import { readWorkstationHealth } from '@/api/runtime'
import { componentRows, healthLabel, marketGapGroups, needsAttention } from '@/utils/workstationHealth'
import { useWorkstationRead } from '@/composables/useWorkstationRead'
import { useWorkstationAccounts } from '@/composables/useWorkstationAccounts'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { monitorMoney } from '@/utils/simulationPresentation'
import { readSimulationWorkspace, simulationAccountLabel } from '@/api/simulationCenter'
import { activityChartLink } from '@/utils/workstationRoutes'

const { subing, subingAccount, rows } = useWorkstationAccounts()
const { value: simnow, state: simulationState, refresh: refreshSimulation } = useWorkstationRead(readSimulationWorkspace)
const model = subing.value
const modelRead = subing.status
const modelState: Record<string, string> = {
  RUNNING: '运行中', SESSION_BREAK: '时段间休市', SESSION_COMPLETE: '本交易日已处理完毕',
  SESSION_CLOSED: '休市等待', STALE_OR_STOPPED: '运行核验已过期或已停止',
  INTERRUPTED: '观察中断', BLOCKED: '启动或运行受阻', NOT_STARTED: '尚未启动',
  WAITING_OBSERVATIONS: '等待完整行情原件', WAITING_EXECUTION_FACTS: '等待当日执行事实',
  WAITING_MARKET_METADATA: '等待交易日历或主力合约', WARMING_UP: '正在准备模型',
}
const modelValuationAt = computed(() => {
  const times = model.value?.products.flatMap(item => item.accounts.map(account => account.valuation_at)) ?? []
  return times.filter((at): at is string => !!at && Number.isFinite(Date.parse(at)))
    .sort((a, b) => Date.parse(b) - Date.parse(a))[0] ?? null
})
const subingCurrent = computed(() => modelRead.value === 'ready' && subingAccount.value.verified)
const { value: health, state: healthState, refresh: refreshHealth } = useWorkstationRead(readWorkstationHealth)
const archive = computed(() => health.value?.components.after_market)
const exceptions = computed(() => {
  const gapCount = marketGapGroups(health.value).reduce((total, [, count]) => total + count, 0)
  const list: Array<{ title: string; detail: string; to: string }> = componentRows(health.value).filter(row => needsAttention(row.status))
    .map(row => {
      const coverage = row.key === 'live_market' && gapCount ? `${gapCount} 个品种缺少完成分钟` : null
      const progress = row.key === 'after_market' && archive.value
        ? [archive.value.expected_trading_day && `应归档 ${archive.value.expected_trading_day}`,
          archive.value.last_successful_trading_day && `最近成功 ${archive.value.last_successful_trading_day}`,
          archive.value.current_run?.current_symbol].filter(Boolean).join(' · ') : null
      const destination = coverage ? 'quality' : row.key === 'after_market' ? 'maintenance' : row.key === 'weekly_audit' ? 'logs' : 'runtime'
      return { title: row.title, detail: [healthLabel(row.status), row.diagnostic, coverage, progress].filter(Boolean).join(' · '), to: '/system#' + destination }
    })
  if (healthState.value === 'error') list.push({ title: '运行健康', detail: '正式 Runtime 状态来源不可用', to: '/system#runtime' })
  if (simulationState.value === 'error') list.push({ title: 'SimNow 模拟账户', detail: '账户读取失败', to: '/simulations' })
  else if (simnow.value?.accounts.some(account => account.status === 'REGISTERED') && !simnow.value.readback) {
    list.push({ title: 'SimNow 模拟账户', detail: '已登记 · 等待首次完整柜台读回', to: '/simulations' })
  }
  const waiting = ['SESSION_BREAK', 'SESSION_CLOSED', 'SESSION_COMPLETE'].includes(model.value?.status ?? '')
  if (modelRead.value !== 'loading' && !subingCurrent.value && (!waiting || modelRead.value === 'error')) list.push({ title: '苏冰共享 Paper', detail: modelRead.value === 'error' ? '模型读取失败' : modelState[model.value?.status ?? ''] ?? '尚无可核验运行', to: '/research/subing-decision' })
  return list
})
const checking = computed(() => [healthState.value, simulationState.value, modelRead.value].includes('loading'))
function refresh() {
  void refreshHealth()
  void refreshSimulation()
  void subing.refresh()
}
</script>

<template>
  <div class="operations">
    <main>
      <header class="ws-heading"><h1>运行总览</h1><div class="ws-actions"><span v-if="health" class="ws-subtle">{{ health.runtime_identity?.services.api?.runtime_tag ?? '版本待核验' }} · {{ formatBeijingInstant(health.generated_at) }}</span><RouterLink to="/">返回看盘</RouterLink><RouterLink to="/system">查看数据与系统</RouterLink></div></header>
      <div class="ws-metrics" aria-label="运行读回摘要">
        <div><small>运行服务</small><strong>{{ health ? healthLabel(health.status) : healthState === 'error' ? '读取失败' : '正在读取' }}</strong></div>
        <div><small>最近行情 Bar</small><strong>{{ formatBeijingInstant(health?.components.live_market?.last_bar_at) }}</strong></div>
        <div><small>盘后归档成功日</small><strong>{{ health?.components.after_market?.last_successful_trading_day ?? '—' }}</strong></div>
        <div><small>已登记 SimNow 账户</small><strong>{{ simnow?.accounts.length ?? '—' }}</strong></div>
      </div>
      <section class="exceptions" aria-labelledby="exceptions-heading">
        <header><h2 id="exceptions-heading">需关注事项</h2><button class="ws-button" type="button" :disabled="checking" @click="refresh">刷新运行健康</button></header>
        <p v-if="checking" role="status">正在核对运行与账户来源…</p>
        <p v-if="!checking && !exceptions.length">本次运行与账户读回均未报告异常。</p>
        <ul v-if="exceptions.length"><li v-for="item in exceptions" :key="item.title"><RouterLink :to="item.to"><strong>{{ item.title }}</strong><span>{{ item.detail }}</span><span aria-hidden="true">→</span></RouterLink></li></ul>
      </section>
      <section class="accounts" aria-label="账户总览">
        <table>
          <thead><tr><th scope="col">账户来源</th><th scope="col">运行状态</th><th scope="col">核验与估值</th><th scope="col">权益</th><th scope="col">收益</th><th scope="col">详情</th></tr></thead>
          <tbody>
            <tr v-for="account in simnow?.accounts ?? []" :key="account.alias">
              <th scope="row">SimNow · {{ account.alias }}</th>
              <td>{{ simulationAccountLabel(account.status) }}</td>
              <td>{{ account.alias === simnow?.selected && simnow?.readback ? formatBeijingInstant(simnow.readback.observed_at) : '—' }}</td>
              <td>{{ account.status === 'OBSERVING' && account.alias === simnow?.selected ? monitorMoney(simnow?.readback?.account.equity) : '—' }}</td>
              <td>—</td>
              <td><RouterLink :to="{ name: 'simulations', query: { account: account.alias } }">SimNow 详情</RouterLink></td>
            </tr>
            <tr v-if="!simnow?.accounts.length">
              <th scope="row">SimNow</th>
              <td colspan="4">{{ simulationState === 'error' ? '账户读取失败' : simulationState === 'loading' ? '正在读取' : simnow?.status === 'NOT_CONFIGURED' ? '读回未配置' : '暂无登记账户' }}</td>
              <td><RouterLink to="/simulations">模拟交易中心</RouterLink></td>
            </tr>
            <tr>
              <th scope="row">苏冰独立量化</th>
              <td>{{ modelRead === 'error' ? '模型读取失败' : modelRead === 'loading' ? '正在读取' : modelState[model?.status ?? ''] ?? model?.status }}
                <small v-if="modelRead === 'ready' && !model?.run_id">尚无 run</small></td>
              <td>最近提交 {{ formatBeijingInstant(model?.observed_at) }}
                <small v-if="model?.sequence != null">账本序号 {{ model.sequence }}</small>
                <small>工作进程心跳 {{ formatBeijingInstant(model?.worker_at) }}</small>
                <small>最近合约估值 {{ formatBeijingInstant(modelValuationAt) }}</small></td>
              <td>{{ monitorMoney(model?.account.equity) }}<small>{{ subingCurrent ? '组合权益' : '最近可读权益' }}</small><small v-if="model?.predecessor">本段起始资金 {{ monitorMoney(model.account.policy?.initial_cash) }}</small></td>
              <td>{{ monitorMoney(model?.day_net) }}<small>{{ subingCurrent ? '日内净损益' : '历史日内净损益' }} {{ model?.trading_day }}</small></td>
              <td><RouterLink to="/research/subing-decision">持续模型</RouterLink></td>
            </tr>
            <tr v-if="model?.predecessor">
              <th scope="row">苏冰已封存运行<small>{{ model.predecessor.run_id }}</small></th>
              <td>已封存 · 序号 {{ model.predecessor.sequence }}</td>
              <td>{{ formatBeijingInstant(model.predecessor.observed_at) }}</td>
              <td>{{ monitorMoney(model.predecessor.equity) }}<small>起始资金 {{ monitorMoney(model.predecessor.initial_cash) }}</small></td>
              <td>{{ monitorMoney(model.predecessor.net) }}<small>封存段净损益</small></td>
              <td>—</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="activity" aria-labelledby="activity-heading">
        <header>
          <h2 id="activity-heading">持仓与待处理</h2>
        </header>
        <p class="source-notes">苏冰 · {{ subingCurrent ? '模型账户已读回' : '当前持仓与待处理动作待核验' }}</p>
        <p class="source-notes"><RouterLink to="/simulations?view=account">查看 SimNow 原生持仓与委托</RouterLink></p>
        <table v-if="rows.length">
          <thead><tr><th scope="col">账户来源</th><th scope="col">物理合约</th><th scope="col">持仓</th><th scope="col">待处理动作</th><th scope="col">更新时间</th><th scope="col">行情</th></tr></thead>
          <tbody>
            <tr v-for="row in rows" :key="`${row.source}:${row.contract}`">
              <td>{{ row.account }}<small v-if="!subingCurrent">最近快照 · 待核验</small></td>
              <th scope="row">{{ row.contract }}</th>
              <td>{{ row.positions.join(' / ') || (subingCurrent ? '空仓' : '—') }}</td>
              <td><div v-for="(action, index) in row.actions" :key="index">{{ action.label }}<small v-if="action.at">{{ formatBeijingInstant(action.at) }}</small></div><span v-if="!row.actions.length">—</span></td>
              <td>{{ formatBeijingInstant(row.updatedAt) }}</td>
              <td><RouterLink :to="activityChartLink(row)" :aria-label="`看图 ${row.contract} ${row.account}`">看图</RouterLink></td>
            </tr>
          </tbody>
        </table>
        <details v-if="subingCurrent && subingAccount.idleRows.length" class="idle-positions">
          <summary>苏冰已核验空仓且无待处理动作（{{ subingAccount.idleRows.length }}）</summary>
          <ul>
            <li v-for="row in subingAccount.idleRows" :key="row.contract">
              <strong>{{ row.contract }}</strong> · {{ formatBeijingInstant(row.updatedAt) }}
              <RouterLink :to="activityChartLink(row)" :aria-label="`看图 ${row.contract} ${row.account}`">看图</RouterLink>
            </li>
          </ul>
        </details>
      </section>
    </main>
  </div>
</template>

<style scoped>
.operations { min-height: 100%; background: var(--gy-bg-app); }
main { max-width: 1600px; margin: auto; padding: 24px 32px; }
h1 { margin: 0 0 16px; font-size: 24px; }
h2 { margin: 0; font-size: 16px; }
.exceptions { margin: 12px 0; }
.exceptions ul { display: grid; grid-template-columns: repeat(auto-fit,minmax(220px,1fr)); gap: 6px; margin: 10px 0 0; list-style: none; }
.exceptions li a { display: flex; align-items: center; gap: 8px; padding: 6px 8px; border-left: 2px solid #b8894f; background: var(--gy-bg-app); }
.exceptions li span { color: var(--gy-status-warning); font-size: 12px; overflow-wrap: anywhere; }
.exceptions li span:last-child { margin-left: auto; }
.accounts, .activity { overflow-x: auto; }
.accounts table { margin-top: 0; }
section { padding: 16px; background: var(--gy-bg-panel); border: 1px solid var(--gy-border); border-radius: var(--gy-radius-md); }
section header { display: flex; justify-content: space-between; align-items: center; }
section p { margin: 8px 0; }
.source-notes, small { color: var(--gy-text-secondary); font-size: 12px; }
.source-filter { display: flex; gap: 6px; }
.source-filter button { padding: 5px 10px; border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-md); background: var(--gy-bg-panel); color: inherit; font: inherit; cursor: pointer; }
.source-filter button[aria-pressed=true] { background: var(--gy-detail-accent-soft); border-color: var(--gy-detail-accent); }
.activity { margin-top: 16px; }
.idle-positions { margin-top: 12px; }
table { width: 100%; border-collapse: collapse; margin-top: 12px; }
th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--gy-border-subtle); }
thead { color: var(--gy-text-secondary); }
small { display: block; }
a { color: var(--gy-link, #2f5fd2); }
</style>
