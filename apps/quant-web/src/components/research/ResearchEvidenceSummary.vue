<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import request from '@/api/request'
import type { ResearchTaskSummary } from '@/api/statisticsResearch'
import { researchReason } from '@/utils/researchPresentation'

type Summary = {
  members: Array<{ task_id: string; source: Record<string, string>; coverage?: Record<string, unknown>;
    trade_path?: Record<string, unknown>; review?: { recorded: boolean } | null; performance?: { cumulative?: number } | null; settlement_reason?: string }>
  by_source?: Array<{ source: string; cases: number; verified_closed: number; execution_unknown: number }>
  tags?: Array<{ tag: string; cases: number }>
  issue_tags?: Array<{ dimension: string; tag: string; cases: number }>
  coverage?: { reviewed?: number; unreviewed?: number; unknown_review?: number }
}
const props = defineProps<{ kind: 'cases' | 'sources'; recent: ResearchTaskSummary[]; hasMore: boolean; loadingTasks: boolean }>()
const emit = defineEmits<{ 'more-tasks': [] }>()
const selected = ref<string[]>([])
const summary = ref<Summary>()
const pending = ref(false)
const error = ref('')
const choices = computed(() => props.recent.filter(task => task.status === 'SUCCEEDED' &&
  (props.kind === 'cases' ? task.request.source.kind === 'case' : ['fills', 'backtest'].includes(task.request.source.kind))))
const sourceNames: Record<string, string> = { SIMNOW: 'SimNow', SUBING_PAPER: '苏冰共享 Paper', NEWOW_REFERENCE: '牛哇页面参考',
  PAGE_REFERENCE: '页面参考记录', SIMULATED_EXECUTION: '模拟成交', backtest: '因果回测', UNKNOWN: '来源未知', UNVERIFIED: '来源待核验',
  MANUAL: '人工记录', MULTIPLE_SOURCES: '多来源记录', TQKQ_HISTORY: '快期历史交易' }
function name(source?: string) { return source ? sourceNames[source] ?? source : '来源未知' }
watch(selected, () => { summary.value = undefined; error.value = '' })
async function summarize() {
  if (pending.value || selected.value.length < 2 || selected.value.length > 12) return
  const ids = selected.value
  const params = new URLSearchParams()
  for (const id of ids) params.append('task_id', id)
  pending.value = true
  error.value = ''
  try {
    const value = await request.get<unknown, Summary>('/statistics-research/summaries/' + props.kind, { params })
    if (ids === selected.value) summary.value = value
  } catch (failure) {
    if (ids === selected.value) {
      const code = (failure as { response?: { data?: { detail?: { code?: string } } } }).response?.data?.detail?.code
      error.value = code ? researchReason(code) : '当前无法读取所选研究的汇总证据。'
    }
  } finally { pending.value = false }
}
</script>

<template>
  <section class="research-card">
    <header class="research-card-header"><h2>{{ kind === 'cases' ? '已发布案例汇总' : '已发布来源对照' }}</h2></header>
    <div class="research-card-body">
      <p class="research-muted">{{ kind === 'cases' ? '汇总所选案例的执行覆盖与已记录复盘标签。' : '各来源沿用自己的记录和结算口径。' }}</p>
      <form class="controls" @submit.prevent="summarize">
        <label v-if="choices.length" class="research-full">选择已发布研究（2 至 12 项）
          <select v-model="selected" multiple :disabled="pending">
            <option v-for="task in choices" :key="task.id" :value="task.id">{{ task.request.source.kind === 'case' ? '交易案例' : name(task.request.source.book ?? 'backtest') }} · {{ task.request.source.contract ?? '' }} {{ task.request.source.case_id ?? task.request.source.run_id ?? task.id }}</option>
          </select>
        </label>
        <button v-if="choices.length" class="research-primary" :disabled="pending || selected.length < 2 || selected.length > 12">{{ pending ? '正在读取汇总…' : '汇总所选研究' }}</button>
        <button v-if="hasMore" type="button" :disabled="loadingTasks" @click="emit('more-tasks')">加载较早研究</button>
      </form>
      <p v-if="!choices.length" role="status">当前暂无可用于汇总的已发布研究。</p>
      <p v-if="error" role="alert">汇总证据不可用 · {{ error }}</p>
      <template v-if="summary">
        <template v-if="kind === 'cases'">
          <p>已记录复盘 {{ summary.coverage?.reviewed ?? '—' }} 个 · 未复盘 {{ summary.coverage?.unreviewed ?? '—' }} 个 · 复盘证据缺失 {{ summary.coverage?.unknown_review ?? '—' }} 个</p>
          <div v-if="summary.by_source?.length" class="scroll"><table>
            <thead><tr><th>来源</th><th>案例</th><th>已核验闭合</th><th>执行证据缺项</th></tr></thead>
            <tbody><tr v-for="row in summary.by_source" :key="row.source"><th>{{ name(row.source) }}</th><td>{{ row.cases }}</td><td>{{ row.verified_closed }}</td><td>{{ row.execution_unknown }}</td></tr></tbody>
          </table></div>
          <p v-if="summary.tags?.length">案例标签 · {{ summary.tags.map(row => `${row.tag} ${row.cases} 个`).join('、') }}</p>
          <p v-if="summary.issue_tags?.length">复盘问题 · {{ summary.issue_tags.map(row => `${row.dimension} / ${row.tag} ${row.cases} 个`).join('、') }}</p>
        </template>
        <div class="scroll"><table>
          <thead><tr><th>来源 / 合约</th><th>{{ kind === 'cases' ? '执行与复盘' : '记录覆盖' }}</th><th v-if="kind === 'sources'">结算与收益</th><th>原始研究</th></tr></thead>
          <tbody><tr v-for="member in summary.members" :key="member.task_id">
            <td>{{ name(member.source.execution_source ?? member.source.book ?? (member.source.kind === 'backtest' ? 'backtest' : member.source.fact_kind)) }} · {{ member.source.contract }}</td>
            <td v-if="kind === 'cases'">{{ member.trade_path?.closed === true ? '已核验闭合' : member.trade_path?.closed === false ? '未闭合' : '闭合状态缺项' }} · {{ member.review?.recorded === true ? '已复盘' : member.review?.recorded === false ? '未复盘' : '复盘缺项' }}</td>
            <td v-else>{{ member.coverage?.complete === true ? `${member.coverage.total} 条` : member.coverage?.reason ? researchReason(member.coverage.reason) : `${member.coverage?.settlement_days ?? member.coverage?.trading_days ?? '—'} 个结算日` }}</td>
            <td v-if="kind === 'sources'">{{ typeof member.performance?.cumulative === 'number' ? (member.performance.cumulative * 100).toFixed(4) + '%' : member.source.fact_kind === 'PAGE_REFERENCE' ? '页面参考来源无账户结算口径。' : researchReason(member.settlement_reason) }}</td>
            <td><RouterLink :to="{ name: 'statistics-research', params: { taskId: member.task_id } }">查看原始研究</RouterLink></td>
          </tr></tbody>
        </table></div>
      </template>
    </div>
  </section>
</template>
