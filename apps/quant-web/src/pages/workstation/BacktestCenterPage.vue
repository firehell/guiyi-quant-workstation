<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import BacktestWorkbench from '@/components/backtest/BacktestWorkbench.vue'
import BacktestConfiguration from '@/components/backtest/BacktestConfiguration.vue'
import BacktestRunDetails from '@/components/backtest/BacktestRunDetails.vue'
import NewowBacktestPanel from '@/components/market/detail/newow/NewowBacktestPanel.vue'
import { backtestFrequencies } from '@/utils/newowBacktestReader'
import BacktestExperiments from '@/components/backtest/BacktestExperiments.vue'
import './backtestCenter.css'

const route = useRoute()
const router = useRouter()
const archivedRun = computed(() => typeof route.query.archive_run === 'string' && /^[0-9a-f]{64}$/.test(route.query.archive_run) ? route.query.archive_run : '')
const archiveLookup = ref(archivedRun.value)
const runId = computed(() => typeof route.params.runId === 'string' ? route.params.runId : '')
const archivedProduct = ref(typeof route.query.product === 'string' && /^[a-z]{1,12}$/.test(route.query.product) ? route.query.product : 'fu')
const archivedStrategy = ref(route.query.strategy === 'oscillation' || route.query.strategy === 'dual_fusion' ? route.query.strategy : 'trend')
const archivedFrequency = ref(backtestFrequencies.find(frequency => frequency === route.query.frequency) ?? '5m')
const views = [
  ['workbench', '工作台'], ['config', '配置'], ['experiments', '参数实验'], ['validation', '样本外验证'], ['archive', '历史实验 P3/P4'],
] as const
const view = computed(() => views.find(([key]) => key === route.query.view)?.[0] ?? 'workbench')
</script>

<template>
  <div class="backtest-shell">
    <main class="backtest-center">
      <div class="bt-heading">
        <h1>回测中心</h1>
        <RouterLink v-if="!runId && view === 'workbench'" class="bt-button bt-primary" :to="{ name: 'backtests', query: { view: 'config' } }">新建回测</RouterLink>
        <RouterLink v-else-if="runId" class="bt-button" :to="{ name: 'backtests' }">返回工作台</RouterLink>
      </div>
      <nav class="bt-tabs" aria-label="回测中心导航">
        <RouterLink v-for="[key, label] in views" :key="key"
          :to="{ name: 'backtests', query: key === 'workbench' ? {} : { view: key } }"
          :aria-current="view === key && !runId ? 'page' : undefined">{{ label }}</RouterLink>
        <RouterLink class="bt-legacy" :to="{ name: 'research' }">盘后参考研究</RouterLink>
      </nav>
      <BacktestRunDetails v-if="runId" :key="runId" :run-id="runId" />
      <BacktestWorkbench v-else-if="view === 'workbench'" />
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
      <BacktestExperiments v-else :key="view" :validation="view === 'validation'" />
    </main>
  </div>
</template>
