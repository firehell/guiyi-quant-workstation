<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  diagnosticCode, readRun, readRuns, submitExperiment, submitHoldout,
  type ExperimentConfig, type Run,
} from '@/api/backtestCenter'
import { diagnosticLabel, statusLabel } from './backtestDisplay'
import { pendingRunRequest } from './backtestSubmission'

const props = defineProps<{ validation: boolean }>()
const route = useRoute()
const router = useRouter()
const sourceId = ref(typeof route.query.source_run === 'string' ? route.query.source_run : '')
const source = shallowRef<Run>()
const sources = shallowRef<Run[]>([])
const priorHoldouts = shallowRef<Run[]>([])
const start = ref('')
const end = ref('')
const previouslyReviewed = ref(false)
const delay = ref(1)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const historyError = ref('')
const lifetime = new AbortController()
onScopeDispose(() => lifetime.abort())

const delayOptions = [0, 1, 2, 3]
const originalDelay = computed(() => Number(source.value?.config.parameters?.execution_delay_minutes ?? 0))
const valid = computed(() => source.value?.status === 'SUCCEEDED' && (props.validation
  ? start.value && end.value && source.value.config.end < start.value && start.value <= end.value
  : delay.value !== originalDelay.value))

if (props.validation) {
  const filters = { strategy_id: 'newow_trend', product: 'fu', signal_frequency: '5m', start: '', end: '' }
  void Promise.all([
    readRuns({ ...filters, status: 'SUCCEEDED', sample_type: 'historical' }, 0, 30, lifetime.signal),
    readRuns({ ...filters, status: '', sample_type: 'oos' }, 0, 30, lifetime.signal),
  ]).then(([history, holdouts]) => {
    sources.value = history.items
    priorHoldouts.value = holdouts.items.filter(
      item => item.config.sample_type === 'oos' && item.submission_identity?.selection_proof?.holdout,
    )
  }).catch(reason => {
    if (!lifetime.signal.aborted) historyError.value = diagnosticCode(reason) ?? '回测记录读取失败'
  })
}

watch(sourceId, async (id, _, onCleanup) => {
  source.value = undefined
  error.value = ''
  loading.value = false
  if (!id) return
  if (!/^[A-Za-z0-9_-]{1,100}$/.test(id)) {
    error.value = 'BACKTEST_RUN_NOT_FOUND'
    return
  }
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loading.value = true
  try {
    const result = await readRun(id, controller.signal)
    if (controller.signal.aborted) return
    if (result.run_id !== id || result.status !== 'SUCCEEDED' || (result.config.sample_type ?? 'historical') !== 'historical'
      || result.config.strategy_id !== 'newow_trend' || result.config.product.toLowerCase() !== 'fu'
      || result.config.signal_frequency !== '5m') {
      error.value = 'BACKTEST_HOLDOUT_SOURCE_UNAVAILABLE'
      return
    }
    source.value = result
    delay.value = originalDelay.value === 1 ? 2 : 1
  } catch (reason) {
    if (!controller.signal.aborted) error.value = diagnosticCode(reason) ?? '来源回测读取失败'
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

async function submit() {
  const run = source.value
  if (!run || !valid.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (props.validation) {
      const window = { start: start.value, end: end.value, previously_reviewed: previouslyReviewed.value }
      const pending = await pendingRunRequest('holdout', { run_id: run.run_id, ...window })
      const result = await submitHoldout(run.run_id, window.start, window.end, pending.key, window.previously_reviewed)
      pending.accepted()
      if (!lifetime.signal.aborted) await router.push({ name: 'backtests', params: { runId: result.run_id } })
    } else {
      const config = run.config
      const definition: Omit<ExperimentConfig, 'request_key'> = {
        kind: 'comparison', axes: ['parameters'], metric: 'net_return', baseline_run_id: run.run_id,
        configs: [config, { ...config, parameters: { ...config.parameters, execution_delay_minutes: delay.value } }],
      }
      const pending = await pendingRunRequest('experiment', definition)
      const result = await submitExperiment({ ...definition, request_key: pending.key })
      pending.accepted()
      if (!lifetime.signal.aborted) await router.push({ name: 'backtests', query: { view: 'experiments', experiment: result.experiment_id } })
    }
  } catch (reason) {
    if (!lifetime.signal.aborted) error.value = diagnosticCode(reason) ?? '提交结果未确认。再次提交将沿用原请求。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="bt-columns bt-config">
    <section aria-labelledby="bt-run-experiment-heading">
      <h2 id="bt-run-experiment-heading">{{ props.validation ? '固定配置样本外验证' : '对比执行延迟' }}</h2>
      <p class="bt-note">{{ props.validation ? '沿用来源 Run 的策略与成交设定，选择它之后的测试区间。' : '以已完成 Run 为基线，使用相同数据修订、区间和成本对比一个执行延迟。' }}</p>
      <form class="bt-form" @submit.prevent="submit">
        <label v-if="props.validation && !route.query.source_run" class="bt-form-wide">来源回测
          <select v-model="sourceId" :disabled="busy" required>
            <option value="" disabled>请选择已完成回测</option>
            <option v-for="item in sources" :key="item.run_id" :value="item.run_id">
              {{ item.config.contract }} · {{ item.config.start }} 至 {{ item.config.end }} · {{ item.run_id.slice(0, 8) }}
            </option>
          </select>
        </label>
        <template v-if="props.validation">
          <label>测试开始日期 <input v-model="start" type="date" :max="end || undefined" :disabled="busy" required /></label>
          <label>测试结束日期 <input v-model="end" type="date" :min="start || undefined" :disabled="busy" required /></label>
          <details class="bt-evidence bt-form-wide">
            <summary>区间使用记录</summary>
            <label class="bt-holdout-note">
              <input v-model="previouslyReviewed" type="checkbox" :disabled="busy" />
              已看过这段结果或用它调过参数
            </label>
          </details>
        </template>
        <label v-else class="bt-form-wide">对比延迟
          <select v-model="delay" :disabled="busy || !source">
            <option v-for="option in delayOptions" :key="option" :value="option" :disabled="option === originalDelay">{{ option }} 分钟</option>
          </select>
        </label>
        <p v-if="error" class="bt-alert bt-form-wide" role="alert">{{ diagnosticLabel(error) }}</p>
        <div class="bt-form-wide">
          <button class="bt-button bt-primary" type="submit" :disabled="!valid || busy || loading">
            {{ busy ? '正在提交' : props.validation ? '开始样本外验证' : '开始对比' }}
          </button>
        </div>
      </form>
    </section>
    <section aria-label="来源与验证记录">
      <h2>{{ props.validation ? '验证记录' : '来源回测' }}</h2>
      <p v-if="loading" class="bt-note" role="status">正在读取来源 Run</p>
      <dl v-if="source" class="bt-facts">
        <dt>来源 Run</dt><dd><RouterLink :to="{ name: 'backtests', params: { runId: source.run_id } }">{{ source.run_id }}</RouterLink></dd>
        <dt>来源区间</dt><dd>{{ source.config.start }} 至 {{ source.config.end }}</dd>
        <dt>执行延迟</dt><dd>{{ originalDelay }} 分钟</dd>
      </dl>
      <p v-if="historyError" class="bt-alert">{{ diagnosticLabel(historyError) }}</p>
      <p v-if="props.validation && !priorHoldouts.length && !historyError" class="bt-note">暂无固定配置验证记录。</p>
      <ul v-if="priorHoldouts.length" class="bt-list">
        <li v-for="item in priorHoldouts" :key="item.run_id">
          <RouterLink :to="{ name: 'backtests', params: { runId: item.run_id } }">{{ item.config.start }} 至 {{ item.config.end }}</RouterLink>
          <small>{{ statusLabel(item.status) }} · {{ item.submission_identity?.selection_proof?.holdout?.prior_run_overlap || item.submission_identity?.selection_proof?.holdout?.previously_reviewed ? '回顾性' : '固定配置' }}</small>
        </li>
      </ul>
    </section>
  </div>
</template>
