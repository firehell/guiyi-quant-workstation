<script setup lang="ts">
import { computed } from 'vue'
import type { NewowProductSectionResponse } from '@/types/newowProduct'
import type { NewowDecisionV2 } from '@/types/newowDecisionV2'
import { useNewowPublicTradeFacts } from '@/composables/useNewowPublicTradeFacts'
import NewowLevelCard from './NewowLevelCard.vue'
import NewowPublicTradeStateCard from './NewowPublicTradeStateCard.vue'

const props = defineProps<{
  chart: NewowProductSectionResponse<'chart'>
  decision: NewowDecisionV2 | null
  strategy: string
  dominant?: 'trend' | 'oscillation' | null
  dominantReady?: boolean
  observationAt?: string | null
  liveObservation?: boolean
  experimentTrade?: { holding: boolean; buyPrice: number | null }
  dominantAsOf?: string
}>()
const owner = computed(() => {
  const bar = props.chart.value?.bars.at(-1)
  return bar?.completed && bar.observation_eligible ? {
    physicalContract: bar.physical_contract, segmentId: bar.segment_id,
    calculationSegmentId: bar.calculation_segment_id, frequency: props.chart.meta.identity.frequency,
  } : null
})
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
  <NewowLevelCard :decision="decision" :as-of="chart.meta.as_of" :strategy="strategy" :owner="owner"
    :dominant="dominant" :dominant-ready="dominantReady" :dominant-as-of="dominantAsOf" />
  <NewowPublicTradeStateCard v-if="facts" :facts="facts" />
</template>
