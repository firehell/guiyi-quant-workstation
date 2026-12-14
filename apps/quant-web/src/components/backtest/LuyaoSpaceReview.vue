<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { diagnosticCode, type Run } from '@/api/backtestCenter'
import { createSpaceReview, readSpaceReview, type IntactVerdict, type SpaceOutcome, type SpaceReview } from '@/api/luyaoSpaceReview'
import { classicPatternNames } from '@/utils/classicPatterns'
import { candidatePreview } from '@/utils/candidatePreview'
import { formatBeijingInstant as at } from '@/utils/marketDisplay'

const props = defineProps<{ run: Run }>()
const report = shallowRef<SpaceReview>()
const state = ref<'loading' | 'empty' | 'ready' | 'error'>('loading')
const error = ref('')
const writable = import.meta.env.MODE !== 'develop' && !candidatePreview.enabled
let active: AbortController | undefined
onScopeDispose(() => active?.abort())

async function load(generate = false) {
  active?.abort()
  const controller = new AbortController()
  active = controller
  report.value = undefined
  state.value = 'loading'
  const { run_id, result_digest } = props.run
  try {
    const response = await (generate ? createSpaceReview : readSpaceReview)(run_id, controller.signal)
    if (controller.signal.aborted) return
    if (!result_digest || response.source_result_digest !== result_digest || response.source_run_id !== run_id || !Array.isArray(response.cases)
      || response.summary?.count !== response.cases.length) {
      throw new Error('IDENTITY_MISMATCH')
    }
    report.value = response
    state.value = 'ready'
  } catch (reason) {
    if (controller.signal.aborted) return
    if (!generate && diagnosticCode(reason) === 'LUYAO_SPACE_REVIEW_NOT_FOUND') {
      state.value = 'empty'
      return
    }
    error.value = reason instanceof Error && reason.message === 'IDENTITY_MISMATCH' ? '复盘来源与当前 Run 归档不一致。'
      : diagnosticCode(reason) ?? '空间复盘暂时不可用，请重新读取。'
    state.value = 'error'
  }
}
watch(() => [props.run.run_id, props.run.result_digest], () => load(), { immediate: true })

const outcomes: Record<SpaceOutcome, string> = {
  TARGET_FIRST: '先到目标', STOP_FIRST: '先到止损', SAME_MINUTE_AMBIGUOUS: '同分钟顺序未知', UNRESOLVED: '观察期内未决',
}
const pivotPaths = { CLOSE_BEYOND: '收盘越过', TOUCH_ONLY: '触及但未收盘越过', UNTOUCHED: '未触及' } as const
const pivotOrders = { CROSSED_BEFORE_STOP: '先越过旧位', STOP_BEFORE_CROSS: '先触及止损', UNRESOLVED: '观察期内未决' } as const
const intactLabels: Record<IntactVerdict, string> = { INSUFFICIENT: '空间仍不足', SUFFICIENT: '空间足够', MISSING: '缺少可用旧位' }
const countKeys = Object.keys(outcomes) as SpaceOutcome[]
const rows = computed(() => report.value?.cases ?? [])
const otherwiseBlocked = computed(() => rows.value.filter(row => row.non_space_blocks.length).length)
const groupCount = computed(() => new Set(rows.value.map(row => row.overlap_group)).size)
const duplicateGroups = computed(() => new Set(rows.value.filter(row => row.overlap_group_size > 1).map(row => row.overlap_group)).size)
const summary = computed(() => report.value?.summary)
const outcomeGroups = computed(() => {
  const counts = summary.value
  if (!counts) return []
  return [
    { label: '1R · 全部', counts: counts.outcome_1r },
    { label: '2R · 全部', counts: counts.outcome_2r },
    { label: '2R · 旧位曾被收盘越过', counts: counts.stale_vs_outcome_2r.PREBROKEN },
    { label: '2R · 旧位未被收盘越过', counts: counts.stale_vs_outcome_2r.INTACT },
  ]
})
const intactKeys = Object.keys(intactLabels) as IntactVerdict[]
const total = (counts: Record<SpaceOutcome, number>) => Object.values(counts).reduce((sum, n) => sum + n, 0)
const blocks: Record<string, string> = {
  STRUCTURAL_STOP_OUTSIDE_BUDGET: '结构止损超预算', LIQUIDITY_OR_GROUP_LIMIT: '持仓量或组合限额',
  DATED_ORDER_QUANTITY_LIMIT: '当日委托手数限制', SIZE_CHANGED_AT_OPEN: '开盘时手数变化',
  ENTRY_CONTEXT_EXCLUDED: '入场条件不满足', MARGIN_BUDGET_INSUFFICIENT: '保证金预算不足',
}
const triggers: Record<string, string> = { BREAKOUT: '突破', RETEST: '回试' }
const displayTime = (value: string | null | undefined) => value ? at(value) : '未观察到'
</script>

<template>
  <section aria-labelledby="luyao-space-heading">
    <h3 id="luyao-space-heading">空间不足信号复盘</h3>
    <p v-if="state === 'loading'" role="status" class="bt-note">正在读取复盘证据…</p>
    <p v-else-if="state === 'error'" role="alert" class="bt-alert">{{ error }} <button type="button" class="bt-button" @click="load()">重新读取</button></p>
    <p v-else-if="state === 'empty'" class="bt-note">本 Run 尚未生成空间复盘。
      <button v-if="writable" type="button" class="bt-button" @click="load(true)">生成复盘</button>
    </p>
    <template v-else-if="report && summary">
      <p>共 {{ rows.length }} 条被空间条件拦下的信号，按物理合约、方向与信号时点归为 {{ groupCount }} 组。其中 {{ duplicateGroups }} 组含同时出现的信号。不同组的观察窗口也可能重叠，逐条计数不能视作独立交易样本。</p>
      <p class="bt-note">每条信号在下一可用分钟的开盘价计入滑点，得到假设进场价，分别比较原止损与 1R、2R 哪个先触及。开盘已越过某一价位时可确定先后，其余同分钟双触记为顺序未知。截至主力合约段末均未触及时记为未决。另有 {{ otherwiseBlocked }} 条在假设进场时触发其他限制，仍列入价格路径统计。</p>
      <div class="bt-table-scroll">
        <table class="bt-table" aria-label="按目标距离与旧位状态统计">
          <thead><tr><th>目标 / 旧位状态</th><th>信号数</th><th v-for="key in countKeys" :key="key">{{ outcomes[key] }}</th></tr></thead>
          <tbody><tr v-for="group in outcomeGroups" :key="group.label"><th scope="row">{{ group.label }}</th><td>{{ total(group.counts) }}</td>
            <td v-for="key in countKeys" :key="key">{{ group.counts[key] }}</td>
          </tr></tbody>
        </table>
      </div>
      <p class="bt-note">观察窗口内，{{ summary.pivot_path.CLOSE_BEYOND }} 条出现分钟收盘越过旧位，{{ summary.pivot_path.TOUCH_ONLY }} 条仅触及，{{ summary.pivot_path.UNTOUCHED }} 条未触及。对照止损，{{ summary.pivot_vs_stop.CROSSED_BEFORE_STOP }} 条先收盘越过，{{ summary.pivot_vs_stop.STOP_BEFORE_CROSS }} 条先触及止损，{{ summary.pivot_vs_stop.UNRESOLVED }} 条均未发生。</p>
      <h4>仅保留当时仍有效的旧位</h4>
      <p class="bt-note">按信号出现前的 30 分钟收盘检查旧位。收盘越过后的旧位移除，同价重新确认后恢复。以剩余旧位重算信号空间，缺少可用旧位时保留未知。</p>
      <div class="bt-table-scroll">
        <table class="bt-table" aria-label="有效旧位对照与原始 2R 路径">
          <thead><tr><th>按有效旧位重评</th><th>信号数</th><th v-for="key in countKeys" :key="key">{{ outcomes[key] }}</th></tr></thead>
          <tbody><tr v-for="verdict in intactKeys" :key="verdict"><th scope="row">{{ intactLabels[verdict] }}</th><td>{{ total(summary.intact_vs_outcome_2r[verdict]) }}</td>
            <td v-for="key in countKeys" :key="key">{{ summary.intact_vs_outcome_2r[verdict][key] }}</td>
          </tr></tbody>
        </table>
      </div>
      <p class="bt-note">信号时空间足够的 {{ summary.intact_gate_counts.signal_sufficient }} 条中，到候选开盘价计入滑点后仍足够的有 {{ summary.intact_gate_counts.open_sufficient }} 条，继续通过其他入场检查的有 {{ summary.intact_gate_counts.non_space_passed }} 条。</p>
      <h4>逐条证据</h4>
      <p class="bt-note">多头观察旧压力，空头观察旧支撑。展开信号可查当时的空间、旧位年龄和后续逐分钟路径。</p>
      <details v-for="row in rows" :key="row.signal_id" class="bt-evidence space-case">
        <summary>{{ at(row.signal_bar_end) }} · {{ row.contract }} · {{ row.direction === 'LONG' ? '多' : '空' }} · {{ classicPatternNames[row.kind] ?? row.kind }}{{ triggers[row.trigger] ?? row.trigger }}
          · 2R {{ outcomes[row.path.outcome_2r] }}<small v-if="row.overlap_group_size > 1"> · 同组 {{ row.overlap_group_size }} 条</small></summary>
        <dl class="bt-facts">
          <dt>信号可用时点</dt><dd>{{ at(row.signal_available_at, true) }}</dd>
          <dt>信号收盘参考价</dt><dd>{{ row.reference_price }} · {{ row.reference_lots }} 手</dd>
          <dt>归档{{ row.direction === 'LONG' ? '压力' : '支撑' }}位</dt><dd>{{ row.reference_obstacle }}</dd>
          <dt>信号剩余 / 所需空间</dt><dd>{{ row.reference_room }} / {{ row.reference_target_distance }} 点</dd>
          <dt>假设进场时点</dt><dd>{{ displayTime(row.candidate_open_at) }} · 开盘 {{ row.candidate_open_price ?? '未知' }}</dd>
          <dt>含滑点假设进场</dt><dd>{{ row.entry ?? '未知' }} · {{ row.actual_lots ?? '未知' }} 手</dd>
          <dt>进场时约束价位</dt><dd>{{ row.actual_obstacle }}</dd>
          <dt>进场剩余 / 所需空间</dt><dd>{{ row.actual_room ?? '未知' }} / {{ row.actual_target_distance ?? '未知' }} 点</dd>
          <dt>止损 / 1R / 2R</dt><dd>{{ row.stop ?? '未知' }} / {{ row.protect ?? '未知' }} / {{ row.target ?? '未知' }}</dd>
          <dt>其他拦截原因</dt><dd>{{ row.non_space_blocks.map(code => blocks[code] ?? code).join('、') || '无' }}</dd>
          <template v-if="row.path">
            <dt>旧位形成 / 确认</dt><dd>{{ at(row.path.pivot_source_end) }} / {{ at(row.path.pivot_confirmed_end) }}</dd>
            <dt>旧位确认至信号</dt><dd>{{ row.path.pivot_age_bars }} 根 30 分钟线 · {{ row.path.pivot_prebroken ? '期间曾收盘越过' : '期间未收盘越过' }}</dd>
            <dt v-if="row.path.pivot_prebroken">此前首次收盘越过</dt><dd v-if="row.path.pivot_prebroken">{{ displayTime(row.path.pivot_first_prior_close_beyond) }}</dd>
            <dt>信号时有效旧位</dt><dd>{{ intactLabels[row.path.intact_verdict] }}<template v-if="row.path.intact_pivot != null"> · 价位 {{ row.path.intact_pivot }} · 剩余 {{ row.path.intact_space }} 点</template></dd>
            <dt>进场时有效旧位</dt><dd>{{ intactLabels[row.path.intact_open_verdict] }}<template v-if="row.path.intact_open_pivot != null"> · 价位 {{ row.path.intact_open_pivot }} · 剩余 {{ row.path.intact_open_space }} 点</template></dd>
            <dt>有效旧位与其余检查</dt><dd>{{ row.intact_open_eligible ? '全部通过' : '未通过' }}</dd>
            <dt>观察窗口</dt><dd>{{ at(row.path.path_start) }} 至 {{ at(row.path.path_end) }} · {{ row.path.path_minutes }} 根分钟线</dd>
            <dt>1R / 2R 结果</dt><dd>{{ outcomes[row.path.outcome_1r] }} / {{ outcomes[row.path.outcome_2r] }}</dd>
            <dt>首次触及止损的分钟末</dt><dd>{{ displayTime(row.path.first_touch.stop) }}</dd>
            <dt>首次触及 1R / 2R 的分钟末</dt><dd>{{ displayTime(row.path.first_touch.protect) }} / {{ displayTime(row.path.first_touch.target) }}</dd>
            <dt>旧位后续反应</dt><dd>{{ pivotPaths[row.path.pivot_path] }} · {{ pivotOrders[row.path.pivot_vs_stop] }}</dd>
            <dt>首次触及旧位的分钟末</dt><dd>{{ displayTime(row.path.first_touch.pivot) }}</dd>
            <dt>首次收盘越过旧位</dt><dd>{{ displayTime(row.path.pivot_first_close_beyond) }}</dd>
          </template>
          <dt>信号 / 形态标识</dt><dd class="bt-id">{{ row.signal_id }} / {{ row.pattern_id }}</dd>
        </dl>
      </details>
      <details class="bt-evidence">
        <summary>归档身份</summary>
        <dl class="bt-facts"><dt>来源 Run</dt><dd class="bt-id">{{ report.source_run_id }}</dd>
          <dt>来源结果 SHA-256</dt><dd class="bt-id">{{ report.source_result_digest }}</dd>
          <dt>复盘 SHA-256</dt><dd class="bt-id">{{ report.review_digest }}</dd></dl>
      </details>
    </template>
  </section>
</template>

<style scoped>
.space-case { border-bottom: 1px solid var(--gy-border-subtle); padding-bottom: 8px; }
.space-case summary { cursor: pointer; line-height: 1.6; }
</style>
