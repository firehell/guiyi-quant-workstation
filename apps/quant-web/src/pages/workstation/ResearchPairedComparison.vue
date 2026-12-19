<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { readPairedComparisons, readPairedEvidence, type PairedComparisons,
  type PairedEvidenceKind, type PairedRawEvidence, type PairedSide } from '@/api/statisticsResearch'

const route = useRoute()
const catalog = ref<PairedComparisons>()
const catalogError = ref('')
const reload = ref(0)
const summary = computed(() => catalog.value?.comparisons.find(item => item.id === route.query.pair))
const side = ref<PairedSide>('strategy')
const kind = ref<PairedEvidenceKind>('fills')
const sideLabels = { strategy: '牛哇趋势', baseline: 'Donchian' }
const sides = ['strategy', 'baseline'] as const
const periods = { year: '年度窗', scope: '共同窗' }
const costs = ['基准', '压力 1', '压力 2'] as const
const product = ref('')
const cohort = ref('')
const costTier = ref('')
function visible(window: { product: string; cohort: string; tier: number }) {
  return window.product.includes(product.value.trim().toUpperCase())
    && (!cohort.value || window.cohort === cohort.value) && (!costTier.value || String(window.tier) === costTier.value)
}
const comparisons = computed(() => catalog.value?.comparisons.filter(visible) ?? [])
const excluded = computed(() => catalog.value?.excluded.filter(visible) ?? [])
const windowCount = computed(() => new Set([...(catalog.value?.comparisons ?? []), ...(catalog.value?.excluded ?? [])]
  .map(item => `${item.product}/${item.interval}/${item.start}/${item.end}`)).size)
const formatCny = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
function percentage(value: string, digits = 2) {
  return `${(Number(value) * 100).toFixed(digits)}%`
}
function points(value: string) { return (Number(value) * 100).toFixed(2) }
function display(value: unknown) { return value === null || value === undefined ? '—' : String(value) }

function reasonLabel(reason: string) {
  return ({
    PAIRED_RUN_UNAVAILABLE: '原始 Run 缺失或不可读取', PAIRED_RUN_DIGEST_MISMATCH: '原始 Run 文件校验失败',
    PAIRED_RUN_IDENTITY_MISMATCH: '原始 Run 身份冲突', PAIRED_CONDITIONS_MISMATCH: '共同条件核对失败',
    PAIRED_RUN_COUNT_MISMATCH: '原始成交或日结数量不一致', PAIRED_CALENDAR_MISMATCH: '配对交易日不一致',
    PAIRED_SETTLEMENT_MISMATCH: '原始日结权益无法衔接', PAIRED_SUMMARY_MISMATCH: '摘要与原始结算不一致',
    PAIRED_WINDOW_IDENTITY_MISMATCH: '预登记窗口与原始 Run 不一致', PAIRED_WINDOW_INSUFFICIENT: '配对窗口证据不足',
    PAIRED_EVIDENCE_INVALID: '原始证据校验失败', PAIRED_INDEX_INVALID: '研究索引校验失败',
    PAIRED_RUN_CHANGED: '原始 Run 已变化，请重新读取配对结果', PAIRED_WINDOW_NOT_FOUND: '配对窗口不可用',
    PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE: '缺该交易日当时可知的合约交易参数',
    DONCHIAN_DATED_QUANTITY_LIMITS_MISSING: '缺该交易日合约的下单手数限制',
    PLUS_COST_PROFILE_COVERAGE_MISSING: '费用表未覆盖该交易日或合约',
    POINT_IN_TIME_RANK1_EVIDENCE_MISSING: '缺该交易日当时可知的主力映射',
  } as Record<string, string>)[reason] ?? reason
}
function readError(error: unknown) {
  const code = (error as { response?: { data?: { detail?: { code?: string } } } })?.response?.data?.detail?.code
  return code ? reasonLabel(code) : '请求失败'
}

watch(reload, async (_, __, cleanup) => {
  catalog.value = undefined
  catalogError.value = ''
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const response = await readPairedComparisons(controller.signal)
    if (!controller.signal.aborted) catalog.value = response
  } catch (error) {
    if (!controller.signal.aborted) catalogError.value = readError(error)
  }
}, { immediate: true })

const offset = ref(0)
const draftDay = ref('')
const day = ref('')
const evidence = ref<PairedRawEvidence>()
const evidenceError = ref('')
const evidenceRetry = ref(0)
const evidenceSection = ref<HTMLElement>()

watch(() => summary.value?.id, async (id, previous) => {
  side.value = 'strategy'
  kind.value = 'fills'
  day.value = draftDay.value = ''
  offset.value = 0
  if (id && id !== previous) {
    await nextTick()
    evidenceSection.value?.focus({ preventScroll: true })
    evidenceSection.value?.scrollIntoView({ block: 'nearest' })
  }
}, { flush: 'sync' })

watch([summary, side, kind, day, offset, evidenceRetry], async ([selected, which, what, date, from], _, cleanup) => {
  evidence.value = undefined
  evidenceError.value = ''
  if (!selected) return
  const controller = new AbortController()
  cleanup(() => controller.abort())
  const runId = selected.runs[which].id
  try {
    const response = await readPairedEvidence(selected.id, which, what, runId, date, from, controller.signal)
    if (!controller.signal.aborted) evidence.value = response
  } catch (error) {
    if (!controller.signal.aborted) evidenceError.value = readError(error)
  }
})

function filterDay(date: string) {
  day.value = draftDay.value = date
  offset.value = 0
}
function showDayFills(date: string) {
  kind.value = 'fills'
  filterDay(date)
}
function previousPage() {
  if (evidence.value) offset.value = Math.max(0, evidence.value.offset - 50)
}
</script>

<template>
  <div class="research-stack">
    <section class="research-card" aria-labelledby="paired-comparisons-heading">
      <header class="research-card-header">
        <h2 id="paired-comparisons-heading">牛哇趋势与 Donchian 配对比较</h2>
        <button class="research-button" type="button" @click="reload++">刷新配对结果</button>
      </header>
      <div class="research-card-body">
        <p>历史已见样本。按同品种、同交易日、同方向和同风险成本比较两套独立账户。</p>
        <p v-if="catalogError" role="alert">读取配对结果失败 · {{ catalogError }}</p>
        <p v-else-if="!catalog" role="status">正在核对配对索引与原始 Run…</p>
        <p v-else-if="catalog.status === 'UNAVAILABLE'" role="status">配对研究索引待登记。</p>
        <template v-else>
          <p>登记 {{ windowCount }} 个窗口 · 已核验 {{ catalog.comparisons.length }} / {{ catalog.comparisons.length + catalog.excluded.length }} 个档位组合</p>
          <div class="research-controls paired-filters">
            <label>品种 <input v-model="product" placeholder="如 JM" maxlength="8" /></label>
            <label>窗口 <select v-model="cohort"><option value="">全部窗口</option>
              <option v-for="(label, id) in periods" :key="id" :value="id">{{ label }}</option></select></label>
            <label>成本档位 <select v-model="costTier"><option value="">全部档位</option>
              <option v-for="(label, tier) in costs" :key="label" :value="String(tier)">{{ label }}</option></select></label>
          </div>
          <div v-if="comparisons.length" class="research-table-wrap">
            <table class="research-table" aria-label="已核验配对窗口">
              <thead><tr><th scope="col">品种 / 周期</th><th scope="col">评价窗口</th><th scope="col">费用 / 滑点</th>
                <th scope="col">配对日</th><th scope="col">牛哇净收益</th><th scope="col">Donchian 净收益</th>
                <th scope="col">净收益差（百分点）</th><th scope="col">原始证据</th></tr></thead>
              <tbody><tr v-for="item in comparisons" :key="item.id" :class="{ selected: summary?.id === item.id }">
                <th scope="row">{{ item.product }} · {{ item.interval }}</th>
                <td>{{ periods[item.cohort] }} · {{ item.start }} – {{ item.end }}</td>
                <td>{{ item.conditions.commission_multiplier }} 倍 / {{ item.conditions.slippage_ticks }} tick</td>
                <td>{{ item.metrics.days }}</td><td>{{ percentage(item.metrics.strategy.net_return) }}</td>
                <td>{{ percentage(item.metrics.baseline.net_return) }}</td><td>{{ points(item.metrics.cumulative_return_difference) }}</td>
                <td><RouterLink :to="{ name: 'statistics-research', query: { view: 'paired', pair: item.id } }"
                  :aria-label="`查看 ${item.product} ${periods[item.cohort]} ${item.conditions.slippage_ticks} tick 原始证据`">查看证据 →</RouterLink></td>
              </tr></tbody>
            </table>
          </div>
          <p v-else>{{ catalog.comparisons.length ? '当前筛选无已核验窗口。' : '暂无通过原始证据核对的配对窗口。' }}</p>
          <p v-if="route.query.pair && !summary" role="status">所选配对窗口的原始证据当前不可用。</p>
        </template>
      </div>
    </section>

    <section v-if="summary" ref="evidenceSection" class="research-card" tabindex="-1" aria-labelledby="paired-evidence-heading">
      <header class="research-card-header"><h2 id="paired-evidence-heading">{{ summary.product }} {{ summary.interval }} · 配对统计与原始证据</h2></header>
      <div class="research-card-body research-stack">
        <dl class="research-facts">
          <dt>评价窗口</dt><dd>{{ summary.start }} 至 {{ summary.end }} · {{ summary.metrics.days }} 个共同交易日</dd>
          <dt>交易条件</dt><dd>期初空仓，仅多头 · 本金 {{ formatCny.format(Number(summary.conditions.initial_capital)) }} 元 · 上日权益的 {{ percentage(summary.conditions.risk_fraction) }} / 入场风险距离 {{ summary.conditions.atr_multiple }} × ATR{{ summary.conditions.atr_bars }}</dd>
          <dt>共同成本</dt><dd>原交易日、实月合约与开平类型适用手续费 × {{ summary.conditions.commission_multiplier }} · 成交向不利方向滑 {{ summary.conditions.slippage_ticks }} tick</dd>
          <dt>实月合约</dt><dd>{{ summary.physical_contracts.join('、') }}</dd>
          <dt>预热</dt><dd>每段 {{ summary.conditions.warmup_bars }} 根同合约完成 Bar</dd>
          <dt>配对日收益差均值</dt><dd>{{ percentage(summary.metrics.mean_daily_return_difference, 5) }}</dd>
          <dt>最大回撤差</dt><dd>{{ points(summary.metrics.max_drawdown_difference) }} 个百分点</dd>
          <dt>样本资格</dt><dd>{{ summary.metrics.sample_size_status === 'SMALL_SAMPLE' ? '已见历史 · 小样本' : '已见历史 · 描述性比较' }}</dd>
          <dt>共同输入 SHA-256</dt><dd>{{ summary.conditions.input_manifest_sha256 }}</dd>
        </dl>
        <div class="research-table-wrap">
          <table class="research-table" aria-label="配对账户统计">
            <thead><tr><th scope="col">策略</th><th scope="col">日结净损益（元）</th><th scope="col">最大回撤</th>
              <th scope="col">手续费（元）</th><th scope="col">成交腿</th><th scope="col">闭合交易</th></tr></thead>
            <tbody><tr v-for="item in sides" :key="item">
              <th scope="row">{{ sideLabels[item] }}</th><td>{{ formatCny.format(Number(summary.metrics[item].net_cny)) }}</td>
              <td>{{ percentage(summary.metrics[item].max_drawdown) }}</td><td>{{ formatCny.format(Number(summary.metrics[item].fees_cny)) }}</td>
              <td>{{ summary.metrics[item].fills }}</td><td>{{ summary.metrics[item].closed_trades }}</td>
            </tr></tbody>
          </table>
        </div>
        <p class="research-muted">收益差均为牛哇趋势减 Donchian。日结损益含期末持仓结算估值。</p>
        <div class="research-controls" aria-label="选择原始证据">
          <button v-for="item in sides" :key="item" type="button" class="research-button"
            :aria-pressed="side === item" @click="side = item; offset = 0">{{ sideLabels[item] }}原件</button>
          <button type="button" class="research-button" :aria-pressed="kind === 'fills'" @click="kind = 'fills'; offset = 0">原始成交</button>
          <button type="button" class="research-button" :aria-pressed="kind === 'settlements'" @click="kind = 'settlements'; offset = 0">原始日结</button>
          <form class="research-controls" @submit.prevent="filterDay(draftDay)">
            <label>交易日 <input v-model="draftDay" type="date" :min="summary.start" :max="summary.end" /></label>
            <button type="submit" class="research-button">按日查看</button>
            <button v-if="day || draftDay" type="button" class="research-button" @click="filterDay('')">全部日期</button>
          </form>
        </div>
        <dl class="research-facts">
          <dt>{{ sideLabels[side] }} Run</dt><dd>{{ summary.runs[side].id }}</dd>
          <dt>策略版本</dt><dd>{{ summary.runs[side].formula_version }} · {{ summary.runs[side].profile_id }}</dd>
          <dt>结果 SHA-256</dt><dd>{{ summary.runs[side].result_sha256 }}</dd>
        </dl>
        <div v-if="evidenceError" role="alert">读取原始证据失败 · {{ evidenceError }}
          <button class="research-button" type="button" @click="evidenceRetry++">重试</button>
        </div>
        <p v-else-if="!evidence" role="status">正在核对并读取原始证据…</p>
        <template v-else>
          <p v-if="!evidence.total" role="status">{{ day ? `${day} · ` : '' }}未找到{{ kind === 'fills' ? '成交记录' : '日结记录' }}。</p>
          <div v-else class="research-table-wrap">
            <table :key="`${evidence.run.id}-${kind}-${evidence.offset}-${day}`" class="research-table" :aria-label="kind === 'fills' ? '原始成交列表' : '原始日结列表'">
              <thead><tr><th scope="col">交易日</th><th scope="col">物理合约</th>
                <template v-if="kind === 'fills'"><th scope="col">实际成交时间</th><th scope="col">买卖 / 开平</th>
                  <th scope="col">成交价</th><th scope="col">手数</th><th scope="col">费用（元）</th></template>
                <template v-else><th scope="col">结算时间</th><th scope="col">上日权益（元）</th><th scope="col">本日权益（元）</th><th scope="col">费用（元）</th></template>
                <th scope="col">原始记录</th></tr></thead>
              <tbody><tr v-for="row in evidence.items" :key="String(row.native_trade_id ?? row.trading_day)">
                <td>{{ row.trading_day }}</td><td>{{ row.contract }}</td>
                <template v-if="kind === 'fills'"><td>{{ display(row.native_fill_at) }}</td>
                  <td>{{ display(row.side) }} / {{ display(row.position_effect) }}</td>
                  <td>{{ display(row.price) }}</td><td>{{ display(row.quantity) }}</td><td>{{ display(row.fee) }}</td></template>
                <template v-else><td>{{ display(row.at) }}</td><td>{{ display(row.previous_equity) }}</td>
                  <td>{{ display(row.equity) }}</td><td>{{ display(row.fees) }}</td></template>
                <td><details><summary>{{ kind === 'fills' ? `成交 ${display(row.native_trade_id)}` : '展开日结原件' }}</summary>
                  <pre>{{ JSON.stringify(row, null, 2) }}</pre></details>
                  <button v-if="kind === 'settlements'" class="research-text-button" type="button"
                    @click="showDayFills(row.trading_day)">查看当日成交</button></td>
              </tr></tbody>
            </table>
          </div>
          <div v-if="evidence.total" class="research-controls" aria-label="原始证据分页">
            <span>第 {{ evidence.offset + 1 }}–{{ evidence.offset + evidence.items.length }} 条，共 {{ evidence.total }} 条</span>
            <button type="button" class="research-button" :disabled="!evidence.offset" @click="previousPage">上一页</button>
            <button type="button" class="research-button" :disabled="evidence.next_offset === null"
              @click="evidence.next_offset !== null && (offset = evidence.next_offset)">下一页</button>
          </div>
        </template>
      </div>
    </section>

    <section v-if="excluded.length" class="research-card" aria-labelledby="paired-excluded-heading">
      <header class="research-card-header"><h2 id="paired-excluded-heading">证据不足的窗口</h2></header>
      <div class="research-table-wrap">
        <table class="research-table">
          <thead><tr><th scope="col">品种 / 周期</th><th scope="col">评价窗口</th><th scope="col">成本档位</th><th scope="col">缺口</th></tr></thead>
          <tbody><tr v-for="item in excluded" :key="item.id">
            <th scope="row">{{ item.product }} · {{ item.interval }}</th>
            <td>{{ periods[item.cohort] }} · {{ item.start }} – {{ item.end }}</td>
            <td>{{ costs[item.tier] }} · {{ item.commission_multiplier }} 倍 / {{ item.slippage_ticks }} tick</td>
            <td class="research-wrap">{{ reasonLabel(item.reason) }}<template v-if="item.day || item.contract"> · {{ [item.day, item.contract].filter(Boolean).join(' · ') }}</template>
              <small v-if="reasonLabel(item.reason) !== item.reason" class="gap-code">{{ item.reason }}</small></td>
          </tr></tbody>
        </table>
      </div>
    </section>
  </div>
</template>

<style scoped>
.selected > :is(th,td), .research-button[aria-pressed='true'] { background: var(--gy-bg-selected); }
.research-button[aria-pressed='true'] { color: var(--gy-link); }
.research-controls { margin: 0; }
.research-controls.paired-filters { margin-bottom: 12px; }
summary { cursor: pointer; }
pre { max-width: min(42ch, 62vw); max-height: 20rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
.gap-code { display: block; }
.research-table td .research-text-button { margin: 0; }
</style>
