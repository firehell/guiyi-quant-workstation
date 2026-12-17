<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { readExperiment, readExperiments, readRuns, type Experiment, type ExperimentMember, type Run } from '@/api/backtestCenter'
import { readStrategyResearchRecords, type StrategyCandidateReview, type StrategyShadowEvidence } from '@/api/strategyCenter'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { metricValue, runSampleLabel, statusLabel } from '@/components/backtest/backtestDisplay'

const props = defineProps<{ strategy: string; view: 'validation' | 'candidate' | 'performance' }>()
const chunk = 10
const runOffset = ref(0)
const runTotal = ref(0)
const fixedOos = ref(false)
const runs = shallowRef<Run[]>([])
const runBusy = ref(false)
const runsError = ref(false)
const experiments = shallowRef<Experiment[]>([])
const loadedExperiments = ref(0)
const experimentTotal = ref(0)
const experimentBusy = ref(false)
const experimentIncomplete = ref(false)
const reviews = shallowRef<StrategyCandidateReview[]>([])
const shadow = shallowRef<StrategyShadowEvidence[]>([])
const reviewsError = ref(false)
const reviewsBusy = ref(false)
const experimentPage = ref(0)
const experimentLabels: Record<string, string> = { comparison: '对照实验', oos: 'OOS 验证', walk_forward: 'Walk-forward 验证' }
const phaseLabels: Record<string, string> = { comparison: '提交比较', train: '训练候选', test: '验证样本' }
const shadowLabels: Record<string, string> = { OBSERVED: '已有观察', INSUFFICIENT: '证据不足', INTERRUPTED: '观察中断' }
const reviewLabels: Record<string, string> = { CONTINUE_RESEARCH: '继续研究', REJECTED: '已驳回', APPROVAL_RECORDED: '已记录人工批准' }

watch(() => props.strategy, () => {
  runOffset.value = 0
  fixedOos.value = false
  experimentPage.value = 0
  experiments.value = []
  loadedExperiments.value = 0
  experimentTotal.value = 0
}, { flush: 'sync' })

watch(() => [props.strategy, props.view, runOffset.value, fixedOos.value] as const, async ([strategy, view, offset, holdout], _, onCleanup) => {
  if (view === 'candidate') return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  runBusy.value = true
  runsError.value = false
  runs.value = []
  try {
    const result = await readRuns({
      strategy_id: strategy, sample_type: holdout ? 'fixed_oos' : strategy === 'bd_luyao' ? 'historical' : undefined, status: 'SUCCEEDED',
      product: '', signal_frequency: '', start: '', end: '',
    }, offset, chunk, controller.signal)
    if (!controller.signal.aborted) { runs.value = result.items; runTotal.value = result.total }
  } catch {
    if (!controller.signal.aborted) runsError.value = true
  } finally {
    if (!controller.signal.aborted) runBusy.value = false
  }
}, { immediate: true })

watch(() => [props.strategy, props.view] as const, async ([strategy, view], _, onCleanup) => {
  reviews.value = []
  shadow.value = []
  reviewsError.value = false
  reviewsBusy.value = false
  if (view === 'performance') return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  reviewsBusy.value = true
  try {
    const result = await readStrategyResearchRecords(strategy, controller.signal)
    if (!controller.signal.aborted) {
      reviews.value = result.reviews.filter(row => row.strategy_id === strategy)
      shadow.value = result.shadow.filter(row => row.strategy_id === strategy)
    }
  } catch {
    if (!controller.signal.aborted) reviewsError.value = true
  } finally {
    if (!controller.signal.aborted) reviewsBusy.value = false
  }
}, { immediate: true })

watch(() => [props.strategy, props.view, experimentPage.value] as const, async ([strategy, view, offset], _, onCleanup) => {
  if (view === 'performance') return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  experimentBusy.value = true
  experimentIncomplete.value = false
  try {
    const result = await readExperiments(controller.signal, { limit: chunk, offset })
    const matches: Experiment[] = []
    for (const item of result.items) {
      if (controller.signal.aborted) return
      try {
        const detail = await readExperiment(item.experiment_id, controller.signal)
        if (detail.members?.some(member => member.research_config.strategy_id === strategy)) matches.push(detail)
      } catch {
        if (!controller.signal.aborted) experimentIncomplete.value = true
      }
    }
    if (controller.signal.aborted) return
    const existing = offset ? experiments.value : []
    const matching = new Map([...existing, ...matches].map(item => [item.experiment_id, item]))
    experiments.value = [...matching.values()]
    loadedExperiments.value = offset + result.items.length
    experimentTotal.value = result.total ?? loadedExperiments.value
  } catch {
    if (!controller.signal.aborted) experimentIncomplete.value = true
  } finally {
    if (!controller.signal.aborted) experimentBusy.value = false
  }
}, { immediate: true })

const candidates = computed(() => experiments.value.flatMap(experiment =>
  members(experiment).filter(member => member.phase === 'comparison' || member.phase === 'train')
    .map(member => ({ member, experiment }))))
function members(experiment: Experiment): ExperimentMember[] {
  return (experiment.members ?? []).filter(member => member.research_config.strategy_id === props.strategy)
}
function experimentLink(experiment: Experiment) {
  return { name: 'backtests', query: { view: experiment.kind === 'comparison' ? 'experiments' : 'validation', experiment: experiment.experiment_id } }
}
</script>

<template>
  <div class="research-evidence">
    <template v-if="view !== 'candidate'">
      <h4>{{ fixedOos ? '固定样本外 Run' : '归档回测 Run' }}</h4>
      <label v-if="view === 'validation'"><input v-model="fixedOos" type="checkbox" @change="runOffset = 0"> 只看固定样本外</label>
      <p v-if="runBusy" role="status">正在读取回测记录…</p>
      <p v-else-if="runsError" role="alert">回测存储读取失败。</p>
      <p v-else-if="!runs.length">该策略暂无符合条件的已归档 Run。</p>
      <div v-else class="scroll">
        <table>
          <thead><tr><th>Run</th><th>公式 / Profile</th><th>范围</th><th>样本</th><th>净收益</th><th>最大回撤</th><th>成本口径</th></tr></thead>
          <tbody><tr v-for="run in runs" :key="run.run_id">
            <td><RouterLink :to="{ name: 'backtests', params: { runId: run.run_id } }">查看 Run</RouterLink><small><code>{{ run.run_id }}</code></small></td>
            <td>{{ run.config.formula_version ?? '—' }} <small>{{ run.config.profile_id ?? '—' }}</small></td>
            <td>{{ run.config.product.toUpperCase() }} · {{ run.config.signal_frequency }}<small>{{ run.config.start }} 至 {{ run.config.end }}</small></td>
            <td>{{ runSampleLabel(run) }}</td>
            <td>{{ metricValue('net_return', run.summary?.metrics?.net_return) }}</td>
            <td>{{ metricValue('max_drawdown', run.summary?.metrics?.max_drawdown) }}</td>
            <td>{{ run.summary?.cost_basis ?? '见 Run 报告' }}</td>
          </tr></tbody>
        </table>
      </div>
      <div v-if="runTotal > chunk" class="row">
        <button type="button" :disabled="runBusy || runOffset === 0" @click="runOffset -= chunk">上一批 Run</button>
        <span>共 {{ runTotal }} 条</span>
        <button type="button" :disabled="runBusy || runOffset + chunk >= runTotal" @click="runOffset += chunk">下一批 Run</button>
      </div>
    </template>

    <template v-if="view === 'validation'">
      <h4>对照实验、OOS 与 Walk-forward</h4>
      <details v-for="experiment in experiments" :key="experiment.experiment_id">
        <summary>{{ experimentLabels[experiment.kind] }} · {{ statusLabel(experiment.status) }} · {{ formatBeijingInstant(experiment.updated_at) }}</summary>
        <p><RouterLink :to="experimentLink(experiment)">查看实验报告与折明细</RouterLink> · <code>{{ experiment.experiment_id }}</code></p>
        <ul>
          <li v-for="member in members(experiment)" :key="member.member_id">
            {{ phaseLabels[member.phase] ?? member.phase }}<template v-if="member.fold"> · 第 {{ member.fold }} 折</template>
            · {{ member.research_config.start }} 至 {{ member.research_config.end }} · {{ statusLabel(member.status) }}
            <RouterLink v-if="member.run_id" :to="{ name: 'backtests', params: { runId: member.run_id } }">查看对应 Run</RouterLink>
          </li>
        </ul>
      </details>
      <p v-if="!experiments.length && !experimentBusy && !experimentIncomplete">已读取的实验未收录该策略。</p>
      <h4>Shadow 证据登记</h4>
      <p v-if="reviewsBusy" role="status">正在读取证据登记…</p>
      <p v-else-if="reviewsError" role="alert">策略研究证据登记读取失败。</p>
      <p v-else-if="!shadow.length">当前策略暂无已登记的 Shadow 证据。</p>
      <details v-for="record in shadow" :key="record.evidence_id">
        <summary>{{ shadowLabels[record.outcome] }} · {{ record.since }} 至 {{ record.through }}</summary>
        <p>{{ record.source }} · {{ formatBeijingInstant(record.recorded_at) }}</p>
        <p>Run <code>{{ record.run_id }}</code> · 公式 <code>{{ record.formula_version }}</code> · Profile <code>{{ record.profile_id }}</code></p>
        <p>{{ record.note }}</p>
        <small>证据 <code>{{ record.evidence_id }}</code> · SHA256 <code>{{ record.source_sha256 }}</code></small>
      </details>
    </template>

    <template v-if="view === 'candidate'">
      <h4>实验提交的研究候选</h4>
      <details v-for="{ member, experiment } in candidates" :key="member.member_id">
        <summary>{{ member.research_config.product.toUpperCase() }} · {{ member.research_config.signal_frequency }} · {{ phaseLabels[member.phase] }} · {{ statusLabel(member.status) }}</summary>
        <p>公式 {{ member.research_config.formula_version ?? '—' }} · Profile {{ member.research_config.profile_id ?? '—' }}
          · {{ member.research_config.start }} 至 {{ member.research_config.end }}</p>
        <p>手续费倍率 {{ member.research_config.commission_multiplier ?? '—' }} · 滑点 {{ member.research_config.slippage_ticks ?? '—' }}
          · 执行延迟 {{ member.research_config.parameters?.execution_delay_minutes ?? '—' }}</p>
        <p><RouterLink :to="experimentLink(experiment)">研究依据与验证记录</RouterLink>
          <RouterLink v-if="member.run_id" :to="{ name: 'backtests', params: { runId: member.run_id } }"> · 查看 Run</RouterLink>
        </p>
        <small>候选记录 <code>{{ member.member_id }}</code></small>
      </details>
      <p v-if="!candidates.length && !experimentBusy && !experimentIncomplete">已读取的实验未收录该策略的候选。</p>
      <h4>人工评审记录</h4>
      <p v-if="reviewsBusy" role="status">正在读取人工评审…</p>
      <p v-else-if="reviewsError" role="alert">人工评审登记读取失败。</p>
      <p v-else-if="!reviews.length">当前策略尚无已登记的人工评审。</p>
      <details v-for="review in reviews" :key="review.review_id">
        <summary>{{ reviewLabels[review.decision] }} · {{ formatBeijingInstant(review.reviewed_at) }} · {{ review.reviewer }}</summary>
        <p>{{ review.reason }}</p><small>候选 <code>{{ review.member_id }}</code> · 记录 <code>{{ review.review_id }}</code></small>
        <p><RouterLink :to="{ name: 'backtests', query: { view: review.member_id.includes(':comparison:') ? 'experiments' : 'validation', experiment: review.experiment_id } }">核对实验依据</RouterLink></p>
      </details>
    </template>

    <template v-if="view !== 'performance'">
      <p v-if="experimentBusy" role="status">正在读取实验档案…</p>
      <p v-else-if="experimentIncomplete" role="alert">部分实验档案读取失败。</p>
      <button v-if="loadedExperiments < experimentTotal" type="button" :disabled="experimentBusy" @click="experimentPage = loadedExperiments">继续查阅实验</button>
      <small v-if="experimentTotal">已查阅 {{ loadedExperiments }} / {{ experimentTotal }} 项实验</small>
    </template>
  </div>
</template>

<style scoped>
.research-evidence { margin: 12px 0; }
h4 { margin: 12px 0 6px; }
small { display: block; color: var(--gy-text-secondary); }
.scroll { overflow: auto; }
table { width: 100%; border-collapse: collapse; white-space: nowrap; }
td, th { padding: 8px 10px; border-bottom: 1px solid var(--gy-border); text-align: left; }
th { background: var(--gy-table-header); }
details { border-bottom: 1px solid var(--gy-border); padding: 8px 0; }
summary { cursor: pointer; }
.row { display: flex; gap: 8px; align-items: center; margin-top: 10px; }
button { padding: 4px 8px; color: var(--gy-text-primary); background: var(--gy-bg-canvas); border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-sm); cursor: pointer; }
button:disabled { color: var(--gy-text-disabled); }
</style>
