<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch, type CSSProperties } from 'vue'
import { calculateMinute, type MinuteMode } from '@/utils/newowMinuteFormula'
import { minuteClock, minuteLayout, paintMinuteChart, type MinutePoint } from './newowMinuteRenderer'

const props = defineProps<{
  points: readonly MinutePoint[]
  previousClose: number
  upperLimit?: number | null
  lowerLimit?: number | null
  incomplete?: boolean
  sessionTimes?: readonly string[]
  totalSlots: number
}>()

const modes = [1, 2] as const
const mode = ref<MinuteMode>(1)
const formula = computed(() => {
  if (!props.incomplete) return calculateMinute(props.points, props.previousClose, mode.value)
  // Retain observed bars; every indicator stays empty until the session gap is repaired.
  return {
    ...calculateMinute([], props.previousClose, mode.value),
    prices: props.points.map(point => point.price),
    volumes: props.points.map(point => point.volume),
  }
})
const stats = computed(() => {
  const { prices, averagePrices, var6Arr, var7Arr } = formula.value
  return {
    latest: prices.at(-1), average: averagePrices.at(-1),
    high: prices.length && !props.incomplete ? Math.max(...prices) : undefined,
    low: prices.length && !props.incomplete ? Math.min(...prices) : undefined,
    sell: var6Arr.at(-1), buy: var7Arr.at(-1),
  }
})
const display = (v: number | null | undefined) => v != null && Number.isFinite(v) ? v.toFixed(2) : '--'

const plot = ref<HTMLElement>()
const width = ref(0)
const dark = ref(false)
const zoom = ref(1)
const start = ref(0)
const lastSlot = computed(() => Math.max(0, props.totalSlots - 1))
const windowSpan = computed(() => spanAtZoom(zoom.value))
const end = computed(() => start.value + windowSpan.value)
const layout = computed(() => minuteLayout(props.points, props.previousClose, width.value, start.value, end.value))
const hovered = ref<number | null>(null)

function spanAtZoom(value: number) {
  return Math.min(lastSlot.value, Math.max(29, Math.round(props.totalSlots / value) - 1))
}

function clamp(value: number, min: number, max: number) {
  return Math.max(min, Math.min(value, max))
}

function reset() {
  zoom.value = 1
  start.value = 0
  hovered.value = null
}

watch([() => props.totalSlots, () => props.points[0]?.time], reset)

const crosshair = computed(() => {
  const i = hovered.value
  if (i === null || !layout.value.indexes.includes(i)) return null
  const point = props.points[i]
  const x = layout.value.x(i)
  const y = layout.value.y(point.price)
  const pct = 100 * (point.price - props.previousClose) / props.previousClose
  const color = pct >= 0 ? '#ff3b30' : '#34c759'
  const style = { '--x': x + 'px', '--y': y + 'px', '--signal': color } as CSSProperties
  return {
    style, time: minuteClock(point.time), point, pct: (pct >= 0 ? '+' : '') + display(pct) + '%',
    tooltipStyle: { left: clamp(x + 8, 2, width.value - 146) + 'px', top: clamp(y - 63, 3, 242) + 'px' },
  }
})

function ratioAt(clientX: number) {
  const rect = plot.value!.getBoundingClientRect()
  const g = layout.value
  return clamp((clientX - rect.left - g.left) / (g.right - g.left), 0, 1)
}

function hoverAt(clientX: number) {
  const slot = start.value + ratioAt(clientX) * windowSpan.value
  const indexes = layout.value.indexes
  if (!indexes.length) {
    hovered.value = null
    return
  }
  const nearest = indexes.reduce((best, i) =>
    Math.abs(props.points[i].slot - slot) < Math.abs(props.points[best].slot - slot) ? i : best, indexes[0])
  hovered.value = props.incomplete && props.points[nearest].slot !== Math.round(slot) ? null : nearest
}

function zoomAt(value: number, slot: number, ratio: number) {
  zoom.value = clamp(value, 1, 8)
  const span = windowSpan.value
  start.value = clamp(Math.round(slot - span * ratio), 0, lastSlot.value - span)
  hovered.value = null
}

function wheel(e: WheelEvent) {
  if (!e.deltaY) return
  const ratio = ratioAt(e.clientX)
  zoomAt(Math.round(zoom.value) + (e.deltaY < 0 ? 1 : -1), start.value + ratio * windowSpan.value, ratio)
}

const pointers = new Map<number, { x: number; y: number }>()
let gesture: { start: number; x: number; span: number; distance: number; centerSlot: number; zoom: number } | undefined
let touchTap: { x: number; y: number; at: number } | undefined
let tapCandidate = false
function pointerPair() {
  const [a, b] = [...pointers.values()]
  return { distance: Math.hypot(a.x - b.x, a.y - b.y), centerX: (a.x + b.x) / 2 }
}

function beginGesture() {
  const first = pointers.values().next().value
  if (!first) {
    gesture = undefined
    return
  }
  const pair = pointers.size >= 2 ? pointerPair() : { distance: 0, centerX: first.x }
  gesture = {
    start: start.value, span: windowSpan.value, x: first.x, distance: pair.distance,
    zoom: zoom.value, centerSlot: start.value + ratioAt(pair.centerX) * windowSpan.value,
  }
}

function pointerDown(e: PointerEvent) {
  if (e.button !== 0) return
  pointers.set(e.pointerId, { x: e.clientX, y: e.clientY })
  plot.value!.setPointerCapture(e.pointerId)
  beginGesture()
  tapCandidate = pointers.size === 1
  if (tapCandidate) hoverAt(e.clientX)
  else hovered.value = null
}

function pointerMove(e: PointerEvent) {
  if (!pointers.has(e.pointerId) || !gesture) {
    if (!pointers.size && e.pointerType !== 'touch') hoverAt(e.clientX)
    return
  }
  pointers.set(e.pointerId, { x: e.clientX, y: e.clientY })
  if (pointers.size >= 2 && gesture.distance > 0) {
    const pair = pointerPair()
    zoomAt(gesture.zoom * pair.distance / gesture.distance, gesture.centerSlot, ratioAt(pair.centerX))
    return
  }
  const dx = e.clientX - gesture.x
  if (Math.abs(dx) > 4) tapCandidate = false
  const g = layout.value
  start.value = clamp(Math.round(gesture.start - dx * gesture.span / (g.right - g.left)), 0, lastSlot.value - windowSpan.value)
  hoverAt(e.clientX)
}

function pointerEnd(e: PointerEvent) {
  if (!pointers.delete(e.pointerId)) return
  if (tapCandidate && e.type === 'pointerup' && e.pointerType === 'touch') {
    const now = Date.now()
    if (touchTap && now - touchTap.at < 300 && Math.hypot(e.clientX - touchTap.x, e.clientY - touchTap.y) < 24) {
      reset()
      touchTap = undefined
    } else touchTap = { x: e.clientX, y: e.clientY, at: now }
  } else touchTap = undefined
  tapCandidate = false
  if (e.pointerType === 'touch' || e.type === 'pointercancel') hovered.value = null
  beginGesture()
}

function keyboard(e: KeyboardEvent) {
  const indexes = layout.value.indexes
  if (e.key === 'Escape' || e.key === 'Home') {
    e.preventDefault()
    reset()
  } else if (['+', '=', '-'].includes(e.key)) {
    e.preventDefault()
    zoomAt(Math.round(zoom.value) + (e.key === '-' ? -1 : 1), start.value + windowSpan.value / 2, 0.5)
  } else if (indexes.length && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
    e.preventDefault()
    const current = hovered.value === null ? indexes.length : indexes.indexOf(hovered.value)
    hovered.value = indexes[clamp(current + (e.key === 'ArrowLeft' ? -1 : 1), 0, indexes.length - 1)]
  }
}

let resizeObserver: ResizeObserver | undefined
let themeObserver: MutationObserver | undefined
let colorPreference: MediaQueryList | undefined
let animationFrame = 0

function updateTheme() {
  const el = plot.value
  if (!el) return
  const explicit = el.closest('[data-theme]')?.getAttribute('data-theme')
  const scheme = explicit || getComputedStyle(el).colorScheme
  dark.value = scheme === 'dark' || (scheme !== 'light' && !!colorPreference?.matches)
}

function schedulePaint() {
  cancelAnimationFrame(animationFrame)
  animationFrame = requestAnimationFrame(() => {
    if (!plot.value || width.value <= 0) return
    paintMinuteChart([...plot.value.querySelectorAll('canvas')], layout.value, props.points, formula.value, props.previousClose, dark.value, props.sessionTimes, props.incomplete)
  })
}

watch([layout, formula, dark, () => props.sessionTimes], schedulePaint, { flush: 'post' })
onMounted(() => {
  const el = plot.value!
  width.value = el.getBoundingClientRect().width
  resizeObserver = new ResizeObserver(() => {
    width.value = el.getBoundingClientRect().width
    schedulePaint()
  })
  resizeObserver.observe(el)
  colorPreference = window.matchMedia('(prefers-color-scheme: dark)')
  colorPreference.addEventListener('change', updateTheme)
  themeObserver = new MutationObserver(updateTheme)
  for (let parent: Element | null = el; parent; parent = parent.parentElement) {
    themeObserver.observe(parent, { attributes: true, attributeFilter: ['data-theme', 'class', 'style'] })
  }
  updateTheme()
  schedulePaint()
})
onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  themeObserver?.disconnect()
  colorPreference?.removeEventListener('change', updateTheme)
  cancelAnimationFrame(animationFrame)
})
</script>

<template>
  <section
    class="newow-minute" :class="{ 'minute-dark': dark }" aria-label="牛哇分时图"
    data-testid="newow-minute-chart" :data-window-start="start" :data-window-end="end" :data-incomplete="!!incomplete"
  >
    <div class="minute-info">
      <div class="minute-row">
        <span>分时价:<b>{{ display(stats.latest) }}</b></span>
        <span>均价:<b>{{ display(stats.average) }}</b></span>
        <span>最高:<b>{{ display(stats.high) }}</b></span>
        <span>最低:<b>{{ display(stats.low) }}</b></span>
        <span class="minute-modes">
          <button v-for="v in modes" :key="v" type="button" :data-algo-version="v" :aria-pressed="mode === v" @click="mode = v">分时{{ v }}</button>
        </span>
      </div>
      <div class="minute-row">
        <span class="sell-level">卖出参考:<b>{{ display(stats.sell) }}</b></span>
        <span class="buy-level">买入参考:<b>{{ display(stats.buy) }}</b></span>
        <span>涨停价:<b class="rise">{{ display(upperLimit) }}</b></span>
        <span>跌停价:<b class="fall">{{ display(lowerLimit) }}</b></span>
      </div>
    </div>
    <div
      ref="plot" class="minute-plots" tabindex="0" role="group"
      aria-label="分时、成交量、NEWOW1 趋势线和主力动向。滚轮或双指缩放，拖动平移，双击还原。左右方向键查看数据。"
      @wheel.prevent="wheel" @dblclick="reset" @keydown="keyboard" @blur="hovered = null"
      @pointerdown="pointerDown" @pointermove="pointerMove" @pointerup="pointerEnd" @pointercancel="pointerEnd"
      @lostpointercapture="pointerEnd" @pointerleave="!pointers.size && (hovered = null)"
    >
      <canvas class="minute-price" data-testid="newow-minute-price" role="img" aria-label="分时价、均价、高低带与买卖参考点" />
      <canvas class="minute-volume" data-testid="newow-minute-volume" role="img" aria-label="分钟成交量与五分钟均量线" />
      <canvas v-if="!incomplete" class="minute-trend" data-testid="newow-minute-trend" role="img" aria-label="NEWOW1 趋势线与买卖标记" />
      <canvas v-if="!incomplete" class="minute-force" data-testid="newow-minute-force" role="img" aria-label="主力动向：进场、洗盘、拉高、出货" />
      <div v-if="crosshair" class="crosshair" data-testid="newow-minute-crosshair" :style="crosshair.style">
        <i class="vertical" /><i class="horizontal" /><i class="point" />
        <span class="price-tag">{{ display(crosshair.point.price) }}</span>
        <span class="time-tag">{{ crosshair.time }}</span>
        <span class="minute-tip" :style="crosshair.tooltipStyle">
          <small>{{ crosshair.time }}</small>
          <strong>{{ display(crosshair.point.price) }} {{ crosshair.pct }}</strong>
          <small>成交量: {{ crosshair.point.volume }}</small>
        </span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.newow-minute {
  --minute-surface: #fafafa; --minute-header: #fff; --minute-muted: #666; --minute-text: #333;
  --minute-divider: #f0f0f0; --minute-border: #ccc; --minute-cross: rgba(0,0,0,.25);
  box-sizing: border-box; min-width: 0; width: 100%; font-family: -apple-system, BlinkMacSystemFont, sans-serif;
  background: var(--minute-surface); color: var(--minute-text);
}
.minute-dark {
  --minute-surface: #1c1c1e; --minute-header: #2c2c2e; --minute-muted: #aeaeb2; --minute-text: #e5e5e7;
  --minute-divider: #3a3a3c; --minute-border: #555; --minute-cross: rgba(255,255,255,.4);
}
.minute-info { padding: 4px 16px 6px; background: var(--minute-header); border-bottom: 1px solid var(--minute-divider); }
.minute-row { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 2px 8px; color: var(--minute-muted); font-size: 11px; line-height: 1.5; }
.minute-row span { white-space: nowrap; }
.minute-row b { margin-left: 2px; color: var(--minute-text); font-weight: 500; font-variant-numeric: tabular-nums; }
.minute-row .sell-level, .minute-row .sell-level b, .minute-row .rise { color: #e53935; }
.minute-row .buy-level, .minute-row .buy-level b, .minute-row .fall { color: #43a047; }
.minute-modes { display: inline-flex; gap: 3px; }
.minute-modes button { height: 24px; padding: 2px 8px; border: 1px solid var(--minute-border); border-radius: 4px; background: var(--minute-header); color: var(--minute-text); font: inherit; cursor: pointer; }
.minute-modes button[aria-pressed="true"] { border-color: #007aff; background: #007aff; color: #fff; }
.minute-plots { position: relative; width: 100%; min-width: 0; cursor: crosshair; touch-action: none; user-select: none; }
.minute-plots:focus-visible { outline: 2px solid #007aff; outline-offset: -2px; }
.minute-plots canvas { display: block; width: 100%; background: var(--minute-surface); }
.minute-price { height: 320px; }
.minute-volume { height: 80px; }
.minute-trend, .minute-force { height: 130px; margin-top: 4px; }
.crosshair { pointer-events: none; position: absolute; inset: 0; overflow: hidden; font-size: 10px; }
.crosshair > * { position: absolute; }
.vertical { left: var(--x); top: 0; bottom: 0; border-left: 1px dashed var(--minute-cross); }
.horizontal { top: var(--y); left: 0; right: 0; border-top: 1px dashed var(--minute-cross); }
.point { left: var(--x); top: var(--y); transform: translate(-50%, -50%); width: 6px; height: 6px; border-radius: 100%; background: var(--signal); }
.price-tag, .time-tag { padding: 2px 5px; border-radius: 3px; }
.price-tag { right: 3px; top: var(--y); transform: translateY(-50%); background: var(--signal); color: #fff; }
.time-tag { left: var(--x); top: 300px; transform: translateX(-50%); color: var(--minute-text); background: var(--minute-header); border: 1px solid var(--minute-border); }
.minute-tip { display: grid; min-width: 112px; padding: 5px 9px; background: rgba(18,18,18,.87); border-radius: 4px; line-height: 1.55; }
.minute-tip small { font-size: 10px; color: #ccc; }
.minute-tip strong { font-size: 11px; color: var(--signal); }
@media (max-width: 520px) {
  .minute-info { padding-inline: 6px; }
  .minute-row { column-gap: 5px; row-gap: 3px; }
}
</style>
