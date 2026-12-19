<script setup lang="ts">
import { computed, ref } from 'vue'
import type { PaperExample } from '@/api/simulationCenter'
import { formatBeijingInstant, formatDecimalText } from '@/utils/marketDisplay'

const props = defineProps<{ trade: PaperExample }>()
const leg = ref<'entry' | 'exit'>('entry')
const fill = computed(() => props.trade[leg.value])
const side = (quantity: number) => quantity > 0 ? '买入' : '卖出'
const price = (value: string) => formatDecimalText(value, { grouping:true, minimumFractionDigits:0, maximumFractionDigits:6 })
const graph = computed(() => {
  const { entry, exit, points } = props.trade
  const prices = [...points.map(p => Number(p.close)), Number(entry.price), Number(exit.price)]
  const min = Math.min(...prices)
  const span = Math.max(...prices) - min || 1
  const x = (index: number) => 82 + 790 * index / (points.length - 1)
  const y = (value: string) => 184 - (Number(value) - min) / span * 140
  const breaks: number[] = []
  const path = points.map((p, i) => {
    const gap = i > 0 && Date.parse(p.at) - Date.parse(points[i - 1].at) !== 60000
    if (gap) breaks.push((x(i) + x(i - 1)) / 2)
    return (gap || !i ? 'M' : 'L') + x(i) + ',' + y(p.close)
  }).join(' ')
  const marks = ([entry, exit]).map((f, i) => {
    const index = points.findIndex(p => p.at === f.fill_at)
    return { x: x(index), y: y(f.price), price: price(f.price), buy: f.signed_quantity > 0,
      label: (i ? '平' : '开') + (entry.signed_quantity > 0 ? '多' : '空'), key: i ? 'exit' : 'entry' }
  })
  const labels = Array.from({length:Math.min(5,points.length)}, (_,i) => Math.round(i * (points.length - 1) / Math.min(4, points.length - 1)))
  return { path, breaks, marks, ticks: [0,1,2,3,4].map(i => ({ y:184-i*35, label:+(min + span*i/4).toFixed(4) })),
    times: labels.map(i => ({ x:x(i), label:formatBeijingInstant(points[i].at).slice(11,16) })) }
})
</script>

<template>
  <p><strong>{{ trade.entry.contract }}</strong>　交易日 {{ trade.entry.trading_day }} · 1 分钟收盘价 · 北京时间</p>
  <div class="scroll">
    <svg viewBox="0 0 910 235" role="img" :aria-label="trade.entry.contract + ' 分钟收盘价与模拟开平仓'">
      <g v-for="tick in graph.ticks" :key="tick.y">
        <text x="70" :y="tick.y + 5" text-anchor="end">{{ tick.label }}</text>
        <path :d="'M82 '+tick.y+'H872'" stroke="var(--gy-border)" />
      </g>
      <text v-for="t in graph.times" :key="t.x" :x="t.x" y="226" text-anchor="middle">{{ t.label }}</text>
      <path v-for="x in graph.breaks" :key="x" :d="'M'+x+' 20V202'" stroke="var(--gy-border)" stroke-width="5"/>
      <path :d="graph.path" stroke="var(--gy-link)" fill="none" stroke-width="2"/>
      <g v-for="m in graph.marks" :key="m.key" :style="{ color:m.buy ? 'var(--gy-up)' : 'var(--gy-down)' }">
        <circle :cx="m.x" :cy="m.y" :r="m.key === leg ? 6 : 4" fill="currentColor" stroke="var(--gy-bg-canvas)" />
        <text :x="m.x" :y="m.y + (m.key === 'entry' ? -17 : 23)" :text-anchor="m.x > 805 ? 'end' : m.x < 150 ? 'start' : 'middle'"
          style="fill:currentColor;paint-order:stroke;stroke:var(--gy-bg-canvas);stroke-width:4px">{{ m.label }} {{ m.price }}</text>
      </g>
    </svg>
  </div>
  <div class="tools">
    <button :aria-pressed="leg === 'entry'" @click="leg = 'entry'">{{ side(trade.entry.signed_quantity) }}开仓</button>
    <button :aria-pressed="leg === 'exit'" @click="leg = 'exit'">{{ side(trade.exit.signed_quantity) }}平今</button>
    <strong>本笔净损益　<span :class="{ gain: Number(trade.net) > 0, loss: Number(trade.net) < 0 }">{{ formatDecimalText(trade.net, { signed:true, grouping:true }) }} 元</span></strong>
  </div>
  <p>{{ formatBeijingInstant(fill.fill_at) }}　{{ side(fill.signed_quantity) }}{{ leg === 'entry' ? '开仓' : '平今' }} {{ Math.abs(fill.signed_quantity) }} 手，成交价 {{ price(fill.price) }}，手续费 {{ price(fill.commission ?? fill.fee) }} 元，{{ fill.execution_policy === 'htdy_independent_cost_v2' ? '独立滑点 ' + price(fill.execution_cost!) + ' 元' : '滑点已计入成交价' }}。</p>
  <small>圆点为模拟成交价，折线为已完成分钟的收盘价。休市和缺失分钟压缩并断开显示。</small>
</template>

<style scoped>
.scroll { overflow:auto; background:var(--gy-bg-canvas); border-radius:6px; }
svg { display:block; width:100%; min-width:610px; font-size:13px; fill:var(--gy-text-secondary); }
.tools { display:flex; align-items:center; flex-wrap:wrap; gap:6px; margin-top:12px; }
p { margin:10px 0; }
.tools strong { margin-left:auto; }
.gain { color:var(--gy-up); }
.loss { color:var(--gy-down); }
button { background:var(--gy-bg-canvas); border:1px solid var(--gy-border); border-radius:4px; padding:6px 10px; cursor:pointer; color:inherit; }
button[aria-pressed="true"] { color:var(--gy-link); background:var(--gy-bg-selected); }
small { color:var(--gy-text-secondary); }
</style>
