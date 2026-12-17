<script setup lang="ts">
import { computed, defineAsyncComponent, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { previewOnly } from '@/components/backtest/backtestDisplay'
import BacktestWorkbench from '@/components/backtest/BacktestWorkbench.vue'
import BacktestConfiguration from '@/components/backtest/BacktestConfiguration.vue'
import BacktestSelectionForm from '@/components/backtest/BacktestSelectionForm.vue'
import BacktestRunDetails from '@/components/backtest/BacktestRunDetails.vue'
import NewowBacktestPanel from '@/components/market/detail/newow/NewowBacktestPanel.vue'
import { backtestFrequencies } from '@/utils/newowBacktestReader'
import BacktestRunExperiment from '@/components/backtest/BacktestRunExperiment.vue'
import BacktestExperiments from '@/components/backtest/BacktestExperiments.vue'
import BacktestRolloverEvidence from '@/components/backtest/BacktestRolloverEvidence.vue'
import LuyaoPairedReplay from '@/components/backtest/LuyaoPairedReplay.vue'
import LuyaoBlindReplay from '@/components/backtest/LuyaoBlindReplay.vue'
import './backtestCenter.css'

const HtdyPortfolios = defineAsyncComponent(() => import('@/components/research/HtdyPortfolios.vue'))
const route = useRoute()
const router = useRouter()
const archivedRun = computed(() => typeof route.query.archive_run === 'string' && /^[0-9a-f]{64}$/.test(route.query.archive_run) ? route.query.archive_run : '')
const archiveLookup = ref(archivedRun.value)
const runId = computed(() => typeof route.params.runId === 'string' ? route.params.runId : '')
const archivedProduct = ref(typeof route.query.product === 'string' && /^[a-z]{1,12}$/.test(route.query.product) ? route.query.product : 'fu')
const archivedStrategy = ref(route.query.strategy === 'oscillation' || route.query.strategy === 'dual_fusion' ? route.query.strategy : 'trend')
const archivedFrequency = ref(backtestFrequencies.find(frequency => frequency === route.query.frequency) ?? '5m')
const views = [
  ['workbench', '工作台'], ['new', '新建回测'], ['experiments', '实验与验证'], ['htdy-portfolios', '火天大有组合'],
] as const
const pages = ['workbench', 'htdy-portfolios', 'new', 'config', 'experiments', 'validation', 'rollover', 'luyao-blind', 'luyao-pair', 'archive'] as const
const view = computed(() => pages.find(key => key === route.query.view) ?? 'workbench')
const secondary = { 'htdy-portfolios': 'htdy-portfolios', workbench: 'workbench', new: 'new', config: 'new', experiments: 'experiments', validation: 'experiments', rollover: 'experiments', 'luyao-blind': 'experiments', 'luyao-pair': 'experiments', archive: 'workbench' } as const
const selected = computed(() => secondary[view.value])
const advancedValidation = computed(() => route.query.mode === 'advanced' || !!route.query.experiment)
const runExperiment = computed(() => view.value === 'validation' ? !advancedValidation.value : !!route.query.source_run)
</script>

<template>
  <div class="backtest-shell">
    <main class="backtest-center">
      <div class="bt-heading">
        <h1>回测中心</h1>
        <RouterLink v-if="!runId && view === 'workbench'" class="bt-button bt-primary" :to="{ name: 'backtests', query: { view: 'new' } }">新建回测</RouterLink>
        <RouterLink v-else-if="runId" class="bt-button" :to="{ name: 'backtests' }">返回工作台</RouterLink>
      </div>
      <nav class="bt-tabs bt-main-navigation" aria-label="回测中心导航">
        <RouterLink v-for="[key, label] in views" :key="key"
          :to="{ name: 'backtests', query: key === 'workbench' ? {} : { view: key } }"
          :aria-current="selected === key && !runId ? 'page' : undefined">{{ label }}</RouterLink>
      </nav>
      <p v-if="previewOnly" class="bt-note">开发预览只读，可查看资格、回放和历史记录。提交核验、保存和执行操作未开放。</p>
      <BacktestRunDetails v-if="runId" :key="runId" :run-id="runId" />
      <BacktestWorkbench v-else-if="view === 'workbench'" />
      <HtdyPortfolios v-else-if="view === 'htdy-portfolios'" />
      <BacktestSelectionForm v-else-if="view === 'new'" />
      <BacktestConfiguration v-else-if="view === 'config'" />
      <section v-else-if="view === 'archive'" class="bt-panel" aria-label="P3/P4 历史实验">
        <h2>牛哇历史实验 P3/P4</h2>
        <p>开源 RQAlpha 历史结果，保留当时的输入和资格。</p>
        <form class="bt-tabs" @submit.prevent="router.replace({ name: 'backtests', query: { view: 'archive', archive_run: archiveLookup || undefined } })">
          <label>按 Run ID 查询 <input v-model.trim="archiveLookup" pattern="[0-9a-f]{64}" maxlength="64" /></label>
          <button type="submit">查询</button>
        </form>
        <div v-if="!archivedRun" class="bt-tabs">
          <label>品种 <input v-model.trim="archivedProduct" maxlength="12" /></label>
          <label>策略 <select v-model="archivedStrategy"><option value="trend">趋势</option><option value="oscillation">震荡</option><option value="dual_fusion">双策略</option></select></label>
          <label>周期 <select v-model="archivedFrequency"><option v-for="frequency in backtestFrequencies" :key="frequency">{{ frequency }}</option></select></label>
        </div>
        <NewowBacktestPanel v-if="archivedRun || /^[a-z]{1,12}$/i.test(archivedProduct)" :archived-run="archivedRun" :product="archivedProduct"
          :strategy="archivedStrategy" :frequency="archivedFrequency" after-market />
      </section>
      <template v-else>
        <nav class="bt-tabs" aria-label="实验与验证">
          <RouterLink :to="{ name: 'backtests', query: { view: 'experiments' } }" :aria-current="view === 'experiments' ? 'page' : undefined">参数实验</RouterLink>
          <RouterLink :to="{ name: 'backtests', query: { view: 'validation' } }" :aria-current="view === 'validation' && !advancedValidation ? 'page' : undefined">固定样本外</RouterLink>
          <RouterLink :to="{ name: 'backtests', query: { view: 'validation', mode: 'advanced' } }" :aria-current="view === 'validation' && advancedValidation ? 'page' : undefined">滚动与多模板</RouterLink>
          <RouterLink :to="{ name: 'backtests', query: { view: 'luyao-blind' } }" :aria-current="view === 'luyao-blind' ? 'page' : undefined">路遥盲标回放</RouterLink>
          <RouterLink :to="{ name: 'backtests', query: { view: 'luyao-pair' } }" :aria-current="view === 'luyao-pair' ? 'page' : undefined">触发与收盘配对盲评</RouterLink>
          <RouterLink :to="{ name: 'backtests', query: { view: 'rollover' } }" :aria-current="view === 'rollover' ? 'page' : undefined">换月验收</RouterLink>
        </nav>
        <LuyaoBlindReplay v-if="view === 'luyao-blind'" />
        <LuyaoPairedReplay v-else-if="view === 'luyao-pair'" />
        <BacktestRolloverEvidence v-else-if="view === 'rollover'" />
        <BacktestRunExperiment v-else-if="runExperiment" :key="[view, route.query.source_run].join('/')" :validation="view === 'validation'" />
        <BacktestExperiments v-else :key="view" :validation="view === 'validation'" />
      </template>
    </main>
  </div>
</template>
