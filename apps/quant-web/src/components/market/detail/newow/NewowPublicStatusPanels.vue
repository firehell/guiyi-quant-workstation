<script setup lang="ts">
import { computed, ref } from 'vue'
import { guardedDecision, type ChartStudy } from '@/utils/newowChartStudy'
import { readNewowBasis } from '@/utils/newowDecisionPreferences'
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
const dual = computed(() => props.strategy === 'dual_fusion' || props.strategy === 'dual')
const recommendation = computed(() => {
  if (!props.workstation || (dual.value && (!props.dominantReady || props.dominantAsOf !== props.chart?.meta.as_of))) return null
  return guardedDecision(props.chart, props.decision, dual.value ? 'dual' : props.strategy, basis.value, props.dominant ?? null, props.study ?? null)
})
const floating = computed(() => {
  const change = props.study?.entry?.mark_change_pct
  return change == null ? null : Number(change).toFixed(2)
})
const facts = useNewowPublicTradeFacts({
  chart: () => props.chart,
  observationAt: () => props.observationAt ?? null,
  liveObservation: () => props.liveObservation === true,
  decision: () => props.decision,
  kind: () => props.strategy === 'trend' ? 'trend' : props.strategy === 'oscillation' || isExperiment.value ? 'osc' : null,
  get latestTrade() {
    if (isExperiment.value) return () => props.experimentTrade
    const study = props.study
    if (!study) return props.workstation ? () => undefined : undefined
    return () => ({ holding: !!study.entry, buyPrice: study.entry ? Number(study.entry.entry_reference_price) : null,
      markChangePct: study.entry?.mark_change_pct ?? null })
  },
})
</script>

<template>
  <NewowLevelCard :workstation="workstation" :checking="checking" :decision="decision" :as-of="chart?.meta.as_of ?? ''" :strategy="strategy" :owner="owner"
    :dominant="dominant" :dominant-ready="dominantReady" :dominant-as-of="dominantAsOf" />
  <section v-if="workstation" class="strategy-status">
    <h3>{{ strategyLabel }}操盘提醒</h3>
    <NewowPublicTradeStateCard v-if="facts" :facts="facts" separate-mark />
    <template v-else-if="study">
      <p>{{ study.frequency }} · {{ study.entry ? '参考持仓' : '参考空仓' }} · {{ formatBeijingInstant(study.bar_end) }}</p>
      <p v-if="dual && dominantReady && dominant">主导策略 · {{ dominant === 'trend' ? '趋势' : '震荡' }}</p>
      <p v-if="mainRiseState">{{ mainRiseState.label }}{{ chart?.value?.reduce_ends?.includes(chart.value.bars.at(-1)!.bar_end) ? ' · J 减仓提示（不改变参考仓位）' : '' }}</p>
    </template>
    <p v-else-if="mainRiseState">已完成周期 · {{ mainRiseState.label }}<br><small>{{ mainRiseState.cutoff }}</small></p>
    <p v-else-if="dominantReady && dominant">已核验主导策略 · {{ dominant === 'trend' ? '趋势' : '震荡' }}</p>
    <p v-else>{{ checking ? '正在核验当前策略状态…' : '当前策略与周期暂无已核验的操盘提醒' }}</p>
    <p v-if="study?.entry">
      {{ label(study.entry.entry_source) }}
      建仓 {{ study.entry.entry_reference_price }} · {{ formatBeijingInstant(study.entry.entry_bar_end) }}
      <span v-if="floating !== null"> · 末根浮动 {{ floating }}%</span>
    </p>
    <p v-if="study" :title="study.page_version">
      普通页面估算 {{ study.ordinary ? study.ordinary.cumReturn + '% · ' + study.ordinary.tradeCount + ' 笔' : '暂无样本' }}
      <br><small>{{ study.since }} 至 {{ study.through }} · 零成本，非成交</small>
    </p>
    <details v-if="study?.closed.length" :key="study.strategy + study.bar_end + study.physical_contract">
      <summary>区间内建仓且已清仓的参考记录 · {{ study.closed.length }} 笔</summary>
      <div class="reference-list">
        <p v-for="row in study.closed" :key="row.reference_trade_id">
          <strong>{{ row.physical_contract }} · {{ Number(row.reference_return_pct).toFixed(2) }}%</strong>
          <br>{{ formatBeijingInstant(row.entry_bar_end) }} {{ label(row.entry_source) }}建仓 {{ row.entry_reference_price }}
          <br>{{ formatBeijingInstant(row.exit_bar_end) }} {{ label(row.exit_source) }}清仓 {{ row.exit_reference_price }}
        </p>
      </div>
    </details>
  </section>
  <NewowPublicTradeStateCard v-else-if="facts" :facts="facts" />
  <section v-if="workstation && strategy !== 'main_rise'" class="strategy-status" data-testid="newow-guard">
    <h3>综合决策 · {{ recommendation?.action ?? '待核验' }}</h3>
    <select v-model="basis" aria-label="综合决策口径">
      <option value="week">周线定向 · 日线执行</option>
      <option value="day">日线定向 · 60分钟执行</option>
    </select>
    <p v-if="recommendation">{{ recommendation.reason }}</p>
    <p v-else>{{ checking ? '核验中' : '同一截止的策略依据不足' }}</p>
    <small>页面解释 · 回看标记可能重绘，不改变参考交易</small>
  </section>
</template>

<style scoped>
.reference-list { max-height: 15rem; overflow: auto; overflow-wrap: anywhere; }
.reference-list p { border-top: 1px solid var(--gy-border); padding-block: 5px; }
summary { cursor: pointer; font-size: 12px; }
</style>
