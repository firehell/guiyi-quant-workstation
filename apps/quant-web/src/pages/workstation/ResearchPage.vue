<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onScopeDispose, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import request from '@/api/request'
import { readResearchDefinitions, readResearchSources, readResearchTasks,
  type FactorDistribution, type ResearchDefinitions, type ResearchSourceStatus, type ResearchTaskSummary } from '@/api/statisticsResearch'
import ResearchDialog from '@/components/research/ResearchDialog.vue'
import ResearchNewowReference from '@/components/research/ResearchNewowReference.vue'
import ResearchQuantileChart from '@/components/research/ResearchQuantileChart.vue'
import ResearchTaskTable from '@/components/research/ResearchTaskTable.vue'
import { researchKindLabels, researchSections, researchStatus, resolveResearchView, type ResearchKind } from '@/utils/researchNavigation'
import ResearchRunArchive from '@/components/research/ResearchRunArchive.vue'
import ResearchAnalysis from './ResearchAnalysis.vue'
import ResearchPairedComparison from './ResearchPairedComparison.vue'
import './researchCenter.css'

type Highlight = {
  source?: { member_ids?: string[] }
  coverage: { sample_count?: number; eligible_cross_sections?: number; members?: number }
  factor?: { distribution?: FactorDistribution } | null
  advanced?: { eligible_cross_sections?: number; estimate?: { mean: number | null };
    quantiles?: Record<string, { mean_label: number | null; member_observations: number }> }
}

const ProductMatrix = defineAsyncComponent(() => import('@/components/research/ProductMatrix.vue'))
const HtdyPortfolios = defineAsyncComponent(() => import('@/components/research/HtdyPortfolios.vue'))
const route = useRoute()
const router = useRouter()
const inferredKind = ref<ResearchKind>()
const inferredView = ref<string>()
const view = computed(() => resolveResearchView(route.query.view ?? inferredView.value, route.query.mode, inferredKind.value, route.name === 'statistics-research'))
const section = computed(() => researchSections.find(item => item.views.some(entry => entry.id === view.value.id))!)
watch(() => route.params.taskId, () => { inferredKind.value = undefined; inferredView.value = undefined }, { flush: 'sync' })
function updateTaskKind(kind: ResearchKind, analysisView?: string) {
  inferredKind.value = kind
  inferredView.value = analysisView
}

const controller = new AbortController()
onScopeDispose(() => controller.abort())
const sources = ref<ResearchSourceStatus[]>([])
const definitions = ref<ResearchDefinitions>()
const catalogError = ref('')
const definitionsError = ref('')
const worker = ref(false)
const version = ref('')
const tasks = ref<ResearchTaskSummary[]>([])
const olderTasks = ref<ResearchTaskSummary[]>([])
const nextOffset = ref<number | null>(null)
const tasksLoading = ref(false)
const tasksError = ref('')
let taskRequest = 0
async function loadTasks(offset = 0) {
  const sequence = ++taskRequest
  tasksLoading.value = true
  tasksError.value = ''
  try {
    const result = await readResearchTasks(controller.signal, offset)
    if (sequence !== taskRequest || controller.signal.aborted) return
    if (!offset) {
      tasks.value = result.items
      olderTasks.value = []
    } else {
      const known = new Set([...tasks.value, ...olderTasks.value].map(task => task.id))
      olderTasks.value.push(...result.items.filter(task => !known.has(task.id)))
    }
    nextOffset.value = result.next_offset ?? null
  } catch (error) {
    if (sequence === taskRequest && !controller.signal.aborted) tasksError.value = failure(error)
  } finally {
    if (sequence === taskRequest) tasksLoading.value = false
  }
}
function failure(error: unknown) {
  return (error as { response?: { data?: { detail?: { code?: string } } } })?.response?.data?.detail?.code ?? '请求失败'
}
const newOpen = ref(false)
let catalogRequested = false
watch(() => view.value.id !== 'product-matrix' || newOpen.value, async needed => {
  if (!needed || catalogRequested) return
  catalogRequested = true
  void loadTasks()
  try {
    const result = await readResearchSources(controller.signal)
    if (controller.signal.aborted) return
    sources.value = result.sources
    version.value = result.version
    worker.value = result.worker
  } catch (error) { if (!controller.signal.aborted) catalogError.value = failure(error) }
}, { immediate: true })
watch(() => ['panel', 'factor-catalog', 'factor-detail', 'factor', 'factor-correlations', 'event', 'event-test'].includes(view.value.id),
  async (needed, _, cleanup) => {
    if (!needed || definitions.value) return
    const pending = new AbortController()
    cleanup(() => pending.abort())
    definitionsError.value = ''
    try {
      const result = await readResearchDefinitions(pending.signal)
      if (!pending.signal.aborted) definitions.value = result
    } catch (error) { if (!pending.signal.aborted) definitionsError.value = failure(error) }
  }, { immediate: true })

const availableTasks = computed(() => [...tasks.value, ...olderTasks.value])
const highlightedTask = computed(() => tasks.value.find(task => task.status === 'SUCCEEDED' && task.request.source.kind === 'panel')
  ?? tasks.value.find(task => task.status === 'SUCCEEDED'))
const selectedDefinition = computed(() => {
  const factors = definitions.value?.factors ?? []
  if (typeof route.query.factor === 'string') return factors.find(factor => factor.id === route.query.factor)
  return factors.find(factor => factor.id === 'open_interest_change') ?? factors[0]
})
const relatedFactors = computed(() => availableTasks.value.filter(task => task.request.source.kind === 'factor' && task.request.source.feature === selectedDefinition.value?.id))
const latestFactor = computed(() => relatedFactors.value.find(task => task.status === 'SUCCEEDED'))
const highlight = ref<Highlight>()
const highlightError = ref('')
watch(() => view.value.id === 'workspace' ? highlightedTask.value?.id : view.value.id === 'factor-detail' ? latestFactor.value?.id : undefined, async (id, _, cleanup) => {
  highlight.value = undefined
  highlightError.value = ''
  if (!id) return
  const pending = new AbortController()
  cleanup(() => pending.abort())
  try {
    const detail = await request.get<unknown, { result?: Highlight }>('/statistics-research/tasks/' + encodeURIComponent(id), { signal: pending.signal })
    if (!pending.signal.aborted) highlight.value = detail.result
  } catch (error) { if (!pending.signal.aborted) highlightError.value = failure(error) }
}, { immediate: true })
const highlightQuantiles = computed(() => highlight.value?.advanced?.quantiles)
const highlightObservations = computed(() => {
  const count = highlight.value?.source?.member_ids?.length ?? highlight.value?.coverage.members
  const sections = highlight.value?.advanced?.eligible_cross_sections
  return count !== undefined && sections !== undefined ? count * sections : undefined
})

const replayTask = ref<ResearchTaskSummary>()
const replayOpen = ref(false)
function showReplay(task: ResearchTaskSummary) {
  replayTask.value = task
  replayOpen.value = true
}

const newView = ref('factor')
const newQuestion = ref('')
const analysisQuestion = ref('')
const newOptions = [
  ['factor', '因子实验'], ['panel', '同步横截面'], ['factor-correlations', '因子相关性'], ['event', '事件研究'],
  ['event-test', '事件稳健检验'], ['backtest', '回测统计'], ['cases', '交易案例统计'], ['accounts', '账户与参考证据'],
  ['attribution', '策略归因'], ['environment', '市场环境'], ['oos', 'OOS 研究方案'], ['assistant', 'AI 研究'],
]
function viewLocation(id: string, query: Record<string, string> = {}) {
  if (id === 'paired' || id === 'htdy-portfolios' || id === 'product-matrix') return { name: 'statistics-research', query: { view: id, ...query } }
  return { name: 'research', query: { view: id === 'workspace' ? undefined : id, ...query } }
}
function navigate(id: string) { void router.push(viewLocation(id)) }
async function beginStudy() {
  analysisQuestion.value = newView.value === 'assistant' ? newQuestion.value.trim() : ''
  newOpen.value = false
  await router.push(viewLocation(newView.value))
  await nextTick()
  document.querySelector<HTMLElement>('#statistics-analysis-form')?.scrollIntoView({ block: 'nearest' })
  document.querySelector<HTMLElement>('#statistics-analysis-form input, #statistics-analysis-form select, #statistics-analysis-form textarea')?.focus()
}
async function showReference() {
  await router.push(viewLocation('accounts'))
  await nextTick()
  document.getElementById('newow-reference')?.scrollIntoView({ block: 'start' })
}

const sourceLabels: Record<string, string> = {
  backtest: '历史回测', case: '交易日志', factor: '因子研究', event: '事件研究', paper: 'Paper',
  simnow: 'SimNow', reference: '页面参考', advanced: '高级研究', assistant: 'AI 助手',
}
const sideNotes = computed(() => {
  if (section.value === researchSections[1]) return {
    heading: '统计口径', notes: [
      ['账户绩效', '同一 Run 或账户的有效日结算用于核算净收益、回撤及风险指标。'],
      ['逐笔统计', '使用已闭合、可追溯的交易。各来源独立列示，保留成本与覆盖。'],
    ],
  }
  if (section.value === researchSections[2]) return {
    heading: '样本与标签', notes: [
      ['特征可知时点', '在当前 Bar 完成后读取。研究记录保留决策、修订与合约段。'],
      ['未来价格标签', '同一物理合约段未来第 5 根收盘价相对当前收盘价的变化，未计交易成本。'],
    ],
  }
  if (section.value === researchSections[3]) return {
    heading: '事件取样', notes: [
      ['确认时点', '事件定义、触发、确认和标签区间随结果归档。'],
      ['稳健检验', '从已发布事件研究取样。保留去重、匹配、反例及排除原因。'],
    ],
  }
  if (section.value === researchSections[4]) return {
    heading: '研究与执行', notes: [
      ['策略归因', '以已发布 Run 为样本，按交易方向、时段或已确认的日周趋势拆解。'],
      ['回测交接', '核对训练与测试切分、物理合约、预热和预算后提交实验，回查原始 Run。'],
    ],
  }
  return {
    heading: '引用材料', notes: [
      ['研究证据', '读取已发布研究；报告保留原始研究、样本和模型身份。'],
      ['待验证假设', '以证据为基础生成报告草稿，可配置有来源约束的后续实验。'],
    ],
  }
})
</script>

<template>
  <div class="research-center">
    <main class="research-main">
      <header class="research-heading">
        <div><h1>研究中心</h1><p>研究任务、实验结果与原始证据</p></div>
        <button class="research-button research-primary" type="button" @click="newOpen = true">＋ 新建研究</button>
      </header>
      <nav class="research-tabs" aria-label="研究中心栏目">
        <button v-for="item in researchSections" :key="item.label" type="button" :aria-pressed="section === item"
          :aria-current="section === item ? 'page' : undefined" @click="navigate(item.views[0]!.id)">{{ item.label }}</button>
      </nav>
      <nav class="research-subnav" aria-label="栏目内页面">
        <button v-for="item in section.views" :key="item.id" type="button" :aria-pressed="view.id === item.id"
          :aria-current="view.id === item.id ? 'page' : undefined" @click="navigate(item.id)">{{ item.label }}</button>
      </nav>

      <ResearchPairedComparison v-if="view.id === 'paired'" />
      <ProductMatrix v-else-if="view.id === 'product-matrix'" />
      <HtdyPortfolios v-else-if="view.id === 'htdy-portfolios'" />
      <ResearchRunArchive v-else-if="view.id === 'backtest' && !route.params.taskId && typeof route.query.archive === 'string'"
        :key="route.fullPath" :run-id="route.query.archive" :digest="typeof route.query.digest === 'string' ? route.query.digest : undefined" />
      <div v-else class="research-grid">
        <div class="research-stack">
          <template v-if="view.id === 'workspace'">
            <section class="research-card research-hero" aria-labelledby="research-highlight">
              <div class="research-card-body">
                <div class="research-between"><h2 id="research-highlight">{{ highlightedTask?.request.source.kind === 'panel' ? '最近横截面研究' : '最近研究' }}</h2>
                  <span v-if="highlightedTask" class="research-status" data-status="SUCCEEDED">{{ researchStatus(highlightedTask.status) }}</span></div>
                <template v-if="highlightedTask">
                  <h3>{{ highlightedTask.request.source.question || researchKindLabels[highlightedTask.request.source.kind as ResearchKind] }}</h3>
                  <p>{{ highlightedTask.request.source.contract || highlightedTask.request.source.product || highlightedTask.id }}</p>
                  <div v-if="highlight?.advanced?.eligible_cross_sections !== undefined" class="research-kpis">
                    <div><small>有效截面</small><strong>{{ highlight.advanced.eligible_cross_sections }}</strong></div>
                    <div><small>有效成员观测</small><strong>{{ highlightObservations ?? '—' }}</strong></div>
                    <div><small>平均 Rank IC</small><strong>{{ highlight.advanced.estimate?.mean?.toFixed(4) ?? '—' }}</strong></div>
                  </div>
                  <ResearchQuantileChart v-if="highlightQuantiles" :quantiles="highlightQuantiles" />
                  <p v-if="highlightError" role="status">结果摘要读取失败 · {{ highlightError }}</p>
                  <RouterLink :to="{ name: 'statistics-research', params: { taskId: highlightedTask.id } }">查看研究结果与覆盖 →</RouterLink>
                </template>
                <p v-else-if="tasksLoading" role="status">正在读取已发布结果…</p>
                <p v-else>暂无可展示的已发布研究结果。</p>
                <button v-if="!highlightedTask" type="button" class="research-button" @click="newOpen = true">配置研究</button>
              </div>
            </section>
            <section class="research-card">
              <header class="research-card-header"><h2>研究任务</h2><RouterLink :to="viewLocation('history')">研究历史 →</RouterLink></header>
              <ResearchTaskTable :tasks="tasks.slice(0, 6)" :error="tasksError" :loading="tasksLoading" />
            </section>
          </template>
          <section v-else-if="view.id === 'history'" class="research-card">
            <header class="research-card-header"><h2>研究历史</h2><button class="research-button" type="button" @click="loadTasks()">刷新</button></header>
            <ResearchTaskTable :tasks="availableTasks" :error="tasksError" :loading="tasksLoading && !availableTasks.length" history @replay="showReplay" />
            <div v-if="nextOffset !== null" class="research-card-body">
              <button class="research-button" type="button" :disabled="tasksLoading" @click="loadTasks(nextOffset)">加载较早任务</button>
            </div>
          </section>
          <section v-else-if="view.id === 'factor-catalog' || view.id === 'factor-detail'" class="research-card">
            <header class="research-card-header"><h2>{{ view.label }}</h2></header>
            <p v-if="definitionsError" class="research-empty" role="status">读取因子定义失败 · {{ definitionsError }}</p>
            <p v-else-if="!definitions" class="research-empty" role="status">正在读取因子定义…</p>
            <div v-else-if="view.id === 'factor-catalog'" class="research-table-wrap">
              <table class="research-table">
                <thead><tr><th>分类</th><th>因子定义</th><th>回看 Bar</th><th>适用周期</th></tr></thead>
                <tbody><tr v-for="factor in definitions.factors" :key="factor.id">
                  <td>{{ factor.category ?? '—' }}</td>
                  <td><RouterLink :to="viewLocation('factor-detail', { factor: factor.id })">{{ factor.label }} →</RouterLink></td>
                  <td>{{ factor.lookback ?? '—' }}</td><td>{{ factor.frequencies?.join(' / ') ?? '—' }}</td>
                </tr></tbody>
              </table>
              <p v-if="!definitions.factors.length" class="research-empty">暂无注册因子。</p>
            </div>
            <div v-else-if="selectedDefinition" class="research-card-body">
              <label>因子 <select :value="selectedDefinition.id" @change="router.push(viewLocation('factor-detail', { factor: ($event.target as HTMLSelectElement).value }))">
                <option v-for="factor in definitions.factors" :key="factor.id" :value="factor.id">{{ factor.label }}</option>
              </select></label>
              <h3>{{ selectedDefinition.label }}</h3>
              <p v-if="selectedDefinition.description">{{ selectedDefinition.description }}</p>
              <dl class="research-facts">
                <dt>定义 ID</dt><dd>{{ selectedDefinition.id }}</dd>
                <dt v-if="selectedDefinition.formula_version || selectedDefinition.version">版本</dt><dd v-if="selectedDefinition.formula_version || selectedDefinition.version">{{ selectedDefinition.formula_version ?? selectedDefinition.version }}</dd>
                <dt>公式</dt><dd>{{ selectedDefinition.formula ?? '—' }}</dd>
                <dt>回看 Bar</dt><dd>{{ selectedDefinition.lookback ?? '—' }}</dd>
              </dl>
              <RouterLink :to="viewLocation('factor', { factor: selectedDefinition.id })">使用此定义配置实验 →</RouterLink>
              <template v-if="latestFactor">
                <h3>最近已发布实验的样本分布</h3>
                <p v-if="highlight?.factor?.distribution">P10 {{ highlight.factor.distribution.p10 }} · 中位数 {{ highlight.factor.distribution.median }} · P90 {{ highlight.factor.distribution.p90 }}</p>
                <p v-else class="research-muted">{{ highlightError ? '读取分布失败 · ' + highlightError : '该结果暂无可展示的样本分布。' }}</p>
                <RouterLink :to="{ name: 'statistics-research', params: { taskId: latestFactor.id } }">查看分布的原始实验 →</RouterLink>
              </template>
              <h3>相关研究</h3>
              <ResearchTaskTable :tasks="relatedFactors" :loading="tasksLoading" :error="tasksError" />
            </div>
            <p v-else class="research-empty">所选因子没有注册定义。</p>
          </section>
          <ResearchAnalysis v-else-if="view.kind" :view="view.id" :title="view.label" :kind="view.kind"
            :definitions="definitions" :definitions-error="definitionsError" :sources="sources" :worker="worker"
            :recent="availableTasks" :next-offset="nextOffset" :loading-tasks="tasksLoading" :list-error="tasksError"
            :initial-question="analysisQuestion" @task-kind="updateTaskKind" @refresh-tasks="loadTasks()"
            @more-tasks="nextOffset !== null && loadTasks(nextOffset)" />
          <ResearchNewowReference v-if="view.id === 'accounts'" />
        </div>

        <aside class="research-stack" aria-label="研究说明与入口">
          <section v-if="view.id === 'workspace' || view.id === 'history'" class="research-card">
            <header class="research-card-header"><h2>{{ view.id === 'workspace' ? '研究路径' : '复算记录' }}</h2></header>
            <div class="research-card-body">
              <ol v-if="view.id === 'workspace'" class="research-trail">
                <li><strong>固定输入与定义</strong><small>指定窗口、物理合约与特征口径。</small></li>
                <li><strong>查看结果与样本</strong><small>核对有效样本、来源、缺项和反例。</small></li>
                <li><strong>设计样本外检验</strong><small>确认独立测试窗口后交回测中心。</small></li>
              </ol>
              <p v-else>任务详情保留输入摘要、结果摘要和原始证据。通过「复算记录」可回查原任务。</p>
            </div>
          </section>
          <section v-else class="research-card">
            <header class="research-card-header"><h2>{{ sideNotes.heading }}</h2></header>
            <div class="research-card-body research-tiles">
              <div v-for="[heading, note] in sideNotes.notes" :key="heading" class="research-tile"><strong>{{ heading }}</strong><p>{{ note }}</p></div>
              <RouterLink v-if="view.id === 'factor-detail'" :to="viewLocation('factor-catalog')">返回因子目录 →</RouterLink>
              <RouterLink v-if="view.id === 'event'" :to="viewLocation('event-test')">配置事件稳健检验 →</RouterLink>
              <RouterLink v-if="view.id === 'attribution' || view.id === 'environment'" :to="viewLocation('oos')">配置 OOS 研究方案 →</RouterLink>
              <RouterLink v-if="view.id === 'assistant'" :to="viewLocation('report')">查看研究报告 →</RouterLink>
            </div>
          </section>

          <section class="research-card">
            <header class="research-card-header"><h2>来源与覆盖</h2><small v-if="version">v{{ version }}</small></header>
            <div class="research-card-body">
              <p v-if="catalogError" role="status">读取来源失败 · {{ catalogError }}</p>
              <p v-else-if="!sources.length" role="status">正在读取来源与覆盖…</p>
              <dl v-else class="research-facts">
                <template v-for="source in sources" :key="source.kind">
                  <dt>{{ sourceLabels[source.kind] ?? source.kind }}</dt><dd>{{ researchStatus(source.status) }}</dd>
                </template>
              </dl>
            </div>
          </section>

          <section v-if="view.id === 'workspace' || view.id === 'accounts'" class="research-card">
            <header class="research-card-header"><h2>快捷入口</h2></header>
            <div class="research-card-body research-quick">
              <RouterLink :to="{ name: 'backtests', query: { view: 'archive' } }">牛哇历史实验 P3/P4</RouterLink>
              <RouterLink :to="{ name: 'subing-decision', query: { mode: 'history' } }">苏冰独立量化回放</RouterLink>
              <button v-if="view.id !== 'accounts'" class="research-text-button" type="button" @click="showReference">牛哇盘后参考</button>
              <RouterLink :to="viewLocation('accounts')">账户与参考证据</RouterLink>
              <RouterLink :to="viewLocation('paired')">策略配对比较</RouterLink>
              <RouterLink :to="viewLocation('oos')">OOS 研究方案</RouterLink>
              <RouterLink :to="viewLocation('report')">研究报告</RouterLink>
            </div>
          </section>
        </aside>
      </div>

      <ResearchDialog v-model="newOpen" title="新建研究">
        <form class="research-draft" @submit.prevent="beginStudy">
          <label>研究类型 <select v-model="newView"><option v-for="[id, label] in newOptions" :key="id" :value="id">{{ label }}</option></select></label>
          <label v-if="newView === 'assistant'">研究问题 <textarea v-model="newQuestion" maxlength="480" required rows="3" /></label>
          <p>进入配置后，核对所选证据与输入再运行分析。</p>
          <button class="research-button research-primary" type="submit">进入配置</button>
        </form>
      </ResearchDialog>
      <ResearchDialog v-model="replayOpen" title="同输入复算记录" drawer>
        <dl v-if="replayTask" class="research-facts">
          <dt>本次任务</dt><dd>{{ replayTask.id }}</dd>
          <dt>原始任务</dt><dd>{{ replayTask.request.rerun_of }}</dd>
          <dt>结果</dt><dd>{{ researchStatus(replayTask.status) }} {{ replayTask.reason }}</dd>
        </dl>
        <RouterLink v-if="replayTask" :to="{ name: 'statistics-research', params: { taskId: replayTask.id } }">查看复算结果与输入 →</RouterLink><br v-if="replayTask" />
        <RouterLink v-if="replayTask?.request.rerun_of" :to="{ name: 'statistics-research', params: { taskId: replayTask.request.rerun_of } }">查看原任务与输入 →</RouterLink>
      </ResearchDialog>
    </main>
  </div>
</template>
