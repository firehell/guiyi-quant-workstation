<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { CandlestickSeries, ColorType, createChart, HistogramSeries, type IChartApi } from 'lightweight-charts'
import { getMarketBarsPage } from '@/api/market'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { historicalDisplayBar } from '@/utils/marketBarDisplay'
import { createDetailChartSession, detailChartTime } from '@/utils/detailChartSession'
import { captureObservationPane } from '@/utils/observationCapture'
import { resolveChartTheme } from '@/styles/chartTheme'
import type { BarData, MarketFrequency } from '@/types/market'
import type { MarketDetailIdentity } from '@/types/marketDetail'

const periodLabels = { '1w': '周线', '1d': '日线', '15m': '15分钟', '5m': '5分钟' } as Record<string, string>
const props = defineProps<{ identity: MarketDetailIdentity; period: MarketFrequency; active: boolean }>()
defineEmits<{ expand: []; activate: [] }>()
const el = ref<HTMLDivElement>(),
  status = ref('读取历史行情…'),
  bars = shallowRef<BarData[]>([])
const owner = createDetailChartSession({ createChart })
let chart: IChartApi | undefined,
  serial = 0,
  pending: AbortController | null = null
async function load() {
  if (!el.value) return
  const generation = ++serial
  pending?.abort()
  pending = new AbortController()
  status.value = '读取历史行情…'
  bars.value = []
  chart?.remove()
  owner.setIdentity(
    JSON.stringify([props.identity.symbol, props.identity.seriesKind, props.identity.contract, props.period]),
  )
  owner.resetWindow()
  const theme = resolveChartTheme(el.value)
  chart = owner.acquire(el.value, {
    autoSize: true,
    layout: { background: { type: ColorType.Solid, color: theme.background }, textColor: theme.text, fontSize: 12, fontFamily: theme.fontFamily },
    grid: { vertLines: { color: theme.grid }, horzLines: { color: theme.grid } },
    timeScale: { timeVisible: props.period.endsWith('m'), secondsVisible: false },
  })
  const candles = chart.addSeries(CandlestickSeries, {
    upColor: theme.candleUp,
    downColor: theme.candleDown,
    wickUpColor: theme.candleUp,
    wickDownColor: theme.candleDown,
    borderVisible: false,
    priceLineColor: theme.lastPrice,
  })
  const volume = chart.addSeries(HistogramSeries, {
    priceScaleId: 'volume',
    priceFormat: { type: 'volume' },
    priceLineVisible: false,
    lastValueVisible: false,
  })
  volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })
  candles.priceScale().applyOptions({ scaleMargins: { top: 0.07, bottom: 0.25 } })
  try {
    const identity = props.identity
    const page = await getMarketBarsPage(
      {
        symbol: identity.symbol,
        series_kind: identity.seriesKind,
        contract: identity.contract,
        frequency: props.period,
        limit: 160,
      },
      pending.signal,
    )
    if (generation !== serial) return
    const data = page.bars.map((b) => historicalDisplayBar(page, b))
    if (!data.length) {
      status.value = '此合约与周期暂无历史 Bar'
      return
    }
    const rows = data.map((b) => ({ ...b, time: detailChartTime(b, props.period) }))
    candles.setData(rows)
    volume.setData(
      rows.map((b) => ({ time: b.time, value: b.volume, color: b.close >= b.open ? theme.volumeUp : theme.volumeDown })),
    )
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, rows.length - 65), to: rows.length + 1 })
    bars.value = data
    status.value = ''
  } catch {
    if (generation === serial) status.value = '历史行情或合约映射不可用'
  }
}
onMounted(load)
watch(() => [props.identity.symbol, props.identity.seriesKind, props.identity.contract, props.period], load)
onBeforeUnmount(() => {
  ++serial
  pending?.abort()
  owner.dispose()
})
defineExpose({
  tradingDay: () => bars.value.at(-1)?.trading_day,
  physicalContract: () => bars.value.at(-1)?.physicalContract,
  capture: () =>
    captureObservationPane(
      owner,
      { ...props.identity, view: 'free', strategy: undefined, newowMode: undefined, frequency: props.period },
      bars.value,
      [],
      { display: ['price', 'volume'] },
    ),
})
</script>
<template>
  <section class="period" :class="{ selected: active }" @pointerdown="$emit('activate')">
    <header>
      <button type="button" :aria-pressed="active" @click="$emit('activate')">
        {{ identity.symbol.toUpperCase() }} · {{ periodLabels[period] ?? period }} <small>{{ bars.at(-1)?.physicalContract ?? identity.contract }}</small>
      </button>
      <span v-if="bars.length" class="pane-source">Canonical · {{ formatBeijingInstant(bars.at(-1)!.time) }}</span>
      <button type="button" @click="$emit('expand')" :aria-label="'展开' + (periodLabels[period] ?? period)">⤢</button>
    </header>
    <p v-if="status" role="status">{{ status }}</p>
    <div ref="el" class="canvas" @dblclick="$emit('expand')"></div>
  </section>
</template>
<style scoped>
.period {
  position: relative;
  min-width: 0;
  background: var(--gy-chart-bg);
  border: 1px solid var(--gy-border);
  border-radius: var(--gy-radius-md);
}
.period header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 4px 8px;
  font-size: 12px;
}
.period p {
  position: absolute;
  top: 25%;
  left: 10%;
  z-index: 1;
  color: var(--gy-text-secondary);
}
.canvas {
  height: clamp(190px, 31vh, 440px);
}
.period.selected { border-color: var(--gy-accent); }
.pane-source { margin-left: auto; padding: 0 5px; color: var(--gy-text-secondary); font-size: 11px; }
.period header small { color: var(--gy-text-muted); font: 11px var(--gy-font-mono); }
button {
  color: inherit;
  background: transparent;
  min-height: var(--gy-toolbar-height);
  padding-inline: var(--gy-space-2);
  border: 1px solid var(--gy-border-strong);
  border-radius: var(--gy-radius-md);
}
button[aria-pressed="true"] {
  color: var(--gy-link);
  background: var(--gy-bg-selected);
  box-shadow: inset 0 -2px var(--gy-accent);
}
</style>
