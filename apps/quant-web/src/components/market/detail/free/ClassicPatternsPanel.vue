<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { getMarketChartStudyDisplay, getMarketChartStudyTail } from '@/api/market'
import { formatChartTimeInShanghai } from '@/utils/barTime'
import { classicGeometry, classicPatternNames, classicPatternStates, type ClassicPatternRead } from '@/utils/classicPatterns'
import type { PatternGeometry } from '@/utils/newowPatternDisplay'
import type { BarData } from '@/types/market'
import type { MarketDetailIdentity } from '@/types/marketDetail'

const props = defineProps<{ identity: MarketDetailIdentity; bars: BarData[] }>()
const emit = defineEmits<{ geometry: [PatternGeometry | null] }>()
const history = shallowRef<ClassicPatternRead | null>(null)
const tail = shallowRef<ClassicPatternRead | null>(null)
const error = ref('')
const tailError = ref('')
const loading = ref(false)
const chosen = ref('')
const kind = ref('')
const reload = ref(0)
const scope = computed(() => ({
  symbol: props.identity.symbol, frequency: props.identity.frequency, series_kind: props.identity.seriesKind,
  contract: props.identity.contract ?? undefined, profile: 'free' as const, studies: 'classic_patterns',
}))
const canonical = computed(() => props.bars.filter(bar => bar.marketSource === 'canonical').slice(-2000))
const windowKey = computed(() => JSON.stringify([scope.value, canonical.value.map(bar => [bar.time, bar.sourceBarSha256])]))
const liveKey = computed(() => JSON.stringify(props.bars.filter(bar => bar.marketSource === 'completed_live')
  .map(bar => [bar.time, bar.sourceBarSha256, bar.open, bar.high, bar.low, bar.close, bar.volume])))

watch(() => JSON.stringify(scope.value), () => { chosen.value = ''; kind.value = '' }, { flush: 'sync' })
watch([windowKey, reload], async (_, __, cleanup) => {
  const controller = new AbortController()
  cleanup(() => controller.abort())
  history.value = null
  error.value = ''
  loading.value = false
  const first = canonical.value[0], last = canonical.value.at(-1)
  if (!first || !last) return
  loading.value = true
  try {
    const value = await getMarketChartStudyDisplay({
      ...scope.value, first: first.time, last: last.time, count: canonical.value.length,
    }, controller.signal) as ClassicPatternRead
    if (!controller.signal.aborted) history.value = value
  } catch {
    if (!controller.signal.aborted) error.value = '形态历史暂不可用'
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true, flush: 'sync' })

watch([history, liveKey], async (_, __, cleanup) => {
  const controller = new AbortController()
  cleanup(() => controller.abort())
  tail.value = null
  tailError.value = ''
  const end = canonical.value.at(-1)?.time
  const through = props.bars.filter(bar => bar.marketSource === 'completed_live').at(-1)?.time
  if (!history.value?.source_revision || !end || !through || Date.parse(end) >= Date.parse(through)) return
  try {
    const result = await getMarketChartStudyTail({
      ...scope.value, canonical_end: end, source_revision: history.value.source_revision,
      completed_through: through, include_preview: false,
    }, controller.signal) as ClassicPatternRead
    if (!controller.signal.aborted) tail.value = result
  } catch {
    if (!controller.signal.aborted) tailError.value = '盘中完成 K 线形态暂不可用'
  }
}, { immediate: true, flush: 'sync' })

const timelines = computed(() => {
  const result = new Map<string, NonNullable<ClassicPatternRead['patterns']>['events']>()
  for (const event of [...(history.value?.patterns?.events ?? []), ...(tail.value?.patterns?.events ?? [])]) {
    const group = result.get(event.pattern_id) ?? []
    group.push(event)
    result.set(event.pattern_id, group)
  }
  return result
})
const choices = computed(() => Array.from(timelines.value.values()).flatMap(events => {
  const event = events.at(-1)
  return event && (!kind.value || kind.value === event.kind) ? [event] : []
}).sort((a, b) => Date.parse(b.bar_end) - Date.parse(a.bar_end)))
watch(kind, () => { chosen.value = '' })
const selected = computed(() => timelines.value.get(chosen.value) ?? [])
watch([selected, () => props.bars], () => {
  const latest = selected.value.at(-1)
  const formula = (latest?.source === 'completed_live' ? tail.value : history.value)?.patterns?.formula_version
  emit('geometry', latest && formula ? classicGeometry(
    latest, selected.value, props.bars, props.identity.frequency, formula,
  ) : null)
}, { immediate: true })
</script>

<template>
  <section class="classic-patterns" aria-label="经典形态因子">
    <p v-if="loading" role="status">正在载入经典形态…</p>
    <p v-else-if="error" role="status">{{ error }} <button type="button" @click="reload++">重试</button></p>
    <p v-else-if="history?.unavailable_reason" role="status">请选择可确认物理合约归属的行情。</p>
    <template v-else>
      <label>形态类型
        <select v-model="kind">
          <option value="">全部</option>
          <option v-for="(label, value) in classicPatternNames" :key="value" :value="value">{{ label }}</option>
        </select>
      </label>
      <label>形态实例
        <select v-model="chosen">
          <option value="">请选择</option>
          <option v-for="event in choices" :key="event.pattern_id" :value="event.pattern_id">
            {{ classicPatternNames[event.kind] }} · {{ classicPatternStates[event.state] }} · {{ event.physical_contract }} · {{ formatChartTimeInShanghai(event.bar_end) }}
          </option>
        </select>
      </label>
      <span v-if="!choices.length" role="status">{{ history?.patterns?.status === 'WARMING' ? '形态预热中' : '当前窗口无匹配形态' }}</span>
      <p v-if="tailError || tail?.tail_unavailable_reason" role="status">{{ tailError || '盘中形态数据暂不完整' }}</p>
      <p v-if="selected.length">
        首次可知 {{ formatChartTimeInShanghai(selected[0]!.first_available_at) }}
        <template v-for="event in selected.filter(event => !['FORMING', 'CANDIDATE'].includes(event.state) && event.reason !== 'TOUCH')" :key="event.state + event.bar_end">
          · {{ classicPatternStates[event.state] }} {{ formatChartTimeInShanghai(event.available_at) }}
        </template>
      </p>
    </template>
  </section>
</template>

<style scoped>
.classic-patterns { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; padding: 6px 0; }
.classic-patterns p { margin: 0; }
.classic-patterns select { max-width: min(320px, 70vw); color: inherit; background: var(--gy-bg-panel); }
</style>
