<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  backtestDiagnostic, diagnosticCode, readBacktestPreflight, readEligibility, readRun, submitSelection,
  type BacktestPreflight, type BacktestSelection, type GuidedBacktestChoice,
} from '@/api/backtestCenter'
import { isArchivedStrategy, previewOnly, diagnosticLabel, formatBacktestDiagnostic, formatCny } from './backtestDisplay'
import { clearSelectionSubmission, pendingRunRequest, readSelectionSubmission, rememberSelectionSubmission } from './backtestSubmission'
import { isRetiredProduct } from '@/utils/retiredProducts'

const route = useRoute()
const router = useRouter()
const unresolved = ref(readSelectionSubmission())
const blankSelection = (): BacktestSelection => ({
  product: 'fu', strategy_id: 'newow_trend', signal_frequency: '5m', start: '', end: '',
})
const draft = reactive(unresolved.value ? { ...unresolved.value.selection } : blankSelection())
const preview = ref<BacktestPreflight>()
const checking = ref(false)
const submitting = ref(false)
const loadingSource = ref(false)
const error = ref('')
const lifetime = new AbortController()
const choices = ref<GuidedBacktestChoice[]>([])
const loadingChoices = ref(true)
const selectionIssue = ref('')
const products = computed(() => new Map(choices.value.map(row => [row.product, row.product_label])))
const strategies = computed(() => new Map(choices.value.filter(row => row.product === draft.product)
  .map(row => [row.strategy_id, row.strategy_label])))
const frequencies = computed(() => choices.value.find(row => row.product === draft.product
  && row.strategy_id === draft.strategy_id)?.frequencies ?? [])
const frequencyLabel = (frequency: string) => frequency === '1d' ? '日线' : frequency === '1w' ? '周线'
  : frequency.endsWith('m') ? `${frequency.slice(0, -1)} 分钟` : frequency
onMounted(async () => {
  try {
    const { guided } = await readEligibility(lifetime.signal)
    if (!lifetime.signal.aborted) choices.value = (guided ?? []).filter(row => !isRetiredProduct(row.product))
  } catch {
    choices.value = []
  } finally {
    loadingChoices.value = false
  }
})
function updateChoice() {
  selectionIssue.value = ''
  if (!strategies.value.has(draft.strategy_id)) draft.strategy_id = strategies.value.keys().next().value ?? ''
  if (!frequencies.value.includes(draft.signal_frequency)) draft.signal_frequency = frequencies.value[0] ?? ''
}
let checkingRequest: AbortController | undefined
const sourceRun = computed(() => typeof route.query.source_run === 'string' ? route.query.source_run : '')
const ready = computed(() => preview.value?.status === 'READY' ? preview.value : undefined)
const complete = computed(() => Boolean(!previewOnly && draft.product && draft.strategy_id && draft.signal_frequency
  && draft.start && draft.end && draft.start <= draft.end
  && (unresolved.value || (!selectionIssue.value && !isRetiredProduct(draft.product)
    && frequencies.value.includes(draft.signal_frequency)))))

watch(draft, () => {
  checkingRequest?.abort()
  checking.value = false
  preview.value = undefined
  error.value = ''
}, { flush: 'sync' })
watch(sourceRun, async (id, previousId, onCleanup) => {
  loadingSource.value = false
  if (unresolved.value) return
  if (previousId) Object.assign(draft, blankSelection())
  if (!id) return
  if (!/^[A-Za-z0-9_-]{1,100}$/.test(id)) {
    error.value = 'BACKTEST_RUN_NOT_FOUND'
    return
  }
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loadingSource.value = true
  try {
    const run = await readRun(id, controller.signal)
    if (controller.signal.aborted) return
    if (run.run_id !== id) throw new Error('BACKTEST_RUN_IDENTITY_MISMATCH')
    if (isArchivedStrategy(run.config.strategy_id)
      || (run.config.strategy_id === 'bd_luyao' && run.config.sample_type === 'experiment')) {
      Object.assign(draft, { product: '', strategy_id: '', signal_frequency: '' })
      error.value = 'STRATEGY_ARCHIVED'
      return
    }
    if (isRetiredProduct(run.config.product)) {
      error.value = 'PRODUCT_RETIRED'
      return
    }
    for (const key of ['product', 'strategy_id', 'signal_frequency', 'start', 'end'] as const) {
      draft[key] = run.config[key]
    }
  } catch (reason) {
    if (!controller.signal.aborted) error.value = diagnosticCode(reason) ?? '来源回测读取失败'
  } finally {
    if (!controller.signal.aborted) loadingSource.value = false
  }
}, { immediate: true })
watch([choices, sourceRun, () => route.query.strategy, () => route.query.product, () => route.query.frequency],
  ([available, source, strategy, product, frequency]) => {
    selectionIssue.value = ''
    if (source || unresolved.value || !available.length) return
    if (!strategy && !product && !frequency) {
      if (!products.value.has(draft.product)) draft.product = available[0]!.product
      updateChoice()
      return
    }
    const row = available.find(item => item.strategy_id === strategy && item.product === product)
    if (!row || typeof frequency !== 'string' || !row.frequencies.includes(frequency)) {
      selectionIssue.value = '所选品种、策略与周期未开放通用回测。请查看接入资格，或重新选择组合。'
      Object.assign(draft, { product: '', strategy_id: '', signal_frequency: '' })
      return
    }
    Object.assign(draft, { product: row.product, strategy_id: row.strategy_id, signal_frequency: frequency })
  }, { immediate: true })

onBeforeUnmount(() => {
  lifetime.abort()
  checkingRequest?.abort()
})

async function advance() {
  if (!complete.value || checking.value || submitting.value || loadingSource.value) return
  const selection = { ...draft, product: draft.product.toLowerCase() }
  error.value = ''
  const checked = ready.value
  if (!checked && !unresolved.value) {
    const controller = new AbortController()
    checkingRequest = controller
    checking.value = true
    try {
      const result = await readBacktestPreflight(selection, controller.signal)
      if (!controller.signal.aborted) preview.value = result
    } catch (reason) {
      if (!controller.signal.aborted) error.value = diagnosticCode(reason) ?? '资格读取失败，请重试。'
    } finally {
      if (checkingRequest === controller) checking.value = false
    }
    return
  }
  submitting.value = true
  try {
    const key = await pendingRunRequest('selection', unresolved.value?.selection ?? selection)
    const pending = unresolved.value ?? (checked && rememberSelectionSubmission(selection, checked.preflight_id, key.key))
    if (!pending) return
    unresolved.value = pending
    const run = await submitSelection(pending.request_key, pending.selection, pending.preflight_id)
    clearSelectionSubmission(pending.request_key)
    if (key.key === pending.request_key) key.accepted()
    unresolved.value = undefined
    if (!lifetime.signal.aborted) await router.push({ name: 'backtests', params: { runId: run.run_id } })
  } catch (reason) {
    const diagnostic = backtestDiagnostic(reason)
    const status = (reason as { response?: { status?: number } })?.response?.status
    if (diagnostic && status !== undefined && status >= 400 && status < 500 && diagnostic.code !== 'BACKTEST_PREFLIGHT_BUSY') {
      if (unresolved.value) clearSelectionSubmission(unresolved.value.request_key)
      unresolved.value = undefined
      preview.value = undefined
      if (diagnostic.code === 'PRODUCT_RETIRED') Object.assign(draft, blankSelection())
    }
    if (!lifetime.signal.aborted) {
      error.value = unresolved.value
        ? '提交结果未确认。再次点击将沿用原请求。'
        : diagnostic ? formatBacktestDiagnostic(diagnostic) : '无法提交回测。请重新核对资格。'
    }
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="bt-columns bt-config bt-selection">
    <section aria-labelledby="bt-selection-heading">
      <h2 id="bt-selection-heading">新建回测</h2>
      <p class="bt-note">选择品种、策略、周期和日期，系统自动选约、预热并处理换月。</p>
      <p v-if="!loadingChoices && !choices.length && !unresolved" class="bt-alert" role="alert">未读到回测资格，暂停新建。</p>
      <p v-else-if="selectionIssue" class="bt-alert" role="alert">{{ selectionIssue }}</p>
      <RouterLink :to="{ name: 'backtests', query: { view: 'config' } }">查看全部策略资格与独立回放入口</RouterLink>
      <p v-if="draft.strategy_id === 'bd_luyao'" class="bt-note">独立账户 100 万元 · 单笔风险预算 1% · 保证金上限 20% · 每边 1 跳</p>
      <form class="bt-form" @submit.prevent="advance">
        <fieldset class="bt-form-wide bt-form bt-selection-fields" :disabled="loadingChoices || submitting || loadingSource || !!unresolved">
          <legend class="bt-visually-hidden">回测范围</legend>
          <label>品种
            <select v-model="draft.product" required @change="updateChoice">
              <option v-if="(sourceRun || unresolved) && !products.has(draft.product) && !isRetiredProduct(draft.product)" :value="draft.product">{{ draft.product.toUpperCase() }}</option>
              <option v-for="[product, label] in products" :key="product" :value="product">{{ label }}</option>
            </select>
          </label>
          <label>策略
            <select v-model="draft.strategy_id" required @change="updateChoice">
              <option v-if="(sourceRun || unresolved) && !strategies.has(draft.strategy_id)" :value="draft.strategy_id">{{ draft.strategy_id }}</option>
              <option v-for="[strategy, label] in strategies" :key="strategy" :value="strategy">{{ label }}</option>
            </select>
          </label>
          <label class="bt-form-wide">信号周期
            <select v-model="draft.signal_frequency" required>
              <option v-if="(sourceRun || unresolved) && !frequencies.includes(draft.signal_frequency)" :value="draft.signal_frequency">{{ frequencyLabel(draft.signal_frequency) }}</option>
              <option v-for="frequency in frequencies" :key="frequency" :value="frequency">{{ frequencyLabel(frequency) }}</option>
            </select>
          </label>
          <label>开始日期 <input v-model="draft.start" type="date" :max="draft.end || undefined" required /></label>
          <label>结束日期 <input v-model="draft.end" type="date" :min="draft.start || undefined" required /></label>
        </fieldset>
        <p v-if="unresolved && !submitting && !error" class="bt-note bt-form-wide">上次提交结果未确认。先确认原请求，再核对新的范围。</p>
        <p v-if="error" class="bt-alert bt-form-wide" role="alert">{{ diagnosticLabel(error) }}</p>
        <div class="bt-actions bt-form-wide">
          <button class="bt-button bt-primary" type="submit" :disabled="!complete || checking || submitting || loadingSource">
            {{ loadingSource ? '读取回测' : submitting ? '正在提交' : checking ? '正在核对' : unresolved ? '确认上次提交' : ready ? '开始回测' : '核对资格' }}
          </button>
        </div>
      </form>
    </section>
    <section aria-labelledby="bt-preflight-heading">
      <div class="bt-panel-header">
        <h2 id="bt-preflight-heading">回测资格</h2>
        <span v-if="preview" class="bt-status" :data-status="preview.status === 'READY' ? 'QUALIFIED' : 'BLOCKED'">
          {{ preview.status === 'READY' ? '可试运行' : '当前范围不可运行' }}
        </span>
      </div>
      <div aria-live="polite" :aria-busy="checking">
        <p v-if="checking" class="bt-note">正在核对历史主力、交易时段和回测数据。</p>
        <p v-else-if="!preview" class="bt-note">选择起止日期后，核对这段历史的主力档案、执行分钟和费用。</p>
        <template v-else-if="preview.status === 'BLOCKED'">
          <p class="bt-alert">{{ diagnosticLabel(preview.diagnostic.code) }}</p>
          <p v-if="preview.diagnostic.trading_day || preview.diagnostic.contract" class="bt-note">
            {{ [preview.diagnostic.trading_day, preview.diagnostic.contract].filter(Boolean).join(' · ') }}
          </p>
          <p v-if="preview.diagnostic.code === 'POINT_IN_TIME_RANK1_EVIDENCE_MISSING'" class="bt-note">
            需要首个交易时段开盘前的主力归档。
          </p>
          <details v-if="(preview.diagnostic.missing_rank1?.length ?? 0) > 1" class="bt-evidence">
            <summary>查看全部 {{ preview.diagnostic.missing_rank1?.length }} 个缺证交易日</summary>
            <ul class="bt-note bt-missing-rank1">
              <li v-for="day in preview.diagnostic.missing_rank1" :key="day.trading_day">
                <time :datetime="day.trading_day">{{ day.trading_day }}</time> · {{ day.contract }}
              </li>
            </ul>
          </details>
        </template>
        <template v-else>
          <p class="bt-note">本地行情与费用证据已核对。引擎授权会在启动时复核。</p>
          <p v-if="preview.rollover_policy" class="bt-note">
            共 {{ preview.segments.length - 1 }} 次换月。旧合约有仓时先平仓，新合约独立预热，等待新的建仓信号。
          </p>
          <dl class="bt-facts">
            <dt>回测区间</dt><dd>{{ draft.start }} 至 {{ draft.end }}</dd>
            <dt>信号 / 成交</dt><dd>{{ frequencyLabel(draft.signal_frequency) }} / 原生 1 分钟</dd>
            <template v-if="preview.initial_capital">
              <dt>回测初始本金</dt><dd>{{ formatCny(preview.initial_capital) }}</dd>
            </template>
          </dl>
          <details class="bt-evidence">
            <summary>数据证据</summary>
            <dl class="bt-facts">
              <dt>自动预热起点</dt><dd>{{ preview.warmup_start }}</dd>
              <dt>数据修订</dt><dd class="bt-id">{{ preview.data_revision }}</dd>
              <template v-if="preview.rank1_proof?.length">
                <dt>主力依据</dt><dd>{{ preview.rank1_proof.length }} 个交易日已通过盘前核验</dd>
              </template>
            </dl>
          </details>
        </template>
        <div v-if="preview?.segments.length" class="bt-table-scroll">
          <p v-if="preview.status === 'BLOCKED' && preview.diagnostic.code === 'POINT_IN_TIME_RANK1_EVIDENCE_MISSING'" class="bt-note">
            下表来自当前历史目录。缺证交易日尚未通过盘前核验。
          </p>
          <table class="bt-table" aria-label="历史主力合约">
            <thead><tr><th>历史主力</th><th>首个交易日</th><th>最后交易日</th></tr></thead>
            <tbody><tr v-for="segment in preview.segments" :key="segment.start">
              <td>{{ segment.contract }}</td><td>{{ segment.start }}</td><td>{{ segment.end }}</td>
            </tr></tbody>
          </table>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.bt-missing-rank1 {
  max-block-size: 13rem;
  overflow-y: auto;
  padding-inline-start: 1.25rem;
}
</style>
