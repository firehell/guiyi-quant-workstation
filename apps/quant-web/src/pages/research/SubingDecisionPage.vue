<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import SubingPortfolioWorkbench from '@/components/subing/SubingPortfolioWorkbench.vue'
import { accountViews } from '../workstation/paperSnapshot'
import SimulationSources from '../workstation/SimulationSources.vue'

const route = useRoute()
const router = useRouter()
const mode = computed(() => route.query.mode === 'history' ? 'history' : 'status')
const view = computed(() => accountViews.find(([key]) => key !== 'overview' && key === route.query.view)?.[0])
function selectView(next: 'status' | 'history') {
  void router.push({ name: 'subing-decision', query: { ...route.query, mode: next === 'history' ? next : undefined } })
}
</script>

<template>
  <main class="simulation-workspace">
    <SimulationSources v-if="mode === 'status'" active="subing" :view="view">
      <h1>苏冰模拟账户</h1>
    </SimulationSources>
    <SubingPortfolioWorkbench :mode="mode" :view="mode === 'status' ? view : undefined" @mode="selectView" />
  </main>
</template>
