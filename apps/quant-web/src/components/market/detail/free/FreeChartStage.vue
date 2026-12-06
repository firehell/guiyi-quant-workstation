<script setup lang="ts">
import type { DynamicRangeDisplay } from '@/utils/dynamicRange'
import type { PatternGeometry } from '@/utils/newowPatternDisplay'
import MarketKlineStage from '@/components/market/detail/MarketKlineStage.vue'
import type { BarData, MainIndicatorId, SeriesKind } from '@/types/market'
import type { MarketSeriesMutation } from '@/composables/useMarketSeries'

defineProps<{
  hasMoreBefore?: boolean; loadingBefore?: boolean; historyError?: string | null
  dynamicRange?: DynamicRangeDisplay | null
  patternGeometry?: PatternGeometry | null
  bars: BarData[]
  activeBar?: BarData | null
  mutation: MarketSeriesMutation
  loading: boolean
  error: string | null
  period: string
  seriesKind: SeriesKind
  visibleMainIndicators: MainIndicatorId[]
  rangeDetectorSourceIdentity: string
  rangeDetectorAnchorTime: string | null
  identityKey: string
  focusBarEnd?: string | null
}>()
const emit = defineEmits<{
  'visible-from-change': [time: string | null]
  'range-detector-result': [result: { count: number; calculationMs: number }]

  loadEarlier: []
  'focus-resolved': [focusBarEnd: string]
}>()
</script>

<template>
  <MarketKlineStage chart-profile="free" hide-layer-diagnostics :subing-volume-tiers="true" :has-more-before="hasMoreBefore" :loading-before="loadingBefore" :history-error="historyError"
    :bars="bars"
    :active-bar="activeBar"
    :dynamic-range="dynamicRange"
    :pattern-geometry="patternGeometry"
    :mutation="mutation"
    :loading="loading"
    :error="error"
    :period="period"
    :series-kind="seriesKind"
    :visible-main-indicators="visibleMainIndicators"
    :range-detector-source-identity="rangeDetectorSourceIdentity"
    :range-detector-anchor-time="rangeDetectorAnchorTime"
    :identity-key="identityKey"
    :focus-bar-end="focusBarEnd"
    :marker-selection-enabled="false"
    @load-earlier="emit('loadEarlier')"
    @focus-resolved="emit('focus-resolved', $event)"
    @visible-from-change="emit('visible-from-change', $event)"
    @range-detector-result="emit('range-detector-result', $event)"
  />
</template>
