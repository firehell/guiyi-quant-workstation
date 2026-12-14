<script setup lang="ts">
import { onMounted, onScopeDispose, ref, watch } from 'vue'
import { mountChartHost, type ChartHost } from '@guiyi/quant-chart'
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, LineSeries, type AutoscaleInfo, type IPriceLine, type SeriesMarker, type Time, type UTCTimestamp } from 'lightweight-charts'
import type { Equity, ReplayBar, ReplayMarker } from '@/api/backtestCenter'
import type { BlindBar } from '@/api/luyaoBlind'
import { formatChartAxisTimeInShanghai, formatChartTimeInShanghai } from '@/utils/barTime'
import { resolveChartTheme } from '@/styles/chartTheme'

import { replayMarkerLabel } from './backtestDisplay'

const props = defineProps<{
  label?: string
  blindLevels?: {price: number; label: string}[]
  series: { kind: 'equity'; rows: Equity[] } | { kind: 'blind'; bars: BlindBar[] } | { kind: 'trades'; bars: ReplayBar[]; markers: Array<ReplayMarker & { selected: boolean }>; levels?: { price: number; label: string }[] }
}>()
const canvas = ref<HTMLElement | null>(null)
const failed = ref(false)
let host: ChartHost | undefined
let updateBlindLevels: (() => void) | undefined

function stamp(value: string) {
  return Math.floor(Date.parse(value) / 1000) as UTCTimestamp
}

function render() {
  if (!canvas.value) return
  updateBlindLevels = undefined
  host?.dispose()
  host = undefined
  failed.value = false
  const series = props.series
  const theme = resolveChartTheme(canvas.value)
  try {
    const chartHost = mountChartHost(canvas.value, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: theme.background }, textColor: theme.text, fontSize: 12, fontFamily: theme.fontFamily },
      grid: { vertLines: { color: theme.grid }, horzLines: { color: theme.grid } },
      rightPriceScale: { borderColor: theme.axis },
      timeScale: { borderColor: theme.axis, timeVisible: series.kind !== 'equity', tickMarkFormatter: series.kind === 'blind' ? (index: Time) => String(index) : formatChartAxisTimeInShanghai },
      localization: { timeFormatter: series.kind === 'blind' ? (index: Time) => `第 ${index} 根` : formatChartTimeInShanghai },
    }, createChart)
    host = chartHost
    if (series.kind === 'equity') {
      const equity = chartHost.chart.addSeries(LineSeries, { color: theme.htdyZk1, lineWidth: 2, priceLineVisible: false, priceLineColor: theme.lastPrice })
      chartHost.own(() => chartHost.chart.removeSeries(equity))
      equity.setData(series.rows.map(row => ({ time: stamp(row.at), value: Number(row.equity) })))
    } else {
      const prices = chartHost.chart.addSeries(CandlestickSeries, {
        upColor: theme.candleUp, wickUpColor: theme.candleUp, borderUpColor: theme.candleUp,
        downColor: theme.candleDown, wickDownColor: theme.candleDown, borderDownColor: theme.candleDown,
        priceLineColor: theme.lastPrice,
      })
      chartHost.own(() => chartHost.chart.removeSeries(prices))
      const rows = series.kind === 'blind' ? series.bars.map(bar => ({
        time: bar.i as UTCTimestamp, open: Number(bar.o), high: Number(bar.h), low: Number(bar.l), close: Number(bar.c),
      })) : series.bars.map(bar => ({
        time: stamp(bar.at), open: Number(bar.open), high: Number(bar.high), low: Number(bar.low), close: Number(bar.close),
      }))
      if (!rows.length || rows.some(row => !Object.values(row).every(Number.isFinite))) throw new Error('REPLAY_BARS_INVALID')
      prices.setData(rows)
      if (series.kind === 'blind') {
        let lines: IPriceLine[] = []
        updateBlindLevels = () => {
          lines.forEach(line => prices.removePriceLine(line))
          lines = (props.blindLevels ?? []).map(level => prices.createPriceLine({
            price: level.price, title: level.label, color: theme.ema10, lineStyle: 2, lineWidth: 1,
          }))
        }
        prices.applyOptions({
          autoscaleInfoProvider: (original: () => AutoscaleInfo | null) => {
            const info = original()
            if (!info?.priceRange || !props.blindLevels?.length) return info
            const values = props.blindLevels.map(level => level.price)
            return { ...info, priceRange: {
              minValue: Math.min(info.priceRange.minValue, ...values),
              maxValue: Math.max(info.priceRange.maxValue, ...values),
            } }
          },
        })
        updateBlindLevels()
        chartHost.chart.timeScale().fitContent()
        return
      }
      for (const level of series.levels ?? []) {
        prices.createPriceLine({ price: level.price, title: level.label, color: theme.ema10, lineStyle: 2, lineWidth: 1 })
      }

      const times = new Set(rows.map(row => row.time))
      const markers = series.markers.map(marker => ({ ...marker, time: stamp(marker.at) }))
        .filter(marker => times.has(marker.time)).sort((left, right) => left.time - right.time)
      const rendered = createSeriesMarkers(prices, markers.map((marker): SeriesMarker<UTCTimestamp> => {
        const entry = ['ENTRY', 'BUILD', 'OPEN'].includes(marker.kind)
        const exit = ['EXIT', 'CLEAR', 'CLOSE'].includes(marker.kind)
        const valuation = marker.kind === 'VALUATION'
        const annotation = {
          id: marker.native_trade_id,
          time: marker.time,
          shape: entry ? 'arrowUp' as const : exit ? 'arrowDown' as const : 'circle' as const,
          color: marker.selected ? valuation ? theme.ema10 : entry ? theme.htdyZk1 : exit ? theme.up : theme.htdy : theme.textMuted,
          text: replayMarkerLabel(marker),
        }
        const value = marker.price == null ? NaN : Number(marker.price)
        if (marker.selected && (marker.native_trade_id || valuation) && Number.isFinite(value)) {
          return { ...annotation, position: entry ? 'atPriceBottom' : exit ? 'atPriceTop' : 'atPriceMiddle', price: value }
        }
        return { ...annotation, position: entry ? 'belowBar' : 'aboveBar' }
      }))
      chartHost.own(() => rendered.detach())

      const selected = markers.filter(marker => marker.selected)
      const entry = selected.find(marker => marker.kind === 'ENTRY')
      const valuation = selected.filter(marker => marker.kind === 'VALUATION').at(-1)
      const exit = selected.filter(marker => marker.kind === 'EXIT').at(-1)
      const positionEnd = series.bars.filter(bar => bar.in_position).at(-1)?.at
      const terminal = valuation ?? (positionEnd ? { time: stamp(positionEnd) } : exit)
      const terminalPrice = valuation?.price ?? (exit?.time === terminal?.time ? exit?.price : undefined) ?? entry?.price
      if (entry?.price != null && terminal && entry.time < terminal.time) {
        const interval = chartHost.chart.addSeries(LineSeries, {
          color: theme.ema10, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
        })
        chartHost.own(() => chartHost.chart.removeSeries(interval))
        interval.setData([
          { time: entry.time, value: Number(entry.price) },
          { time: terminal.time, value: Number(terminalPrice) },
        ])
      }
    }
    chartHost.chart.timeScale().fitContent()
  } catch {
    host?.dispose()
    host = undefined
    failed.value = true
  }
}

onMounted(render)
watch(() => props.series, render)
watch(() => props.blindLevels, () => updateBlindLevels?.())
onScopeDispose(() => host?.dispose())
</script>

<template>
  <div ref="canvas" class="backtest-chart" :class="{ 'bt-equity-chart': series.kind === 'equity' }"
       :aria-description="blindLevels?.map(l => l.label + ' ' + l.price).join('，') || undefined"
       role="img" :aria-label="label ?? (series.kind === 'equity' ? '本 Run 的资金曲线' : '同 Run 的成交回放')" />
  <p v-if="failed" class="bt-alert" role="alert">无法绘制已归档图窗，请查阅明细。</p>
</template>
