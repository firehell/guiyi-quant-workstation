<script setup lang="ts">
import { formatBeijingInstant, formatDisplayNumber } from '@/utils/marketDisplay'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import NewowDetailDialog from './NewowDetailDialog.vue'
import { getNewowAiAnalysis, type AiAnalysis, type RunComparison, type RunCombo, type AiCombo, type ComparisonChart } from '@/api/newowAiAnalysis'
const props = withDefaults(defineProps<{ open: boolean; product: string; productLabel?: string; historical?: boolean; chart?: ComparisonChart | null; available?: boolean; asOf: string | null; identityKey: string }>(), { available: true })
const emit = defineEmits<{ close: []; adopt: [combo: Pick<AiCombo, 'strategy' | 'frequency'>] }>()
const payload = ref<AiAnalysis | RunComparison | null>(null)
const result = computed(() => payload.value?.schema_version === 'newow_backtest_comparison_v1' ? null : payload.value)
const runs = computed(() => payload.value?.schema_version === 'newow_backtest_comparison_v1' ? payload.value : null)
const runBest = computed(() => runs.value?.combos.find(c => c.is_best))
const percent = (value: string | null) => value === null ? '—' : (Number(value) * 100).toFixed(2) + '%'
function reason(row: RunCombo) {
  if (row.reason === 'unsettled') return '截止前未结算'
  return row.reason === 'no_run' ? '暂无回测' : '未通过核验'
}
const loading = ref(false)
const error = ref<string | null>(null)
let generation = 0
let pending: AbortController | null = null
const best = computed(() => result.value?.combos.find(c => c.is_best) ?? null)
const fourStepComparison = computed(() => {
  const fourStep = result.value?.four_step
  if (!fourStep?.summary || !fourStep.page_baseline) return null
  return {
    winRateDelta: fourStep.summary.win_rate - fourStep.page_baseline.win_rate,
    worstLossDelta: Number(fourStep.summary.worst_return_pct) - Number(fourStep.page_baseline.worst_return_pct),
  }
})
const ranked = computed(() => [...(result.value?.combos ?? [])].sort((a, b) => Number(b.score ?? -1) - Number(a.score ?? -1)))
const strategyName = (c: Pick<AiCombo, 'strategy'>) => c.strategy === 'trend' ? '趋势策略' : '震荡策略'
const periodName = (c: Pick<AiCombo, 'frequency'>) => c.frequency === '1w' ? '周线' : c.frequency === '1d' ? '日线' : '60分钟'
const comparisonRows = computed(() => (['trend', 'oscillation'] as const).flatMap(strategy =>
  (['1w', '1d', '60m'] as const).map(frequency => ({
    strategy, frequency, item: result.value?.combos.find(item => item.strategy === strategy && item.frequency === frequency),
  })),
))
const signed = (v: string) => `${Number(v) >= 0 ? '+' : '−'}${Math.abs(Number(v)).toFixed(2)}%`
function stop() { ++generation; pending?.abort(); pending = null; loading.value = false; payload.value = null; error.value = null }
async function run() {
  stop()
  if (!props.open) return
  if (props.available === false) { error.value = '当前运行环境尚未开放六组合比较。'; return }
  if (!props.asOf) { error.value = '当前行情快照尚未就绪，请待图表加载完成后重试。'; return }
  const current = generation
  pending = new AbortController(); loading.value = true
  try {
    const value = await getNewowAiAnalysis(props.product, props.asOf, { signal: pending.signal, chart: props.chart })
    if (current === generation && props.open) payload.value = value
  } catch (failure) {
    if (current !== generation || !props.open) return
    const code = failure instanceof Error ? failure.message : ''
    if (code === 'NEWOW_AFTER_MARKET_ONLY') {
      error.value = '当前服务仅提供盘后归档，六组合比较尚未开放。'
    } else if (code === 'NEWOW_RESOURCE_BUSY') {
      error.value = '图表或回测仍在计算，请稍后点击“重新比较”。'
    } else {
      error.value = '分析数据暂不可用，请重新比较。行情质量或身份未确认时不生成推荐。'
    }
  } finally { if (current === generation) { loading.value = false; pending = null } }
}
function adopt() {
  const selected = runBest.value ?? best.value
  if (!props.historical && !loading.value && selected && props.open) emit('adopt', selected)
}
watch(() => [props.open, props.product, props.asOf, props.identityKey, props.available, props.chart] as const, () => {
  if (props.open) void run(); else stop()
}, { immediate: true })
onBeforeUnmount(stop)
</script>
<template>
  <NewowDetailDialog :open="open" :title="chart ? '牛哇回测比较' : '牛哇页面参考比较'"  :identity-key="identityKey" variant="ai-analysis" @close="emit('close')">
    <div class="ai-toolbar">
      <p class="ai-subtitle"><strong>{{ productLabel || product.toUpperCase() }}</strong> · 震荡与趋势策略<br>周线 / 日线 / 60 分钟 · {{ chart ? '回测中心' : '页面参考' }}</p>
      <button type="button" class="ai-refresh" :disabled="loading || available === false" @click="run">重新比较</button>
    </div>
    <p v-if="chart && asOf" class="ai-subtitle">
      {{ chart.frequency }} 主图截至 {{ formatBeijingInstant(asOf) }} · 输入 {{ chart.revision.slice(0,12) }}
      <br>仅比较截至主图时点已结算的回测。净收益率包含回测手续费和期末估值，胜率只统计已平仓交易。
      <br v-if="historical"><strong v-if="historical">固定历史观察，仅比较，不跳转到最新行情。</strong>
    </p>
    <div v-if="loading" class="ai-loading" role="status"><span class="ai-spinner" />正在比较 2 策略 × 3 周期…</div>
    <p v-else-if="error" class="ai-error" role="alert">{{ error }}</p>
    <template v-if="runs">
      <p v-if="runBest" class="ai-banner">同口径评分首位 · {{ strategyName(runBest) }} · {{ periodName(runBest) }} · {{ runBest.score }}</p>
      <p v-else class="ai-subtitle">同口径样本不足或回测条件不同，仅列结果。</p>
      <div class="reference-comparison">
        <table aria-label="六组策略与周期的回测结果">
          <thead><tr><th>策略</th><th>周期</th><th>平仓</th><th>净收益率</th><th>最大回撤</th><th>胜率</th><th>评分</th><th>回测依据</th></tr></thead>
          <tbody>
            <tr v-for="row in runs.combos" :key="row.strategy + row.frequency">
              <th scope="row">{{ strategyName(row) }}</th><td>{{ periodName(row) }}</td>
              <template v-if="row.summary">
                <td>{{ row.summary.trade_count }}</td><td>{{ percent(row.summary.net_return) }}</td>
                <td>{{ percent(row.summary.max_drawdown) }}</td><td>{{ percent(row.summary.win_rate) }}</td>
                <td>{{ row.score ?? '—' }}</td>
              </template>
              <td v-else colspan="5">{{ reason(row) }}</td>
              <td><details v-if="row.run_id && row.reason !== 'unverified'"><summary>{{ row.through }}</summary>
                {{ row.since }} 至 {{ row.through }} · {{ row.source }} · {{ row.run_id }}
                <br>手续费倍率 {{ row.commission_multiplier }} · 滑点 {{ row.slippage_ticks }} 跳
                <br>{{ row.formula_version }} · 结果 {{ row.result_digest?.slice(0,12) }}
              </details></td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="ai-subtitle">日线四步法尚无回测中心独立策略，暂无结果。双策略融合单独核算。</p>
      <p class="ai-disclaimer">至少两组各有 3 笔平仓且窗口、合约、数据与成本口径一致才评分。净收益、收益回撤比和胜率权重为 40%、35%、25%，不足 10 笔乘 0.85。仅供历史比较，切换图表不执行交易。</p>
    </template>
    <template v-if="result">
      <div v-if="best?.summary" class="ai-banner">
        <div class="ai-banner-title">综合评分推荐</div>
        <div class="ai-banner-main">页面排名首位 <strong>{{ strategyName(best) }} · {{ periodName(best) }}</strong></div>
        <div class="ai-reason">理由：累计收益 <b>{{ signed(best.summary.cumulative_return) }}</b>；六组合综合评分优先推荐（同分比较交易数）；胜率 <b>{{ formatDisplayNumber(best.summary.win_rate) }}%</b>；最大回撤 <b>{{ Number(best.summary.max_drawdown).toFixed(2) }}%</b>。<span v-if="best.confidence === 'mid'">样本较少，请谨慎参考。</span></div>
      </div>
      <p v-else class="ai-error" role="status">有效交易样本不足 3 次，暂不推荐策略。</p>
    </template>
      <div v-if="!chart" class="reference-comparison">
        <table aria-label="六组策略与周期的页面参考结果">
          <thead><tr><th>策略</th><th>周期</th><th>参考交易数</th><th>累计参考收益</th><th>最大回撤</th><th>胜率</th><th>样本窗口 / 状态</th></tr></thead>
          <tbody>
            <tr v-for="row in comparisonRows" :key="row.strategy + row.frequency">
              <th scope="row">{{ strategyName(row) }}</th><td>{{ periodName(row) }}</td>
              <template v-if="row.item?.summary">
                <td>{{ row.item.summary.trade_count }}</td><td>{{ signed(row.item.summary.cumulative_return) }}</td>
                <td>{{ Number(row.item.summary.max_drawdown).toFixed(2) }}%</td><td>{{ row.item.summary.win_rate }}%</td>
                <td><details><summary>{{ row.item.through }}</summary>{{ row.item.since }} 至 {{ row.item.through }} · 含 {{ row.item.summary.terminal_valuation_count }} 次段末参考估值</details></td>
              </template>
              <template v-else>
                <td>—</td><td>—</td><td>—</td><td>—</td>
                <td>{{ row.item ? '数据或预热不足' : loading ? '读取中' : '待核验' }}</td>
              </template>
            </tr>
          </tbody>
        </table>
      </div>
      <section v-if="!chart" class="ai-group ai-four-step" aria-label="双策略四步法 · 日线参考">
        <h3>双策略四步法 · 日线参考 <span>日线</span><span>底仓 50%</span></h3>
          <ol class="ai-four-step-flow">
            <li>震荡信号开半仓</li>
            <li>趋势信号加至满仓</li>
            <li>震荡清仓时全平</li>
            <li>趋势清仓也全平</li>
          </ol>
          <p>震荡或趋势的参考清仓先出现，即结束参考持有。</p>
        <template v-if="result?.four_step?.summary">
          <div class="ai-win-rate"><strong>{{ result.four_step.summary.win_rate }}%</strong> 胜率</div>
          <dl class="ai-four-step-metrics">
            <div><dt>交易数</dt><dd>{{ result.four_step.summary.trade_count }} 次</dd></div>
            <div><dt>平均每笔</dt><dd>{{ signed(result.four_step.summary.average_return_pct) }}</dd></div>
            <div><dt>最差单笔</dt><dd>{{ signed(result.four_step.summary.worst_return_pct) }}</dd></div>
            <div><dt>平均持仓</dt><dd>{{ result.four_step.summary.average_holding_bars }} 根</dd></div>
          </dl>
          <p v-if="result.four_step.page_baseline && fourStepComparison" class="ai-baseline">
            页面基线胜率 <b>{{ result.four_step.page_baseline.win_rate }}%</b>，最差单笔
            <b>{{ signed(result.four_step.page_baseline.worst_return_pct) }}</b>。
            四步法较基线的胜率变化 <b>{{ formatDisplayNumber(fourStepComparison.winRateDelta) }}</b> 个百分点，
            最差单笔收益变化 <b>{{ formatDisplayNumber(fourStepComparison.worstLossDelta) }}</b> 个百分点。
            其中 <b>{{ result.four_step.summary.trend_exit_count }}</b> 笔由趋势信号结束，两组均采用该退出规则。
          </p>
          <p>{{ result.four_step.since }} 至 {{ result.four_step.through }}。半仓开、趋势加至满仓，期末按段估值，零费用和滑点。</p>
        </template>
        <p v-else role="status">{{ result?.four_step?.reason_code === 'NEWOW_FOUR_STEP_NO_ENTRIES' ? '当前日线窗口未出现四步法建仓。' : '当前日线结果待核验。' }}</p>
      </section>
    <template v-if="result">
      <div class="ai-ranks" aria-label="综合评分排行">
        <div v-for="(item, index) in ranked" :key="`${item.strategy}:${item.frequency}`" class="ai-rank-row" :class="{ top: item.is_best }">
          <span class="ai-rank-number">{{ index + 1 }}</span><span class="ai-rank-name">{{ strategyName(item) }} · {{ periodName(item) }}<small v-if="item.score === null"> 样本不足</small></span><b>{{ item.score === null ? '—' : (Number(item.score) * 100).toFixed(2) }}</b>
        </div>
      </div>
      <details class="ai-method"><summary>评分与统计口径</summary><p>累计收益、收益回撤比、胜率分别归一化后按 40% / 35% / 25% 加权。至少 3 次交易参与排名；不足 10 次评分乘 0.85；推荐同分时交易数较多者优先。</p><p>按物理合约及质量段分别预热和回看，段末按收盘价参考估值；不跨合约配对，不代表清仓或换月成交。回撤为含浮动的累计收益峰值差（百分点），与下方仅已完成参考交易统计不同。六组合均使用同一历史截止快照。</p><p>截止快照 {{ result.as_of }}；期末参考估值也计入交易次数和胜率。{{ result.formula_version }}</p></details>
    </template>
    <p v-if="!chart" class="ai-disclaimer">历史页面参考收益。费用、滑点和涨跌停限制未计入。采纳推荐仅切换图表策略与周期。</p>
    <template #footer>
      <div class="ai-actions"><button type="button" class="ai-ghost" @click="emit('close')">知道了</button><button type="button" class="ai-primary" :disabled="historical || loading || !(best || runBest)" @click="adopt">采纳推荐</button></div>
    </template>
  </NewowDetailDialog>
</template>
<style scoped>
.ai-four-step {
  padding: 14px;
  border: 1px solid var(--gy-border);
  border-radius: 12px;
  background: var(--gy-newow-dialog-inset);
}
.ai-four-step h3 { margin: 0; font-size: 14px; }
.ai-four-step h3 span { display: inline-block; margin-left: 5px; padding: 0 5px; border-radius: 4px; background: var(--gy-bg-elevated); color: var(--gy-text-muted); font-size: 11px; font-weight: 500; }
.ai-four-step-flow {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 3px 18px;
  margin: 8px 0 0;
  padding-left: 18px;
  color: var(--gy-text-muted);
  font-size: 12px;
  line-height: 1.55;
}
.ai-four-step-flow li::marker { color: var(--gy-ai-emphasis); font-weight: 650; }
.ai-four-step p { margin: 8px 0 0; color: var(--gy-text-muted); font-size: 12px; line-height: 1.6; }
.ai-win-rate { margin-top: 8px; color: var(--gy-text-muted); font-size: 12px; }
.ai-win-rate strong { color: var(--gy-ai-emphasis); font-size: 27px; line-height: 1.15; }
.ai-four-step-metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 16px; margin: 10px 0; }
.ai-four-step-metrics dt { color: var(--gy-text-muted); font-size: 11px; }
.ai-four-step-metrics dd { margin: 2px 0 0; font-size: 14px; font-weight: 650; }
.ai-four-step .ai-baseline { border-top: 1px solid var(--gy-border); padding-top: 8px; }
.ai-baseline b { color: var(--gy-ai-emphasis); }
.ai-subtitle { margin: 0; font-size: 12px; color: var(--gy-text-muted); line-height: 1.5; }
.ai-toolbar { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }.ai-refresh { padding:7px 16px; border:1px solid var(--gy-border); border-radius:10px; font-size:13px; font-weight:600; background:var(--gy-bg-elevated); color:var(--gy-text-primary); cursor:pointer; }
.ai-banner { border-radius:14px; padding:12px 14px; margin-bottom:12px; background:color-mix(in srgb, var(--gy-ai-emphasis) 11%, var(--gy-newow-dialog-inset)); border:1px solid var(--gy-border); border-inline-start:3px solid var(--gy-ai-emphasis); }
.ai-banner-title { font-size:12px; font-weight:700; color:var(--gy-ai-emphasis); margin-bottom:4px; }.ai-banner-main { font-size:15px; font-weight:700; line-height:1.5; }.ai-banner-main strong,.ai-reason b { color:var(--gy-ai-emphasis); }.ai-reason { font-size:12px; margin-top:4px; line-height:1.55; color:var(--gy-text-muted); }
.ai-group { margin-bottom:12px; }
.reference-comparison { overflow:auto; margin:12px 0; }
.reference-comparison table { border-collapse:collapse; width:100%; font-size:12px; font-variant-numeric:tabular-nums; }
.reference-comparison th, .reference-comparison td { padding:8px; text-align:right; border-bottom:1px solid var(--gy-border); white-space:nowrap; }
.reference-comparison th:first-child, .reference-comparison td:nth-child(2) { text-align:left; }
.reference-comparison thead { color:var(--gy-text-muted); background:var(--gy-bg-elevated); }
.reference-comparison summary { cursor:pointer; }
.ai-rank-row { display:flex; align-items:center; gap:8px; font-size:12px; padding:7px 10px; border-radius:8px; }.ai-rank-row:nth-child(odd) { background:var(--gy-bg-elevated); }.ai-rank-number { width:14px; text-align:center; font-weight:800; color:var(--gy-text-muted); }.ai-rank-name { flex:1; font-weight:600; }.ai-rank-row b { color:var(--gy-text-muted); }.ai-rank-row.top b,.ai-rank-row.top .ai-rank-number { color:#ff6b35; }.ai-rank-name small { color:#ff9500; font-weight:400; font-size:10px; }
.ai-method { font-size:12px; color:var(--gy-text-muted); margin:12px 0; line-height:1.6; }.ai-method summary { cursor:pointer; }.ai-disclaimer { font-size:12px; color:var(--gy-text-muted); line-height:1.6; text-align:center; padding-top:10px; border-top:1px solid var(--gy-border); margin:6px 0 0; }.ai-actions { display:flex; gap:10px; width:100%; }.ai-actions button { flex:1; padding:10px 0; border:0; border-radius:var(--gy-radius-md); font-size:14px; cursor:pointer; font-weight:600; min-height:44px; }.ai-actions button.ai-ghost { background:var(--gy-bg-elevated); color:var(--gy-text-primary); border:1px solid var(--gy-border-strong); }.ai-actions button.ai-primary { background:var(--gy-accent); color:var(--gy-text-on-accent); }
.ai-actions button.ai-primary:hover:not(:disabled) { background:var(--gy-accent-hover); }
.ai-actions button.ai-primary:active:not(:disabled) { background:var(--gy-accent-pressed); }
.ai-refresh:hover:not(:disabled), .ai-actions button.ai-ghost:hover { background:var(--gy-bg-hover); }
button:disabled { opacity:.45; cursor:default; }button:focus-visible { outline:2px solid var(--gy-border-focus); outline-offset:2px; }
.ai-loading { text-align:center; padding:18px; color:var(--gy-text-muted); font-size:13px; }.ai-spinner { display:block; width:20px; height:20px; border:3px solid var(--gy-border); border-top-color:var(--gy-accent); border-radius:50%; margin:0 auto 8px; animation:ai-spin .8s linear infinite; }.ai-error { background:#37272d; color:#ffb7b1; border:1px solid #734651; border-radius:12px; padding:10px 14px; font-size:12px; }@keyframes ai-spin { to { transform:rotate(360deg); } }@media(prefers-reduced-motion:reduce) { .ai-spinner { animation:none; } }
</style>
