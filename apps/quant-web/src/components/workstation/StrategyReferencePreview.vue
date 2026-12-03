<script setup lang="ts">
import { ref, watch } from 'vue'
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers } from 'lightweight-charts'
import { getMarketBarsPage } from '@/api/market'
import { getMarketAfterClosePresentation } from '@/api/referenceTrading'
import { resolveChartTheme } from '@/styles/chartTheme'
import type { MarketAfterCloseFrame } from '@/types/referenceTrading'
import type { NewowFrequency } from '@/types/marketDetail'
import { detailChartTime } from '@/utils/detailChartSession'
import { historicalDisplayBar } from '@/utils/marketBarDisplay'
import { projectMarketReferenceChart } from '@/utils/newowMarketReference'

const props = defineProps<{ source: {
  streamId: string; cutoff: string; through: string; snapshot: string
  product: string; frequency: NewowFrequency; owner: string; frames?: MarketAfterCloseFrame[]
} }>()
const emit = defineEmits<{ action: [point: Record<string, unknown>] }>()
const host = ref<HTMLDivElement>()
const note = ref('')
const ready = ref(false)

watch([() => props.source, host], ([source, element], _, onCleanup) => {
  if (!element) return
  const controller = new AbortController()
  let chart: ReturnType<typeof createChart> | undefined
  onCleanup(() => { controller.abort(); chart?.remove() })
  ready.value = false
  note.value = '正在核对归档与 K 线…'
  void load()

  async function load() {
    if (!element) return
    const end = Date.parse(source.cutoff)
    try {
      const [frames, page] = await Promise.all([
        source.frames ?? getMarketAfterClosePresentation({ stream_id: source.streamId, cutoff: source.cutoff }, source.snapshot, {
          since: source.through, through: source.through, from: new Date(end - 7 * 86400_000).toISOString(), to: source.cutoff,
        }, { signal: controller.signal }).then(archive => archive.frames),
        getMarketBarsPage({ symbol: source.product, frequency: source.frequency, series_kind: 'actual_dominant',
          before: new Date(end + 1).toISOString(), limit: 64 }, controller.signal),
      ])
      if (controller.signal.aborted) return
      if (page.request.symbol.toLowerCase() !== source.product || page.request.frequency !== source.frequency
        || page.request.series_kind !== 'actual_dominant') throw new Error('REFERENCE_INPUT_MISMATCH')
      const bars = page.bars.map(bar => historicalDisplayBar(page, bar))
      const projection = projectMarketReferenceChart(frames, bars, source.product, source.owner, source.frequency)
      if (!projection.matched.length) {
        note.value = '当前归档缺少可与行情对应的 K 线。'
        return
      }
      const theme = resolveChartTheme(element)
      const time = (bar: typeof bars[number]) => detailChartTime(bar, source.frequency)
      const coordinateByBar = new Map(bars.map(bar => [Date.parse(bar.time), time(bar)]))
      chart = createChart(element, {
        autoSize: true,
        layout: { background: { type: ColorType.Solid, color: theme.background }, textColor: theme.text, fontSize: 11 },
        grid: { vertLines: { color: theme.grid }, horzLines: { color: theme.grid } },
        timeScale: { timeVisible: source.frequency.endsWith('m'), secondsVisible: false },
      })
      const series = chart.addSeries(CandlestickSeries, {
        upColor: theme.candleUp, wickUpColor: theme.candleUp, downColor: theme.candleDown,
        wickDownColor: theme.candleDown, borderVisible: false, lastValueVisible: false, priceLineVisible: false,
      })
      series.setData(bars.map(bar => ({ time: time(bar), open: bar.open, high: bar.high, low: bar.low, close: bar.close })))
      const styles = getComputedStyle(element)
      const lookup = new Map<string, Record<string, unknown>[]>()
      const marks = projection.markers.flatMap(marker => {
        const at = coordinateByBar.get(Date.parse(marker.time))
        const frame = projection.matched.find(row => Date.parse(row.bar_end) === Date.parse(marker.time))
        const action = frame?.actions.find(row => (row.signal_id ?? row.source_signal_id) === marker.id)
        if (at === undefined || !frame || !action) return []
        const id = String(at)
        const point = { ...action, bar_end: frame.bar_end, physical_contract: frame.physical_contract }
        lookup.set(id, [...(lookup.get(id) ?? []), point])
        const build = marker.shape === 'arrowUp'
        return [{ id: marker.id, time: at, position: build ? 'belowBar' as const : 'aboveBar' as const,
          shape: build ? 'arrowUp' as const : 'arrowDown' as const, text: build ? '建仓' : '清仓',
          color: styles.getPropertyValue(build ? '--gy-accent' : '--gy-status-warning').trim() }]
      })
      createSeriesMarkers(series, marks)
      chart.subscribeClick(event => {
        const points = lookup.get(String(event.time))
        const picked = points?.find(point => (point.signal_id ?? point.source_signal_id) === event.hoveredObjectId)
        if (picked) emit('action', picked)
        else if (points?.length === 1) emit('action', points[0]!)
      })
      ready.value = true
      chart.timeScale().fitContent()
      note.value = marks.length ? '' : '当前图窗暂无可定位的建仓或清仓动作。'
    } catch {
      if (!controller.signal.aborted) {
        chart?.remove()
        chart = undefined
        ready.value = false
        note.value = '归档图表或行情读取失败。可在信号页查看已返回的记录。'
      }
    }
  }
}, { flush: 'post', immediate: true })
</script>

<template>
  <div class="reference-preview">
    <header><strong>参考动作回放</strong><small>{{ source.product.toUpperCase() }} · {{ source.frequency }}</small></header>
    <div ref="host" class="chart" :class="{ hidden: !ready }" aria-label="归档参考动作与 K 线"></div>
    <p v-if="note">{{ note }}</p>
  </div>
</template>

<style scoped>
.reference-preview { padding: 12px; background: var(--gy-bg-canvas); border-block: 1px solid var(--gy-border); }
header { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
small, p { color: var(--gy-text-secondary); }
p { margin: 8px 0 0; font-size: var(--gy-font-size-sm); }
.chart { height: 200px; }
.chart.hidden { height: 0; overflow: hidden; }
</style>
