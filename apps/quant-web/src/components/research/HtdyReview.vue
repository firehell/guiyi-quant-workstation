<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { products, directions, type PortfolioReport } from '@/api/htdyPortfolios'
import { conditions, describe, localTime, money, pct, title } from './portfolioDisplay'

const props = defineProps<{ reports: PortfolioReport[] }>()
const main = computed(() => props.reports[0]!)
const aligned = computed(() => props.reports.every(r => r.days.length === main.value.days.length &&
  main.value.days.every((d, i) => d.day === r.days[i]?.day)))
const fields = { equity: '日结权益', drawdown: '日结回撤', margin: '日结保证金', peak_usage: '当日最高占用率' }
const metric = ref<keyof typeof fields>('equity')
const percent = computed(() => metric.value === 'drawdown' || metric.value === 'peak_usage')
const cursor = ref(main.value.days.length - 1)
const selected = computed(() => main.value.days[cursor.value]!)
const maxLossIndex = computed(() => main.value.days.reduce((worst, day, i, rows) =>
  Number(day.drawdown) > Number(rows[worst]!.drawdown) ? i : worst, 0))
const charts = computed(() => {
  // Floats only locate plotted points. The account API owns every financial metric.
  const rows = props.reports.map(report => report.days.map(d => Number(d[metric.value])))
  const values = rows.flat()
  const min = metric.value === 'equity' ? Math.min(...values) : 0
  const max = Math.max(...values)
  const scale = max - min
  const axis = Array.from({ length: 5 }, (_, j) => {
    const value = max - j * scale / 4
    return { y: 20 + j * 50, text: percent.value ? pct(String(value)) : money(value) }
  })
  const lines = rows.map(row => row.map((v, i) =>
    x(i).toFixed(1) + ',' + (scale === 0 ? 120 : 20 + 200 * (max - v) / scale).toFixed(2)).join(' '))
  return { lines, axis: scale ? axis : [axis[2]!] }
})
function x(i: number) { return 100 + i * 875 / Math.max(main.value.days.length - 1, 1) }
function move(e: PointerEvent) {
  const rect = (e.currentTarget as SVGElement).getBoundingClientRect()
  const fraction = ((e.clientX - rect.left) * 1000 / rect.width - 100) / 875
  cursor.value = Math.round(Math.max(0, Math.min(1, fraction)) * (main.value.days.length - 1))
}

const intervals = { years: '年报', months: '月报', weeks: '周报' }
const interval = ref<keyof typeof intervals>('years')
const periods = computed(() => props.reports.flatMap((r, i) =>
  (r[interval.value] ?? []).map(row => ({ ...row, group: i })),
).sort((a, b) => b.end.localeCompare(a.end) || a.group - b.group))

const flagLabels: Record<string, string> = {
  NEGATIVE_60D: '近 60 日净亏损',
  LOWER_60D_NET: '净损益低于前 60 日',
  UNRECOVERED_AT_END: '期末未回到前高',
}
const diagnostics = computed(() => props.reports.map(r => ({
  id: r.run_id, name: title(r), window: r.diagnostics,
  paper: r.diagnostics?.paper?.mode === 'HISTORICAL_LEDGER_REPLAY' ? r.diagnostics.paper : null,
})))

const product = ref('')
const direction = ref('')
const status = ref('')
const page = ref(0)
const pageSize = 20
watch([product, direction, status], () => { page.value = 0 })
const trades = computed(() => main.value.trades.filter(t =>
  (!product.value || product.value === t.product) &&
  (!direction.value || direction.value === t.direction) &&
  (!status.value || (status.value === 'closed') === !!t.exit_at)))
const visible = computed(() => trades.value.slice(page.value * pageSize, (page.value + 1) * pageSize))
const roleLabels: Record<string, string> = { REVERSE_CLOSE: '反向平仓', ROLL_CLOSE_OLD: '换月平仓' }
function chartLink(trade: PortfolioReport['trades'][number], time: string) {
  return { name: 'market-chart', query: { symbol: trade.product.toLowerCase(), contract: trade.contract, view: 'free',
    series_kind: 'contract', frequency: '1m', focus_bar_end: time } }
}
</script>

<template>
  <div class="hp-card">
    <div class="hp-bar">
      <h3>资金与风险</h3>
      <button v-for="(name, key) in fields" :key="key" :aria-pressed="metric === key" @click="metric = key">{{ name }}</button>
    </div>
    <div v-for="(r,i) in reports" :key="r.run_id" class="hp-series" :class="{ 'hp-contrast': i }">
      <strong>{{ i ? '对照' : '主组' }} · {{ r.label }} · {{ r.config.slip }} 跳 · {{ r.execution_policy === 'htdy_independent_cost_v2' ? '滑点独立扣费' : '滑点计入成交价' }}</strong>
      <span>{{ describe(r.config) }}</span><span v-if="conditions(r.config)">{{ conditions(r.config) }}</span>
      <code>{{ r.run_id }}</code>
    </div>
    <p v-if="!aligned" role="alert">日结日期不一致，无法叠加曲线。</p>
    <template v-else>
      <svg viewBox="0 0 1000 256" class="hp-chart" role="img" :aria-label="fields[metric] + '曲线'" @pointermove="move">
        <g v-for="tick in charts.axis" :key="tick.y">
          <line x1="100" x2="975" :y1="tick.y" :y2="tick.y" stroke="var(--gy-border)" />
          <text x="92" :y="tick.y + 4" text-anchor="end">{{ tick.text }}</text>
        </g>
        <polyline v-for="(points,i) in charts.lines" :key="i" :points="points" stroke-width="1.6" fill="none"
          :stroke="i ? 'var(--hp-contrast)' : 'var(--gy-accent)'" :stroke-dasharray="i ? '5 2' : undefined" />
        <line :x1="x(cursor)" :x2="x(cursor)" y1="16" y2="226" stroke="var(--gy-text-secondary)" stroke-dasharray="3 3" />
        <text x="100" y="245">{{ main.days[0]!.day }}</text>
        <text x="975" y="245" text-anchor="end">{{ main.days[main.days.length - 1]!.day }}</text>
      </svg>
      <div class="hp-controls">
        <label>交易日<select v-model.number="cursor"><option v-for="(row,i) in main.days" :key="row.day" :value="i">{{ row.day }}</option></select></label>
        <button @click="cursor = maxLossIndex">主组最大日结回撤日</button>
        <span>{{ main.days.length }} 个交易日 · 金额单位为元</span>
      </div>
      <div class="hp-scroll">
        <table aria-label="当日结算">
          <thead><tr><th>组合</th><th>权益</th><th>日损益</th><th>回撤</th><th>保证金</th><th>最高占用率</th><th>持仓品种</th></tr></thead>
          <tbody><tr v-for="r in reports" :key="r.run_id">
            <th>{{ title(r) }}</th><td>{{ money(r.days[cursor]!.equity) }}</td><td>{{ money(r.days[cursor]!.pnl) }}</td>
            <td>{{ pct(r.days[cursor]!.drawdown) }}</td><td>{{ money(r.days[cursor]!.margin) }}</td>
            <td>{{ pct(r.days[cursor]!.peak_usage) }}</td><td>{{ r.days[cursor]!.held }}</td>
          </tr></tbody>
        </table>
      </div>
    </template>
    <div class="hp-scroll">
      <table aria-label="全期资金与交易">
        <thead><tr><th>全期</th><th>平均保证金</th><th>最高保证金</th><th>最低可用现金</th><th>最多持仓品种</th><th>手续费</th><th>滑点</th><th>已平笔数</th><th>已平胜率</th></tr></thead>
        <tbody><tr v-for="r in reports" :key="r.run_id">
          <th>{{ title(r) }}</th><td>{{ money(r.avg_margin) }}</td><td>{{ money(r.peak_margin) }}</td>
          <td>{{ money(r.min_cash) }}</td><td>{{ r.max_held }}</td><td>{{ money(r.commission ?? r.fees) }}</td>
          <td>{{ r.execution_policy === 'htdy_independent_cost_v2' ? money(r.execution_cost ?? null) : '已计入成交价' }}</td>
          <td>{{ r.closed }}</td><td>{{ pct(r.win_rate) }}</td>
        </tr></tbody>
      </table>
    </div>
  </div>
  <div class="hp-card">
    <h3>最近 60 个交易日</h3>
    <p>截至 {{ main.days[main.days.length - 1]!.day }}，对比前 60 个交易日。期末未恢复天数按全期统计，指日结权益连续低于前高的交易日数。变化仅供复盘，不自动判定策略失效。</p>
    <div class="hp-scroll">
      <table aria-label="近期表现">
        <thead><tr><th>组合</th><th>近 60 日净损益（元）</th><th>前 60 日净损益（元）</th><th>最大回撤</th>
          <th>亏损天数</th><th>期末未恢复天数</th><th>最差单日（元）</th><th>变化</th></tr></thead>
        <tbody><tr v-for="row in diagnostics" :key="row.id">
          <th>{{ row.name }}</th>
          <template v-if="row.window?.rolling_days === 60">
            <td>{{ money(row.window.net) }}</td><td>{{ money(row.window.previous_net) }}</td>
            <td>{{ pct(row.window.drawdown) }}</td><td>{{ row.window.loss_days }}</td><td>{{ row.window.underwater_days }}</td>
            <td>{{ money(row.window.worst_pnl) }}<small>{{ row.window.worst_day }}</small></td>
            <td class="hp-wrap">{{ row.window.flags.map(flag => flagLabels[flag] ?? flag).join(' · ') || '无标记' }}</td>
          </template>
          <td v-else colspan="7">暂无 60 日统计</td>
        </tr></tbody>
      </table>
    </div>
    <div class="hp-bar hp-ledger">
      <h3>历史模拟账本核验</h3>
      <strong>持续模拟未启用</strong>
    </div>
    <p>仅展示已与回测逐日核平的账本。历史重放不计入自然运行天数。</p>
    <div class="hp-scroll">
      <table aria-label="历史模拟账本">
        <thead><tr><th>组合</th><th>重放交易日</th><th>成交笔数</th><th>期末权益（元）</th><th>重启核验</th><th>自然有效天数</th></tr></thead>
        <tbody><tr v-for="row in diagnostics" :key="row.id">
          <th>{{ row.name }}</th>
          <template v-if="row.paper">
            <td>{{ row.paper.days }}</td><td>{{ row.paper.fills }}</td><td>{{ money(row.paper.equity) }}</td>
            <td>{{ row.paper.restart_verified ? '通过' : '未核验' }}</td><td><strong>{{ row.paper.natural_days }} 天</strong></td>
          </template>
          <td v-else colspan="5">暂无核平记录</td>
        </tr></tbody>
      </table>
    </div>
  </div>
  <div class="hp-columns">
    <div class="hp-card">
      <h3>品种净贡献（元）</h3>
      <div class="hp-scroll">
        <table><thead><tr><th>品种</th><th>主组配置</th><th>主组全期</th>
          <th v-if="reports[1]">对照全期</th><th>主组 {{ selected.day }}</th></tr></thead>
          <tbody><tr v-for="(name,key) in products" :key="key">
            <th>{{ name }}</th><td>{{ main.config.frequencies[key] }} · {{ directions[main.config.modes[key]] }}</td>
            <td>{{ money(main.contribution[key]) }}</td><td v-if="reports[1]">{{ money(reports[1].contribution[key]) }}</td>
            <td>{{ money(selected.changes[key]) }}</td>
          </tr></tbody>
        </table>
      </div>
      <details>
        <summary>主组品种间亏损重叠</summary>
        <p>按日结净损益统计两个品种在同一交易日均亏损的天数。</p>
        <div class="hp-overlap">
          <div v-for="pair in main.overlap" :key="pair.a + pair.b">
            {{ products[pair.a] }} / {{ products[pair.b] }} · {{ pair.days }} 天
          </div>
        </div>
      </details>
    </div>
    <div class="hp-card">
      <div class="hp-bar">
        <h3>分期收益与回撤</h3>
        <button v-for="(name, key) in intervals" :key="key" :aria-pressed="interval === key" @click="interval = key">{{ name }}</button>
      </div>
      <p>按交易日结算，每段独立计算回撤，起止日为该段实际覆盖日期。</p>
      <p v-if="reports.some(r => !r[interval]?.length)" role="alert">部分原件暂无对应区间的统计。</p>
      <div v-if="periods.length" class="hp-scroll" :key="interval">
        <table :aria-label="intervals[interval]"><thead><tr><th>组合</th><th>区间</th><th>净损益（元）</th><th>回撤</th></tr></thead>
          <tbody>
            <tr v-for="row in periods" :key="row.group + row.start">
              <th>{{ row.group ? '对照' : '主组' }}</th><td>{{ row.start }} 至 {{ row.end }}</td>
              <td>{{ money(row.net) }}</td><td>{{ pct(row.drawdown) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
  <div class="hp-card">
    <div class="hp-bar">
      <h3>逐笔复盘 · {{ title(main) }}</h3>
      <label>品种<select v-model="product"><option value="">全部</option>
        <option v-for="(name,key) in products" :key="key" :value="key">{{ name }}</option></select></label>
      <label>方向<select v-model="direction"><option value="">全部</option><option value="LONG">多</option><option value="SHORT">空</option></select></label>
      <label>持仓状态<select v-model="status"><option value="">全部</option><option value="closed">已平仓</option><option value="open">期末持仓</option></select></label>
    </div>
    <p>点击成交确认时间，按北京时间定位到实月合约的 1 分钟行情。行情展示使用现有数据，成交和期末盯市以本次回测记录为准。</p>
    <div v-if="visible.length" class="hp-scroll">
      <table aria-label="主组交易记录">
        <thead><tr><th>合约</th><th>方向</th><th>手数</th><th>开仓确认</th><th>开仓价</th>
          <th>平仓确认</th><th>平仓 / 盯市价</th><th>退出方式</th><th>手续费</th><th>滑点</th><th>净损益（元）</th><th>成交凭证</th></tr></thead>
        <tbody><tr v-for="row in visible" :key="row.entry_id">
          <th>{{ row.contract }}</th><td>{{ row.direction === 'LONG' ? '多' : '空' }}</td><td>{{ row.quantity }}</td>
          <td><RouterLink target="_blank" rel="noopener" :to="chartLink(row, row.entry_at)">{{ localTime(row.entry_at) }}</RouterLink></td>
          <td>{{ row.entry_price }}</td>
          <td><RouterLink v-if="row.exit_at" target="_blank" rel="noopener" :to="chartLink(row, row.exit_at)">{{ localTime(row.exit_at) }}</RouterLink><span v-else>未平</span></td>
          <td>{{ row.exit_price }}</td><td>{{ row.exit_at ? roleLabels[row.role] ?? row.role : '期末盯市' }}</td>
          <td>{{ money(row.commission ?? row.fees) }}</td>
          <td>{{ main.execution_policy === 'htdy_independent_cost_v2' ? money(row.execution_cost ?? null) : '已计入成交价' }}</td><td>{{ money(row.net) }}</td>
          <td><details><summary>原始成交</summary>
            <p>开仓模型时刻 {{ localTime(row.modeled_entry_at) }} · {{ row.entry_id }}</p>
            <p v-if="row.modeled_exit_at && row.exit_id">平仓模型时刻 {{ localTime(row.modeled_exit_at) }} · {{ row.exit_id }}</p>
          </details></td>
        </tr></tbody>
      </table>
    </div>
    <p v-else>当前条件下没有交易。</p>
    <div class="hp-controls">
      <span>共 {{ trades.length }} 笔</span>
      <button :disabled="page === 0" @click="page--">上一页</button>
      <span>{{ trades.length ? page + 1 : 0 }} / {{ Math.ceil(trades.length / pageSize) }}</span>
      <button :disabled="(page + 1) * pageSize >= trades.length" @click="page++">下一页</button>
    </div>
  </div>
</template>
