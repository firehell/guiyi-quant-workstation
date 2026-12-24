<script setup lang="ts">
import type { WorkstationPane, WorkstationStyles } from '@/utils/workstationChartPanes'
import type { ChartProfileId, LayerStatus } from '@guiyi/quant-chart'
import type { DynamicRangeDisplay } from '@/utils/dynamicRange'
import type { PatternGeometry } from '@/utils/newowPatternDisplay'
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import type { KlineQualityBreak, KlineReferenceCallout, KlineReferenceIndicator, KlineReferenceSelection } from '@/types/referenceCallout'
import KlineChart from '@/components/kline/KlineChart.vue'
import ChartLayerDiagnostics from '@/components/kline/ChartLayerDiagnostics.vue'
import MarketDetailIcon from '@/components/market/detail/MarketDetailIcon.vue'
import type { BarData, KlineBarWindow, KlineMarker, MainIndicatorId, SeriesKind } from '@/types/market'
import { DETAIL_CHART_SESSION } from '@/utils/detailChartSession'
import type { ChartReferenceLevel, SavedReferenceLine } from '@/utils/newowMarketReference'
import type { WorkstationNewowMain } from '@/utils/newowWorkstationOverlays'
import type { MarketSeriesMutation } from '@/composables/useMarketSeries'
import { MARKET_CHART_STUDY_BAR_LIMIT, MARKET_CHART_STUDY_CONTEXT, chartStudySource, marketChartStudyCutoff } from '@/utils/marketChartStudies'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { candidatePreview } from '@/utils/candidatePreview'
import { useMarketChartStudies } from '@/composables/useMarketChartStudies'
import { SUBING_CROSS_VOLUME, supportsSubingChart } from '@/utils/subingCrossVolume'

const props = withDefaults(defineProps<{
  chartProfile?: ChartProfileId
  newowPricePreview?: boolean
  workstationPanes?: WorkstationPane[]
  workstationStyles?: WorkstationStyles
  logPrice?: boolean
  dynamicRange?: DynamicRangeDisplay | null
  patternGeometry?: PatternGeometry | null
  subingVolumeTiers?: boolean
  volumeScoring?: boolean
  researchMarkers?: KlineMarker[]
  savedReferenceLines?: SavedReferenceLine[]
  referenceLevels?: ChartReferenceLevel[]
  newowMain?: WorkstationNewowMain
  newowIdentity?: string
  bars: BarData[]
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
  showNavigationButtons?: boolean
  hideLayerDiagnostics?: boolean
  showDerivedMarkers?: boolean
  markerSelectionEnabled?: boolean
  referenceCallouts?: KlineReferenceCallout[]
  referenceIndicators?: KlineReferenceIndicator[]
  referenceSelection?: KlineReferenceSelection[]
  qualityBreaks?: KlineQualityBreak[]
  hasMoreBefore?: boolean
  loadingBefore?: boolean
  historyError?: string | null
}>(), { volumeScoring: true, markerSelectionEnabled: true, showDerivedMarkers: true, showNavigationButtons: true })

const emit = defineEmits<{
  loadEarlier: []
  'visible-from-change': [time: string | null]
  'visible-window-change': [window: KlineBarWindow]
  'range-detector-result': [result: { count: number; calculationMs: number }]
  'focus-resolved': [focusBarEnd: string]
  'marker-select': [marker: KlineMarker]
}>()
const pageOwnsNavigation = Boolean(inject(DETAIL_CHART_SESSION, null))
const chart = ref<InstanceType<typeof KlineChart> | null>(null)
const market = inject(MARKET_CHART_STUDY_CONTEXT, null)
const studyContext = computed(() => {
  const context = market?.value
  if (!context || context.identity.profile !== (props.workstationPanes ? 'newow' : props.chartProfile)
    || context.identity.frequency !== props.period || context.identity.seriesKind !== props.seriesKind) return null
  return props.focusBarEnd ? { ...context, allowTail: false } : context
})
const showTalibMacd = computed(() => props.workstationPanes ? props.workstationPanes.some(p => p.id === 'macd') : studyContext.value?.talibMacd === true)
const freeStudies = computed(() => props.chartProfile === 'free' ? studyContext.value?.freeStudies ?? [] : [])
const { demand: studyRequest, canonical: studyDisplay, canonicalIssue: studyIssue, historyUnavailable: studyUnavailable,
  baseLoading: studyLoading, completed: studyCompleted, tailIssue: studyTailIssue, retry: retryStudy } = useMarketChartStudies(
  () => studyContext.value,
  () => props.bars,
  () => [...props.visibleMainIndicators, ...freeStudies.value.filter(id => id !== SUBING_CROSS_VOLUME), ...(showTalibMacd.value ? ['macd' as const] : [])],
)
// The sparse cross events have their own revision and Live tail, independent of the dense studies.
const showSubing = computed(() => {
  const identity = studyContext.value?.identity
  return !candidatePreview.enabled && !!identity && freeStudies.value.includes(SUBING_CROSS_VOLUME)
    && supportsSubingChart(identity.frequency, identity.seriesKind)
})
const { demand: subingRequest, canonical: subingHistory, canonicalIssue: subingIssue, baseLoading: subingLoading,
  completed: subingCompleted, tailIssue: subingTailIssue, retry: retrySubing } = useMarketChartStudies(
  () => showSubing.value ? studyContext.value : null, () => props.bars, () => [SUBING_CROSS_VOLUME],
)
const subingEvents = computed(() => {
  const base = subingHistory.value?.subing
  if (!showSubing.value) return undefined
  return base ? [...base.events, ...(subingCompleted.value?.subing?.events ?? [])] : []
})
// Crosses are sparse. The last verified bar establishes coverage even when no cross occurred.
const subingDiagnostics = computed(() => {
  if (!showSubing.value) return undefined
  const live = subingCompleted.value?.subing?.cutoff ? subingCompleted.value : null
  const source = live ?? subingHistory.value
  const current = source?.subing
  const issue = subingIssue.value ?? subingTailIssue.value
  const pending = subingLoading.value || studyContext.value?.revisionPending.value
  const status: LayerStatus = issue?.status ?? (pending ? 'loading'
    : !current?.cutoff || current.status === 'UNKNOWN' ? 'missing_input'
      : current.status === 'WARMING' ? 'warming' : 'ready')
  return {
    status, dataCutoff: current?.cutoff ?? null, sourceIdentity: source?.sourceRevision ?? null,
    sourceStage: !current?.cutoff ? null : live ? 'completed_live' : 'canonical',
    lastError: issue?.reason ?? null,
  } as const
})
const subingStatus = computed(() => {
  if (!showSubing.value) return ''
  if (!subingRequest.value && props.bars.length && !props.loading && !studyContext.value?.revisionPending.value)
    return '缺少可核验的已完成历史 K 线，苏冰量价共振暂不可用。'
  if (subingLoading.value) return '正在读取苏冰量价共振…'
  if (subingIssue.value) return '苏冰量价共振读取失败。'
  if (subingTailIssue.value?.reason === 'MARKET_CHART_STUDY_LIVE_GAP') return '实时 K 线有缺口，苏冰量价共振仅显示到缺口前。'
  if (subingTailIssue.value) return '苏冰量价共振的实时更新失败。'
  const current = subingCompleted.value?.subing ?? subingHistory.value?.subing
  if (current?.status === 'WARMING') return '苏冰量价共振预热中，当前合约的有效 K 线不足。'
  if (current?.status === 'UNKNOWN') return '当前合约的苏冰量价共振暂不可用。'
  if (subingRequest.value?.truncatedBefore) return `苏冰量价共振仅覆盖最近 ${MARKET_CHART_STUDY_BAR_LIMIT.toLocaleString('zh-CN')} 根已完成行情。`
  return ''
})
const indicatorCutoff = computed(() => marketChartStudyCutoff(props.bars, studyRequest.value?.ids ?? [], studyDisplay.value, studyCompleted.value))
const warmingEma = computed(() => {
  if (!studyRequest.value) return ''
  for (let index = props.bars.length - 1; index >= 0; index--) {
    const bar = props.bars[index]!
    const source = chartStudySource(bar, studyDisplay.value, studyCompleted.value)
    if (!source) continue
    return studyRequest.value.ids.filter(id => id.startsWith('ema_') && source.points[id]?.[bar.time]?.status === 'WARMING')
      .map(id => id.replace('ema_', 'EMA')).join('、')
  }
  return ''
})
const followLatest = ref(true)
const fullscreen = ref(false)
let resolvedFocusKey: string | null = null

function resolveFocus(): boolean {
  if (!props.focusBarEnd) return false
  const focusKey = `${props.identityKey}:${props.focusBarEnd}`
  if (resolvedFocusKey === focusKey) return true
  if (!chart.value?.revealTime(props.focusBarEnd)) return false
  resolvedFocusKey = focusKey
  followLatest.value = false
  emit('focus-resolved', props.focusBarEnd)
  return true
}

watch(() => props.identityKey, () => {
  resolvedFocusKey = null
  followLatest.value = true
})

watch(() => [props.identityKey, props.focusBarEnd], async () => {
  await nextTick()
  resolveFocus()
}, { immediate: true })

onMounted(async () => {
  await nextTick()
  requestAnimationFrame(() => resolveFocus())
})

watch(() => props.mutation, async (mutation) => {
  await nextTick()
  if (!chart.value) return
  if (mutation.kind === 'replace') chart.value.replaceBars(props.bars, !followLatest.value)
  else if (mutation.kind === 'prepend') chart.value.prependWindow(props.bars)
  else {
    chart.value.updateLiveBars(props.bars)
    if (followLatest.value) chart.value.scrollToLatest()
  }
  resolveFocus()
}, { deep: true })

function syncFullscreen() { fullscreen.value = Boolean(document.fullscreenElement) }
document.addEventListener('fullscreenchange', syncFullscreen)
onBeforeUnmount(() => document.removeEventListener('fullscreenchange', syncFullscreen))
defineExpose({ inspectLayers: () => chart.value?.inspectLayers() ?? [] })
</script>

<template>
  <section class="market-kline-stage" :class="{ 'market-kline-stage--fullscreen': fullscreen }">
    <div class="market-kline-stage__controls">
      <button v-if="showNavigationButtons && !pageOwnsNavigation && !followLatest" type="button" @click="chart?.scrollToLatest()"><MarketDetailIcon name="refresh" :size="16" />回到最新</button>
    </div>
    <div v-if="hasMoreBefore !== undefined && (loadingBefore || historyError || hasMoreBefore === false)" class="market-kline-stage__history" role="status">
      <button v-if="hasMoreBefore && historyError" type="button" :disabled="loading || loadingBefore" @click="emit('loadEarlier')">
        {{ loadingBefore ? '加载中…' : '重试' }}
      </button>
      <span v-if="loadingBefore">加载中…</span>
      <span v-if="hasMoreBefore === false && !loading && bars.length">已到最早可用数据</span>
      <span v-if="historyError">{{ historyError }}</span>
    </div>
    <div v-if="studyRequest" class="market-kline-stage__history" role="status">
      <span>所选指标截至 {{ indicatorCutoff ? formatBeijingInstant(indicatorCutoff) : '—' }}</span>
      <span v-if="studyLoading">正在读取当前窗口指标…</span>
      <span v-else-if="studyIssue">当前窗口指标读取失败。</span>
      <span v-else-if="studyUnavailable">当前行情窗口的所选指标暂不可用。</span>
      <span v-else-if="studyTailIssue?.reason === 'MARKET_CHART_STUDY_LIVE_GAP'">实时行情缺少已完成的 K 线，EMA 等指标保留到缺口之前。</span>
      <span v-else-if="studyTailIssue">当前窗口的实时指标更新失败。</span>
      <span v-else-if="warmingEma">{{ warmingEma }} 预热中，当前合约的有效 K 线不足。</span>
      <button v-if="studyIssue || studyTailIssue" :disabled="studyLoading" type="button" @click="retryStudy">重试当前指标</button>
    </div>
    <p v-if="studyDisplay && studyRequest?.truncatedBefore" class="market-kline-stage__history" role="status">
      所选通用指标仅覆盖最近 {{ MARKET_CHART_STUDY_BAR_LIMIT.toLocaleString('zh-CN') }} 根已完成行情。
    </p>
    <div v-if="subingStatus" class="market-kline-stage__history" role="status">
      <span>{{ subingStatus }}</span>
      <button v-if="subingIssue || subingTailIssue" :disabled="subingLoading" type="button" @click="retrySubing">重试苏冰指标</button>
    </div>
    <KlineChart
      :key="identityKey"
      :chart-profile="chartProfile"
      :newow-price-preview="newowPricePreview"
      :workstation-panes="workstationPanes" :workstation-styles="workstationStyles" :log-price="logPrice"
      :show-derived-markers="showDerivedMarkers"
      ref="chart"
      :bars="bars"
      :subing-volume-tiers="subingVolumeTiers"
      :volume-scoring="volumeScoring"
      :research-markers="researchMarkers"
      :saved-reference-lines="savedReferenceLines"
      :reference-levels="referenceLevels"
      :newow-main="newowMain" :newow-identity="newowIdentity"
      :dynamic-range="dynamicRange"
      :pattern-geometry="patternGeometry"
      :loading="loading"
      :error="error"
      :period="period"
      :series-kind="seriesKind"
      :visible-main-indicators="visibleMainIndicators"
      :study-display="studyDisplay"
      :study-issue="studyIssue"
      :study-completed="studyCompleted"
      :study-tail-issue="studyTailIssue"
      :talib-macd="showTalibMacd"
      :free-studies="freeStudies"
      :subing-events="subingEvents"
      :subing-diagnostics="subingDiagnostics"
      :allow-generic-macd="Boolean(studyContext) && !candidatePreview.enabled"
      @toggle-talib-macd="studyContext?.toggleMacd()"
      :range-detector-source-identity="rangeDetectorSourceIdentity"
      :range-detector-anchor-time="rangeDetectorAnchorTime"
      :marker-selection-enabled="markerSelectionEnabled"
      :reference-callouts="referenceCallouts"
      :reference-indicators="referenceIndicators"
      :reference-selection="referenceSelection"
      :quality-breaks="qualityBreaks"
      @need-more-before="!loadingBefore && !historyError && hasMoreBefore !== false && emit('loadEarlier')"
      @follow-latest-change="followLatest = $event"
      @visible-from-change="emit('visible-from-change', $event)"
      @visible-window-change="emit('visible-window-change', $event)"
      @range-detector-result="emit('range-detector-result', $event)"
      @marker-select="emit('marker-select', $event)"
    >
      <template v-if="$slots['pane-toolbar']" #pane-toolbar><slot name="pane-toolbar" /></template>
    </KlineChart>
    <ChartLayerDiagnostics v-if="chart && !hideLayerDiagnostics" :key="identityKey" :inspect="chart.inspectLayers" />
  </section>
</template>

<style scoped>
.market-kline-stage { position: relative; min-width: 0; }
.market-kline-stage__history { display: flex; align-items: center; gap: 8px; min-height: 32px; font-size: 12px; color: var(--gy-text-secondary); }
.market-kline-stage__history button { cursor: pointer; padding: 4px 10px; border: 1px solid var(--gy-border); border-radius: 4px; background: var(--gy-bg-panel); color: inherit; }
.market-kline-stage__controls { position: absolute; z-index: 4; top: 10px; right: 10px; display: flex; gap: 8px; }
.market-kline-stage__controls button { min-height: 44px; min-width: 44px; padding: 0 10px; border: 1px solid var(--gy-border); border-radius: var(--gy-radius-sm); color: var(--gy-text-primary); background: var(--gy-bg-panel); cursor: pointer; }
.market-kline-stage--fullscreen { display: grid; height: 100vh; padding: 16px; background: var(--gy-bg-app); }
.market-kline-stage--fullscreen :deep(.kline-shell) { height: 100%; }
</style>
