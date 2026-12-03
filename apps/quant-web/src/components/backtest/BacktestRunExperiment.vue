<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  backtestDiagnostic, diagnosticCode, readHoldoutPreflight, readRun, readRuns, submitExperiment, submitHoldout,
  type BacktestPreflight, type ExperimentConfig, type Run, type RunPage,
} from '@/api/backtestCenter'
import { diagnosticLabel, formatBacktestDiagnostic, runSampleLabel, statusLabel } from './backtestDisplay'
import { pendingRunRequest } from './backtestSubmission'

const props = defineProps<{ validation: boolean }>()
const route = useRoute()
const router = useRouter()
const sourceId = ref(typeof route.query.source_run === 'string' ? route.query.source_run : '')
const source = shallowRef<Run>()
const sources = shallowRef<Run[]>([])
const holdoutPage = shallowRef<RunPage>()
const holdoutOffset = ref(0)
const holdoutsPerPage = 30
const historyLoading = ref(false)
const start = ref('')
const end = ref('')
const previouslyReviewed = ref(false)
const axis = ref<'parameters' | 'slippage'>('parameters')
const delay = ref(1)
const slippage = ref(1)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const sourceListError = ref('')
const historyError = ref('')
const preview = shallowRef<BacktestPreflight>()
const checking = ref(false)
let previewRequest: AbortController | undefined
const lifetime = new AbortController()
onScopeDispose(() => {
  lifetime.abort()
  previewRequest?.abort()
})

const delayOptions = [0, 1, 2, 3]
const slippageOptions = Array.from({ length: 21 }, (_, index) => index)
const originalDelay = computed(() => Number(source.value?.config.parameters?.execution_delay_minutes ?? 0))
const originalSlippage = computed(() => Number(source.value?.config.slippage_ticks ?? 0))
const ready = computed(() => preview.value?.status === 'READY' ? preview.value : undefined)
const valid = computed(() => source.value?.status === 'SUCCEEDED' && (props.validation
  ? start.value && end.value && source.value.config.end < start.value && start.value <= end.value
  : axis.value === 'slippage' ? slippage.value !== originalSlippage.value : delay.value !== originalDelay.value))

if (props.validation) {
  const filters = { strategy_id: 'newow_trend', product: 'fu', signal_frequency: '5m', start: '', end: '' }
  if (!route.query.source_run) {
    void readRuns({ ...filters, status: 'SUCCEEDED', sample_type: 'historical' }, 0, 30, lifetime.signal)
      .then(result => { if (!lifetime.signal.aborted) sources.value = result.items })
      .catch(reason => {
        if (!lifetime.signal.aborted) sourceListError.value = diagnosticCode(reason) ?? '来源回测列表读取失败'
      })
  }
  watch(holdoutOffset, async (offset, _, onCleanup) => {
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    historyError.value = ''
    historyLoading.value = true
    try {
      const page = await readRuns({ ...filters, status: '', sample_type: 'fixed_oos' }, offset, holdoutsPerPage, controller.signal)
      if (!controller.signal.aborted) holdoutPage.value = page
    } catch (reason) {
      if (!controller.signal.aborted) historyError.value = diagnosticCode(reason) ?? '固定样本外记录读取失败'
    } finally {
      if (!controller.signal.aborted) historyLoading.value = false
    }
  }, { immediate: true })
  watch([sourceId, start, end], () => {
    previewRequest?.abort()
    checking.value = false
    preview.value = undefined
    error.value = ''
  }, { flush: 'sync' })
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
    slippage.value = originalSlippage.value === 1 ? 2 : 1
  } catch (reason) {
    if (!controller.signal.aborted) error.value = diagnosticCode(reason) ?? '来源回测读取失败'
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

async function submit() {
  const run = source.value
  if (!run || !valid.value || checking.value || busy.value) return
  error.value = ''
  const checked = ready.value
  if (props.validation && !checked) {
    const controller = new AbortController()
    previewRequest = controller
    checking.value = true
    try {
      const result = await readHoldoutPreflight(run.run_id, start.value, end.value, controller.signal)
      if (!controller.signal.aborted) preview.value = result
    } catch (reason) {
      if (!controller.signal.aborted) {
        const diagnostic = backtestDiagnostic(reason)
        error.value = diagnostic ? formatBacktestDiagnostic(diagnostic) : '无法核对样本外资格。'
      }
    } finally {
      if (previewRequest === controller) checking.value = false
    }
    return
  }
  busy.value = true
  try {
    if (props.validation && checked) {
      const window = { start: start.value, end: end.value, previously_reviewed: previouslyReviewed.value }
      const pending = await pendingRunRequest('holdout', { run_id: run.run_id, ...window })
      const result = await submitHoldout(run.run_id, window.start, window.end, pending.key, window.previously_reviewed, checked.preflight_id)
      pending.accepted()
      if (!lifetime.signal.aborted) await router.push({ name: 'backtests', params: { runId: result.run_id } })
    } else {
      const config = run.config
      const variant = axis.value === 'slippage' ? { ...config, slippage_ticks: slippage.value }
        : { ...config, parameters: { ...config.parameters, execution_delay_minutes: delay.value } }
      const definition: Omit<ExperimentConfig, 'request_key'> = {
        kind: 'comparison', axes: [axis.value], metric: 'net_return', baseline_run_id: run.run_id, configs: [config, variant],
      }
      const pending = await pendingRunRequest('experiment', definition)
      const result = await submitExperiment({ ...definition, request_key: pending.key })
      pending.accepted()
      if (!lifetime.signal.aborted) await router.push({ name: 'backtests', query: { view: 'experiments', experiment: result.experiment_id } })
    }
  } catch (reason) {
    if (!lifetime.signal.aborted) {
      const diagnostic = backtestDiagnostic(reason)
      const status = (reason as { response?: { status?: number } })?.response?.status
      if (props.validation && diagnostic && status === 409 && diagnostic.code !== 'BACKTEST_PREFLIGHT_BUSY') preview.value = undefined
      error.value = diagnostic ? formatBacktestDiagnostic(diagnostic) : '提交结果未确认。再次提交将沿用原请求。'
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="bt-columns bt-config">
    <section aria-labelledby="bt-run-experiment-heading">
      <h2 id="bt-run-experiment-heading">{{ props.validation ? '固定配置样本外验证' : '单项对比' }}</h2>
      <p class="bt-note">{{ props.validation ? '沿用来源 Run 的策略与成交设定，选择它之后的测试区间。' : '固定来源 Run 的区间、数据修订和其他设定，只调整选中的一项。' }}</p>
      <form class="bt-form" @submit.prevent="submit">
        <label v-if="props.validation && !route.query.source_run" class="bt-form-wide">来源回测
          <select v-model="sourceId" :disabled="busy" required>
            <option value="" disabled>请选择已完成回测</option>
            <option v-for="item in sources" :key="item.run_id" :value="item.run_id">
              {{ item.config.contract }} · {{ item.config.start }} 至 {{ item.config.end }} · {{ item.run_id.slice(0, 8) }}
            </option>
          </select>
        </label>
        <p v-if="sourceListError" class="bt-alert bt-form-wide" role="alert">{{ diagnosticLabel(sourceListError) }}</p>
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
          <div class="bt-form-wide" aria-live="polite" :aria-busy="checking">
            <p v-if="checking" class="bt-note">正在核对样本外资格。</p>
            <p v-else-if="preview?.status === 'BLOCKED'" class="bt-alert">{{ formatBacktestDiagnostic(preview.diagnostic) }}</p>
            <p v-else-if="ready" class="bt-note">已核对所选区间<span v-if="ready.segments.length"> · {{ ready.segments.map(segment => segment.contract).join('、') }}</span></p>
          </div>
        </template>
        <template v-else>
          <label>调整项
            <select v-model="axis" :disabled="busy || !source">
              <option value="parameters">执行延迟</option>
              <option value="slippage">滑点</option>
            </select>
          </label>
          <label v-if="axis === 'parameters'">对比延迟
            <select v-model="delay" :disabled="busy || !source">
              <option v-for="option in delayOptions" :key="option" :value="option" :disabled="option === originalDelay">{{ option }} 分钟</option>
            </select>
          </label>
          <label v-else>对比滑点
            <select v-model="slippage" :disabled="busy || !source">
              <option v-for="option in slippageOptions" :key="option" :value="option" :disabled="option === originalSlippage">{{ option }} 跳</option>
            </select>
          </label>
        </template>
        <p v-if="error" class="bt-alert bt-form-wide" role="alert">{{ diagnosticLabel(error) }}</p>
        <div class="bt-form-wide">
          <button class="bt-button bt-primary" type="submit" :disabled="!valid || busy || loading || checking">
            {{ busy ? '正在提交' : checking ? '正在核对' : props.validation ? ready ? '开始样本外验证' : '核对样本外资格' : '开始对比' }}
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
        <dt>滑点</dt><dd>{{ originalSlippage }} 跳</dd>
      </dl>
      <p v-if="historyError" class="bt-alert">{{ diagnosticLabel(historyError) }}</p>
      <p v-if="props.validation && historyLoading" class="bt-note" role="status">正在读取固定配置验证记录</p>
      <p v-else-if="props.validation && holdoutPage?.total === 0" class="bt-note">暂无固定配置验证记录。</p>
      <ul v-if="holdoutPage?.items.length && !historyLoading && !historyError" class="bt-list">
        <li v-for="item in holdoutPage.items" :key="item.run_id">
          <RouterLink :to="{ name: 'backtests', params: { runId: item.run_id } }">{{ item.config.start }} 至 {{ item.config.end }}</RouterLink>
          <small>{{ statusLabel(item.status) }} · {{ runSampleLabel(item) }}</small>
        </li>
      </ul>
      <div v-if="holdoutPage && holdoutPage.total > holdoutsPerPage" class="bt-pager">
        <button class="bt-button" :disabled="holdoutOffset === 0 || historyLoading" @click="holdoutOffset -= holdoutsPerPage">上一页</button>
        <span>第 {{ Math.floor(holdoutOffset / holdoutsPerPage) + 1 }} 页 · {{ holdoutPage.total }} 项</span>
        <button class="bt-button" :disabled="holdoutOffset + holdoutsPerPage >= holdoutPage.total || historyLoading" @click="holdoutOffset += holdoutsPerPage">下一页</button>
      </div>
    </section>
  </div>
</template>
