<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { readSpotQuotes } from '@/api/market'
import { spotReference, type SpotTable } from '@/utils/marketSpot'
import { marketHomePercent, marketHomePrice, marketHomeRatio } from '@/utils/marketHomePresentation'
import { formatBeijingInstant, formatMarketNumber } from '@/utils/marketDisplay'
import { productSectorLabel } from '@/utils/productDirectory'
import { readProductFavorites, saveProductFavorites } from '@/utils/marketProductFavorites'
import { boardQualityText, sortBoardRows, trendLabel, type BoardRow, type BoardSort } from '@/utils/marketHomeBoard'
import MarketHomeSpark from './MarketHomeSpark.vue'
import { useMarketWatchPreference, watchText } from '@/utils/marketWatchPreferences'

const props = defineProps<{ reloadSequence: number; rows: BoardRow[]; sector: string; liveStatus: string; dailyAsOf: string | null; stale: boolean; loading: boolean; directoryReady: boolean; needsRead: boolean; running: boolean; researchStatus: string }>()
const emit = defineEmits<{ sector: [value: string]; openView: [view: 'free' | 'newow', symbol: string]; refresh: [] }>()
const favorites = ref(readProductFavorites())
const onlyFavorites = useMarketWatchPreference('quote:favorites', false, value => value === true)
const query = useMarketWatchPreference('quote:query', '', value => watchText(value))
const selectedSymbol = useMarketWatchPreference('quote:selected', '', value => watchText(value, 12))
const expanded = useMarketWatchPreference('quote:expanded', '', value => watchText(value, 12))
const sort = useMarketWatchPreference<BoardSort>('quote:sort', 'change',
  value => ['symbol', 'price', 'spot', 'basis', 'basisRate', 'change', 'volume', 'interest', 'ratio', 'oiChange'].includes(String(value)) ? value as BoardSort : 'change')
const descending = useMarketWatchPreference('quote:descending', true, value => value !== false)
const rank = useMarketWatchPreference<'change' | 'volume' | 'interest'>('quote:rank', 'change',
  value => value === 'volume' || value === 'interest' ? value : 'change')
const sorts = [
  ['price', '最新价'], ['spot', '现货价'], ['basis', '基差'], ['basisRate', '基差率'], ['change', '涨跌幅'], ['volume', '成交量'], ['interest', '持仓量'], ['oiChange', '增仓率'], ['ratio', '量比'],
] as const
const ranks = [['change','涨跌幅'],['volume','成交量'],['interest','持仓量']] as const
const sectors = computed(() => [...new Set(props.rows.map(row => row.sector).filter(Boolean))])
const quoteDay = computed(() => props.rows.reduce((day, row) => row.quoteDay && row.quoteDay > day ? row.quoteDay : day, ''))
const tables = ref<SpotTable>({})
// Only while the board is open. Returning from sleep/another tab checks the current publication window.
function publicationPhase() {
  const beijing = new Date(Date.now() + 8 * 3600_000)
  const minute = beijing.getUTCHours() * 60 + beijing.getUTCMinutes()
  return beijing.toISOString().slice(0, 10) + '-' + [915, 995, 1030, 1080].filter(t => minute >= t).length
}
const phase = ref(publicationPhase())
let timer: ReturnType<typeof setInterval>
function checkPublication() {
  if (document.visibilityState === 'visible') phase.value = publicationPhase()
}
onMounted(() => {
  timer = setInterval(checkPublication, 60_000)
  document.addEventListener('visibilitychange', checkPublication)
})
onUnmounted(() => {
  clearInterval(timer)
  document.removeEventListener('visibilitychange', checkPublication)
})
watch([() => props.reloadSequence, quoteDay, phase], (_, __, onCleanup) => {
  if (!quoteDay.value) return
  const controller = new AbortController()
  let retry: ReturnType<typeof setTimeout> | undefined
  onCleanup(() => {
    clearTimeout(retry)
    controller.abort()
  })
  for (const source of ['rqdata', 'sunsirs', 'supplement'] as const) {
    async function load(first: boolean) {
      try {
        const result = await readSpotQuotes(source, controller.signal)
        if (controller.signal.aborted) return
        tables.value[source] = result.quotes
        if (Object.keys(result.quotes).length >= 6) return
      } catch {
        if (controller.signal.aborted) return
        tables.value[source] ??= {}
      }
      if (first && source === 'supplement') retry = setTimeout(() => void load(false), 125_000)
    }
    void load(true)
  }
}, { immediate: true })
const references = computed(() => props.rows.map(row => ({ ...row, ...spotReference(row, tables.value, quoteDay.value) })))
const available = computed(() => references.value.filter(row => row.spot !== null).length)
const spotCount = computed(() => references.value.filter(row => row.spot !== null && row.spotDay === quoteDay.value).length)
const filtered = computed(() => sortBoardRows(references.value.filter(row => {
  const search = query.value.trim().toLowerCase()
  return (!props.sector || row.sector === props.sector) && (!onlyFavorites.value || favorites.value.includes(row.symbol))
    && (!search || [row.name, row.symbol, row.contract].some(value => value?.toLowerCase().includes(search)))
}), sort.value, descending.value))
const picked = computed(() => filtered.value.find(row => row.symbol === selectedSymbol.value) ?? filtered.value[0])
const needsDailyMetrics = computed(() => props.needsRead && props.rows.some(row =>
  (!props.sector || row.sector === props.sector) && (!row.dailyAsOf || row.dailyAsOf !== props.dailyAsOf)))
const current = computed(() => props.rows.filter(row => row.quoteDay && row.quoteDay === quoteDay.value && row.change !== null))
const up = computed(() => current.value.filter(row => row.change! > 0).length)
const down = computed(() => current.value.filter(row => row.change! < 0).length)
const measured = computed(() => props.rows.filter(row => row.ratio !== null && row.dailyAsOf === props.dailyAsOf))
const ranking = computed(() => sortBoardRows(rank.value === 'change' ? current.value : props.rows.filter(row => row[rank.value] !== null && row.dailyAsOf === props.dailyAsOf), rank.value, true, rank.value === 'change').slice(0, 6))
const maxRank = computed(() => Math.max(0, ...ranking.value.map(row => Math.abs(row[rank.value] ?? 0))))
const tone = (value: number | null) => value === null || value === 0 ? '' : value > 0 ? 'positive' : 'negative'
const trendGlyph = { up: '↑', down: '↓', neutral: '→', unavailable: '—' }
function trendTitle(row: BoardRow) {
  return [trendLabel[row.daily] + ' / ' + trendLabel[row.weekly], boardQualityText(row)].filter(Boolean).join(' · ')
}

function selectRow(row: BoardRow) { selectedSymbol.value = row.symbol; expanded.value = expanded.value === row.symbol ? '' : row.symbol }
function showRanked(row: BoardRow) { query.value = ''; emit('sector', ''); onlyFavorites.value = false; selectedSymbol.value = row.symbol; expanded.value = row.symbol }
function toggleStar(symbol: string) {
  favorites.value = favorites.value.includes(symbol) ? favorites.value.filter(item => item !== symbol) : [...favorites.value, symbol]
  saveProductFavorites(favorites.value)
}
function setSort(key: BoardSort) { descending.value = sort.value === key ? !descending.value : key !== 'symbol'; sort.value = key }
function sortMark(key: BoardSort) { return sort.value === key ? descending.value ? ' ↓' : ' ↑' : ' ↕' }
</script>
<template>
  <div class="board-heading"><div><h1>行情总览</h1><p>{{ quoteDay ? '交易日 ' + quoteDay + ' · ' : '' }}{{ liveStatus }}</p></div>
    <button class="board-primary" :disabled="!picked" @click="picked && emit('openView','free',picked.symbol)">打开看盘 ›</button>
  </div>
  <p v-if="stale && dailyAsOf && needsRead" class="board-warning" role="status">保留截至 {{ dailyAsOf }} 的日周数据，部分品种待核验。</p>
  <div class="board-metrics">
    <article><small>观察品种</small><strong>{{ directoryReady || rows.length ? rows.length : '—' }}</strong><small>报价可用 {{ rows.filter(row => row.price !== null).length }} 个</small></article>
    <article><small>市场广度</small><strong><span class="positive">{{ current.length ? up : '—' }}</span> <em>/</em> <span class="negative">{{ current.length ? down : '—' }}</span></strong><div class="breadth" v-if="current.length"><i :style="{width: up / current.length * 100 + '%'}"/><b :style="{width: down / current.length * 100 + '%'}"/></div><small>上涨 / 下跌 · 同交易日</small></article>
    <article><small>成交活跃</small><strong>{{ measured.length ? measured.filter(row => row.ratio! >= 1.5).length : '—' }}<em> 个</em></strong><small>日线量比 ≥ 1.5 · 有值 {{ measured.length }} 个</small></article>
    <article><small>已加载日线指标</small><strong>{{ dailyAsOf ? rows.filter(row => row.dailyAsOf === dailyAsOf).length : '—' }} <em>/ {{ rows.length || '—' }}</em></strong><small>{{ dailyAsOf ? (stale ? '历史快照 · ' : '收盘 · ') + dailyAsOf : '暂无日线指标日期' }}</small></article>
  </div>
  <div class="board-grid"><section class="board-panel">
    <header class="board-panel-head"><h2>期货行情</h2><div class="board-actions">
      <button :aria-pressed="!onlyFavorites" @click="onlyFavorites = false">全部</button><button :aria-pressed="onlyFavorites" @click="onlyFavorites = true">★ 自选 {{ favorites.length }}</button>
    </div></header>
    <div class="board-sectors"><button :aria-pressed="!sector" @click="emit('sector','')">全部</button><button v-for="item in sectors" :key="item" :aria-pressed="sector === item" @click="emit('sector',item)">{{ productSectorLabel(item) }}</button></div>
    <div class="board-toolbar"><input v-model="query" type="search" placeholder="搜索品种 / 合约" aria-label="筛选期货行情"><small>现货参考 {{ available }}/{{ rows.length }} · 同日 {{ spotCount }} · 筛选 {{ filtered.length }}</small><RouterLink class="board-button" to="/market?panel=scan">市场扫描 ›</RouterLink></div>
    <div v-if="running || needsDailyMetrics" class="board-notice" role="status">{{ researchStatus || '部分日线指标暂不可用。' }}</div>
    <div class="board-table-wrap"><table class="board-prices"><thead><tr><th aria-label="自选"/><th><button @click="setSort('symbol')">品种{{ sortMark('symbol') }}</button></th><th>物理合约</th>
      <th v-for="[key, label] in sorts" :key="key" class="number"><button :class="{ active: sort === key }" @click="setSort(key)">{{ label }}{{ sortMark(key) }}</button></th><th>日线 / 周线</th><th/></tr></thead>
      <tbody><template v-for="row in filtered" :key="row.symbol"><tr :class="{ selected: expanded === row.symbol }" @click="selectRow(row)">
        <td><button class="board-star" :aria-pressed="favorites.includes(row.symbol)" :aria-label="(favorites.includes(row.symbol) ? '移出自选 ' : '加入自选 ') + row.name" @click.stop="toggleStar(row.symbol)">{{ favorites.includes(row.symbol) ? '★' : '☆' }}</button></td>
        <td><button class="board-name" :aria-expanded="expanded === row.symbol" @click.stop="selectRow(row)">{{ row.name }}<small>{{ row.symbol.toUpperCase() }}</small></button></td>
        <td class="mono">{{ row.contract ?? '—' }}</td><td class="number" :class="tone(row.change)" :title="row.quoteTime ?? row.quoteDay ?? ''">{{ marketHomePrice(row.price) }}</td>
        <td class="number" :title="row.note">{{ marketHomePrice(row.spot) }}<small v-if="row.spotUnit">{{ row.spotUnit }}</small><small v-if="row.spotDay && row.spotDay !== quoteDay" class="spot-date">{{ row.spotDay }}</small></td>
        <td class="number" :class="tone(row.basis)" :title="row.note">{{ row.basis !== null && row.basis > 0 ? '+' : '' }}{{ marketHomePrice(row.basis) }}</td>
        <td class="number" :class="tone(row.basisRate)" :title="row.note">{{ marketHomePercent(row.basisRate) }}</td>
        <td class="number" :class="tone(row.change)">{{ marketHomePercent(row.change) }}</td>
        <td class="number">{{ formatMarketNumber(row.volume,0) }}</td><td class="number">{{ formatMarketNumber(row.interest,0) }}</td>
        <td class="number" :class="tone(row.oiChange)">{{ marketHomePercent(row.oiChange) }}</td><td class="number">{{ marketHomeRatio(row.ratio) }}</td>
        <td :title="trendTitle(row)"><span :data-trend="row.daily">{{ trendGlyph[row.daily] }}</span> / <span :data-trend="row.weekly">{{ trendGlyph[row.weekly] }}</span> <small v-if="boardQualityText(row)" class="board-note">断点</small></td>
        <td><button class="board-link" @click.stop="emit('openView','newow',row.symbol)">看图 ›</button></td></tr>
        <tr v-if="expanded === row.symbol"><td colspan="14" class="board-expanded"><strong>{{ row.name }}</strong> · {{ row.contract || '合约待核验' }} · 日线 {{ trendLabel[row.daily] }} / 周线 {{ trendLabel[row.weekly] }} · {{ row.dailyAsOf ?? '收盘日期待核验' }} · {{ row.note }} <button @click="emit('openView','free',row.symbol)">自由看盘</button> <button @click="emit('openView','newow',row.symbol)">牛哇参考</button></td></tr>
      </template><tr v-if="!filtered.length"><td colspan="14" class="board-empty">{{ loading ? '正在读取行情…' : rows.length ? '没有匹配品种' : '暂无可读取的品种目录及行情' }}</td></tr></tbody>
    </table></div>
    <footer>现货为参考报价，股指取指数收盘，欧线取结算运价指数，原油取阿曼现货周报。基差＝现货价－期货最新价，基差率＝基差÷现货价。日期或规格不一致时不计算。<br>最新价按已完成报价显示，成交量、持仓量、量比和增仓率取同物理合约日线收盘。</footer>
  </section>
  <aside class="board-side"><section class="board-panel"><header class="board-panel-head"><h2>品种速览</h2><button v-if="picked" class="board-link" @click="emit('openView','free',picked.symbol)">看图 ›</button></header>
    <div v-if="picked" class="board-body"><strong>{{ picked.name }}</strong> <span class="mono">{{ picked.contract || picked.symbol.toUpperCase() }}</span><div class="board-bigquote" :class="tone(picked.change)">{{ marketHomePrice(picked.price) }} <small>{{ marketHomePercent(picked.change) }}</small></div>
      <p class="board-note">{{ picked.note }}</p><MarketHomeSpark :row="picked"/><div class="board-pair"><span>日线 <b :data-trend="picked.daily">{{ trendLabel[picked.daily] }}</b></span><span>周线 <b :data-trend="picked.weekly">{{ trendLabel[picked.weekly] }}</b></span></div>
      <p v-if="boardQualityText(picked)" class="board-note">{{ boardQualityText(picked) }}</p>
      <p class="board-note">{{ picked.source === 'completed_1m' ? '已完成分钟' : picked.source === 'completed_1d' ? '已完成日线' : '报价待核验' }} · {{ picked.quoteTime ? formatBeijingInstant(picked.quoteTime) : picked.quoteDay || '—' }}</p>
      <button class="board-full" @click="emit('openView','newow',picked.symbol)">查看牛哇参考图表 ›</button></div><div v-else class="board-empty">选择品种查看报价</div></section>
    <section class="board-panel"><header class="board-panel-head"><h2>市场排行</h2></header><div class="board-body"><div class="board-segment"><button v-for="[key,label] in ranks" :key="key" :aria-pressed="rank === key" @click="rank = key">{{ label }}</button></div>
      <button v-for="(row,index) in ranking" :key="row.symbol" class="board-rank" @click="showRanked(row)"><span>{{ String(index+1).padStart(2,'0') }}</span><span>{{ row.name }}<i :class="rank === 'change' ? tone(row.change) : ''" :style="{width: maxRank ? Math.abs(row[rank]!) / maxRank * 100 + '%' : '0%'}"/></span><b :class="rank === 'change' ? tone(row.change) : ''">{{ rank === 'change' ? marketHomePercent(row.change) : formatMarketNumber(row[rank],0) }}</b></button>
      <p v-if="!ranking.length" class="board-empty">暂无同日可比较数据</p></div></section>
    <section class="board-panel"><header class="board-panel-head"><h2>数据状态</h2><button class="board-link" @click="emit('refresh')">刷新</button></header><dl class="board-kv"><dt>行情连接</dt><dd>{{ liveStatus }}</dd><dt>指标收盘日</dt><dd>{{ dailyAsOf ?? '待核验' }}</dd><dt>数据源</dt><dd>RQData</dd></dl></section>
  </aside></div>
</template>
