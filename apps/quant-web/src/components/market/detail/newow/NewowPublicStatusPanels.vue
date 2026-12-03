<script setup lang="ts">
import { computed } from 'vue'
import type { NewowProductSectionResponse } from '@/types/newowProduct'
import type { NewowDecisionV2 } from '@/types/newowDecisionV2'
import { useNewowPublicTradeFacts } from '@/composables/useNewowPublicTradeFacts'
import NewowLevelCard from './NewowLevelCard.vue'
import NewowPublicTradeStateCard from './NewowPublicTradeStateCard.vue'

const props = defineProps<{
  chart: NewowProductSectionResponse<'chart'> | null
  workstation?: boolean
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
const strategyLabel = computed(() => ({ trend: '趋势', oscillation: '震荡', dual_fusion: '双策略', main_rise: '主升浪' }[props.strategy] ?? '策略'))
const isExperiment = computed(() => /^osc-test(?:[2-5])?$/.test(props.strategy))
const facts = useNewowPublicTradeFacts({
  chart: () => props.chart,
  observationAt: () => props.observationAt ?? null,
  liveObservation: () => props.liveObservation === true,
  decision: () => props.decision,
  kind: () => props.strategy === 'trend' ? 'trend' : props.strategy === 'oscillation' || isExperiment.value ? 'osc' : null,
  get latestTrade() { return isExperiment.value ? () => props.experimentTrade : undefined },
})
</script>

<template>
  <NewowLevelCard :workstation="workstation" :checking="checking" :decision="decision" :as-of="chart?.meta.as_of ?? ''" :strategy="strategy" :owner="owner"
    :dominant="dominant" :dominant-ready="dominantReady" :dominant-as-of="dominantAsOf" />
  <section v-if="workstation" class="strategy-status">
    <h3>{{ strategyLabel }}操盘提醒</h3>
    <NewowPublicTradeStateCard v-if="facts" :facts="facts" />
    <p v-else-if="mainRiseState">已完成周期 · {{ mainRiseState.label }}<br><small>{{ mainRiseState.cutoff }}</small></p>
    <p v-else-if="dominantReady && dominant">已核验主导策略 · {{ dominant === 'trend' ? '趋势' : '震荡' }}</p>
    <p v-else>{{ checking ? '正在核验当前策略状态…' : '当前策略与周期暂无已核验的操盘提醒' }}</p>
  </section>
  <NewowPublicTradeStateCard v-else-if="facts" :facts="facts" />
</template>
