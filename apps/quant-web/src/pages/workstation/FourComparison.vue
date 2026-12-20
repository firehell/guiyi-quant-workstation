<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { readFourComparison, type ComparisonDay, type HtdyPaperAccount } from '@/api/simulationCenter'
import { returnCurveLayout } from '@/utils/returnCurveLayout'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const props = defineProps<{ account: HtdyPaperAccount }>()
const days = shallowRef<ComparisonDay[]>()
const failed = ref(false)
const abort = new AbortController()
onScopeDispose(() => abort.abort())
readFourComparison(abort.signal).then(result => {
  if (result.account !== 'FOUR644' || result.run_id !== props.account.run_id || result.capital !== props.account.capital
    || !Array.isArray(result.days) || result.days.some((r, i, a) => i > 0 && a[i-1]!.day >= r.day)) throw Error()
  days.value = result.days
}).catch(() => { if (!abort.signal.aborted) failed.value = true })

const status = { UNSETTLED: '待日结', PENDING: '待回测', INVALID: '结果核验失败', INCOMPLETE: '样本不足', DIFFERENCE: '有差异', MATCH: '一致' }
const fields = { signals: '信号', fills: '成交', positions: '持仓' }
const sides = { paper: '模拟', native: '回测' }
const selected = ref('')
const different = ref(false)
const rows = computed(() => (days.value ?? []).filter(r => !different.value || r.status === 'DIFFERENCE').reverse())
const current = computed(() => rows.value.find(r => r.day === selected.value) ?? rows.value.find(r => r.native) ?? rows.value[0])
const paired = computed(() => days.value?.filter(r => r.native) ?? [])
const latest = computed(() => paired.value.at(-1))
const percent = ref(true)
const metric = computed(() => percent.value ? 'return_pct' : 'net')
const money = new Intl.NumberFormat('zh-CN', {minimumFractionDigits: 2, maximumFractionDigits: 2})
function cash(value?: string) { return value == null ? '—' : '¥ ' + money.format(Number(value)) }
function rate(value?: string, diff = false) {
  return value == null ? '—' : Number(value).toFixed(4) + (diff ? ' 个百分点' : '%')
}
const plot = computed(() => {
  const series = days.value ?? []
  return returnCurveLayout(series.flatMap((r, i) => (['paper','native'] as const).map(key => ({
    date: r.day, position: i, segment: key, value: r[key] ? Number(r[key][metric.value]) : null,
  }))), { start: 0, end: Math.max(1, series.length - 1), valueUnit: percent.value ? 'percent' : 'currency',
    areaBaseline: 'zero', headroom: 1.12 })
})
function line(side: string) {
  let last = -2
  return plot.value.points.filter(p => p.segment === side).map(p => {
    const op = last + 1 === p.position ? 'L' : 'M'
    last = p.position
    return op + p.x + ',' + p.y
  }).join(' ')
}
function inspect(e: PointerEvent) {
  const rect = (e.currentTarget as SVGElement).getBoundingClientRect()
  const i = Math.round((e.clientX - rect.left) / rect.width * ((days.value?.length ?? 1) - 1))
  const day = days.value?.[i]
  if (day) { different.value = false; selected.value = day.day }
}
const terms: Record<string,string> = { none: '无信号', blocked: '受阻', buy: '买', sell: '卖', open: '开仓', close: '平昨', close_today: '平今' }
function describe(values: (string | number)[]) {
  return values.map(v => typeof v === 'string' && v.includes('T') && v.includes(':')
    ? formatBeijingInstant(v, true) : terms[v] ?? v).join(' · ')
}
</script>

<template>
  <p v-if="failed" role="alert" class="sim-warning">同期结果无法核验，请刷新重试。模拟账户不受影响。</p>
  <p v-else-if="!days" role="status">正在核对日结账本…</p>
  <template v-else>
    <section class="sim-panel comparison">
      <div class="sim-panel-head">
        <h2>累计收益对比</h2>
        <div class="sim-line"><span class="paper">━ 模拟</span><span class="native">┅ 回测</span>
          <select v-model="percent" aria-label="累计收益口径"><option :value="true">收益率</option><option :value="false">净收益（元）</option></select>
        </div>
      </div>
      <p>初始资金 {{ cash(account.capital) }} · 按日结计算，差额为模拟减回测。已对比 {{ paired.length }} 天，其中 {{ paired.filter(r => r.status === 'DIFFERENCE').length }} 天有差异。</p>
      <div v-if="latest" class="sim-line">
        <strong>最近对比 {{ latest.day }}</strong>
        <span>模拟 {{ rate(latest.paper?.return_pct) }}</span><span>回测 {{ rate(latest.native?.return_pct) }}</span>
        <strong>累计差额 {{ cash(latest.delta?.net) }} · {{ rate(latest.delta?.return_pct, true) }}</strong>
      </div>
      <p v-else role="status">暂无同期回测结果。每天 20:00 核对，当日结算和回测完成后可刷新查看。</p>
      <p v-if="plot.message" role="alert">{{ plot.message }}</p>
      <div v-else-if="plot.points.length" class="curve">
        <span v-for="level in plot.levels" :key="level.y" :style="{ top: level.y / 1.4 + '%' }">{{ level.label }}</span>
        <svg viewBox="0 0 712 140" preserveAspectRatio="none" role="img" aria-label="模拟与同期回测累计收益曲线" @pointerdown="inspect">
          <line v-for="l in plot.levels" :key="l.y" x1="0" x2="712" :y1="l.y" :y2="l.y" stroke="var(--gy-border)" />
          <line x1="0" x2="712" :y1="plot.zero" :y2="plot.zero" stroke="var(--gy-text-muted)" />
          <path v-for="(_, k) in sides" :key="k" :class="k" :d="line(k)" fill="none" stroke="currentColor" stroke-width="2.3"
            vector-effect="non-scaling-stroke" :stroke-dasharray="k === 'native' ? '6 4' : undefined" />
          <circle v-for="p in plot.points" :key="p.date+p.segment" :class="p.segment" :cx="p.x" :cy="p.y"
            :r="p.date === current?.day ? 4 : 2" fill="currentColor"><title>{{ p.date }} · {{ p.segment === 'paper' ? '模拟' : '回测' }} {{ p.value }}</title></circle>
        </svg>
        <small v-for="t in plot.ticks" :key="t.day" :style="{ left: t.x / 7.12 + '%' }">{{ t.label }}</small>
      </div>
      <small>缺少结果的日期不补零。启动日、未合格日保留账面收益，未成交不判定全面一致。</small>
    </section>
    <section class="sim-panel">
      <div class="sim-panel-head"><h2>每日差异</h2><label><input v-model="different" type="checkbox"> 只看有差异</label></div>
      <p v-if="!rows.length">{{ different ? '暂无已确认的差异。' : '暂无交易日。' }}</p>
      <div v-else class="sim-table daily" tabindex="0" role="region" aria-label="每日差异">
        <table><thead><tr><th>交易日</th><th>核对结果</th><th v-for="v in fields" :key="v">{{ v }}（模 / 回）</th>
          <th>模拟当日</th><th>回测当日</th><th>当日差额</th><th>累计差额</th></tr></thead>
          <tbody><tr v-for="r in rows" :key="r.day" :class="{ chosen: current === r }">
            <td><button :aria-pressed="current === r" @click="selected = r.day">{{ r.day }}</button></td>
            <td><strong :class="{ 'sim-loss': r.status === 'DIFFERENCE' || r.status === 'INVALID' }">{{ status[r.status] }}</strong>
              <small v-if="r.issues.includes('PARTIAL_ACTIVATION_DAY')"> · 启动日</small><small v-else-if="r.paper && !r.qualified"> · 未合格</small></td>
            <td v-for="(_, k) in fields" :key="k"><template v-if="r[k]">{{ r[k].paper }} / {{ r[k].native }}
              <strong v-if="r[k].paper_only.length || r[k].native_only.length"> 有差异</strong></template><template v-else>—</template></td>
            <td>{{ cash(r.paper?.pnl) }}</td><td>{{ cash(r.native?.pnl) }}</td><td>{{ cash(r.delta?.pnl) }}</td><td>{{ cash(r.delta?.net) }}</td>
          </tr></tbody>
        </table>
      </div>
    </section>
    <section v-if="current" class="sim-panel">
      <div class="sim-panel-head"><h2>{{ current.day }} 核对明细</h2><strong>{{ status[current.status] }}</strong></div>
      <p v-if="current.issues.length">样本说明 · {{ current.issues.map(i => i === 'PARTIAL_ACTIVATION_DAY' ? '启动日未覆盖全天' : i).join('、') }}</p>
      <template v-if="current.native">
        <p v-for="(name, key) in sides" :key="key">{{ name }} · 结算权益 {{ cash(current[key]?.equity) }} · 累计净收益 {{ cash(current[key]?.net) }} · 收益率 {{ rate(current[key]?.return_pct) }} · 保证金 {{ cash(current[key]?.margin) }}</p>
        <template v-for="(name, k) in fields" :key="k">
          <div v-if="current[k] && (current[k].paper_only.length || current[k].native_only.length)">
            <h3>{{ name }}差异</h3>
            <small>{{ k === 'signals' ? '北京时间 · 合约 · 方向' : k === 'fills' ? '北京时间 · 合约 · 开平 · 有符号手数 · 价格 · 手续费 · 滑点' : '合约 · 有符号手数 · 结算成本' }}</small>
            <p v-for="(item, i) in current[k].paper_only" :key="'p'+i">仅模拟 · {{ describe(item) }}</p>
            <p v-for="(item, i) in current[k].native_only" :key="'b'+i">仅回测 · {{ describe(item) }}</p>
          </div>
        </template>
        <small class="run">回测 Run · {{ current.run_id }}</small>
      </template>
    </section>
  </template>
</template>

<style scoped>
.paper { color: var(--gy-link) }
.native { color: #c77b18 }
.curve { height: 192px; position: relative; margin: 22px 22px 36px 90px; font-size: 11px; font-variant-numeric: tabular-nums }
.curve svg { width: 100%; height: 100%; overflow: visible; cursor: crosshair }
.curve span { position: absolute; right: calc(100% + 9px); transform: translateY(-50%); white-space: nowrap }
.curve small { position: absolute; top: 104%; transform: translateX(-50%) }
.daily { max-height: 370px }
.daily th { position: sticky; top: 0; z-index: 1; background: var(--gy-bg-canvas) }
.chosen { background: var(--gy-bg-selected) }
.run { overflow-wrap: anywhere }
@media (max-width: 680px) { .curve small:nth-of-type(even) { display: none } }
</style>
