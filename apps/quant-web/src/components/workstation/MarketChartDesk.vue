<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { CHART_PROFILES, DISPLAY_CATALOG, type ChartProfileId } from '@guiyi/quant-chart'
import JournalObservations from '@/pages/workstation/JournalObservations.vue'
import UiIcon from '@/components/common/UiIcon.vue'
import PricePeriodPane from './PricePeriodPane.vue'
import { captureObservationPane, fixedParameters, freezeObservation, type NewowObservationSource } from '@/utils/observationCapture'
import { chartLayerStatusLabels } from '@/utils/chartLayerStatus'
import { saveObservation } from '@/api/journalObservations'
import { type DetailChartSession, type ManualChartLevel } from '@/utils/detailChartSession'
import type { MarketDetailIdentity } from '@/types/marketDetail'
import { MARKET_FREQUENCIES, type BarData, type MarketHomeLiveItem, type MarketFrequency } from '@/types/market'
import type { ProductOption } from '@/utils/productSearch'

const props = defineProps<{
  identity: MarketDetailIdentity
  inactive?: boolean
  frequencies?: readonly MarketFrequency[]
  fixedEndpoint?: boolean
  newowEvidence?: NewowObservationSource
  session: DetailChartSession
  bars: BarData[]
  products: ProductOption[]
  quotes?: ReadonlyMap<string, MarketHomeLiveItem>
  staleQuotes?: boolean
  preferences: Record<string, unknown>
  status: string
}>()
const emit = defineEmits<{
  select: [option: ProductOption]
  period: [frequency: MarketFrequency]
  single: [visible: boolean]
}>()
const router = useRouter()
let viewGeneration = 0
let mounted = true
watch(
  router.currentRoute,
  () => {
    viewGeneration++
    reviewDialog.value?.close()
    dialog.value?.close()
    frozen.value = null
  },
  { flush: 'sync' },
)
onBeforeUnmount(() => {
  mounted = false
})
function read(key: string): unknown {
  try {
    return JSON.parse(localStorage.getItem('guiyi.workstation.desk.v1.' + key) || 'null')
  } catch {
    return null
  }
}
function persist(key: string, value: unknown) {
  try {
    localStorage.setItem('guiyi.workstation.desk.v1.' + key, JSON.stringify(value))
  } catch {
    /* Layout preferences are optional. */
  }
}
const initialDock = read('dock')
const dock = ref<'watch' | 'layers' | ''>(
  initialDock === 'layers' || initialDock === '' ? initialDock : 'watch',
)
const watchDockToggle = ref<HTMLButtonElement>()
const layerDockToggle = ref<HTMLButtonElement>()
const storedWidth = read('dockWidth')
const dockWidth = ref(
  typeof storedWidth === 'number' && Number.isFinite(storedWidth)
    ? Math.min(400, Math.max(160, storedWidth))
    : 214,
)
function setDockWidth(width: number) {
  dockWidth.value = Math.round(Math.max(160, Math.min(400, width)))
}
function resizeDock(event: PointerEvent) {
  const handle = event.currentTarget as HTMLElement
  const start = event.clientX
  const before = dockWidth.value
  handle.setPointerCapture(event.pointerId)
  const move = (e: PointerEvent) => setDockWidth(before + start - e.clientX)
  const stop = () => {
    handle.removeEventListener('pointermove', move)
    persist('dockWidth', dockWidth.value)
  }
  handle.addEventListener('pointermove', move)
  handle.addEventListener('lostpointercapture', stop, { once: true })
}
function resizeWithKey(event: KeyboardEvent) {
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
  event.preventDefault()
  setDockWidth(dockWidth.value + (event.key === 'ArrowLeft' ? 16 : -16))
  persist('dockWidth', dockWidth.value)
}
const favorites = defineModel<string[]>('favorites', { required: true })
const onlyFavorites = ref(favorites.value.length > 0),
  search = ref(''),
  layerSearch = ref('')
const products = computed(() =>
  props.products.filter(
    (p) =>
      (!onlyFavorites.value || favorites.value.includes(p.symbol)) &&
      (p.name + p.symbol + (props.quotes?.get(p.symbol)?.physicalContract ?? p.contract ?? '')).toLowerCase().includes(search.value.trim().toLowerCase()),
  ),
)
const quadPreference = ref(read('quad') === true)
const fixedHistory = computed(() => props.fixedEndpoint || props.identity.newowSource === 'canonical-recompute')
const quad = computed(() => !fixedHistory.value && quadPreference.value),
  periods = ['1w', '1d', '15m', '5m'] as const
const lastQuadPeriod = read('activeQuadPeriod')
const activePeriod = ref<MarketFrequency>(
  periods.find((p) => p === lastQuadPeriod) ?? periods.find((p) => p === props.identity.frequency) ?? '15m',
)
watch(activePeriod, (value) => persist('activeQuadPeriod', value))
watch(quad, (value) => emit('single', !value), { immediate: true, flush: 'sync' })
const charts = ref<InstanceType<typeof PricePeriodPane>[]>([])
const message = ref(''),
  note = ref(''),
  drawing = ref(false),
  busy = ref(false)
const dialog = ref<HTMLDialogElement>()
const frozen = shallowRef<Awaited<ReturnType<typeof freezeObservation>> | null>(null)
const previewUrl = ref('')
watch(frozen, (frame, _, cleanup) => {
  previewUrl.value = frame ? URL.createObjectURL(frame.png) : ''
  const url = previewUrl.value
  if (url) cleanup(() => URL.revokeObjectURL(url))
})
const reviewDialog = ref<HTMLDialogElement>()
const reviewOpen = ref(false)
const reviewDay = ref('')
const attempted = ref(false)
let captureId = ''
const key = computed(() =>
  [
    props.identity.symbol,
    props.identity.seriesKind,
    props.identity.contract || 'rank1',
    props.identity.frequency,
  ].join('/'),
)
const levels = shallowRef<ManualChartLevel[]>([])
watch(
  key,
  () => {
    drawing.value = false
    props.session.startPricePick()
    message.value = ''
    const saved = read('lines.' + key.value)
    levels.value = Array.isArray(saved)
      ? saved
          .filter(
            (v) => v && typeof v.contract === 'string' && typeof v.at === 'string' && Number.isFinite(v.price),
          )
          .slice(-32)
      : []
  },
  { immediate: true },
)
watch(
  levels,
  (l) => {
    props.session.setAnnotations(l)
    persist('lines.' + key.value, l)
  },
  { immediate: true, flush: 'post' },
)
onBeforeUnmount(() => {
  props.session.startPricePick()
  props.session.setAnnotations([])
})
const profile = computed<ChartProfileId>(() =>
  props.identity.view === 'newow'
    ? props.identity.newowMode === 'dual'
      ? 'newow_dual'
      : props.identity.strategy === 'main_rise'
        ? 'newow_main_rise'
        : props.identity.strategy === 'oscillation'
          ? 'newow_oscillation'
          : 'newow_trend'
    : props.identity.view === 'htdy'
      ? 'htdy'
      : 'free',
)
const catalog = computed(() =>
  CHART_PROFILES[profile.value].allowed
    .map((id) => ({ id, d: DISPLAY_CATALOG[id] }))
    .filter(
      ({ id, d }) => d && !d.retired && (id + d.label).toLowerCase().includes(layerSearch.value.toLowerCase()),
    ),
)
function toggleDock(kind: 'watch' | 'layers') {
  dock.value = dock.value === kind ? '' : kind
  persist('dock', dock.value)
}
function closeDock() {
  const toggle = dock.value === 'watch' ? watchDockToggle : layerDockToggle
  dock.value = ''
  persist('dock', dock.value)
  toggle.value?.focus()
}
function quoteChange(symbol: string) {
  const change = props.quotes?.get(symbol)?.priceChange
  return change == null ? '—' : (change > 0 ? '+' : '') + (change * 100).toFixed(2) + '%'
}
function favorite(symbol: string) {
  favorites.value = favorites.value.includes(symbol)
    ? favorites.value.filter((v) => v !== symbol)
    : [...favorites.value, symbol]
}
const layerFacts = shallowRef<ReturnType<DetailChartSession['inspectDisplayedLayers']>>([])
function refreshLayers() {
  layerFacts.value = props.session.inspectDisplayedLayers()
}
function pick() {
  if (quad.value) return
  drawing.value = !drawing.value
  message.value = drawing.value ? '点击主图上的价格位置。' : ''
  props.session.startPricePick(
    drawing.value
      ? (level) => {
          levels.value = [...levels.value.slice(-31), level]
          drawing.value = false
          message.value = '已标记 ' + level.contract + ' · ' + level.price.toFixed(2)
        }
      : undefined,
  )
}
function layout() {
  drawing.value = false
  props.session.startPricePick()
  quadPreference.value = !quad.value
  persist('quad', quadPreference.value)
}
function expand(p: MarketFrequency) {
  if (quad.value) layout()
  emit('period', p)
}
function activeChartDay() {
  const frequency = quad.value ? activePeriod.value : props.identity.frequency
  const day = quad.value
    ? charts.value.find((c) => c.$props.period === frequency)?.tradingDay()
    : props.bars.at(-1)?.trading_day
  return { day, frequency }
}
function review() {
  reviewDay.value = activeChartDay().day ?? ''
  reviewOpen.value = true
  reviewDialog.value?.showModal()
}
function writePlan() {
  const { day, frequency } = activeChartDay()
  if (!day) {
    message.value = '当前周期还没有可核对的交易日。'
    return
  }
  void router.push({
    name: 'trade-journal',
    query: { day, compose: 'plan', product: props.identity.symbol, frequency },
    state: { sourceChart: router.currentRoute.value.fullPath },
  })
}
async function capture() {
  if (busy.value) return
  const generation = viewGeneration
  busy.value = true
  message.value = ''
  try {
    const rows = quad.value
      ? periods.map((p) => {
          const chart = charts.value.find((c) => c.$props.period === p)
          if (!chart) throw new Error('等待四周期图表就绪。')
          return chart.capture()
        })
      : [captureObservationPane(props.session, props.identity, props.bars, levels.value, props.preferences, props.newowEvidence)]
    const result = await freezeObservation(
      props.identity.symbol,
      rows,
      quad.value ? activePeriod.value : props.identity.frequency,
    )
    if (!mounted || generation !== viewGeneration) return
    frozen.value = result
    note.value = ''
    captureId = crypto.randomUUID()
    attempted.value = false
    await nextTick()
    dialog.value?.showModal()
  } catch (e) {
    message.value = e instanceof Error ? e.message : '无法生成当前观察原图。'
  } finally {
    busy.value = false
  }
}
async function save() {
  const f = frozen.value
  if (!f || busy.value || !note.value.trim()) return
  const generation = viewGeneration
  busy.value = true
  attempted.value = true
  message.value = ''
  try {
    const result = await saveObservation(
      captureId,
      { note: note.value.trim(), trading_day: f.tradingDay, snapshot: f.snapshot },
      f.png,
    )
    if (!mounted || generation !== viewGeneration || frozen.value !== f) return
    dialog.value?.close()
    frozen.value = null
    await router.push({ name: 'trade-journal', query: { observation: result.id, day: f.tradingDay } })
  } catch {
    if (mounted && generation === viewGeneration) message.value = '保存结果未确认。重试会核对同一笔观察。'
  } finally {
    busy.value = false
  }
}
function keys(event: KeyboardEvent) {
  if (
    props.inactive ||
    event.altKey ||
    event.metaKey ||
    event.ctrlKey ||
    event.repeat ||
    dialog.value?.open || reviewDialog.value?.open ||
    (event.target instanceof HTMLElement &&
      event.target.closest('input,select,textarea,dialog,[contenteditable=true]'))
  )
    return
  if (event.key.toLowerCase() === 'w') toggleDock('watch')
  if (event.key.toLowerCase() === 'i') toggleDock('layers')
  const i = Number(event.key) - 1
  const frequency = MARKET_FREQUENCIES[i]
  if (!frequency || !/^[1-7]$/.test(event.key) || fixedHistory.value || quad.value) return
  if (props.identity.view === 'htdy' && frequency === '1m') return
  if (!props.frequencies || props.frequencies.includes(frequency)) expand(frequency)
}
onMounted(() => document.addEventListener('keydown', keys))
onBeforeUnmount(() => document.removeEventListener('keydown', keys))
</script>
<template>
  <section class="chart-desk" aria-label="我的看盘">
    <div class="desk-tools">
      <slot name="periods" :quad="quad" />
      <div class="layout-switch" role="group" aria-label="图表布局">
        <button type="button" :aria-pressed="!quad" @click="quad && layout()"><UiIcon name="chart" :size="14" />单图</button>
        <button type="button" :disabled="fixedHistory" :title="fixedHistory ? '当前图表绑定固定端点' : undefined" :aria-pressed="quad" @click="!quad && layout()">四周期</button>
      </div>
      <button ref="watchDockToggle" type="button" title="打开或收起品种列表（W）"
        :aria-pressed="dock === 'watch'" aria-keyshortcuts="W" @click="toggleDock('watch')"><UiIcon name="sidebar" :size="14" />品种 <kbd>W</kbd></button>
      <button ref="layerDockToggle" type="button" aria-keyshortcuts="I" :aria-pressed="dock === 'layers'" @click="toggleDock('layers')"><UiIcon name="layers" :size="14" />指标 <kbd>I</kbd></button>
      <button type="button" :disabled="quad" :aria-pressed="drawing" @click="pick">水平线</button>
      <button v-if="levels.length && !quad" type="button" @click="levels = levels.slice(0, -1)">
        撤销画线
      </button>
      <div class="zoom-tools" role="group" aria-label="图表视窗">
        <button type="button" aria-label="缩小" title="缩小" :disabled="quad || !bars.length" @click="session.zoom('out')">−</button>
        <button type="button" aria-label="放大" title="放大" :disabled="quad || !bars.length" @click="session.zoom('in')">＋</button>
        <button type="button" :disabled="quad || !bars.length" @click="session.scrollToLatest()">回到最新</button>
      </div>
      <button type="button" @click="writePlan">品种观察计划</button>
      <button class="save" type="button" :disabled="busy" @click="capture">保存观察</button>
      <button type="button" @click="review">观察回看</button>
    </div>
    <slot name="below-tools" :quad="quad" />
    <p v-if="message && !dialog?.open" role="status">{{ message }}</p>
    <div class="desk-columns" :class="{ 'has-dock': dock }" :style="{ '--desk-dock-width': dockWidth + 'px' }">
      <div class="desk-plot">
        <div v-if="quad" class="four">
          <PricePeriodPane
            v-for="p in periods"
            :key="p"
            ref="charts"
            :identity="identity"
            :period="p"
            :active="p === activePeriod"
            @activate="activePeriod = p"
            @expand="expand(p)"
          />
        </div>
        <p v-if="quad" class="quad-caption"><strong>四周期</strong>周线 / 日线 / 15分钟 / 5分钟 · 独立价格与成交量<span>双击图窗进入单图</span></p>
        <slot v-else />
      </div>
      <aside v-if="dock">
        <div
          role="separator"
          aria-label="调整侧栏宽度"
          aria-orientation="vertical"
          :aria-valuenow="dockWidth"
          :aria-valuemin="160"
          :aria-valuemax="400"
          tabindex="0"
          class="desk-resize"
          @pointerdown.prevent="resizeDock"
          @keydown="resizeWithKey"
        ></div>
        <header>
          <strong>{{ dock === 'watch' ? '品种列表' : '指标与图层' }}</strong
          ><button type="button" aria-label="收起侧栏" @click="closeDock">×</button>
        </header>
        <template v-if="dock === 'watch'"
          ><div class="switch">
            <button :aria-pressed="!onlyFavorites" @click="onlyFavorites = false">全市场</button
            ><button :aria-pressed="onlyFavorites" @click="onlyFavorites = true">
              自选 {{ favorites.length }}
            </button>
          </div>
          <input v-model="search" aria-label="搜索列表" placeholder="品种、代码或合约" />
          <div class="list">
            <div v-for="p in products" :key="p.symbol" class="item" :class="{ selected: p.symbol === identity.symbol }">
              <button :aria-pressed="p.symbol === identity.symbol" @click="emit('select', p)">
                <span>{{ p.name }} <small>{{ quotes?.get(p.symbol)?.physicalContract ?? p.contract ?? p.symbol.toUpperCase() }}</small></span>
                <span v-if="quotes?.get(p.symbol)?.price != null" class="watch-quote" :title="(staleQuotes ? '保留快照 · ' : '') + (quotes.get(p.symbol)?.barEnd ?? '')">
                  {{ quotes.get(p.symbol)?.price?.toLocaleString('zh-CN', { maximumFractionDigits: 4 }) }}
                  <small :class="(quotes.get(p.symbol)?.priceChange ?? 0) > 0 ? 'up' : (quotes.get(p.symbol)?.priceChange ?? 0) < 0 ? 'down' : ''">{{ quoteChange(p.symbol) }}</small>
                </span></button
              ><button
                :aria-pressed="favorites.includes(p.symbol)"
                :aria-label="(favorites.includes(p.symbol) ? '移出' : '加入') + '自选 ' + p.name"
                @click="favorite(p.symbol)"
              >
                {{ favorites.includes(p.symbol) ? '★' : '☆' }}
              </button>
            </div>
            <p v-if="!products.length">
              {{
                status === 'loading'
                  ? '读取品种目录…'
                  : status === 'error'
                    ? '品种目录不可用'
                    : '当前列表没有匹配品种'
              }}
            </p>
          </div></template
        >
        <p v-else-if="quad">四周期显示价格与成交量。双击一个周期可进入单图设置指标。</p>
        <template v-else
          ><input
            v-model="layerSearch"
            aria-label="查找指标"
            placeholder="查找指标或来源 ID"
          />
          <slot v-if="!layerSearch.trim()" name="settings" />
          <div class="list">
            <details v-for="{ id, d } in catalog" :key="id" @toggle="refreshLayers">
              <summary>
                {{ d!.label }}
                <small>{{ { main: '主图', volume: '量能轨', auxiliary: '副图' }[d!.pane] }}</small>
              </summary>
              <code>{{ id }}</code>
              <p>
                {{
                  d!.source.type === 'quant_feature'
                    ? '量化计算中心 · ' + d!.source.featureId
                    : d!.source.type === 'business_fact'
                      ? d!.source.owner
                      : d!.source.version
                }}
              </p>
              <p v-if="Object.keys(fixedParameters(id)).length">
                固定参数
                {{
                  Object.entries(fixedParameters(id))
                    .map(([k, v]) => k + ' ' + v)
                    .join(' / ')
                }}
              </p>
              <template
                v-for="fact in layerFacts.filter((f) => f.indicatorId === id)"
                :key="fact.indicatorId + String(fact.pane)"
              >
                <p>{{ chartLayerStatusLabels[fact.status] }} · {{ fact.formulaVersion || '未提供公式版本' }}</p>
                <p>截止 {{ fact.dataCutoff || '尚无输出' }}</p>
                <p v-if="fact.lastError">{{ fact.lastError }}</p>
              </template>
              <p v-if="!layerFacts.some((f) => f.indicatorId === id)">当前图未挂载</p>
              <p v-if="d!.retrospective">回看重绘 · 仅供观察</p>
              <button type="button" @click="refreshLayers">刷新状态</button>
            </details>
          </div></template
        >
      </aside>
    </div>
  color: var(--gy-text-primary);
  background: var(--gy-chart-bg);
