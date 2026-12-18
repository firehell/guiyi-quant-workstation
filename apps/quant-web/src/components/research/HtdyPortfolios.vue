<script setup lang="ts">
import { computed, nextTick, onMounted, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { previewOnly } from '@/components/backtest/backtestDisplay'
import { candidatePreview } from '@/utils/candidatePreview'
import {
  products, directions, policies, frequencies, createPortfolio, listPortfolios, readPortfolio,
  type PortfolioConfig, type PortfolioIndex, type PortfolioReport, type PortfolioSummary,
} from '@/api/htdyPortfolios'
import { conditions, describe, money, pct, title } from './portfolioDisplay'
import HtdyReview from './HtdyReview.vue'
import './htdyPortfolios.css'

const route = useRoute()
const router = useRouter()
const index = shallowRef<PortfolioIndex>()
const loading = ref(false)
const error = ref('')
let timer: number | undefined
let pending: AbortController | undefined
let disposed = false
onScopeDispose(() => {
  disposed = true
  pending?.abort()
  window.clearTimeout(timer)
})
function reason(e: unknown) {
  const code = (e as { response?: { data?: { detail?: { code?: string } } } })?.response?.data?.detail?.code
  return code && /^[A-Z0-9_]{1,100}$/.test(code) ? ' · ' + code : ''
}
async function load() {
  window.clearTimeout(timer)
  pending?.abort()
  const controller = new AbortController()
  pending = controller
  loading.value = true
  try {
    const data = await listPortfolios(controller.signal)
    if (controller.signal.aborted) return
    index.value = data
    error.value = ''
    if (data.jobs.some(job => job.status === 'running')) timer = window.setTimeout(load, 8000)
  } catch (e) {
    if (!controller.signal.aborted) {
      index.value = undefined
      error.value = '组合列表读取失败，请刷新重试。' + reason(e)
    }
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}
onMounted(load)
const busy = computed(() => index.value?.jobs.some(j => j.status === 'running'))
const canCreate = computed(() => index.value?.can_create && !busy.value && !previewOnly && !candidatePreview.enabled && !error.value)
const formOpen = ref(false)
const defaults = { commission: '1', delay: 2, max_margin: '1', max_positions: 6, max_lots: 100, risk_policy: 'none' } as const
const config = ref<PortfolioConfig>({
  ...defaults,
  capital: 200000, slip: 1,
  frequencies: { zn: '5m', ta: '60m', ur: '60m', pk: '60m', al: '60m', oi: '60m' },
  modes: { zn: 'both', ta: 'both', ur: 'both', pk: 'both', al: 'both', oi: 'both' },
})
const policyNotes = {
  none: '保留最低手数、持仓与资金准入检查。',
  atr_fixed: '按同一合约的 2 × ATR20 × 最低手数 × 合约乘数估算波动风险，单笔不超过 1,000 元。此处不设置止损单。',
  atr_equity: '按同一合约的 2 × ATR20 × 最低手数 × 合约乘数估算波动风险，单笔不超过前一日结权益的 0.5%。此处不设置止损单。',
  sector: '沪铝与沪锌、菜籽油与花生、PTA 与尿素分为三组，每组最多持有一个品种。',
  pause: '日结回撤触及 10% 或连续 5 笔净亏后暂停开仓 5 个交易日。',
}
const posting = ref(false)
const submitted = ref('')
const submitError = ref('')
async function copy(row: PortfolioSummary) {
  config.value = { ...defaults, ...row.config, ...row.conditions, frequencies: { ...row.config.frequencies }, modes: { ...row.config.modes } }
  formOpen.value = true
  await nextTick()
  document.getElementById('portfolio-form')?.scrollIntoView({ block: 'nearest' })
}
async function submit() {
  if (!canCreate.value || posting.value) return
  posting.value = true
  submitted.value = ''
  submitError.value = ''
  try {
    const job = await createPortfolio(config.value)
    if (disposed) return
    submitted.value = '任务 ' + job.job_id.slice(0, 10) + ' 已登记，请查看下方任务状态。'
    formOpen.value = false
    await load()
    if (job.run_id && !disposed) choose(job.run_id)
  } catch (e) {
    if (!disposed) {
      submitError.value = '未能确认提交结果，请先刷新任务列表，避免重复提交。' + reason(e)
      await load()
    }
  } finally { posting.value = false }
}
const sort = ref<'source' | 'return_rate' | 'drawdown' | 'peak_usage'>('source')
const sorted = computed(() => {
  const items = index.value?.items ?? []
  const key = sort.value
  if (key === 'source') return items
  return [...items].sort((a, b) => (Number(a[key]) - Number(b[key])) * (key === 'return_rate' ? -1 : 1))
})
const primary = computed(() => route.query.run ?? index.value?.items[0]?.run_id)
const comparison = computed(() => route.query.compare)
function choose(id: string, second = false) {
  const current = index.value?.items.find(r => r.run_id === primary.value)
  const run = second && current ? current.run_id : id
  const compare = second ? id : comparison.value && index.value?.items.some(r => r.run_id === comparison.value)
    ? comparison.value : undefined
  void router.push({ query: { view: 'htdy-portfolios', run, compare: compare && run !== compare ? compare : undefined } })
}
const details = shallowRef<PortfolioReport[]>([])
const detailError = ref('')
const loadingReport = ref(false)
const retry = ref(0)
const ids = computed(() => {
  const available = index.value?.items
  if (!available?.length) return ''
  const keys = comparison.value == null ? [primary.value] : [primary.value, comparison.value]
  if (keys.some(k => !available.some(i => i.run_id === k)) || keys[0] === keys[1]) return 'invalid'
  return keys.join(',')
})
async function refresh() {
  const before = ids.value
  await load()
  // Ledger verification can arrive after the market run, without changing its ID.
  if (!disposed && before && before === ids.value) retry.value++
}
watch([ids, retry], async ([keys], _, cleanup) => {
  details.value = []
  detailError.value = ''
  loadingReport.value = false
  if (!keys) return
  if (keys === 'invalid') {
    detailError.value = '请求的组合不可用，请从已核验的结果中重新选择。'
    return
  }
  loadingReport.value = true
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const rows = await Promise.all(keys.split(',').map(id => readPortfolio(id, controller.signal)))
    if (!controller.signal.aborted) details.value = rows
  } catch (e) {
    if (!controller.signal.aborted) detailError.value = '组合明细或原始证据不可用。' + reason(e)
  } finally {
    if (!controller.signal.aborted) loadingReport.value = false
  }
}, { immediate: true })
</script>

<template>
  <div class="htdy-portfolios">
    <div class="hp-card">
      <div class="hp-bar">
        <h2>火天大有 · 六品种共享账户</h2>
        <button type="button" :disabled="loading" @click="refresh">{{ loading ? '读取中…' : '刷新记录' }}</button>
        <button class="hp-action" type="button" :aria-expanded="formOpen" @click="formOpen = !formOpen">
          {{ formOpen ? '收起配置' : '新建组合' }}
        </button>
      </div>
      <p>2023-12-03 至 2026-12-02 · 历史研究 · 每次按当时最低允许手数开仓，反向先平仓，换月先平旧仓。</p>
      <p>原公式会重绘。每个时点只取最近 32 根已完成 K 线的末端信号。结果未经独立样本外验证，不连接 SimNow 或真实交易。</p>
      <form v-show="formOpen" id="portfolio-form" @submit.prevent="submit">
        <fieldset :disabled="posting">
          <legend>共享资金与交易条件</legend>
          <div class="hp-controls">
            <label>初始资金（元）<input v-model.number="config.capital" type="number" min="10000" max="10000000" step="1" required /></label>
            <label>单边滑点<select v-model.number="config.slip"><option :value="1">1 跳</option><option :value="2">2 跳</option><option :value="3">3 跳</option></select></label>
            <label>手续费倍数<input v-model.trim="config.commission" inputmode="decimal" required
              pattern="(?:[1-9](?:[.][0-9]{1,4})?|10(?:[.]0{1,4})?)" title="1 至 10，最多四位小数" /></label>
            <label>信号延迟（秒）<input v-model.number="config.delay" type="number" min="2" max="600" required /></label>
            <label>最多持仓品种<input v-model.number="config.max_positions" type="number" min="1" max="6" required /></label>
            <label>单笔最多手数<input v-model.number="config.max_lots" type="number" min="1" max="100" required /></label>
            <label>预估保证金 / 上次标记权益<input v-model.trim="config.max_margin" inputmode="decimal" required
              pattern="(?:0[.](?!0+$)[0-9]{1,4}|1(?:[.]0{1,4})?)" title="0.0001 至 1，最多四位小数" /></label>
            <label>风险规则<select v-model="config.risk_policy">
              <option v-for="(text,key) in policies" :key="key" :value="key">{{ text }}</option>
            </select></label>
          </div>
          <p>新回测按候选分钟开盘价成交，滑点逐笔独立扣费。平仓未成交时，等确认后再选尚未开始的分钟重试。</p>
          <p>{{ policyNotes[config.risk_policy] }} 限制仅拦截新开仓，不缩减最低手数或阻止平仓。</p>
          <p>保证金比例填 1 时沿用原生账户资金检查。低于 1 时，开仓前用上次标记权益计算限额，首次标记前使用本金。预估占用包含持仓保证金、冻结资金和本次及同一时刻已提交开仓的预留金额。</p>
          <div class="hp-legs">
            <div v-for="(name, code) in products" :key="code">
              <strong>{{ name }} · {{ code.toUpperCase() }}</strong>
              <label>周期<select v-model="config.frequencies[code]" :aria-label="name + '周期'">
                <option v-for="f in frequencies" :key="f" :value="f">{{ f.slice(0,-1) }} 分钟</option>
              </select></label>
              <label>方向<select v-model="config.modes[code]" :aria-label="name + '方向'">
                <option v-for="(text, mode) in directions" :key="mode" :value="mode">{{ text }}</option>
              </select></label>
            </div>
          </div>
          <div class="hp-controls">
            <button class="hp-action" :disabled="!canCreate" type="submit">{{ posting ? '提交中…' : '提交组合回测' }}</button>
            <span v-if="busy">当前组合正在计算，完成后可再次提交。</span>
            <span v-else-if="!canCreate">当前只读，可检查配置。请在已启用组合研究的工作站提交。</span>
          </div>
        </fieldset>
      </form>
      <p v-if="submitted" role="status">{{ submitted }}</p>
      <p v-if="submitError || error" role="alert">{{ submitError }} {{ error }}</p>
      <template v-if="index">
        <div v-if="index.jobs.length" class="hp-scroll">
          <table aria-label="组合任务"><thead><tr><th>任务</th><th>本金</th><th>单边滑点</th><th>配置</th><th>运行状态</th></tr></thead>
            <tbody><tr v-for="job in index.jobs" :key="job.job_id">
              <th :title="job.job_id">{{ job.job_id.slice(0,10) }}</th><td>{{ money(job.config.capital) }}</td>
              <td>{{ job.config.slip }} 跳</td><td class="hp-wrap">{{ describe(job.config) }}<small>{{ conditions(job.config) }}</small></td>
              <td><button v-if="job.status === 'completed' && job.run_id" @click="choose(job.run_id)">查看结果</button>
                <span v-else-if="job.status === 'running'">计算中，自动刷新</span>
                <span v-else>{{ job.status === 'failed' ? '运行失败' : '结果待核验' }} {{ job.error }}</span></td>
            </tr></tbody>
          </table>
        </div>
        <p v-if="index.unavailable.length" role="alert">以下记录无法核验，未参与比较。{{ index.unavailable.join('、') }}</p>
      </template>
    </div>
    <div v-if="index" class="hp-card">
      <div class="hp-bar">
        <h3>组合对比 · {{ index.items.length }} 组</h3>
        <label>排序 <select v-model="sort"><option value="source">默认顺序</option><option value="return_rate">收益率高到低</option>
          <option value="drawdown">日结回撤低到高</option><option value="peak_usage">占用峰值低到高</option></select></label>
        <button v-if="comparison && typeof primary === 'string'" @click="choose('', true)">取消对照</button>
      </div>
      <p v-if="!sorted.length">暂无已核验的组合结果。</p>
      <div v-else class="hp-scroll">
        <table aria-label="组合收益与风险"><thead><tr>
          <th>主组 / 对照</th><th>组合</th><th>本金（元）</th><th>单边滑点</th><th>净损益（元）</th><th>收益率</th><th>日结回撤</th><th>分钟回撤</th><th>平均占用率</th><th>最高占用率</th><th>操作</th>
        </tr></thead><tbody>
          <tr v-for="row in sorted" :key="row.run_id" :class="{ 'hp-primary': row.run_id === primary, 'hp-second': row.run_id === comparison }">
            <td>
              <button :aria-pressed="row.run_id === primary" :aria-label="'复盘 ' + title(row)" @click="choose(row.run_id)">复盘</button>
              <button :aria-pressed="row.run_id === comparison" :aria-label="'对照 ' + title(row)" :disabled="row.run_id === primary"
                @click="choose(row.run_id === comparison ? '' : row.run_id, true)">对照</button>
            </td>
            <th :title="row.run_id">{{ title(row) }}<small class="hp-wrap">{{ describe(row.config) }}</small>
              <small v-if="conditions(row.config)" class="hp-wrap">{{ conditions(row.config) }}</small></th>
            <td>{{ money(row.config.capital) }}</td><td>{{ row.config.slip }} 跳<small>{{ row.execution_policy === 'htdy_independent_cost_v2' ? '独立扣费' : '计入成交价' }}</small></td>
            <td>{{ money(row.net) }}</td><td>{{ pct(row.return_rate) }}</td><td>{{ pct(row.drawdown) }}</td>
            <td>{{ pct(row.minute_drawdown) }}</td><td>{{ pct(row.avg_usage) }}</td><td>{{ pct(row.peak_usage) }}</td>
            <td><button :disabled="posting" @click="copy(row)">套用配置</button></td>
          </tr>
        </tbody></table>
      </div>
      <p>占用率为持仓保证金占当时权益的比例。不同滑点各自撮合，交易次数和持仓路径可能不同。</p>
    </div>
    <p v-if="loadingReport" role="status">正在读取日结、保证金与交易明细…</p>
    <p v-else-if="detailError" role="alert">{{ detailError }}
      <button v-if="ids === 'invalid' && index?.items[0]" @click="router.push({ query: { view: 'htdy-portfolios' } })">重置选择</button>
      <button v-else @click="retry++">重新读取</button>
    </p>
    <HtdyReview v-else-if="details.length" :key="ids" :reports="details" />
  </div>
</template>
