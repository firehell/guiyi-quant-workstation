<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRouter } from 'vue-router'
import { CHART_PROFILES, DISPLAY_CATALOG, type ChartProfileId } from '@guiyi/quant-chart'
import JournalObservations from '@/pages/workstation/JournalObservations.vue'
import UiIcon from '@/components/common/UiIcon.vue'
import PricePeriodPane from './PricePeriodPane.vue'
import { capturedIndicatorLabels, captureObservationPane, fixedParameters, freezeObservation, newowObservationSourceLabels, type NewowObservationSource } from '@/utils/observationCapture'
import { formatBeijingInstant, marketFrequencyLabel } from '@/utils/marketDisplay'
import { chartLayerStatusLabels } from '@/utils/chartLayerStatus'
import { saveObservation } from '@/api/journalObservations'
import { type DetailChartSession, type ManualChartLevel } from '@/utils/detailChartSession'
import type { MarketDetailIdentity } from '@/types/marketDetail'
import { MARKET_FREQUENCIES, type BarData, type MarketHomeLiveItem, type MarketFrequency } from '@/types/market'
import type { ProductOption } from '@/utils/productSearch'
import { isFreeChartStudy, type FreeChartStudy } from '@/utils/marketChartStudies'
import { SUBING_CROSS_VOLUME, supportsSubingChart } from '@/utils/subingCrossVolume'
import { candidatePreview } from '@/utils/candidatePreview'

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
  freeStudies?: readonly FreeChartStudy[]
  status: string
}>()
const emit = defineEmits<{
  select: [option: ProductOption]
  period: [frequency: MarketFrequency]
  single: [visible: boolean]
  toggleFreeStudy: [id: FreeChartStudy]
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
const moreTools = ref(false)
const initialDock = read('dock')
type DeskDock = 'watch' | 'layers' | ''
const singleDock = ref<DeskDock>(
  initialDock === 'layers' || initialDock === '' || initialDock === 'watch'
    ? initialDock : window.matchMedia('(max-width: 660px)').matches ? '' : 'watch',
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
const initialQuadDock = read('quadDock')
const quadDock = ref<DeskDock>(initialQuadDock === 'watch' || initialQuadDock === 'layers' ? initialQuadDock : '')
const dock = computed({
  get: () => quad.value ? quadDock.value : singleDock.value,
  set: (value: DeskDock) => {
    if (quad.value) quadDock.value = value
    else singleDock.value = value
    persist(quad.value ? 'quadDock' : 'dock', value)
  },
})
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
const selectedProductName = computed(() => props.products.find(p => p.symbol === props.identity.symbol)?.name ?? props.identity.symbol.toUpperCase())
const frozenPanes = computed(() => frozen.value?.snapshot.panes.map(pane => ({
  pane, labels: [...new Set(['K 线', '成交量', ...capturedIndicatorLabels(pane)])],
  reference: pane.source.newow as NewowObservationSource | undefined,
})) ?? [])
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
      ({ id, d }) => d && !d.retired && (!isFreeChartStudy(id) || props.identity.view === 'free')
        && (id + d.label).toLowerCase().includes(layerSearch.value.toLowerCase()),
    ),
)
function toggleDock(kind: 'watch' | 'layers') {
  dock.value = dock.value === kind ? '' : kind
}
function closeDock() {
  const toggle = dock.value === 'watch' ? watchDockToggle : layerDockToggle
  dock.value = ''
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
const subingSupported = computed(() => !candidatePreview.enabled && !quad.value
  && supportsSubingChart(props.identity.frequency, props.identity.seriesKind))
async function toggleFreeStudy(id: string) {
  if (profile.value !== 'free' || !isFreeChartStudy(id)) return
  if (id === SUBING_CROSS_VOLUME && !subingSupported.value) return
  emit('toggleFreeStudy', id)
  await nextTick()
  refreshLayers()
}
function toggleTools() {
  if (drawing.value) pick()
  moreTools.value = !moreTools.value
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
  reviewDay.value = frozen.value?.tradingDay ?? activeChartDay().day ?? ''
  reviewOpen.value = true
  reviewDialog.value?.showModal()
}
function reviewToCapture() {
  reviewDialog.value?.close()
  // A review opened over an existing capture returns to the same frozen PNG and note.
  if (!dialog.value?.open) void capture()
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
    state: { sourceChart: router.currentRoute.value.fullPath, sourceProductName: selectedProductName.value,
      sourceContract: quad.value ? charts.value.find(c => c.$props.period === frequency)?.physicalContract() : props.bars.at(-1)?.physicalContract },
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
      <div class="zoom-tools" role="group" aria-label="图表视窗">
        <button type="button" aria-label="缩小" title="缩小" :disabled="quad || !bars.length" @click="session.zoom('out')">−</button>
        <button type="button" aria-label="放大" title="放大" :disabled="quad || !bars.length" @click="session.zoom('in')">＋</button>
        <button type="button" :disabled="quad || !bars.length" @click="session.scrollToLatest()">回到最新</button>
      </div>
      <button class="save" type="button" :disabled="busy" @click="capture">保存观察</button>
      <slot name="actions" :quad="quad" />
      <RouterLink :to="{ name: 'trade-journal', query: { tab: 'pending', product: identity.symbol.toUpperCase() } }">品种复盘</RouterLink>
      <button type="button" :aria-expanded="moreTools" aria-controls="chart-more-tools" @click="toggleTools">更多工具</button>
    </div>
    <div v-show="moreTools" id="chart-more-tools" class="desk-tools secondary-tools">
      <button type="button" :disabled="quad" :aria-pressed="drawing" @click="pick">水平线</button>
      <button v-if="levels.length && !quad" type="button" @click="levels = levels.slice(0, -1)">
        撤销画线
      </button>
      <button type="button" @click="writePlan">品种观察计划</button>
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
              <label v-if="profile === 'free' && isFreeChartStudy(id)">
                <input type="checkbox" :aria-label="'显示 ' + d!.label"
                  :disabled="id === SUBING_CROSS_VOLUME && !subingSupported"
                  :checked="(id !== SUBING_CROSS_VOLUME || subingSupported) && freeStudies?.includes(id)"
                  @change="toggleFreeStudy(id)" />
                显示 {{ d!.label }}
              </label>
              <p v-if="id === SUBING_CROSS_VOLUME">
                <template v-if="candidatePreview.enabled">预览环境不读取苏冰量价共振。</template>
                <template v-else-if="!subingSupported">请在实际主力或实月合约单图查看，支持 5、15、30、60 分钟和日、周线。</template>
                <template v-else>EMA21 上方看多、下方看空，逆向交叉提示减仓。前量倍数比较上一根 K 线，共振统计 15、30、60 分钟和日线的同向 MACD。</template>
              </p>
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
                :key="fact.indicatorId + String(fact.pane) + fact.sourceStage"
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
    <dialog ref="reviewDialog" class="observation-dialog" aria-label="观察回看" @close="reviewOpen = false">
      <header><h3>观察回看</h3><button type="button" aria-label="关闭观察回看" @click="reviewDialog?.close()">×</button></header>
      <label>交易日 <input v-model="reviewDay" type="date" /></label>
      <JournalObservations v-if="reviewOpen && reviewDay" :anchor="reviewDay" period="day" :chart-product="identity.symbol.toUpperCase()" />
      <p v-else>选择交易日查看已保存的观察。</p>
      <footer class="observation-actions">
        <button v-if="!frozen" type="button" @click="reviewDialog?.close()">返回图表</button>
        <button class="save" type="button" @click="reviewToCapture">{{ frozen ? '返回待保存观察' : '保存新观察' }}</button>
      </footer>
    </dialog>
    <dialog ref="dialog" class="observation-dialog" @close="frozen = null" aria-labelledby="observation-dialog-title" @cancel="busy && $event.preventDefault()">
      <form @submit.prevent="save">
        <h3 id="observation-dialog-title">保存行情观察</h3>
        <p v-if="frozen">
          {{ selectedProductName }} · {{ frozen.snapshot.physical_contract }} ·
          {{ frozen.snapshot.panes.map((p) => p.frequency).join(' / ') }} · {{ frozen.tradingDay }}
        </p>
        <img v-if="previewUrl" class="capture-preview" :src="previewUrl" alt="待保存的原始行情快照" />
        <div v-if="frozen" class="capture-facts" aria-label="冻结视窗的图层与截止">
          <p v-for="{ pane, labels, reference } in frozenPanes" :key="pane.id">
            <strong>{{ marketFrequencyLabel(pane.frequency) }} · {{ pane.physical_contract }}</strong>
            <span>可见行情截至 {{ formatBeijingInstant(pane.window.to) }}</span>
            <span>图层：{{ labels.join('、') }}</span>
            <span>画线 {{ pane.drawings.length }} 条</span>
            <span v-if="reference">{{ newowObservationSourceLabels[reference.kind] }} · 参考截至 {{ formatBeijingInstant(reference.cutoff) }} · 版本 {{ reference.revision.slice(0, 12) }}</span>
          </p>
        </div>
        <label
          >观察依据<textarea
            v-model="note"
            maxlength="2000"
            required
            :readonly="attempted"
            placeholder="记下现在看到了什么，以及后续要核对什么。"
          ></textarea>
        </label>
        <p v-if="message" role="status">{{ message }}</p>
        <div class="observation-actions">
          <button type="button" class="review-saved" :disabled="busy" @click="review">查看已保存观察</button>
          <button type="button" :disabled="busy" @click="dialog?.close()">取消</button
          ><button type="submit" :disabled="busy || !note.trim()">
            {{ attempted ? '核对并保存' : '保存原图与观察' }}
          </button>
        </div>
      </form>
    </dialog>
  </section>
</template>
<style scoped>
.chart-desk {
  min-width: 0;
  color: var(--gy-text-primary);
  background: var(--gy-chart-bg);
  border: 1px solid #2a3848;
  border-radius: 5px;
  margin-block: 6px;
}
.desk-tools,
.desk-tools > div,
aside header,
.switch,
.item {
  display: flex;
  align-items: center;
  gap: 5px;
}
.desk-tools {
  padding: 6px;
  background: #192432;
  flex-wrap: wrap;
}
.desk-tools { gap: 4px; border-bottom: 1px solid var(--gy-border); background: var(--gy-bg-panel); }
.secondary-tools { justify-content: flex-end; }
.desk-tools :deep(a) { font-size: 12px; padding: 5px 7px; white-space: nowrap; color: var(--gy-link); }
.desk-tools :deep(a:hover) { background: var(--gy-bg-hover); }
.desk-tools > .zoom-tools { margin-left: auto; gap: 3px; }
.desk-tools .layout-switch { padding-inline: 6px; border-inline: 1px solid var(--gy-border); }
.desk-tools button { display: inline-flex; align-items: center; justify-content: center; gap: 4px; white-space: nowrap; }
.desk-tools kbd { color: var(--gy-text-muted); font: 10px var(--gy-font-mono); }
.desk-tools :deep(.chart-reference-toolbar) { padding: 0; border: none; }
.quad-caption { display: flex; align-items: center; gap: 8px; margin: 0; padding: 6px 8px; color: var(--gy-text-secondary); font-size: 11px; }
.quad-caption span { margin-left: auto; }

.desk-tools span,
small,
code {
  color: var(--gy-text-secondary);
  font-size: 11px;
}
.chart-desk button,
.chart-desk input,
.chart-desk textarea {
  font: inherit;
  color: inherit;
  background: var(--gy-bg-panel);
  border: 1px solid var(--gy-border-strong);
  border-radius: var(--gy-radius-md);
  padding: 4px 7px;
}
.chart-desk button {
  cursor: pointer;
  font-size: 12px;
  min-height: 28px;
}
.chart-desk button[aria-pressed='true'] {
  color: var(--gy-link);
  background: var(--gy-bg-selected);
  box-shadow: inset 0 -2px var(--gy-accent);
}
.chart-desk :is(.save, dialog button[type='submit']) {
  color: var(--gy-text-on-accent);
  background: var(--gy-accent);
}
.chart-desk :is(.save, dialog button[type='submit']):hover:not(:disabled) { background: var(--gy-accent-hover); }
.chart-desk :is(.save, dialog button[type='submit']):active:not(:disabled) { background: var(--gy-accent-pressed); }
.chart-desk button:disabled {
  opacity: 0.5;
}
.desk-columns {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
}
.desk-columns.has-dock {
  grid-template-columns: minmax(0, 1fr) clamp(175px, 16vw, 255px);
}
.desk-plot {
  min-width: 0;
}
.four {
  display: grid;
  grid-template-columns: 1fr 1fr;
  min-width: 0;
}
.four > * {
  min-width: 0;
}
aside {
  background: var(--gy-bg-panel);
  border-left: 1px solid #2a3848;
  min-width: 0;
  padding: 8px;
  overflow-wrap: anywhere;
}
.chart-desk aside header {
  justify-content: space-between;
}
.chart-desk aside input:not([type=checkbox]):not([type=color]) {
  box-sizing: border-box;
  width: 100%;
  margin: 6px 0;
}
.list {
  max-height: 65vh;
  overflow: auto;
}
.item {
  margin: 2px 0;
}
.item { border-bottom: 1px solid var(--gy-border); padding: 2px; }
.item.selected { background: var(--gy-bg-selected); }
.item button { border:none; background:transparent; }
.item button[aria-pressed=true] { background:transparent; box-shadow:none; }
.item button:nth-child(2) { color:var(--gy-text-muted); }
.item button:nth-child(2)[aria-pressed=true] { color:#e6ba74; }
.watch-quote { text-align:right; font:12px var(--gy-font-mono); }
.watch-quote .up {color:var(--gy-up)} .watch-quote .down {color:var(--gy-down)}
.item button:first-child {
  display:flex; align-items:center; justify-content:space-between; gap:4px;
  flex: 1;
  text-align: left;
}
.item small {
  display: block;
}
summary {
  cursor: pointer;
  padding: 5px 0;
}
aside p,
.chart-desk > p {
  font-size: 12px;
  padding: 3px 6px;
}
.chart-desk dialog {
  background: var(--gy-bg-overlay);
  color: var(--gy-text-primary);
  border: 1px solid var(--gy-border-strong);
  border-radius: var(--gy-radius-xl);
  max-width: 460px;
  width: 80%;
}
.chart-desk dialog::backdrop { background: var(--gy-overlay-backdrop); }
.chart-desk dialog textarea {
  display: block;
  width: 100%;
  box-sizing: border-box;
  min-height: 85px;
  margin: 5px 0;
}
.desk-columns.has-dock {
  grid-template-columns: minmax(0, 1fr) min(var(--desk-dock-width), 32%);
}
aside {
  position: relative;
}
.desk-resize {
  position: absolute;
  left: -3px;
  top: 0;
  bottom: 0;
  width: 6px;
  cursor: col-resize;
  touch-action: none;
}
.desk-resize:focus-visible,
.desk-resize:hover {
  background: #4883a7;
}
.chart-desk aside :deep(.desk-generic-studies) {
  border: 0;
  padding: 8px 0;
  margin: 8px 0;
  display: grid;
  gap: 5px;
}
.chart-desk aside :deep(.desk-generic-studies input) {
  width: auto;
  margin-right: 6px;
}
@media (max-width: 920px) {
  .desk-columns.has-dock {
    grid-template-columns: minmax(0, 1fr) min(var(--desk-dock-width), 34%);
  }
}
.chart-desk dialog.observation-dialog { position:fixed; inset:0; margin:auto; width:min(820px,calc(100vw - 32px)); max-width:100%; max-height:84dvh; overflow:auto; padding:18px; }
.observation-actions { display:flex; justify-content:flex-end; gap:8px; margin-top:14px; flex-wrap:wrap; }
.review-saved { margin-right:auto; }
.capture-facts p { display:flex; flex-wrap:wrap; column-gap:12px; margin:5px 0; font-size:12px; color:var(--gy-text-secondary); }
.observation-dialog header { display:flex; align-items:center; justify-content:space-between; margin-bottom:12px; }
.observation-dialog h3 { margin:0 0 8px; }
.capture-preview { display:block; width:100%; max-height:40vh; object-fit:contain; background:#101720; margin:8px 0 12px; }
@media (max-width: 660px) {
  .desk-columns.has-dock { grid-template-columns: minmax(0, 1fr); }
  .desk-columns.has-dock > aside { grid-row: 1; max-height: 45dvh; overflow: auto; border-bottom: 1px solid var(--gy-border); border-left: 0; }
  .desk-resize { display: none; }
  .desk-tools > .zoom-tools { margin-left: 0; }
  .quad-caption { flex-wrap: wrap; }
}
</style>
