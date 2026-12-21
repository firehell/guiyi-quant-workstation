<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ForwardProgress } from '@/api/simulationCenter'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { htdyPaperLink } from '@/utils/workstationNavigation'

const props = defineProps<{ progress: ForwardProgress; compact?: boolean }>()
const emit = defineEmits<{ inspect: [day: string] }>()
const milestones = [
  { days: 5, title: '运行覆盖', detail: '核对四品种行情、信号与无信号端点、日结和自动对账。' },
  { days: 20, title: '成交核验', detail: '逐日核对成交时点和价格、手续费、滑点、持仓与收益。' },
  { days: 60, title: '收益与回撤', detail: '对比累计收益、日结和盘中最大回撤，检查中断和执行偏差。' },
  { days: 120, title: '综合评估', detail: '汇总成交样本、风险和持续偏差，交由人工评估。不会自动调整参数或切换账户。' },
]
const next = computed(() => milestones.find(m => m.days > props.progress.days))
const selection = ref<number>()
const active = computed(() => selection.value ?? props.progress.reports.at(-1)?.target ?? 5)
const report = computed(() => props.progress.reports.find(r => r.target === active.value))
const sides = { paper: '模拟', native: '回测' } as const
const products = { oi: '菜籽油', pk: '花生', ur: '尿素', eb: '苯乙烯' }
const risks = { daily: '日结最大回撤', intraday: '盘中最大回撤' } as const
const lists = computed((): Record<string, string[]> => {
  const r = report.value
  return r ? { 待回测: r.missing.filter(day => !r.invalid.includes(day)), 核验失败: r.invalid,
    有差异: r.different, 原因待核实: r.pending, 未计入: r.excluded } : {}
})
const money = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
function cash(v?: string) { return v == null ? '—' : money.format(Number(v)) }
function pct(v?: string | null, delta = false) {
  return v == null ? '证据不足' : Number(v).toFixed(4) + (delta ? ' 个百分点' : '%')
}
</script>

<template>
  <section class="sim-panel stages" aria-label="前向验证">
    <div class="sim-panel-head">
      <h2>前向验证 · {{ progress.days }} 个完整交易日</h2>
      <RouterLink v-if="compact" :to="htdyPaperLink('comparison')">查看阶段分析 ↗</RouterLink>
      <strong v-if="next">距第 {{ next.days }} 天还差 {{ next.days - progress.days }} 天</strong>
      <strong v-else>四个节点已到达 · 持续观察</strong>
    </div>
    <p>已对账 {{ progress.paired }}/{{ progress.days }} 天 · 有差异 {{ progress.different }} 天 · 待补 {{ progress.days - progress.paired }} 天 · 另有 {{ progress.excluded }} 天日结未计入</p>
    <div class="steps">
      <button v-for="m in milestones" :key="m.days" type="button" :disabled="compact"
        :aria-pressed="compact ? undefined : active === m.days" @click="selection = m.days">
        <strong>{{ m.days }} 天 · {{ m.title }}</strong>
        <progress :value="Math.min(progress.days, m.days)" :max="m.days" :aria-label="m.title" />
        <span>{{ Math.min(progress.days, m.days) }}/{{ m.days }} 天 · {{ progress.days >= m.days ? '已有报告' : next === m ? '进行中' : '待到达' }}</span>
      </button>
    </div>
    <small>只累计四品种完整覆盖且合格的日结。启动日部分覆盖，单独列示。未对账和有差异的完整日照常计数。</small>
    <template v-if="!compact">
      <h3>第 {{ active }} 天 · {{ milestones.find(m => m.days === active)?.title }}{{ report ? ' · 截至 ' + report.through : ' · 待到达' }}</h3>
      <p>{{ milestones.find(m => m.days === active)?.detail }}</p>
      <template v-if="report">
        <p>已对账 {{ report.paired }}/{{ active }} 天 · 缺证 {{ report.missing.length }} 天 · 差异 {{ report.different.length }} 天，其中 {{ report.different.length - report.pending.length }} 天已解释、{{ report.pending.length }} 天待核实。完整日共记录 {{ report.actual_endpoints }} 个模拟端点、{{ report.actual_fills }} 笔模拟成交。</p>
        <div v-if="report.endpoints_by_product" class="sim-line">
          <strong>完整日 60 分钟端点</strong>
          <span v-for="(name, symbol) in products" :key="symbol">{{ name }} {{ report.endpoints_by_product[symbol] }}</span>
        </div>
        <div v-if="active === 120" class="sim-line dates">
          <strong>各阶段累计差异</strong>
          <span v-for="r in progress.reports" :key="r.target">第 {{ r.target }} 天 {{ r.different.length }}/{{ r.paired }} 个已对账日</span>
        </div>
        <p v-if="!report.paired">尚无可对照的回测结果。</p>
        <p v-else-if="!report.paper.paired?.fills || !report.native.paired?.fills" class="sim-warning">成交样本不足，暂不能判断执行一致性。</p>
        <p v-else-if="report.different.length">差异按交易日统计，可选择下方日期核对成交明细与归因。</p>
        <p v-else>已对账范围内未发现差异。未对账日期不参与判断。</p>
        <div class="sim-table" role="region" aria-label="已对账日统计" tabindex="0">
          <table><thead><tr><th>已对账日</th><th>端点</th><th>信号</th><th>无信号</th><th>受阻</th><th>成交</th><th>手续费（元）</th><th>滑点（元）</th></tr></thead>
            <tbody><tr v-for="(title, key) in sides" :key="key">
              <th>{{ title }}</th>
              <template v-if="report[key].paired">
                <td>{{ report[key].paired.endpoints }}</td><td>{{ report[key].paired.signals }}</td>
                <td>{{ report[key].paired.endpoints - report[key].paired.signals - report[key].paired.blocked }}</td>
                <td>{{ report[key].paired.blocked }}</td><td>{{ report[key].paired.fills }}</td>
                <td>{{ cash(report[key].paired.commission) }}</td><td>{{ cash(report[key].paired.slippage) }}</td>
              </template><td v-else colspan="7">证据不足</td>
            </tr></tbody>
          </table>
        </div>
        <p v-if="report.paired">信号差异 {{ report.mismatches.signals }} 天 · 成交差异 {{ report.mismatches.fills }} 天 · 持仓差异 {{ report.mismatches.positions }} 天 · 当日损益差异 {{ report.pnl_days }} 天</p>
        <div v-if="active >= 20" class="sim-table" role="region" aria-label="阶段收益与风险" tabindex="0">
          <table><thead><tr><th>截止日指标</th><th>模拟</th><th>回测</th><th>模拟减回测</th></tr></thead>
            <tbody>
              <tr><th>累计净收益（元）</th><td v-for="(_, key) in sides" :key="key">{{ cash(report[key].cutoff?.net) }}</td><td>{{ cash(report.delta?.net) }}</td></tr>
              <tr><th>累计收益率</th><td v-for="(_, key) in sides" :key="key">{{ pct(report[key].cutoff?.return_pct) }}</td><td>{{ pct(report.delta?.return_pct, true) }}</td></tr>
              <template v-if="report.risk_delta"><tr v-for="(label, field) in risks" :key="field"><th>{{ label }}</th>
                <td v-for="(_, key) in sides" :key="key">{{ pct(report[key].risk?.[field]) }}</td>
                <td>{{ pct(report.risk_delta[field], true) }}</td></tr></template>
            </tbody>
          </table>
          <small>从初始 20 万元连续计算，保留启动日等未计入天数的实际损益。<template v-if="active >= 60">盘中按每分钟收盘及日结估值，不含分钟内极值。</template></small>
        </div>
        <template v-for="(title, key) in sides" :key="key">
          <details v-if="report[key].risk?.gaps.length"><summary>{{ title }}回撤证据不足 · {{ report[key].risk?.gaps.length }} 天</summary>
            <p v-for="g in report[key].risk?.gaps" :key="g.day">{{ g.day }} · {{ g.contract }} {{ g.at ? formatBeijingInstant(g.at, true) : '' }} {{ g.reason }}</p>
          </details>
        </template>
        <template v-for="(dates, label) in lists" :key="label">
          <div v-if="dates.length" class="sim-line dates"><strong>{{ label }} {{ dates.length }} 天</strong>
            <a v-for="day in dates" :key="day" href="#four-day" @click="emit('inspect', day)">{{ day }}</a>
          </div>
        </template>
      </template>
      <small v-else>到达节点后自动汇总，缺少的对账记录补齐后同步更新。</small>
    </template>
  </section>
</template>

<style scoped>
.stages { font-variant-numeric: tabular-nums }
.stages h3 { margin: 16px 0 0; padding-top: 14px; border-top: 1px solid var(--gy-border) }
.steps { display: grid; grid-template-columns: repeat(4, minmax(0,1fr)); gap: 10px; margin: 12px 0 }
.steps button { display: grid; gap: 8px; height: auto; white-space: normal; text-align: left; padding: 12px; background: var(--gy-bg-canvas); color: inherit; border: 1px solid var(--gy-border); border-radius: var(--gy-radius-md) }
.steps button[aria-pressed="true"] { border-color: var(--gy-link); background: var(--gy-bg-selected) }
.steps button:disabled { opacity: 1; cursor: default }
.steps span, small { font-size: 12px; color: var(--gy-text-secondary) }
progress { accent-color: var(--gy-link); width: 100%; height: 6px }
details, .dates, .sim-table { margin: 12px 0 0 }
summary { cursor: pointer }
.stages a { color: var(--gy-link) }
@media(max-width:780px) { .steps { grid-template-columns: repeat(2, minmax(0,1fr)) } }
</style>
