<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { readSubingPortfolioStatus, type SubingPortfolioStatus } from '@/api/subingPortfolio'
import SubingAccountRecords from './SubingAccountRecords.vue'
import SubingTradeComparison from './SubingTradeComparison.vue'
import SubingReplayChart from './SubingReplayChart.vue'
import { label, portfolioStates as states } from './labels'
import { isRetiredProduct } from '@/utils/retiredProducts'
import { isJournalDay } from '@/utils/journalRoutes'
import { formatBeijingInstant, formatMarketPercent } from '@/utils/marketDisplay'
import { color, money, subingCurrent, subingReview, type AccountView } from '@/pages/workstation/paperSnapshot'

const props = defineProps<{ mode: 'status' | 'history'; view?: AccountView }>()
defineEmits<{ mode: [next: 'status' | 'history'] }>()
const names: Record<string, string> = {
  jm: '焦煤', lc: '碳酸锂', rb: '螺纹钢', sa: '纯碱', fg: '玻璃', ma: '甲醇',
  ec: '集运欧线', v: 'PVC', pr: '瓶片', ta: 'PTA', ur: '尿素', sh: '烧碱',
  sc: '原油', cj: '红枣', oi: '菜油', i: '铁矿石',
}
type Row = Record<string, any>
type ProductRow = Row & { code: string; name: string; accounts?: Row[] }
const snapshot = shallowRef<Row | null>(null)
const status = computed(() => props.mode === 'status' ? snapshot.value as SubingPortfolioStatus | null : null)
const projection = computed(() => props.mode === 'status' && (props.view === 'positions' || props.view === 'fills'))
const selected = ref('jm')
const loading = ref(false)
const error = ref(false)
const tab = ref('decisions')
const activeProducts = Object.keys(names).filter(code => !isRetiredProduct(code))
const historical = computed(() => props.mode === 'history' && snapshot.value?.status === 'HISTORICAL_RESULT')
const handoffPending = computed(() => props.mode === 'status' && snapshot.value?.status === 'SCOPE_HANDOFF_PENDING')
const rows = computed<ProductRow[]>(() => {
  const projected = (snapshot.value?.products ?? []) as Row[]
  const products = historical.value ? projected.map(row => String(row.product)) : activeProducts
  return products.map(code => ({
    code, name: names[code] ?? code.toUpperCase(), ...projected.find(row => row.product === code),
  }))
})
watch(rows, list => {
  if (!list.some(row => row.code === selected.value)) selected.value = list[0]?.code ?? ''
})
const current = computed(() => rows.value.find(row => row.code === selected.value))
const accounts = computed<Row[]>(() => current.value?.accounts ?? [])
const account = computed(() => accounts.value[0])
const combined = computed(() => snapshot.value?.account)
const valued = computed(() => !!snapshot.value?.run_id && !combined.value?.valuation_unproven?.length
  && money(combined.value?.equity) !== '—')
const dayNet = computed(() => valued.value && isJournalDay(snapshot.value?.trading_day) ? snapshot.value?.day_net : null)
const contracts = computed<Row[]>(() => snapshot.value?.products?.flatMap((row: Row) => row.accounts) ?? [])
const pending = computed(() => projection.value ? status.value?.simulation?.intents.length
  : contracts.value.filter(row => row.pending).length)
const holds = computed(() => projection.value ? status.value?.simulation?.positions.length
  : contracts.value.filter(row => row.summary?.open_quantity > 0).length)
const active = computed(() => contracts.value.filter(row => row.pending || row.summary?.open_quantity > 0
  || combined.value?.pending_exit_contracts?.includes(row.contract)))
const decision = computed(() => account.value?.latest_decision ?? account.value?.decisions_with_actions?.at(-1))
function fillReview(fill: Row, contract: string) {
  if (status.value && !error.value) return subingReview(status.value, fill, contract)
}
const recent = computed(() => contracts.value.flatMap(row => (row.fills ?? []).map((fill: Row) => ({
  fill, review: fillReview(fill, row.contract),
}))).sort((a, b) => Date.parse(b.fill.fill_at) - Date.parse(a.fill.fill_at)).slice(0, 5))
type PortfolioRecord = { at: string; action: string; detail: string; review?: ReturnType<typeof fillReview> }
const records = computed<PortfolioRecord[]>(() => {
  if (tab.value === 'ledger') {
    return Object.entries(combined.value?.daily ?? {}).reverse()
      .map(([day, row]) => ({ at: day, action: '组合账目', detail: day === snapshot.value?.trading_day && !valued.value
        ? '估值待核验' : `权益 ${money((row as Row).equity)}` }))
  }
  return accounts.value.flatMap(row => {
    if (tab.value === 'fills') return (row.fills ?? []).map((f: Row) => ({
      at: f.fill_at, action: label(f.action), detail: `${row.contract} · ${money(f.price)} · 费用 ${money(f.fee)}`,
      review: fillReview(f, row.contract),
    }))
    if (tab.value === 'positions') return [
      ...(row.open_layers ?? []).map((l: Row) => ({
        at: l.at, action: label(l.side), detail: `${row.contract} · 1手 · 成本 ${money(l.price)}`,
      })),
      ...(row.pending ? [{ at: row.pending.at, action: label(row.pending.kind), detail: row.contract }] : []),
      ...(combined.value?.pending_exit_contracts?.includes(row.contract)
        ? [{ at: row.valuation_at, action: '待退出', detail: row.contract }] : []),
    ]
    return (row.decisions_with_actions ?? []).map((d: Row) => ({
      at: d.at, action: label(d.demand), detail: `${row.contract} · ${label(d.reason)}`,
    }))
  }).sort((a, b) => String(b.at).localeCompare(String(a.at)))
})
const stamp = (value?: string | null) => isJournalDay(value) ? value : formatBeijingInstant(value, true)
const chart = computed(() => snapshot.value?.charts?.[selected.value] ?? [])
function rowStatus(row: Row) {
  const position = row.accounts?.find((entry: Row) => entry.summary?.open_quantity > 0)
  if (position) {
    const side = position.open_layers?.[0]?.side
    return side === 'LONG' ? '多头持仓' : side === 'SHORT' ? '空头持仓' : '持仓'
  }
  return states[row.accounts?.[0]?.status] ?? states[snapshot.value?.status] ?? (row.enabled ? '待观察' : '待登记')
}
const tabs = [['decisions', '决策历史'], ['fills', '模型成交'], ['positions', '持仓与义务'], ['ledger', '组合账目']]

let refresh: (index?: number) => void
const playing = ref(false)
watch([() => props.mode, projection], ([mode, projected], _, onCleanup) => {
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  snapshot.value = null
  async function load(index?: number) {
    if (loading.value || controller.signal.aborted) return
    clearTimeout(timer)
    loading.value = true
    try {
      let result: Row
      if (mode === 'status') {
        result = await readSubingPortfolioStatus(AbortSignal.any([controller.signal, AbortSignal.timeout(20_000)]), projected ? 20 : undefined)
      } else {
        const response = await fetch(`/api/v1/subing-portfolio/history${index == null ? '' : `?index=${index}`}`, { signal: controller.signal })
        if (!response.ok) throw Error()
        result = await response.json()
      }
      if (!controller.signal.aborted) {
        snapshot.value = result
        error.value = false
      }
    } catch {
      if (!controller.signal.aborted) {
        error.value = true
        if (mode === 'status') snapshot.value = null
      }
    } finally {
      if (!controller.signal.aborted) {
        loading.value = false
        if (mode === 'status') timer = setTimeout(load, 10000)
        else {
          const current = snapshot.value
          if (playing.value && !error.value && current && current.index + 1 < current.length) {
            timer = setTimeout(() => { if (playing.value) void load(current.index + 1) }, 350)
          } else playing.value = false
        }
      }
    }
  }
  refresh = (index?: number) => void load(index)
  onCleanup(() => { controller.abort(); clearTimeout(timer); loading.value = false; playing.value = false })
  error.value = false
  refresh()
}, { immediate: true })
</script>

<template>
  <div class="portfolio">
    <section class="sim-context" aria-label="账户来源与快照">
      <header class="sim-line">
        <h1 v-if="mode === 'history'">苏冰决策 <small>{{ rows.length }} 品种历史回放</small></h1>
        <small v-else>苏冰共享 Paper · {{ rows.length }} 品种{{ handoffPending ? '交接中' : '' }}</small>
        <span class="sim-spacer" />
        <nav aria-label="苏冰数据模式">
          <button v-if="mode === 'history'" type="button" @click="$emit('mode', 'status')">持续模型</button>
          <button type="button" class="sim-link" :aria-pressed="mode === 'history'" @click="$emit('mode', 'history')">历史回放</button>
        </nav>
        <button type="button" :disabled="loading" @click="refresh(snapshot?.index)">刷新</button>
      </header>
      <dl v-if="status" class="sim-snapshot">
        <div><dt>交易日</dt><dd>{{ status.trading_day ?? '—' }}</dd></div>
        <div><dt>账本时点</dt><dd>{{ stamp(status.observed_at) }}</dd></div>
        <div><dt>最近心跳</dt><dd>{{ stamp(status.worker_at) }}</dd></div>
        <div><dt>日亏预算</dt><dd>{{ money(combined?.policy?.daily_loss_budget) }}</dd></div>
      </dl>
      <details v-if="status" class="paper-context">
        <summary>风控与账户依据</summary>
        <p v-if="status.run_id">{{ handoffPending ? '交接前账户' : '持续账户' }}身份 {{ status.run_id }}</p>
        <p>单笔风险预算 {{ money(combined?.policy?.trade_loss_budget) }} · 保证金上限 {{ formatMarketPercent(combined?.policy?.margin_fraction, 'ratio') }}</p>
        <p>风险版本 {{ combined?.policy?.version ?? '—' }} · 自动下单关闭</p>
        <RouterLink v-if="status.run_id && status.sequence" :to="{ name: 'simulation-evidence', query: { source: 'paper', run: status.run_id, seq: String(status.sequence) } }">核对账本证据</RouterLink>
      </details>
      <p v-else-if="historical" class="model-context">历史结果身份 {{ snapshot?.run_id }}</p>
    </section>
    <p v-if="mode === 'status' && snapshot?.predecessor" class="model-context">
      苏冰已封存运行 {{ snapshot.predecessor.run_id }} · {{ stamp(snapshot.predecessor.observed_at) }}
      · 组合权益 {{ money(snapshot.predecessor.equity) }} · 封存段净损益 {{ money(snapshot.predecessor.net) }}
      <RouterLink :to="{ name: 'simulation-evidence', query: { source: 'paper', run: snapshot.predecessor.run_id, seq: String(snapshot.predecessor.sequence) } }">
        查看封存账本证据
      </RouterLink>
    </p>
    <template v-if="mode === 'status' && status">
      <p v-for="gap in status.observation_gaps ?? (status.observation_gap ? [status.observation_gap] : [])"
         :key="gap.start" class="sim-warning" role="status">
        观察断档 · {{ gap.contract }} {{ gap.reason === 'LATE_COMPLETED_MINUTE' ? '完成分钟确认超时' : '缺少原始推送' }}
        · {{ stamp(gap.start) }} 至 {{ stamp(gap.through) }}
        · {{ gap.count }} 个分钟批次未交易，{{ gap.carried.length ? '保留 ' + gap.carried.join('、') + ' 原仓' : '断档时空仓' }}。
        {{ gap.day }} 不计完整交易日。
      </p>
    </template>
    <p v-if="error" class="notice" role="alert">读取失败。{{ snapshot ? '正在显示最后一次读取的快照。' : '暂无可用快照。' }}</p>
    <SubingTradeComparison v-if="mode === 'history'" />
    <p v-if="status?.run_id && !subingCurrent(status)" class="sim-warning" role="status">
      {{ handoffPending ? '范围交接未完成，仅展示交接前账户快照。' : '运行状态需核对，仅展示最近的账本快照。' }}
    </p>
    <dl class="sim-metrics" aria-label="共享账户摘要">
      <div><dt>账户权益</dt><dd>{{ money(valued ? combined?.equity : null) }}</dd></div>
      <div><dt>日内净损益</dt><dd :class="color(dayNet)">{{ money(dayNet) }}</dd></div>
      <div><dt>保证金占用</dt><dd>{{ money(valued ? combined?.margin : null) }}</dd></div>
      <div><dt>持仓合约 / 未决动作</dt><dd>{{ combined?.policy ? holds ?? '—' : '—' }} / {{ combined?.policy ? pending ?? '—' : '—' }}</dd></div>
      <div><dt>{{ mode === 'history' ? '回放状态' : '运行状态' }}</dt>
        <dd class="status-label">{{ status?.status === 'RUNNING' && !subingCurrent(status) ? '待核验' : states[snapshot?.status] ?? (loading ? '读取中' : '待核验') }}</dd>
      </div>
    </dl>
    <p v-if="snapshot?.worker_code" class="notice" role="status">{{ snapshot.worker_code }}</p>
    <ul v-if="snapshot?.missing_observations?.length" aria-label="缺失观察">
      <li v-for="gap in snapshot.missing_observations" :key="gap.product + gap.frequency">
        {{ gap.contract ?? gap.product }} · {{ gap.frequency }} · 首个缺口 {{ stamp(gap.first_missing_at) }} · 缺 {{ gap.count }} 根
      </li>
    </ul>
    <p v-if="snapshot?.next_open" class="model-context">最早检查执行事实时间 {{ stamp(snapshot.next_open) }}</p>
    <p v-if="combined?.valuation_unproven?.length" class="notice">待核对估值：{{ combined.valuation_unproven.join('、') }}</p>
    <p v-if="snapshot?.window">历史窗口 {{ snapshot.window.join(' — ') }} · {{ snapshot.length ? '当前回放时刻快照' : '组合窗口结果' }}；历史结果与持续账户独立记账。</p>
    <div v-if="mode === 'history' && snapshot?.length" class="panel playback">
      <button type="button" :disabled="loading || snapshot.index === 0" @click="playing = false; refresh(snapshot.index - 1)">上一步</button>
      <button type="button" :disabled="!playing && (loading || snapshot.index + 1 === snapshot.length)" @click="playing = !playing; if (playing) refresh(snapshot.index + 1)">{{ playing ? '暂停' : '播放' }}</button>
      <button type="button" :disabled="loading || snapshot.index + 1 === snapshot.length" @click="playing = false; refresh(snapshot.index + 1)">下一步</button>
      <input type="range" aria-label="回放时刻" min="0" :max="snapshot.length - 1" :value="snapshot.index" :disabled="loading" @change="playing = false; refresh(Number(($event.target as HTMLInputElement).value))">
      <span>{{ stamp(snapshot.observed_at) }}</span>
    </div>
    <SubingAccountRecords v-if="status && view && view !== 'overview'" :data="status" :view="view" />
    <div v-if="status?.run_id && !view" class="paper-grid">
      <section class="sim-panel">
        <div class="sim-panel-head">
          <h2>持仓与未决动作</h2>
          <RouterLink :to="{ query: { view: 'positions' } }">持仓明细与风控</RouterLink>
        </div>
        <p v-if="!active.length">{{ status.products.length ? '账本快照无持仓与未决动作。' : '持仓与未决动作待核验。' }}</p>
        <p v-for="item in active" :key="item.contract">
          {{ item.contract }}
          <template v-if="item.summary.open_quantity"> · {{ label(item.open_layers[0]?.side) }} {{ item.summary.open_quantity }} 手</template>
          <template v-if="item.pending"> · 待处理 {{ label(item.pending.kind) }}</template>
          <template v-if="combined?.pending_exit_contracts?.includes(item.contract)"> · 待退出</template>
        </p>
      </section>
      <section class="sim-panel" aria-label="苏冰最近成交">
        <div class="sim-panel-head">
          <h2>最近成交</h2>
          <RouterLink :to="{ query: { view: 'fills' } }">成交明细</RouterLink>
        </div>
        <p v-if="!recent.length">{{ status.products.length ? '账本暂无模拟成交。' : '成交待核验。' }}</p>
        <p v-for="{ fill, review } in recent" :key="fill.fill_id" class="sim-line">
          <span>{{ fill.trading_day }} · {{ fill.contract }} · {{ label(fill.action) }} · {{ fill.price }}</span>
          <RouterLink v-if="review" :to="review">逐笔复盘</RouterLink>
          <small v-else>身份待核验</small>
        </p>
      </section>
    </div>
    <details v-if="!view" class="decision-panel" :open="mode === 'history'">
      <summary>按品种查看决策、行情与交易记录</summary>
    <div class="workspace">
      <aside class="panel products" aria-label="品种列表">
        <h2>品种 <small>{{ rows.length }} 个</small></h2>
        <button v-for="row in rows" :key="row.code" type="button" :aria-pressed="row.code === selected" @click="selected = row.code">
          <b>{{ row.name }}</b><small>{{ row.code.toUpperCase() }}</small>
          <span>{{ rowStatus(row) }}</span>
        </button>
      </aside>
      <div class="detail">
        <section class="panel">
          <header class="decision">
            <h2>当前决策 <small>{{ current?.name }} {{ account?.contract ?? selected.toUpperCase() }}</small></h2>
            <span>主需求 <b>{{ decision?.demand ? label(decision.demand) : '—' }}</b></span>
            <span>下一等待条件 <b>{{ decision?.next_wait ? label(decision.next_wait) : '—' }}</b></span>
            <span>持仓 <b>{{ account?.summary?.open_quantity ?? '—' }}</b> · 未决 <b>{{ account?.pending ? label(account.pending.kind) : '—' }}</b></span>
          </header>
          <details>
            <summary>展开完整依据</summary>
            <p>{{ decision?.reason ? label(decision.reason) : '暂无对应决策依据。' }}</p>
            <p v-if="decision?.supporting_reasons?.length">支持 {{ decision.supporting_reasons.map(label).join('、') }}</p>
            <p v-if="decision?.blocking_reasons?.length">阻止 {{ decision.blocking_reasons.map(label).join('、') }}</p>
            <p v-if="decision?.condition_gaps?.length">条件缺口 {{ decision.condition_gaps.map(label).join('、') }}</p>
            <p v-if="decision?.at">决策时间 {{ stamp(decision.at) }}</p>
            <p v-for="item in (snapshot?.coverage ?? []).filter((row: Row) => row.product === selected)" :key="item.contract">{{ item.contract }} · {{ item.status }}</p>
          </details>
        </section>
        <section class="panel chart" aria-label="行情与结构">
          <h2>行情与结构 <small>30分钟 · 已完成 Bar</small></h2>
          <SubingReplayChart v-if="chart.length" :key="selected" :rows="chart" :stop="account?.decision_state?.initial_stop ?? null" :target="account?.decision_state?.profit_target ?? null" />
          <div v-else class="chart-empty">{{ snapshot?.status === 'NOT_STARTED' ? '组合尚未启动，暂无行情快照' : '暂无已登记图表' }}</div>
        </section>
        <section class="panel records">
          <nav aria-label="组合记录">
            <button v-for="[id, title] in tabs" :key="id" type="button" :aria-pressed="tab === id" @click="tab = id">{{ title }}</button>
          </nav>
          <table v-if="records.length">
            <thead><tr><th>时间</th><th>动作</th><th>说明</th></tr></thead>
            <tbody>
              <tr v-for="(record, index) in records.slice(0, 100)" :key="index">
                <td>{{ stamp(record.at) }}</td><td>{{ record.action }}</td>
                <td>{{ record.detail }} <RouterLink v-if="record.review" :to="record.review">逐笔复盘</RouterLink></td>
              </tr>
            </tbody>
          </table>
          <p v-else>暂无记录。</p>
        </section>
      </div>
    </div>
    </details>
  </div>
</template>

<style scoped>
.decision, .playback, nav { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; }
.sim-metrics .status-label { font: 600 16px/1.5 var(--gy-font-sans); }
.paper-grid .sim-panel { margin-bottom: 0; }
.decision-panel { border-top: 1px solid var(--gy-border); padding-top: 12px; }
.decision-panel > summary { font-size: 14px; }
.panel { padding: 14px; margin: 12px 0; border: 1px solid var(--gy-border); border-radius: 8px; background: var(--gy-bg-panel); }
.workspace { display: grid; grid-template-columns: minmax(175px, 218px) minmax(0, 1fr); gap: 12px; align-items: start; }
.products { display: grid; gap: 4px; }
button { border: 1px solid var(--gy-border); border-radius: 6px; background: var(--gy-bg-panel); padding: 6px 10px; color: inherit; cursor: pointer; }
button[aria-pressed=true] { border-color: var(--gy-border-focus); background: var(--gy-detail-accent-soft); color: var(--gy-link); }
.products button { display: grid; grid-template-columns: 1fr 28px 50px; gap: 4px; text-align: left; align-items: center; }
.model-context { color: var(--gy-text-secondary); font-size: 12px; overflow-wrap: anywhere; }
small, .panel details, .chart-empty { color: var(--gy-text-secondary); font-size: 12px; }
h2 { margin: 0 0 8px; font-size: 16px; }
.decision h2 { margin: 0; }
details { margin-top: 8px; }
summary { cursor: pointer; }
.chart-empty { min-height: clamp(280px, 36vh, 520px); display: grid; place-items: center; background: repeating-linear-gradient(var(--gy-bg-panel) 0 37px, var(--gy-border) 38px 39px); }
.notice { padding: 8px; color: var(--gy-status-warning); background: var(--gy-detail-accent-soft); }
.records { overflow: auto; }
table { width: 100%; border-collapse: collapse; margin-top: 8px; text-align: left; }
td, th { padding: 8px; border-bottom: 1px solid var(--gy-border); }
@media (max-width: 780px) {
  .workspace { grid-template-columns: minmax(0, 1fr); }
  .products { grid-template-columns: repeat(auto-fit, minmax(144px, 1fr)); }
  .products h2 { grid-column: 1 / -1; }
}
</style>
