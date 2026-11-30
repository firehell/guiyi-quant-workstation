<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { getAlertEvents } from '@/api/alerts'
import ObservedAlertRecords from '@/components/market/detail/ObservedAlertRecords.vue'
import MarketDetailDrawer from '@/components/market/detail/MarketDetailDrawer.vue'
import { usePersistentAlertMarkers } from '@/composables/usePersistentAlertMarkers'
import type { MarketSeriesMutation } from '@/composables/useMarketSeries'
import type { BarData } from '@/types/market'
import type { MarketDetailIdentity } from '@/types/marketDetail'
import { ALERT_RULE_CODES, isSubingThsAlertEvent } from '@/utils/alertRules'
import { actualEventsToOwnedMarkers } from '@/utils/historicalSignalMerge'
import { supportsSubingAlertLayer } from '@/utils/marketDetailRoute'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { retainedReferenceFocus } from '@/utils/retainedReferenceFocus'

const props = defineProps<{
  identity: MarketDetailIdentity
  bars: BarData[]
  mutation: MarketSeriesMutation
  hasMoreBefore: boolean
  loadEarlier: () => Promise<void>
}>()
const loader = usePersistentAlertMarkers({ fetchEvents: getAlertEvents }, {
  resolveRuleCodes: () => [ALERT_RULE_CODES.SUBING_THS],
})
const active = computed(() => props.identity.showSubingAlerts === true
  && supportsSubingAlertLayer(props.identity.seriesKind, props.identity.frequency))
const identityKey = computed(() => {
  const { symbol, seriesKind, frequency } = props.identity
  return active.value ? `${symbol}:${seriesKind}:${frequency}` : null
})
const events = computed(() => active.value ? loader.events.value.filter(isSubingThsAlertEvent) : [])
const markers = computed(() => actualEventsToOwnedMarkers(events.value, props.bars, {
  symbol: props.identity.symbol, frequency: props.identity.frequency, strategy: 'subing',
}).map(item => item.marker))
const selectedId = ref<number | null>(null)
const selectedEvent = computed(() => events.value.find(event => event.id === selectedId.value) ?? null)
const chartRegion = ref<HTMLElement | null>(null)
const recordsRegion = ref<HTMLElement | null>(null)
const focus = ref<string | null>(null)
const requestId = ref(0)
const focusNotice = ref<string | null>(null)
let focusGeneration = 0

function alignmentLabel(status: string | undefined) {
  if (status === 'PASS') return '六周期同向'
  if (status === 'FAIL') return '未全部同向'
  if (status === 'UNKNOWN') return '无法判断'
  return '未记录'
}

async function openHistory() {
  await nextTick()
  const audit = recordsRegion.value?.querySelector('details')
  if (!audit) return
  audit.open = true
  audit.scrollIntoView({ block: 'start', behavior: 'smooth' })
}

async function focusObservation(identity: { barEnd: string; physicalContract: string }) {
  const own = ++focusGeneration
  const key = identityKey.value
  const current = () => own === focusGeneration && key === identityKey.value && active.value
  focusNotice.value = null
  try {
    const found = await retainedReferenceFocus(identity, {
      bars: () => props.bars, hasMore: () => props.hasMoreBefore, loadEarlier: props.loadEarlier, current,
    })
    if (!current()) return
    if (!found) {
      focusNotice.value = '未找到该物理合约对应的精确历史K线，请核对数据范围'
      return
    }
    focus.value = identity.barEnd
    requestId.value += 1
    chartRegion.value?.scrollIntoView({ block: 'start', behavior: 'smooth' })
  } catch {
    if (current()) focusNotice.value = '历史行情读取失败，请重试定位。'
  }
}

watch(identityKey, () => {
  loader.dispose()
  focusGeneration += 1
  focus.value = null
  focusNotice.value = null
  selectedId.value = null
}, { flush: 'sync' })
watch(() => props.identity.focusBarEnd, (value) => {
  if (!value) return
  focusGeneration += 1
  focus.value = null
  focusNotice.value = null
})
watch([identityKey, () => props.bars, () => props.mutation], () => {
  if (active.value) void loader.sync(props.identity, props.bars, props.mutation.kind)
}, { immediate: true })
onBeforeUnmount(() => { focusGeneration += 1; loader.dispose() })
defineExpose({ openHistory })
</script>

<template>
  <div ref="chartRegion" class="free-workspace__chart-surface">
    <slot :markers="markers" :focus="focus" :request-id="requestId" />
  </div>
  <section v-if="active" ref="recordsRegion" aria-label="苏冰预警记录">
    <ObservedAlertRecords show-details :product="identity.symbol.toUpperCase()" :frequency="identity.frequency"
      :events="events" :unavailable="loader.unavailable.value" @focus="focusObservation" @details="selectedId = $event" />
    <p v-if="focusNotice" role="status">{{ focusNotice }}</p>
    <MarketDetailDrawer :open="selectedEvent !== null" title="苏冰预警详情" @close="selectedId = null">
      <template v-if="selectedEvent">
        <p>{{ selectedEvent.result_codes[0] === 'buy' ? 'S↑ 多头预警' : 'S↓ 空头预警' }} ·
          {{ formatBeijingInstant(selectedEvent.bar_end) }} · {{ selectedEvent.contract }}</p>
        <p>{{ alignmentLabel(selectedEvent.subing_alignment?.status) }}</p>
        <template v-if="selectedEvent.subing_alignment">
          <p>快照 {{ formatBeijingInstant(selectedEvent.subing_alignment.as_of) }} · {{ selectedEvent.subing_alignment.policy_version }}</p>
          <div class="subing-alert-snapshot">
            <table>
              <thead><tr><th>周期</th><th>合约 / 已完成 Bar</th><th>收盘价</th><th>EMA21</th><th>方向</th></tr></thead>
              <tbody>
                <tr v-for="period in selectedEvent.subing_alignment.periods" :key="period.frequency">
                  <td>{{ period.frequency }}</td><td>{{ period.contract }} · {{ formatBeijingInstant(period.bar_end) }}</td>
                  <td>{{ period.close ?? '—' }}</td><td>{{ period.ema21 ?? '—' }}</td>
                  <td>{{ period.direction === 'LONG' ? '均线上方' : period.direction === 'SHORT' ? '均线下方'
                    : period.direction === 'FLAT' ? '等于均线' : '无法判断' }}{{ period.reason ? ` · ${period.reason}` : '' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </template>
    </MarketDetailDrawer>
  </section>
</template>

<style scoped>
.subing-alert-snapshot { overflow-x: auto; }
.subing-alert-snapshot table { width: 100%; border-collapse: collapse; font-size: var(--gy-font-size-sm); }
.subing-alert-snapshot th, .subing-alert-snapshot td { padding: 8px; text-align: left; border-bottom: 1px solid var(--gy-border); }
</style>
