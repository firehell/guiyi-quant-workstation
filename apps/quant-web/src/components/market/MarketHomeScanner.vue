<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { boardQualityText, defaultScan, missingScanInputs, scanBoardRows, trendLabel, type BoardRow, type BoardScan } from '@/utils/marketHomeBoard'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { productSectorLabel } from '@/utils/productDirectory'
import { marketHomePercent, marketHomeRatio } from '@/utils/marketHomePresentation'

import { useMarketWatchPreference, watchText } from '@/utils/marketWatchPreferences'

const props = defineProps<{ rows: BoardRow[]; hourlyRows: BoardRow[]; needsRead: boolean; loading: boolean; running: boolean; status: string; stale: boolean; hourlyStale: boolean }>()
const emit = defineEmits<{ chart: [symbol: string, contract: string, period: '1d' | '1w' | '60m']; run: [sector: string, hourly: boolean]; cancel: [] }>()
function scanPreference(value: unknown): BoardScan {
  const input = value as Partial<BoardScan> | null
  return {
    sector: watchText(input?.sector),
    period: input?.period === '60m' || input?.period === '1w' ? input.period : '1d',
    direction: input?.direction === 'up' || input?.direction === 'down' || input?.direction === 'neutral' ? input.direction : '',
    volumeMin: threshold(input?.volumeMin, null), slopeMin: threshold(input?.slopeMin, null),
    oiMin: threshold(input?.oiMin, null), breakout: input?.breakout === true, resonance: input?.resonance === true,
  }
}
function threshold<T extends number | '' | null>(value: unknown, fallback: T): number | T {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}
const draft = useMarketWatchPreference('scan:draft', { ...defaultScan }, scanPreference)
const applied = useMarketWatchPreference('scan:applied', { ...defaultScan }, scanPreference)
const submitted = useMarketWatchPreference('scan:submitted', false, value => value === true)
const ratioEnabled = useMarketWatchPreference('scan:ratio-enabled', false, value => value === true)
const oiEnabled = useMarketWatchPreference('scan:oi-enabled', false, value => value === true)
const slopeEnabled = useMarketWatchPreference('scan:slope-enabled', false, value => value === true)
const minSlope = useMarketWatchPreference<number | ''>('scan:slope', 0, value => threshold(value, ''))
const minRatio = useMarketWatchPreference<number | ''>('scan:ratio', 1.5, value => threshold(value, ''))
const minOi = useMarketWatchPreference<number | ''>('scan:oi', 0, value => threshold(value, ''))
const sectors = computed(() => [...new Set(props.rows.map(row => row.sector))])
const scopeRows = computed(() => (applied.value.period === '60m' ? props.hourlyRows : props.rows)
  .filter(row => !applied.value.sector || row.sector === applied.value.sector))
const latestDay = computed(() => scopeRows.value.reduce((latest, row) => row.dailyAsOf && row.dailyAsOf > latest ? row.dailyAsOf : latest, ''))
const usable = computed(() => scopeRows.value.filter(row => row.dailyAsOf && row.dailyAsOf === latestDay.value))
const lagging = computed(() => scopeRows.value.filter(row => row.dailyAsOf && row.dailyAsOf !== latestDay.value).map(row => row.symbol.toUpperCase()))
const coverage = computed(() => {
  const evaluated = [], missing = new Map<string, string[]>()
  for (const row of scopeRows.value) {
    const fields = row.dailyAsOf && row.dailyAsOf !== latestDay.value ? ['同日快照'] : missingScanInputs(row, applied.value)
    if (!fields.length) evaluated.push(row)
    for (const field of fields) {
      if (!missing.has(field)) missing.set(field, [])
      missing.get(field)!.push(row.symbol.toUpperCase())
    }
  }
  return { evaluated, missing, excluded: scopeRows.value.length - evaluated.length }
})
const matched = computed(() => scanBoardRows(coverage.value.evaluated, applied.value))
const emptyText = computed(() => {
  if (props.loading || props.running) return '正在读取已完成周期数据…'
  if (!scopeRows.value.length) return '本次范围没有已核验的品种目录。'
  if (!usable.value.length && props.needsRead && !props.status) return '点击执行筛选，按所选板块读取物理合约日线。'
  if (!coverage.value.evaluated.length) return '当前条件缺少可核验输入，无法判定匹配。'
  return coverage.value.excluded ? '已核验品种中没有匹配项，其余品种覆盖不足。' : '已核验全部范围，没有品种符合当前条件。'
})
const valid = computed(() => (!ratioEnabled.value || typeof minRatio.value === 'number' && Number.isFinite(minRatio.value) && minRatio.value >= 0)
  && (!slopeEnabled.value || typeof minSlope.value === 'number' && Number.isFinite(minSlope.value))
  && (!oiEnabled.value || typeof minOi.value === 'number' && Number.isFinite(minOi.value)))
function apply(read = true) {
  if (!valid.value) return
  applied.value = { ...draft.value, volumeMin: ratioEnabled.value ? Number(minRatio.value) : null, oiMin: oiEnabled.value ? Number(minOi.value) : null, slopeMin: slopeEnabled.value ? Number(minSlope.value) : null }
  if (read) {
    submitted.value = true
    revalidate()
  }
}
function revalidate() {
  if (submitted.value && (props.needsRead || applied.value.period === '60m')) {
    emit('run', applied.value.sector, applied.value.period === '60m')
  }
}
defineExpose({ revalidate })
onMounted(revalidate)
function reset() {
  submitted.value = false
  draft.value = { ...defaultScan }; ratioEnabled.value = false; oiEnabled.value = false; minRatio.value = 1.5; minOi.value = 0; minSlope.value = 0; slopeEnabled.value = false; emit('cancel'); apply(false)
}
const resultSummary = computed(() => {
  const f: BoardScan = applied.value
  return [f.period === '60m' ? '60 分钟' : f.period === '1d' ? '日线' : '周线', f.sector ? productSectorLabel(f.sector) : '全部板块', f.direction ? trendLabel[f.direction] : '', f.volumeMin !== null ? '量比 ≥ ' + f.volumeMin : '', f.oiMin !== null ? '增仓率 ≥ ' + f.oiMin + '%' : '', f.slopeMin !== null ? '日线斜率 ≥ ' + f.slopeMin + ' bps' : '', f.resonance ? '日周同向' : '', f.breakout ? '突破前20日区间' : ''].filter(Boolean).join(' · ')
})
</script>
<template>
  <div class="board-heading"><div><h1>市场扫描</h1><p>条件筛选 · 已完成周期数据</p></div><RouterLink class="board-button" to="/market">返回行情总览</RouterLink></div>
  <p v-if="latestDay && (stale || (applied.period === '60m' && hourlyStale))" class="board-warning" role="status">扫描沿用截至 {{ latestDay }} 的数据，当前结果待核验。</p>
  <div class="board-scan-grid">
    <section class="board-panel"><header class="board-panel-head"><h2>筛选条件</h2><button class="board-link" @click="reset">重置</button></header>
      <form class="board-form" @submit.prevent="apply()">
        <label>品种范围<select v-model="draft.sector"><option value="">全部板块</option><option v-for="sector in sectors" :value="sector" :key="sector">{{ productSectorLabel(sector) }}</option></select></label>
        <label>观察周期<select v-model="draft.period"><option value="60m">60 分钟</option><option value="1d">日线</option><option value="1w">周线</option></select></label>
        <label>趋势方向<select v-model="draft.direction"><option value="">全部方向</option><option value="up">偏多</option><option value="down">偏空</option><option value="neutral">中性</option></select></label>
        <h3>量价条件</h3>
        <div class="board-condition"><label><input v-model="ratioEnabled" type="checkbox"> 日线量比 ≥</label><input v-model.number="minRatio" type="number" :disabled="!ratioEnabled" min="0" step="any" aria-label="量比下限"></div>
        <div class="board-condition"><label><input v-model="oiEnabled" type="checkbox"> 日线增仓率 ≥</label><input v-model.number="minOi" type="number" :disabled="!oiEnabled" step="any" aria-label="增仓率下限（%）"><small>%</small></div>
        <div class="board-condition"><label><input v-model="slopeEnabled" type="checkbox"> 日线 EMA21 斜率 ≥</label><input v-model.number="minSlope" type="number" :disabled="!slopeEnabled" step="any" aria-label="EMA21 斜率下限（bps）"><small>bps</small></div>
        <label class="board-check"><input v-model="draft.resonance" type="checkbox"> 日线 / 周线方向一致</label>
        <label class="board-check"><input v-model="draft.breakout" type="checkbox"> 日线区间突破</label><p class="board-note">日线收盘价严格高于前 20 个完整日线最高价，或低于其最低价。</p>
        <button class="board-primary" type="submit" :disabled="!valid || running">执行筛选</button>
        <button v-if="running" type="button" @click="emit('cancel')">取消读取</button>
      </form>
    </section>
    <section class="board-panel"><header class="board-panel-head"><div><h2>扫描结果 <small>{{ matched.length }} / {{ coverage.evaluated.length }}</small></h2><p>{{ resultSummary }} · 按日线量比降序</p></div></header>
      <p v-if="status" class="board-notice" role="status">{{ status }}</p>
      <div class="board-table-wrap"><table><thead><tr><th>品种</th><th>物理合约</th><th class="number">最新涨跌幅</th><th class="number">量比</th><th class="number">增仓率</th><th class="number">EMA21 斜率</th><th v-if="applied.period === '60m'">60 分钟方向 / 截止</th><th>日线 / 周线</th><th>指标交易日</th><th/></tr></thead><tbody>
        <tr v-for="row in matched" :key="row.symbol"><td><strong>{{ row.name }}</strong><small>{{ row.symbol.toUpperCase() }}</small></td><td>{{ row.contract }}<small v-if="row.mappingDay">映射 {{ row.mappingDay }}</small></td><td class="number">{{ marketHomePercent(row.change) }}</td><td class="number">{{ marketHomeRatio(row.ratio) }}</td><td class="number">{{ marketHomePercent(row.oiChange) }}</td><td class="number">{{ row.slope === null ? '—' : row.slope.toFixed(2) + ' bps' }}</td><td v-if="applied.period === '60m'">{{ trendLabel[row.hourly] }}<small>{{ formatBeijingInstant(row.hourlyBarEnd) }}</small></td><td><span :data-trend="row.daily">{{ trendLabel[row.daily] }}</span> / <span :data-trend="row.weekly">{{ trendLabel[row.weekly] }}</span><small v-if="boardQualityText(row)" :title="boardQualityText(row)">历史价格断点</small></td><td>{{ row.dailyAsOf }}</td><td><button class="board-link" :disabled="!row.contract" @click="row.contract && emit('chart',row.symbol,row.contract,applied.period)">看图 ›</button></td></tr>
        <tr v-if="!matched.length"><td :colspan="applied.period === '60m' ? 10 : 9" class="board-empty">{{ emptyText }}</td></tr>
      </tbody></table></div><footer>范围 {{ scopeRows.length }} 个品种，{{ latestDay || '本次' }} 日线可用 {{ usable.length }} 个。<span v-if="lagging.length">其他日期已排除 {{ lagging.join('、') }}。</span>可判定 {{ coverage.evaluated.length }} 个，缺少输入 {{ coverage.excluded }} 个。
        <details v-if="coverage.excluded"><summary>查看缺少的输入</summary><p v-for="[field,symbols] in coverage.missing" :key="field">{{ field }} · {{ symbols.join('、') }}</p></details></footer>
    </section>
  </div>
</template>
