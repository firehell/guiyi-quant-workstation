<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { guardedDecision, type ChartStudy } from '@/utils/newowChartStudy'
import { changeCondition, decisionAnchor, decisionEvidence } from '@/utils/newowDecisionInsight'
import { decisionDisplay, decisionResonanceReason, decisionMismatchReason, decisionFactState, decisionFactAge } from '@/utils/newowDecisionV2Presentation'
import { readNewowBasis, saveNewowBasis } from '@/utils/newowDecisionPreferences'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import type { NewowProductSectionResponse } from '@/types/newowProduct'
import type { NewowDecisionV2 } from '@/types/newowDecisionV2'
import { useNewowPublicTradeFacts } from '@/composables/useNewowPublicTradeFacts'
import NewowLevelCard from './NewowLevelCard.vue'
import NewowPublicTradeStateCard from './NewowPublicTradeStateCard.vue'

const props = defineProps<{
  chart: NewowProductSectionResponse<'chart'> | null
  workstation?: boolean
  study?: ChartStudy | null
  checking?: boolean
  decision: NewowDecisionV2 | null
  strategy: string
  dominant?: 'trend' | 'oscillation' | null
  mainRiseState?: { label: string; cutoff: string } | null
  dominantReady?: boolean
  observationAt?: string | null
  liveObservation?: boolean
  experimentTrade?: { holding: boolean; buyPrice: number | null }
  dominantAsOf?: string
}>()
const owner = computed(() => {
  const chart = props.chart
  if (!chart) return null
  const bar = chart.value?.bars.at(-1)
  return bar?.completed && bar.observation_eligible ? {
    physicalContract: bar.physical_contract, segmentId: bar.segment_id,
    calculationSegmentId: bar.calculation_segment_id, frequency: chart.meta.identity.frequency,
  } : null
})
const label = (key: string) => ({ trend: '趋势', oscillation: '震荡', dual_fusion: '双策略', main_rise: '主升浪' }[key] ?? '策略')
const strategyLabel = computed(() => label(props.strategy))
const isExperiment = computed(() => /^osc-test(?:[2-5])?$/.test(props.strategy))
const basis = ref(readNewowBasis())
watch(basis, saveNewowBasis)
const anchor = computed(() => decisionAnchor(props.study, props.decision))
const evidence = computed(() => decisionEvidence(props.chart))
const view = computed(() => props.decision ? decisionDisplay(props.decision.cdv2) : null)
const mainBackground = computed(() => props.strategy === 'main_rise' && !!props.decision?.main_rise_facts?.length)
const dual = computed(() => props.strategy === 'dual_fusion' || props.strategy === 'dual')
const recommendation = computed(() => {
  if (!props.workstation || (dual.value && (!props.dominantReady || props.dominantAsOf !== props.chart?.meta.as_of))) return null
  return guardedDecision(props.chart, props.decision, dual.value ? 'dual' : props.strategy, basis.value, props.dominant ?? null, props.study ?? null)
})
const account = computed(() => props.study?.account?.status === 'unverified' ? null : props.study?.account)
const holding = computed(() => account.value?.status === 'ready' ? account.value.opened : null)
const percent = (fraction: string) => (Number(fraction) * 100).toFixed(2) + '%'
const facts = useNewowPublicTradeFacts({
  chart: () => props.chart,
  observationAt: () => props.observationAt ?? null,
  liveObservation: () => props.liveObservation === true,
  decision: () => props.decision,
  kind: () => props.strategy === 'trend' ? 'trend' : props.strategy === 'oscillation' || isExperiment.value ? 'osc' : null,
  get latestTrade() {
    if (!props.workstation) return isExperiment.value ? () => props.experimentTrade : undefined
    return () => account.value?.status === 'ready' ? {
      holding: !!holding.value, buyPrice: holding.value ? Number(holding.value.entry.price) : null, markChangePct: null,
    } : undefined
  },
})
</script>

<template>
  <NewowLevelCard :workstation="workstation" :checking="checking" :decision="decision" :as-of="chart?.meta.as_of ?? ''" :strategy="strategy" :owner="owner"
    :dominant="dominant" :dominant-ready="dominantReady" :dominant-as-of="dominantAsOf" />
  <section v-if="workstation" class="strategy-status">
    <h3>{{ strategyLabel }}操盘提醒</h3>
    <NewowPublicTradeStateCard v-if="facts" :facts="facts" separate-mark />
    <p v-else-if="mainRiseState">已完成周期 · {{ mainRiseState.label }}<br><small>{{ mainRiseState.cutoff }}</small></p>
    <p v-else-if="dominantReady && dominant">已核验主导策略 · {{ dominant === 'trend' ? '趋势' : '震荡' }}</p>
    <p v-else>{{ checking ? '正在核验当前策略状态…' : '当前策略与周期暂无已核验的操盘提醒' }}</p>
    <details v-if="evidence.caution.length" class="reference-list">
      <summary>小心 · {{ ({ tentative: '暂定', confirmed: '已确认', invalidated: '已失效' })[evidence.caution[0]!.display_state] }} · {{ evidence.caution[0]!.peak_day }}</summary>
      <p v-for="event in evidence.caution" :key="event.event_id">
        峰位 {{ event.peak_day }} · 标记锚点距今 {{ event.age_bars }} 根
        <br>首见 {{ formatBeijingInstant(event.first_visible_at) }}
        <br>{{ event.invalidated_at ? '失效 ' + formatBeijingInstant(event.invalidated_at) : event.confirmed_at ? '确认 ' + formatBeijingInstant(event.confirmed_at) : '暂定，可重绘' }}
      </p>
      <small>已完成线状态，独立于否决用的回看峰。</small>
    </details>
    <p v-if="study?.account?.status === 'unverified'" role="status">回测身份或成交明细未核验，仓位未知。</p>
    <template v-else-if="account">
      <p v-if="account.status === 'outside_window'">图表截止不在回测交易日内，当前仓位未知。</p>
      <p v-else-if="account.status === 'contract_mismatch'">物理合约与回测不符，不跨合约延用仓位。</p>
      <p v-else><strong>{{ account.frequency }} 回测 · {{ holding ? '持多 ' + holding.quantity + ' 手' : '空仓' }}</strong>
        · {{ study?.physical_contract }} · 截至 {{ formatBeijingInstant(study!.bar_end) }}</p>
      <p v-if="account.opened">
        {{ holding ? '回测开仓' : '历史回测未平仓' }} · {{ account.opened.contract }} · {{ account.opened.entry.price }}
        <br>{{ formatBeijingInstant(account.opened.entry.at) }} · 手续费 {{ account.opened.fees }} 元
        <template v-if="account.opened.marked_at"><br>结算未实现盈亏 {{ account.opened.unrealized_pnl }} 元 · {{ formatBeijingInstant(account.opened.marked_at) }}</template>
      </p>
      <p v-if="account.summary">回测净收益率 <b>{{ percent(account.summary.net_return) }}</b> · 最大回撤 {{ percent(account.summary.max_drawdown) }}
        <br>结算截至 {{ formatBeijingInstant(account.summary.settled_at) }}</p>
      <p v-else>图表截止前尚无完整回测结算汇总。</p>
      <details :key="account.result_digest + study!.bar_end">
        <summary>回测已平仓 · {{ account.closed.length }} 笔</summary>
        <div class="reference-list">
          <p v-for="row in account.closed" :key="row.contract + row.trade_id">
            <strong>{{ row.contract }} · {{ row.quantity }} 手 · 净盈亏 {{ row.net_pnl }} 元</strong>
            <br>{{ formatBeijingInstant(row.entry.at) }} 开 {{ row.entry.price }}
            <br>{{ formatBeijingInstant(row.exit!.at) }} 平 {{ row.exit!.price }}
            <br>手续费 {{ row.fees }} 元
          </p>
        </div>
      </details>
      <details class="run-source">
        <summary>回测依据 · {{ account.run_id.slice(0, 10) }}</summary>
        {{ account.since }} 至 {{ account.through }} · {{ account.source }} · {{ account.run_id }}
        <br>初始资金 {{ account.initial_capital }} 元 · 手续费倍率 {{ account.commission_multiplier }} · 滑点 {{ account.slippage_ticks }} 跳
        <br>{{ account.formula_version }} · {{ account.profile_id }}
        <br>输入 {{ account.input_sha256 }}<br>结果 {{ account.result_digest }}
      </details>
    </template>
  </section>
  <NewowPublicTradeStateCard v-else-if="facts" :facts="facts" />
  <section v-if="workstation" class="strategy-status" data-testid="newow-guard">
    <h3>综合决策 · {{ mainBackground ? '趋势与震荡背景' : recommendation?.action ?? '待核验' }}</h3>
    <select v-if="strategy !== 'main_rise'" v-model="basis" aria-label="综合决策口径">
      <option value="week">周线定向 · 日线执行</option>
      <option value="day">日线定向 · 60分钟执行</option>
    </select>
    <template v-if="(recommendation || mainBackground) && decision && view">
      <p v-if="recommendation" :class="{ warning: 'guard' in recommendation }">{{ recommendation.reason }}</p>
      <p v-else>{{ view.direction.text }} 仅作背景，主升浪独立判断。</p>
      <p v-if="anchor" :class="anchor.label === '目标' ? 'target' : 'absorb'">
        {{ anchor.label }}参考 <b>{{ anchor.source.display_value }}</b> · {{ anchor.source.frequency }}
        <small v-if="anchor.source.support_cap_applied"> 已按现价封顶</small>
      </p>
      <p v-else>参考锚点待核验</p>
      <p>改变条件 · {{ recommendation ? changeCondition(recommendation) : '主升浪按本周期已完成动作更新，J 提示不改变回测仓位' }}</p>
      <details class="explain">
        <summary>展开依据 · {{ recommendation?.basisName ?? '主升浪与跨策略背景' }}</summary>
        <h4>局面定性</h4>
        <p>{{ recommendation?.stance.label === '谨慎持仓' ? '底仓观望' : recommendation?.stance.label ?? '背景评分' }} · {{ view.resonance.name }} · {{ view.tier.label }}</p>
        <h4>判定依据</h4>
        <p v-for="fact in recommendation ? [recommendation.directionFact, recommendation.executionFact] : decision.main_rise_facts" :key="fact.role">
          {{ fact.frequency }} {{ decisionFactState(fact) }} · {{ decisionFactAge(fact) }}
          <template v-if="fact.last_signal"><br>{{ fact.last_signal.kind === 'BUILD' ? '建仓信号' : '清仓信号' }} · {{ formatBeijingInstant(fact.last_signal.bar_end) }}</template>
        </p>
        <h4>执行方案</h4>
        <p v-if="recommendation">页面提示 {{ recommendation.action }} · {{ recommendation.strengthText }}</p>
        <p v-else>主升浪 · {{ mainRiseState?.label ?? '自身状态待核验' }}，跨策略评分不生成建清仓动作。</p>
        <p v-if="recommendation?.conflict">{{ recommendation.dirFull }}与{{ recommendation.execFull }}分歧，不改写回测成交。</p>
        <h4>风险与例外</h4>
        <p v-if="mainBackground">主升浪不套用趋势或震荡的建仓否决。</p>
        <p v-else-if="recommendation && 'guard' in recommendation" class="warning">建仓否决生效 · {{ recommendation.reason }}</p>
        <p v-else>{{ study?.risk_hits ? '本次未触发建仓否决' : '风险窗口未就绪' }}</p>
        <p v-for="hit in study?.risk_hits" :key="hit.label">{{ hit.label }} · {{ hit.day }} · {{ hit.ago }} 根前</p>
        <p v-if="recommendation">逃顶近 6 根，或小心近 6 根且 J 减仓近 4 根，仅否决建仓提示。</p>
        <h4>辅助参考</h4>
        <p>综合评分 {{ decision.cdv2.total }} · {{ view.scores.map(s => s.label + ' ' + (s.value ?? '—')).join(' / ') }}</p>
        <p>额外调整 {{ decision.cdv2.cert_extra }} 分 · 小心 {{ decision.cdv2.deductions.care ?? '—' }} / J 减仓 {{ decision.cdv2.deductions.j_reduce ?? '—' }} / 暂定 {{ decision.cdv2.deductions.tent ?? '—' }}。总分限于 0 至 100，独立于建仓否决。</p>
        <p>当前周期量比 {{ evidence.volumeRatio ?? '—' }}（相对前 5 根均量） · 波动率 {{ view.volatility ? view.volatility.value + '%' : '—' }}</p>
        <p>{{ decisionResonanceReason(decision.cdv2) }}</p>
        <p v-if="decision.cdv2.mismatch">{{ decisionMismatchReason(decision.cdv2) }}</p>
        <p v-if="decision.cdv2.missing_roles.length">部分周期缺失，缺值不视为空仓。</p>
      </details>
    </template>
    <p v-else>{{ checking ? '核验中' : '同一截止的策略依据不足' }}</p>
    <small>页面解释 · 回看标记可能重绘，不改变回测成交</small>
  </section>
</template>

<style scoped>
.run-source { overflow-wrap:anywhere; }
.reference-list { max-height: 15rem; overflow: auto; overflow-wrap: anywhere; }
.reference-list p { border-top: 1px solid var(--gy-border); padding-block: 5px; }
.explain h4 { margin:7px 0 2px; font-size:12px; }
.explain { max-height:22rem; overflow:auto; }
.warning { color:var(--gy-status-warning); }
.absorb { color:#cc493d; }
.target { color:#218474; }
summary { cursor: pointer; font-size: 12px; }
</style>
