<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { diagnosticCode } from '@/api/backtestCenter'
import { diagnosticLabel } from './backtestDisplay'
import {
  readBlindStudies, readBlindStudy, revealBlindStudy, submitBlindLabels,
  type Rate, type BlindLabel, type BlindStudy, type BlindSummary, type Direction, type Reviewer,
} from '@/api/luyaoBlind'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { classicPatternNames } from '@/utils/classicPatterns'
import BacktestChart from './BacktestChart.vue'
import LuyaoBlindCreate from './LuyaoBlindCreate.vue'

const route = useRoute()
const router = useRouter()
const batchId = computed(() => typeof route.query.study === 'string' ? route.query.study : '')
const offset = ref(0)
const limit = 30
const total = ref(0)
const summary = shallowRef<BlindSummary[]>([])
const study = shallowRef<BlindStudy>()
const refresh = ref(0)
const busy = ref(false)
const listLoading = ref(true)
const detailLoading = ref(false)
const listFailure = ref('')
const failure = ref('')
const windowId = ref('')
const reviewer = ref<Reviewer | ''>('')
const frequency = ref<'bars' | 'daily'>('bars')
const blanks = (): Draft => ({ direction: '', anchor: '', pressure: '', take: '', reason: '' })
interface Draft { direction: Direction | ''; anchor: string; pressure: string; take: 'YES' | 'NO' | ''; reason: string }
const drafts = ref<Record<string, Draft>>({})
const directions = { LONG: '看多', SHORT: '看空', NEUTRAL: '无方向' }
const statuses = { OPEN: '待盲标', READY_TO_REVEAL: '双评已锁定', REVEALED: '已揭盲' }
const reviewers = ['A', 'B'] as const
const window = computed(() => study.value?.prefixes.find(row => row.case_id === windowId.value))
const candles = computed(() => window.value?.[frequency.value] ?? [])
const chartSeries = computed(() => ({ kind: 'blind' as const, bars: candles.value }))
const draft = computed(() => drafts.value[windowId.value])
const outcome = computed(() => study.value?.result?.cases.find(row => row.case_id === windowId.value))
const verdict = (v: boolean | null | undefined, yes: string, no: string) => v === true ? yes : v === false ? no : '未计分'
const link = (id: string) => ({ name: 'backtests', query: { view: 'luyao-blind', study: id || undefined } })
const visibleLabels = computed(() => study.value?.status === 'REVEALED' && study.value.labels
  ? reviewers.map(who => ({ who, label: study.value!.labels![who].find(row => row.case_id === windowId.value) })) : [])
const validLevel = (v: string) => /^\d+(\.\d{1,8})?$/.test(v) && Number(v) > 0
function complete(d?: Draft) {
  return !!d && d.direction !== '' && d.take !== '' && !!d.reason.trim()
    && (!d.anchor || validLevel(d.anchor)) && (!d.pressure || validLevel(d.pressure))
    && (d.take === 'NO' || (d.direction !== 'NEUTRAL' && validLevel(d.anchor) && validLevel(d.pressure)))
}
const filled = computed(() => Object.values(drafts.value).filter(complete).length)
function clearReview() {
  reviewer.value = ''
  drafts.value = Object.fromEntries((study.value?.prefixes ?? []).map(row => [row.case_id, blanks()]))
}
function useStudy(value: BlindStudy) {
  study.value = value
  if (!value.prefixes.some(row => row.case_id === windowId.value)) windowId.value = value.prefixes[0]?.case_id ?? ''
  clearReview()
}
watch([refresh, offset], async (_, __, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  listLoading.value = true
  listFailure.value = ''
  try {
    const data = await readBlindStudies(offset.value, limit, controller.signal)
    if (!controller.signal.aborted) {
      summary.value = data.items
      total.value = data.total
    }
  } catch (error) {
    if (!controller.signal.aborted) listFailure.value = diagnosticCode(error) ?? '批次列表读取失败'
  } finally {
    if (!controller.signal.aborted) listLoading.value = false
  }
}, { immediate: true })

watch(batchId, async (id, _, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  study.value = undefined
  windowId.value = ''
  clearReview()
  frequency.value = 'bars'
  failure.value = ''
  detailLoading.value = !!id
  if (!id) return
  try {
    const data = await readBlindStudy(id, controller.signal)
    if (!controller.signal.aborted) useStudy(data)
  } catch (error) {
    if (!controller.signal.aborted) failure.value = diagnosticCode(error) ?? '盲标批次读取失败'
  } finally {
    if (!controller.signal.aborted) detailLoading.value = false
  }
}, { immediate: true })
async function lockOrReveal(action: 'lock' | 'reveal') {
  const current = study.value
  if (!current || busy.value) return
  busy.value = true
  failure.value = ''
  try {
    let updated: BlindStudy
    if (action === 'lock') {
      if (!reviewer.value || filled.value !== current.case_count) return
      const labels = current.prefixes.map(({ case_id }): BlindLabel => {
        const d = drafts.value[case_id]
        return { case_id, direction: d.direction as Direction, anchor: d.anchor || null,
          pressure: d.pressure || null, take: d.take === 'YES', reason: d.reason.trim() }
      })
      updated = await submitBlindLabels(current.study_id, reviewer.value, current.prefix_digest, labels)
    } else {
      updated = await revealBlindStudy(current.study_id)
    }
    if (batchId.value === current.study_id) useStudy(updated)
    refresh.value++
  } catch (error) {
    if (batchId.value === current.study_id) failure.value = diagnosticCode(error) ?? '请求未确认，请重新打开批次核对锁定状态。'
  } finally {
    busy.value = false
  }
}
const futureChart = computed(() => ({
  kind: 'trades' as const,
  bars: (outcome.value?.future_bars ?? []).map(b => ({ at: b.at, open: b.o, high: b.h, low: b.l, close: b.c })),
  markers: [],
}))
const rates = (rate: Rate) => rate.eligible ? `${rate.matched} / ${rate.eligible}` : '无适用窗口'
const resultGroups = computed(() => Object.entries(study.value?.result?.groups ?? {}))
const groupName = (v: string) => v === 'discovery' ? '发现组' : v === 'replication' ? '复验组' : v
const shapeName = (key: string) => classicPatternNames[key as keyof typeof classicPatternNames] ?? key
const triggerName: Record<string, string> = { BREAKOUT: '突破', RETEST: '回踩', TOUCH: '触及' }
</script>

<template>
  <section aria-labelledby="blind-heading">
    <div class="bt-panel-header">
      <h2 id="blind-heading">路遥策略盲标回放</h2>
      <RouterLink v-if="batchId" class="bt-button" :to="link('')">返回批次列表</RouterLink>
    </div>
    <template v-if="!batchId">
      <p class="bt-note">两位评审分别标注同一批窗口。两份判断全部锁定后，可揭示后续走势。</p>
      <LuyaoBlindCreate @created="id => { offset = 0; refresh++; router.push(link(id)) }" />
      <p v-if="listFailure" class="bt-alert" role="alert">{{ diagnosticLabel(listFailure) }}</p>
      <p v-else-if="!summary.length" class="bt-note">{{ listLoading ? '正在读取批次' : '尚无盲标批次' }}</p>
      <div v-else class="bt-table-scroll">
        <table class="bt-table" aria-label="盲标批次列表"><thead><tr><th>批次</th><th>创建时间（北京）</th><th>窗口</th><th>已锁评审</th><th>状态</th></tr></thead>
          <tbody><tr v-for="s in summary" :key="s.study_id">
            <td><RouterLink :to="link(s.study_id)">{{ s.study_id }}</RouterLink></td><td>{{ formatBeijingInstant(s.created_at) }}</td>
            <td>{{ s.case_count }}</td><td>{{ s.locked_reviewers.join('、') || '—' }}</td><td>{{ statuses[s.status] }}</td>
          </tr></tbody></table>
      </div>
      <div v-if="total > limit" class="bt-pager">
        <button type="button" class="bt-button" :disabled="offset === 0 || listLoading" @click="offset -= limit">上一页</button>
        <span>第 {{ Math.floor(offset / limit) + 1 }} 页 · {{ total }} 个批次</span>
        <button type="button" class="bt-button" :disabled="offset + limit >= total || listLoading" @click="offset += limit">下一页</button>
      </div>
    </template>
    <p v-if="detailLoading" class="bt-note">正在读取窗口</p>
    <p v-if="failure" class="bt-alert" role="alert">{{ diagnosticLabel(failure) }}</p>
    <template v-if="study && window">
      <p class="bt-note">{{ study.study_id }} · {{ statuses[study.status] }} · {{ study.case_count }} 个窗口 · 已锁评审 {{ study.locked_reviewers.join('、') || '无' }}</p>
      <p v-if="study.protocol.version === 'luyao_blind_close_30m_v1'" class="bt-alert">旧版对照批次。该批结果仅作方法对照，复现判断请以排除既有回测窗口后的批次为准。</p>
      <details class="bt-evidence"><summary>本批预先约定的判定与评分口径</summary>
        <p v-if="study.protocol.archive_scope">{{ study.protocol.archive_scope }}</p>
        <p>{{ study.protocol.judgment }}</p><p>{{ study.protocol.score }}</p><p>{{ study.protocol.risk }}</p>
        <p v-if="study.status === 'REVEALED'">{{ study.protocol.criteria }}</p>
      </details>
      <p v-if="study.status === 'READY_TO_REVEAL'" class="bt-actions">
        <button type="button" class="bt-button bt-primary" :disabled="busy" @click="lockOrReveal('reveal')">{{ busy ? '正在揭盲…' : '揭示后续走势' }}</button>
      </p>
      <div v-if="study.result?.conclusions.length" class="bt-evidence">
        <h3>本批验证结论</h3><ul><li v-for="line in study.result.conclusions" :key="line">{{ line }}</li></ul>
      </div>
      <div class="bt-filters"><label>回放窗口
        <select v-model="windowId"><option v-for="row in study.prefixes" :key="row.case_id">{{ row.case_id }}</option></select>
      </label>
      <label>截断前 K 线
        <select v-model="frequency"><option value="bars">30 分钟</option><option value="daily">日线</option></select>
      </label></div>
      <p class="bt-note">末收 {{ window.current }} · ATR {{ window.atr }} · 最小跳动 {{ window.tick }} · 多头 2R 距离 {{ window.reward_distance.LONG ?? '缺数据' }} · 空头 2R 距离 {{ window.reward_distance.SHORT ?? '缺数据' }}</p>
      <BacktestChart v-if="candles.length" label="截断前匿名 K 线" :series="chartSeries" />
      <details class="bt-evidence"><summary>查看前缀明细（{{ candles.length }} 根）</summary>
        <div class="bt-table-scroll blind-bars"><table class="bt-table"><thead><tr><th>序号</th><th>开</th><th>高</th><th>低</th><th>收</th><th>成交量</th><th>持仓量</th></tr></thead>
          <tbody><tr v-for="bar in candles" :key="bar.i"><td>{{ bar.i }}</td><td>{{ bar.o }}</td><td>{{ bar.h }}</td><td>{{ bar.l }}</td><td>{{ bar.c }}</td><td>{{ bar.v }}</td><td>{{ bar.oi ?? '—' }}</td></tr></tbody>
        </table></div>
      </details>
      <details class="bt-evidence"><summary>已确认高低点（{{ window.pivots.length }}）与形态观察（{{ window.observations.length }}）</summary>
        <p v-for="p in window.pivots" :key="p.i + p.side">第 {{ p.i }} 根 · {{ p.side === 'high' ? '前高' : '前低' }} {{ p.price }} · 第 {{ p.confirmed_i }} 根确认</p>
        <p v-for="o in window.observations" :key="[o.i,o.kind,o.trigger,o.level].join('-')">第 {{ o.i }} 根 · {{ shapeName(o.kind) }} · {{ triggerName[o.trigger] ?? o.trigger }} · {{ o.level }}</p>
      </details>
      <template v-if="study.status === 'OPEN'">
        <div class="bt-filters"><label>独立评审
          <select v-model="reviewer" :disabled="busy" @change="drafts = Object.fromEntries(study.prefixes.map(p => [p.case_id, blanks()]))">
            <option value="">选择评审</option><option v-for="who in reviewers.filter(w => !study?.locked_reviewers.includes(w))" :key="who" :value="who">{{ who }}</option>
          </select>
        </label></div>
        <fieldset v-if="reviewer && draft" :disabled="busy">
          <legend>评审 {{ reviewer }} · {{ windowId }}</legend>
          <div class="bt-form">
            <label>方向<select v-model="draft.direction"><option value="">待判断</option><option v-for="(name, key) in directions" :key="key" :value="key">{{ name }}</option></select></label>
            <label>做不做<select v-model="draft.take"><option value="">待判断</option><option value="YES">做</option><option value="NO">不做</option></select></label>
            <label>入场锚定线<input v-model.trim="draft.anchor" inputmode="decimal" placeholder="无明确锚点可留空" /></label>
            <label>方向上的阻挡位<input v-model.trim="draft.pressure" inputmode="decimal" placeholder="多头压力或空头支撑" /></label>
            <label class="bt-form-wide">判断理由<textarea v-model.trim="draft.reason" rows="2" maxlength="500"></textarea></label>
          </div>
          <p class="bt-note">已标 {{ filled }} / {{ study.case_count }} 个窗口。切换评审或离开批次会清空未锁定草稿。</p>
          <button type="button" class="bt-button bt-primary" :disabled="busy || filled !== study.case_count" @click="lockOrReveal('lock')">锁定评审 {{ reviewer }} 的全部判断</button>
        </fieldset>
      </template>
      <template v-if="study.status === 'REVEALED' && outcome">
        <h3>揭盲后走势</h3>
        <p class="bt-note">{{ groupName(outcome.cohort) }} · {{ outcome.contract }} · {{ formatBeijingInstant(outcome.cutoff) }} 截断 · 后续 {{ outcome.future_bars.length }} 根 30 分钟 K 线</p>
        <p v-if="outcome.status !== 'SCORED'" class="bt-alert">{{ outcome.status === 'ROLLOVER_INTERRUPTED' ? '主力换月，缺少同一主力合约的连续验证行情，此窗口未计分。' : '后续有效行情不足 8 根，此窗口未计分。' }}</p>
        <BacktestChart v-if="outcome.status === 'SCORED' && futureChart.bars.length" label="揭盲后 K 线" :series="futureChart" />
        <dl v-if="outcome.status === 'SCORED'" class="bt-metrics"><div v-if="outcome.outcome_direction"><dt>验证期方向</dt><dd>{{ directions[outcome.outcome_direction] }}</dd></div>
          <div><dt>揭盲首根收盘</dt><dd>{{ outcome.first_close }}</dd></div><div><dt>结束收盘</dt><dd>{{ outcome.last_close }}</dd></div>
          <div><dt>最高 / 最低</dt><dd>{{ outcome.high }} / {{ outcome.low }}</dd></div><div><dt>相对截断价变化</dt><dd>{{ outcome.delta }}</dd></div></dl>
        <div v-for="{who, label} in visibleLabels" :key="who" class="bt-evidence">
          <template v-if="label"><h3>评审 {{ who }} · {{ directions[label.direction] }} · {{ label.take ? '做' : '不做' }}</h3>
            <p>锚定线 {{ label.anchor ?? '—' }} · 阻挡位 {{ label.pressure ?? '—' }}</p><p>{{ label.reason }}</p>
            <p class="bt-note">方向{{ verdict(outcome.by_reviewer[who]?.direction_correct, '命中', '未命中') }} · 锚定线{{ verdict(outcome.by_reviewer[who]?.anchor_touched, '触及', '未触及') }} · 阻挡位{{ verdict(outcome.by_reviewer[who]?.pressure_touched, '触及', '未触及') }}</p>
          </template></div>
        <details v-if="resultGroups.length" class="bt-evidence"><summary>分组统计明细</summary>
          <div class="bt-table-scroll"><table class="bt-table"><thead><tr><th>分组</th><th>已评分 / 总数</th><th>方向一致</th><th>做不做一致</th><th>锚定一致</th><th>阻挡一致</th><th>评审 A 方向命中</th><th>评审 B 方向命中</th></tr></thead>
            <tbody><tr v-for="[key, g] in resultGroups" :key="key"><th>{{ groupName(key) }}</th><td>{{ g.scored }} / {{ g.cases }}</td><td>{{ rates(g.agreement.direction) }}</td><td>{{ rates(g.agreement.take) }}</td><td>{{ rates(g.agreement.anchor) }}</td><td>{{ rates(g.agreement.pressure) }}</td><td>{{ rates(g.direction_accuracy.A) }}</td><td>{{ rates(g.direction_accuracy.B) }}</td></tr></tbody>
          </table></div>
          <div class="bt-table-scroll"><table class="bt-table"><thead><tr><th>分组</th><th>距截断价最近的同侧拐点作锚点</th><th>距截断价最近的对侧拐点作阻挡</th><th>不足 2R 放弃</th><th>评审 A 选择做</th><th>评审 B 选择做</th></tr></thead>
            <tbody><tr v-for="[key, g] in resultGroups" :key="key"><th>{{ groupName(key) }}</th><td>{{ rates(g.candidates.nearest_anchor) }}</td><td>{{ rates(g.candidates.nearest_obstacle) }}</td><td>{{ rates(g.candidates.veto_2r) }}</td><td>{{ g.take_count.A }}</td><td>{{ g.take_count.B }}</td></tr></tbody>
          </table></div>
        </details>
      </template>
    </template>
  </section>
</template>

<style scoped>
.blind-bars { max-height: 22rem; overflow: auto; }
</style>
