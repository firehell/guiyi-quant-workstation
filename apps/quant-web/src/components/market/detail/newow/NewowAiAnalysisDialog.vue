<script setup lang="ts">
import { formatDisplayNumber } from '@/utils/marketDisplay'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import NewowDetailDialog from './NewowDetailDialog.vue'
import { getNewowAiAnalysis, type AiAnalysis, type AiCombo } from '@/api/newowAiAnalysis'
const props = defineProps<{ open: boolean; product: string; asOf: string | null; identityKey: string }>()
const emit = defineEmits<{ close: []; adopt: [combo: AiCombo] }>()
const result = ref<AiAnalysis | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
let generation = 0
let pending: AbortController | null = null
const groups = [{ strategy: 'oscillation', name: '震荡策略', description: '吸筹—拉高' }, { strategy: 'trend', name: '趋势策略', description: '黄蓝带趋势' }] as const
const periods = [{ frequency: '1w', name: '周线' }, { frequency: '1d', name: '日线' }, { frequency: '60m', name: '60分钟' }] as const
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
const strategyName = (c: AiCombo) => c.strategy === 'trend' ? '趋势策略' : '震荡策略'
const periodName = (c: AiCombo) => c.frequency === '1w' ? '周线' : c.frequency === '1d' ? '日线' : '60分钟'
const signed = (v: string) => `${Number(v) >= 0 ? '+' : '−'}${Math.abs(Number(v)).toFixed(2)}%`
function combo(strategy: string, frequency: string) { return result.value?.combos.find(c => c.strategy === strategy && c.frequency === frequency) }
function stop() { ++generation; pending?.abort(); pending = null; loading.value = false; result.value = null; error.value = null }
async function run() {
  stop()
  if (!props.open) return
  if (!props.asOf) { error.value = '当前行情快照尚未就绪，请待图表加载完成后重试。'; return }
  const current = generation
  pending = new AbortController(); loading.value = true
  try {
    const value = await getNewowAiAnalysis(props.product, props.asOf, { signal: pending.signal })
    if (current === generation && props.open) result.value = value
  } catch (failure) {
    if (current === generation && props.open) error.value = failure instanceof Error && failure.message === 'NEWOW_RESOURCE_BUSY'
      ? '图表或融合参考仍在计算，请稍后点击“重新回测”。'
      : '分析数据暂不可用，请重新回测。行情质量或身份未确认时不生成推荐。'
  } finally { if (current === generation) { loading.value = false; pending = null } }
}
function adopt() { if (!loading.value && best.value && props.open) emit('adopt', best.value) }
watch(() => [props.open, props.product, props.asOf, props.identityKey] as const, () => {
  if (props.open) void run(); else stop()
}, { immediate: true })
onBeforeUnmount(stop)
</script>
<template>
  <NewowDetailDialog :open="open" title="AI策略分析推荐" :identity-key="identityKey" variant="ai-analysis" @close="emit('close')">
    <div class="ai-toolbar">
      <p class="ai-subtitle">震荡与趋势策略<br>周线 / 日线 / 60 分钟历史回测</p>
      <button type="button" class="ai-refresh" :disabled="loading" @click="run">重新回测</button>
    </div>
    <div v-if="loading" class="ai-loading" role="status"><span class="ai-spinner" />正在回测 2 策略 × 3 周期…</div>
    <p v-else-if="error" class="ai-error" role="alert">{{ error }}</p>
    <template v-else-if="result">
      <div v-if="best?.summary" class="ai-banner">
        <div class="ai-banner-title">综合评分推荐</div>
        <div class="ai-banner-main">建议采用 <strong>{{ strategyName(best) }} · {{ periodName(best) }}</strong></div>
        <div class="ai-reason">理由：累计收益 <b>{{ signed(best.summary.cumulative_return) }}</b>；六组合综合评分优先推荐（同分比较交易数）；胜率 <b>{{ formatDisplayNumber(best.summary.win_rate) }}%</b>；最大回撤 <b>{{ Number(best.summary.max_drawdown).toFixed(2) }}%</b>。<span v-if="best.confidence === 'mid'">样本较少，请谨慎参考。</span></div>
      </div>
      <p v-else class="ai-error" role="status">有效交易样本不足 3 次，暂不推荐策略。</p>
      <section v-if="result.four_step" class="ai-group ai-four-step" aria-label="双策略四步法回测">
        <h3>双策略四步法回测 <span>日线</span><span>底仓 50%</span></h3>
        <template v-if="result.four_step.summary">
          <ol class="ai-four-step-flow">
            <li>震荡信号开半仓</li>
            <li>趋势信号加至满仓</li>
            <li>震荡清仓时全平</li>
            <li>趋势清仓也全平</li>
          </ol>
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
            任一清仓信号先到，即结束持仓。其中 <b>{{ result.four_step.summary.trend_exit_count }}</b> 笔由趋势信号结束，两组均采用该退出规则。
          </p>
          <p>{{ result.four_step.since }} 至 {{ result.four_step.through }}。半仓开、趋势加至满仓，期末按段估值，零费用和滑点。</p>
        </template>
        <p v-else role="status">{{ result.four_step.reason_code === 'NEWOW_FOUR_STEP_NO_ENTRIES' ? '当前日线窗口未出现四步法建仓。' : '当前日线样本不足或不可用。' }}</p>
      </section>
      <section v-for="group in groups" :key="group.strategy" class="ai-group">
        <div class="ai-group-head"><span class="ai-tag" :class="group.strategy">{{ group.name }}</span><span class="ai-description">{{ group.description }}</span></div>
        <div class="ai-grid">
          <div v-for="period in periods" :key="period.frequency" class="ai-cell" :class="{ best: combo(group.strategy, period.frequency)?.is_best }">
            <span v-if="combo(group.strategy, period.frequency)?.is_best" class="ai-best-flag">推荐</span>
            <div class="ai-period">{{ period.name }}</div>
            <template v-if="combo(group.strategy, period.frequency)?.summary">
              <div class="ai-metric"><span>累计收益</span><b :class="Number(combo(group.strategy, period.frequency)!.summary!.cumulative_return) >= 0 ? 'up' : 'down'">{{ signed(combo(group.strategy, period.frequency)!.summary!.cumulative_return) }}</b></div>
              <div class="ai-metric"><span>胜率</span><b>{{ formatDisplayNumber(combo(group.strategy, period.frequency)!.summary!.win_rate) }}%</b></div>
              <div class="ai-metric"><span>最大回撤</span><b class="drawdown">{{ Number(combo(group.strategy, period.frequency)!.summary!.max_drawdown).toFixed(2) }}%</b></div>
              <div class="ai-metric"><span>交易</span><b>{{ combo(group.strategy, period.frequency)!.summary!.trade_count }}次</b></div>
              <details class="ai-sample"><summary>样本详情</summary><p>含 {{ combo(group.strategy, period.frequency)!.summary!.terminal_valuation_count }} 次段末参考估值</p><p>{{ combo(group.strategy, period.frequency)?.since }} 至 {{ combo(group.strategy, period.frequency)?.through ?? '—' }}</p></details>
            </template>
            <p v-else class="ai-unavailable">数据或预热不足<br>暂不可用</p>
          </div>
        </div>
      </section>
      <div class="ai-ranks" aria-label="综合评分排行">
        <div v-for="(item, index) in ranked" :key="`${item.strategy}:${item.frequency}`" class="ai-rank-row" :class="{ top: item.is_best }">
          <span class="ai-rank-number">{{ index + 1 }}</span><span class="ai-rank-name">{{ strategyName(item) }} · {{ periodName(item) }}<small v-if="item.score === null"> 样本不足</small></span><b>{{ item.score === null ? '—' : (Number(item.score) * 100).toFixed(2) }}</b>
        </div>
      </div>
      <details class="ai-method"><summary>评分与统计口径</summary><p>累计收益、收益回撤比、胜率分别归一化后按 40% / 35% / 25% 加权。至少 3 次交易参与排名；不足 10 次评分乘 0.85；推荐同分时交易数较多者优先。</p><p>按物理合约及质量段分别预热和回看，段末按收盘价参考估值；不跨合约配对，不代表清仓或换月成交。回撤为含浮动的累计收益峰值差（百分点），与下方仅已完成参考交易统计不同。六组合均使用同一历史截止快照。</p><p>截止快照 {{ result.as_of }}；期末参考估值也计入交易次数和胜率。{{ result.formula_version }}</p></details>
    </template>
    <p class="ai-disclaimer">历史页面参考收益。费用、滑点和涨跌停限制未计入。采纳推荐仅切换图表策略与周期。</p>
    <template #footer>
      <div class="ai-actions"><button type="button" class="ai-ghost" @click="emit('close')">知道了</button><button type="button" class="ai-primary" :disabled="loading || !best" @click="adopt">采纳推荐</button></div>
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
.ai-group { margin-bottom:12px; }.ai-group-head { display:flex; align-items:center; gap:8px; margin-bottom:8px; }.ai-tag { font-size:12px; font-weight:700; padding:3px 10px; border-radius:12px; }.ai-tag.oscillation { background:#ff6b351f; color:#ff6b35; border:1px solid #ff6b354d; }.ai-tag.trend { background:#007aff1f; color:var(--gy-accent); border:1px solid #007aff4d; }.ai-description { font-size:12px; color:var(--gy-text-muted); }
.ai-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:8px; }.ai-cell { min-width:0; background:var(--gy-bg-elevated); border:1px solid var(--gy-border); border-radius:14px; padding:10px 8px; position:relative; }.ai-cell.best { border-color:var(--gy-ai-emphasis); }.ai-period { font-size:12px; font-weight:700; text-align:center; margin-bottom:7px; }.ai-metric { display:flex; justify-content:space-between; gap:2px 4px; font-size:12px; line-height:1.65; flex-wrap:wrap; }.ai-metric span { color:var(--gy-text-muted); flex:1; min-width:0; overflow-wrap:anywhere; }.ai-metric b { margin-left:auto; white-space:nowrap; font-variant-numeric:tabular-nums; }.ai-sample summary { cursor:pointer; }.ai-sample p { margin:4px 0 0; }.up { color:#ff746b; }.down { color:#34c759; }.drawdown { color:#ff9500; }.ai-best-flag { position:absolute; top:-9px; left:50%; transform:translateX(-50%); background:var(--gy-ai-emphasis); color:var(--gy-bg-panel); font-size:10px; font-weight:700; padding:2px 8px; border-radius:10px; }
.ai-window,.ai-sample { margin:5px 0 0; font-size:10px; color:var(--gy-text-muted); line-height:1.5; }.ai-unavailable { font-size:12px; color:var(--gy-text-muted); text-align:center; }.ai-rank-row { display:flex; align-items:center; gap:8px; font-size:12px; padding:7px 10px; border-radius:8px; }.ai-rank-row:nth-child(odd) { background:var(--gy-bg-elevated); }.ai-rank-number { width:14px; text-align:center; font-weight:800; color:var(--gy-text-muted); }.ai-rank-name { flex:1; font-weight:600; }.ai-rank-row b { color:var(--gy-text-muted); }.ai-rank-row.top b,.ai-rank-row.top .ai-rank-number { color:#ff6b35; }.ai-rank-name small { color:#ff9500; font-weight:400; font-size:10px; }
.ai-method { font-size:12px; color:var(--gy-text-muted); margin:12px 0; line-height:1.6; }.ai-method summary { cursor:pointer; }.ai-disclaimer { font-size:12px; color:var(--gy-text-muted); line-height:1.6; text-align:center; padding-top:10px; border-top:1px solid var(--gy-border); margin:6px 0 0; }.ai-actions { display:flex; gap:10px; width:100%; }.ai-actions button { flex:1; padding:10px 0; border:0; border-radius:var(--gy-radius-md); font-size:14px; cursor:pointer; font-weight:600; min-height:44px; }.ai-actions button.ai-ghost { background:var(--gy-bg-elevated); color:var(--gy-text-primary); border:1px solid var(--gy-border-strong); }.ai-actions button.ai-primary { background:var(--gy-accent); color:var(--gy-text-on-accent); }
.ai-actions button.ai-primary:hover:not(:disabled) { background:var(--gy-accent-hover); }
.ai-actions button.ai-primary:active:not(:disabled) { background:var(--gy-accent-pressed); }
.ai-refresh:hover:not(:disabled), .ai-actions button.ai-ghost:hover { background:var(--gy-bg-hover); }
button:disabled { opacity:.45; cursor:default; }button:focus-visible { outline:2px solid var(--gy-border-focus); outline-offset:2px; }
.ai-loading { text-align:center; padding:18px; color:var(--gy-text-muted); font-size:13px; }.ai-spinner { display:block; width:20px; height:20px; border:3px solid var(--gy-border); border-top-color:var(--gy-accent); border-radius:50%; margin:0 auto 8px; animation:ai-spin .8s linear infinite; }.ai-error { background:#37272d; color:#ffb7b1; border:1px solid #734651; border-radius:12px; padding:10px 14px; font-size:12px; }@keyframes ai-spin { to { transform:rotate(360deg); } }@media(prefers-reduced-motion:reduce) { .ai-spinner { animation:none; } }
</style>
