<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { diagnosticCode } from '@/api/backtestCenter'
import { previewOnly, diagnosticLabel } from './backtestDisplay'
import {
  readBlindStudies, readBlindStudy, revealBlindStudy, submitBlindLabels,
  submitManagement, readManagementHistory, type ReviewerHistory, type EntryRoute, type ManagementAction, type Rate, type BlindLabel, type BlindStudy, type BlindSummary, type Direction, type Reviewer,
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
const frequency = ref<'bars' | 'daily' | 'minute_bars'>('bars')
const blanks = (): Draft => ({ route: '', trigger: '', invalidation: '', direction: '', anchor: '', pressure: '', take: '', reason: '' })
interface Draft { route: EntryRoute | ''; trigger: string; invalidation: string; direction: Direction | ''; anchor: string; pressure: string; take: 'YES' | 'NO' | ''; reason: string }
const drafts = ref<Record<string, Draft>>({})
const directions = { LONG: '看多', SHORT: '看空', NEUTRAL: '无方向' }
const routeNames = { ANCHOR: '有锚线', ABSOLUTE_REVERSAL: '绝对区位分时反转', UNRESOLVED: '路线待定' }
const actions = { HOLD: '持有', PROTECT: '移到保本保护', EXIT: '退出' }
const manager = ref<Reviewer | ''>('')
const manageAction = ref<ManagementAction | ''>('')
const manageReason = ref('')
const ownHistory = shallowRef<ReviewerHistory>()
const historyError = ref(false)
const progression = computed(() => study.value?.management?.[windowId.value])
watch([windowId, progression, manager], () => { manageReason.value = ''; manageAction.value = '' })
watch([batchId, windowId, progression, manager], async (_, __, onCleanup) => {
  ownHistory.value = undefined
  historyError.value = false
  if (!manager.value || !progression.value || study.value?.status !== 'MANAGING') return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const history = await readManagementHistory(batchId.value, windowId.value, manager.value, controller.signal)
    if (!controller.signal.aborted) ownHistory.value = history
  } catch {
    if (!controller.signal.aborted) historyError.value = true
  }
})
const statuses = { MANAGING: '逐根持仓复核', OPEN: '待盲标', READY_TO_REVEAL: '双评已锁定', REVEALED: '已揭盲' }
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
  const extended = study.value?.protocol.review_mode === 'ENTRY_MANAGEMENT'
  return !!d && d.direction !== '' && d.take !== '' && !!d.reason.trim()
    && (!d.anchor || validLevel(d.anchor)) && (!d.pressure || validLevel(d.pressure))
    && (!extended || !!d.route)
    && (d.take === 'NO' || (d.direction !== 'NEUTRAL' && (validLevel(d.anchor) || extended && d.route === 'ABSOLUTE_REVERSAL')
      && validLevel(d.pressure) && (!extended || d.route !== 'UNRESOLVED' && /^\d+$/.test(d.trigger) && validLevel(d.invalidation))))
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
          pressure: d.pressure || null, take: d.take === 'YES', reason: d.reason.trim(),
          ...(current.protocol.review_mode === 'ENTRY_MANAGEMENT' && d.route ? { route: d.route,
            trigger_i: d.trigger === '' ? null : Number(d.trigger), invalidation: d.invalidation || null } : {}) }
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
async function lockStep() {
  const current = study.value
  if (!current || !progression.value || !manager.value || !manageAction.value || !manageReason.value.trim() || busy.value) return
  busy.value = true
  failure.value = ''
  try {
    const response = await submitManagement(current.study_id, windowId.value, manager.value, progression.value.step,
      manageAction.value, manageReason.value.trim())
    if (batchId.value === current.study_id) useStudy(response)
    manager.value = ''
    refresh.value++
  } catch (error) {
    failure.value = diagnosticCode(error) ?? '请刷新核对这一步是否已经锁定。'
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
const excludeName: Record<string,string> = { screen_miss: '未满足截点前机会条件', closed_or_unknown: '休市或交易日未确认',
  BLIND_PRIOR_BACKTEST_OVERLAP: '与已成功回测重叠', BLIND_PREVIOUSLY_USED_WINDOW: '与既有盲标或教学窗口重叠' }
const levelName: Record<string,string> = { initial_stop: '初始止损', protect_1r: '1R 保本触发', review_44000: '4.4 万元复核', review_2r: '2R 复核' }
const sequenceName: Record<string,string> = { ORDER_UNKNOWN: '同根先后未知', STOP_FIRST: '止损先触及', TARGET_FIRST: '目标先触及',
  STOP_ONLY: '仅止损触及', TARGET_ONLY: '仅目标触及', BOTH_UNSEEN: '均未触及' }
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
      <LuyaoBlindCreate v-if="!previewOnly" @created="id => { offset = 0; refresh++; router.push(link(id)) }" />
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
        <button type="button" class="bt-button bt-primary" :disabled="previewOnly || busy" @click="lockOrReveal('reveal')">{{ busy ? '正在揭盲…' : '揭示后续走势' }}</button>
      </p>
      <div v-if="study.result?.conclusions.length" class="bt-evidence">
        <h3>本批验证结论</h3><ul><li v-for="line in study.result.conclusions" :key="line">{{ line }}</li></ul>
      </div>
      <div class="bt-filters"><label>回放窗口
        <select v-model="windowId"><option v-for="row in study.prefixes" :key="row.case_id">{{ row.case_id }}</option></select>
      </label>
      <label>截断前 K 线
        <select v-model="frequency"><option value="bars">30 分钟</option><option value="daily">日线</option><option v-if="window.minute_bars?.length" value="minute_bars">1 分钟</option></select>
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
        <p v-if="window.daily_range_location">此前 {{ window.daily_range_location.lookback }} 根日线区间 {{ window.daily_range_location.low }} 至 {{ window.daily_range_location.high }}</p>
        <p v-for="f in window.flow_observations" :key="f.i + f.side">分钟 {{ f.i }} · {{ f.side === 'LONG' ? '向上' : '向下' }}反转观察 · 收 {{ f.close }} · 量 {{ f.volume }} · 持仓变化 {{ f.oi_change }}</p>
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
            <template v-if="study.protocol.review_mode === 'ENTRY_MANAGEMENT'">
              <label>入场路线<select v-model="draft.route"><option value="">待判断</option><option v-for="(name, key) in routeNames" :key="key" :value="key">{{ name }}</option></select></label>
              <label>首次触发序号（{{ draft.route === 'ABSOLUTE_REVERSAL' ? '1' : '30' }} 分钟）<input v-model.trim="draft.trigger" inputmode="numeric" placeholder="没有触发可留空" /></label>
              <label>结构失效位<input v-model.trim="draft.invalidation" inputmode="decimal" /></label>
            </template>
            <label>入场锚定线<input v-model.trim="draft.anchor" inputmode="decimal" placeholder="无明确锚点可留空" /></label>
            <label>方向上的阻挡位<input v-model.trim="draft.pressure" inputmode="decimal" placeholder="多头压力或空头支撑" /></label>
            <label class="bt-form-wide">判断理由<textarea v-model.trim="draft.reason" rows="2" maxlength="500"></textarea></label>
          </div>
          <p class="bt-note">已标 {{ filled }} / {{ study.case_count }} 个窗口。切换评审或离开批次会清空未锁定草稿。</p>
          <button type="button" class="bt-button bt-primary" :disabled="previewOnly || busy || filled !== study.case_count" @click="lockOrReveal('lock')">锁定评审 {{ reviewer }} 的全部判断</button>
        </fieldset>
      </template>
      <section v-if="progression" aria-label="逐根持仓复核" class="bt-evidence">
        <h3>逐根持仓复核 · 已观察 {{ progression.step }} 根</h3>
        <p>共同方向 {{ directions[progression.direction] }}，截断参考价 {{ progression.reference_price }}。每次锁定此刻的动作后，再看下一根。</p>
        <p v-for="b in progression.visible_bars" :key="b.i">第 {{ b.i + 1 }} 根 · 开 {{ b.o }} · 高 {{ b.h }} · 低 {{ b.l }} · 收 {{ b.c }}</p>
        <p v-if="progression.complete">该窗口复核结束。</p>
        <template v-else>
          <label>持仓评审<select v-model="manager"><option value="">选择评审</option><option v-for="who in progression.active.filter(r => !progression?.locked.includes(r))" :key="who">{{ who }}</option></select></label>
          <p v-if="historyError" role="alert">此前动作读取失败，请重新选择评审。</p>
          <p v-if="ownHistory">{{ ownHistory.decisions.length }} 个本人已完成步骤 · {{ ownHistory.protected ? '曾标移至保本' : '尚无保本标注' }}。保护动作记录评者意向，1R 价位触及在揭盲后核查。</p>
          <p v-for="d in ownHistory?.decisions ?? []" :key="d.step">第 {{ d.step }} 步 · {{ actions[d.action] }} · {{ d.reason }}</p>
          <label>当前动作<select v-model="manageAction"><option value="">请选择</option><option v-for="(name,key) in actions" :key="key" :value="key">{{ name }}</option></select></label>
          <label>动作依据<input v-model.trim="manageReason" maxlength="500" /></label>
          <button class="bt-button" type="button" :disabled="previewOnly || busy || !ownHistory || !manager || !manageAction || !manageReason" @click="lockStep">锁定本步观察</button>
        </template>
        <p v-for="d in progression.decisions ?? []" :key="d.reviewer + d.step">评审 {{ d.reviewer }} · 已看 {{ d.step }} 根 · {{ actions[d.action] }} · {{ d.reason }}</p>
      </section>
      <template v-if="study.status === 'REVEALED' && outcome">
        <h3>揭盲后走势</h3>
        <p class="bt-note">{{ groupName(outcome.cohort) }}{{ outcome.sampling_arm ? (outcome.sampling_arm === 'natural' ? ' · 自然窗口' : ' · 机会窗口') : '' }} · {{ outcome.contract }} · {{ formatBeijingInstant(outcome.cutoff) }} 截断 · 后续 {{ outcome.future_bars.length }} 根 30 分钟 K 线</p>
        <p v-if="outcome.status !== 'SCORED'" class="bt-alert">{{ outcome.status === 'ROLLOVER_INTERRUPTED' ? '主力换月，缺少同一主力合约的连续验证行情，此窗口未计分。' : '后续有效行情不足 8 根，此窗口未计分。' }}</p>
        <BacktestChart v-if="outcome.status === 'SCORED' && futureChart.bars.length" label="揭盲后 K 线" :series="futureChart" />
        <dl v-if="outcome.status === 'SCORED'" class="bt-metrics"><div v-if="outcome.outcome_direction"><dt>验证期方向</dt><dd>{{ directions[outcome.outcome_direction] }}</dd></div>
          <div><dt>揭盲首根收盘</dt><dd>{{ outcome.first_close }}</dd></div><div><dt>结束收盘</dt><dd>{{ outcome.last_close }}</dd></div>
          <div><dt>最高 / 最低</dt><dd>{{ outcome.high }} / {{ outcome.low }}</dd></div><div><dt>相对截断价变化</dt><dd>{{ outcome.delta }}</dd></div></dl>
        <div v-for="{who, label} in visibleLabels" :key="who" class="bt-evidence">
          <template v-if="label"><h3>评审 {{ who }} · {{ directions[label.direction] }} · {{ label.take ? '做' : '不做' }}</h3>
            <p v-if="label.route">{{ routeNames[label.route] }} · 首次触发序号 {{ label.trigger_i ?? '—' }} · 触发时间 {{ outcome.first_trigger_at?.[who] ? formatBeijingInstant(outcome.first_trigger_at[who]!) : '—' }} · 失效位 {{ label.invalidation ?? '—' }}</p>
            <p>锚定线 {{ label.anchor ?? '—' }} · 阻挡位 {{ label.pressure ?? '—' }}</p><p>{{ label.reason }}</p>
            <p class="bt-note">方向{{ verdict(outcome.by_reviewer[who]?.direction_correct, '命中', '未命中') }} · 锚定线{{ verdict(outcome.by_reviewer[who]?.anchor_touched, '触及', '未触及') }} · 阻挡位{{ verdict(outcome.by_reviewer[who]?.pressure_touched, '触及', '未触及') }}</p>
          </template></div>
        <details v-if="outcome.risk_reference_path" class="bt-evidence"><summary>初始风险与止盈复核价位</summary>
          <p>参考价 {{ outcome.risk_reference_path.reference_price ?? '—' }} · 核验周期 {{ outcome.risk_reference_path.frequency ?? '—' }}</p>
          <p v-for="(price,key) in outcome.risk_reference_path.levels" :key="key">{{ levelName[key] ?? key }} {{ price }} ·
            {{ outcome.risk_reference_path.first_crossing_bar_end?.[key] ? formatBeijingInstant(outcome.risk_reference_path.first_crossing_bar_end[key]!) : '未触及' }}
            {{ sequenceName[outcome.risk_reference_path.initial_stop_vs_threshold?.[key] ?? ''] ?? '' }}</p>
          <p v-if="outcome.risk_reference_path.diagnostic">{{ outcome.risk_reference_path.diagnostic }}</p>
        </details>
        <details v-if="study.sampling_audit" class="bt-evidence"><summary>抽样审计与缺额</summary>
          <p>每条筛选路线最多扫描 {{ study.sampling_audit.calendar_day_budget_per_screen }} 个自然日。共审查 {{ study.sampling_audit.attempts }} 次，同一窗口可按不同路线分别审查。</p>
          <p>{{ study.sampling_audit.provenance === 'RECOVERED_PRELOCK_OUTPUT' ? '审计来源为封存前的筛选输出。' : '筛选记录在登记时归档。' }}</p>
          <table class="bt-table"><thead><tr><th>分组 / 入选依据</th><th>开始日</th><th>审查次数</th><th>入选 / 配额</th><th>缺额</th><th>入选窗口</th><th>排除原因与次数</th></tr></thead>
            <tbody><tr v-for="s in study.sampling_audit.screens" :key="s.cohort+s.arm+s.route">
              <th>{{ groupName(s.cohort) }} · {{ s.route ? routeNames[s.route] : '自然抽样' }}</th>
              <td>{{ s.start }}</td><td>{{ s.attempts }}</td><td>{{ s.selected }} / {{ s.requested }}</td>
              <td>{{ s.requested - s.selected }}</td><td>{{ s.selected_case_ids.join('、') || '无' }}</td>
              <td><div v-for="(n,code) in s.excluded" :key="code">{{ excludeName[code] ?? diagnosticLabel(code) }} {{ n }}</div></td>
            </tr></tbody></table>
        </details>
        <details v-if="study.result?.entry_groups" class="bt-evidence"><summary>入场判断复现</summary>
          <table class="bt-table"><thead><tr><th>抽样 / 分组</th><th>窗口</th><th>双方做</th><th>单方做</th><th>双方放弃</th><th>同向同路线</th><th>首次时刻一致</th></tr></thead>
            <tbody><tr v-for="(g,key) in study.result.entry_groups" :key="key"><th>{{ key.startsWith('natural_') ? '自然' : '机会' }} · {{ groupName(key.split('_')[1] ?? '') }}</th>
              <td>{{ g.cases }}</td><td>{{ g.both_take }}</td><td>{{ g.one_take }}</td><td>{{ g.both_skip }}</td><td>{{ g.same_side_route }}</td><td>{{ g.same_first_trigger }}</td></tr></tbody></table>
        </details>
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
