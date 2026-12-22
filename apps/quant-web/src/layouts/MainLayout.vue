<script setup lang="ts">
import { computed, onErrorCaptured, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import RouteErrorFallback from '@/components/common/RouteErrorFallback.vue'
import UiIcon from '@/components/common/UiIcon.vue'
import { provideShellHealth } from '@/composables/useShellHealth'
import { systemIndicator } from '@/utils/workstationHealth'
import { researchSection, workstationPages, workstationSection } from '@/utils/workstationNavigation'
import { lastWorkstationChart } from '@/utils/workstationRoutes'
import { formalOperationsUrl } from '@/utils/formalOperations'
import '@/styles/workstation.css'

const route = useRoute()
const router = useRouter()
const mode = import.meta.env.MODE
const statusUrl = formalOperationsUrl(mode, 'operations')
const settingsUrl = formalOperationsUrl(mode, 'system')
// The market board already schedules the shared read on visible ticks.
const health = provideShellHealth(computed(() => route.name !== 'market'))
const researchPages = [
  { key: 'library', title: '策略库', to: '/strategies' },
  { key: 'backtests', title: '回测', to: '/backtests' },
  { key: 'validation', title: '验证', to: '/backtests?view=experiments' },
  { key: 'archives', title: '研究档案', to: '/research' },
]
const researchView = computed(() => researchSection(route.name, route.query.view))
const section = computed(() => workstationSection(route.name, route.query.mode, route.query.source))
const current = computed(() => workstationPages.find(page => page.name === section.value))
const pageTitle = computed(() => section.value === 'research'
  ? `研究 · ${researchPages.find(page => page.key === researchView.value)?.title ?? '研究档案'}`
  : String(route.meta.title ?? '工作台'))
const sidebarPreferenceKey = 'guiyi.workstation.sidebar.collapsed'
const sidebarCollapsed = ref(false)
try {
  sidebarCollapsed.value = globalThis.localStorage?.getItem(sidebarPreferenceKey) === 'true'
} catch { /* Browser storage can be unavailable. */ }
const sidebarAction = computed(() => sidebarCollapsed.value ? '展开主导航' : '收起主导航')
const now = ref(new Date())
const status = computed(() => health.state.value === 'loading' ? '读取状态' : systemIndicator(health.value.value, now.value.getTime()))
watch(() => route.name, name => {
  if ((name === 'operations' || name === 'system') && health.state.value !== 'loading') void health.refresh()
})
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hourCycle: 'h23', hour: '2-digit', minute: '2-digit', second: '2-digit' })
const clockText = computed(() => clock.format(now.value))
const routeError = ref<unknown>(null)
let timer: number | undefined
onMounted(() => {
  let lastRead = Date.now()
  timer = window.setInterval(() => {
    now.value = new Date()
    if (document.hidden || route.name === 'market' || now.value.getTime() - lastRead < 60_000) return
    lastRead = now.value.getTime()
    if (health.state.value !== 'loading') void health.refresh()
  }, 1000)
})
onUnmounted(() => window.clearInterval(timer))
onErrorCaptured((error) => {
  routeError.value = error
  console.error('[RouteError]', error instanceof Error ? error.name : 'UNKNOWN')
  return false
})
watch(() => route.fullPath, () => {
  routeError.value = null
  document.title = `${pageTitle.value} · 归一量化`
}, { immediate: true })
function destination(name: string) {
  if (name === 'simulations') return { name, query: { source: 'overview' } }
  if (name === 'research') return '/strategies'
  if (name === 'trade-journal') return '/trade-journal'
  return name === 'market-chart' ? lastWorkstationChart() : { name }
}
function toggleSidebar() {
  sidebarCollapsed.value = !sidebarCollapsed.value
  try {
    globalThis.localStorage?.setItem(sidebarPreferenceKey, String(sidebarCollapsed.value))
  } catch { /* Keep the current layout if the preference cannot be stored. */ }
}
function openPage(event: Event) {
  const name = (event.target as HTMLSelectElement).value
  void router.push(destination(name))
}
</script>

<template>
  <div class="ws-shell" :data-section="section" :class="{ 'ws-shell--rail-collapsed': sidebarCollapsed }">
    <header class="ws-mast">
      <RouterLink class="ws-brand" to="/" aria-label="归一量化 · 我的看盘">
        <span class="ws-monogram" aria-hidden="true">归</span>
        <span>归一量化<small>GUIYI QUANT</small></span>
      </RouterLink>
      <span class="ws-current">{{ pageTitle }}</span>
      <select class="ws-picker" aria-label="切换页面" :value="current?.name ?? ''" @change="openPage">
        <option v-if="!current" value="" disabled>{{ pageTitle }}</option>
        <option v-for="page in workstationPages" :key="page.name" :value="page.name">{{ page.title }}</option>
      </select>
      <div id="ws-mast-tools" />
      <div class="ws-mast-right">
        <span v-if="mode === 'develop'" class="ws-attention">开发预览</span>
        <a v-if="statusUrl" :href="statusUrl" class="ws-status" aria-label="运行总览" :title="status">
          <UiIcon name="pulse" :size="16" />{{ status }}
        </a>
        <RouterLink v-else to="/workstation" class="ws-status" aria-label="运行总览" :title="status"
          :class="{ 'ws-status--warn': status !== '运行状态' && health.state.value !== 'loading' }">
          <UiIcon name="pulse" :size="16" />{{ status }}
        </RouterLink>
        <a v-if="settingsUrl" :href="settingsUrl" aria-label="数据与系统" title="数据与系统"><UiIcon name="settings" /></a>
        <RouterLink v-else to="/system" aria-label="数据与系统" title="数据与系统"><UiIcon name="settings" /></RouterLink>
        <time :datetime="now.toISOString()">北京 {{ clockText }}</time>
      </div>
    </header>
    <aside class="ws-rail">
      <button class="ws-rail-toggle" type="button" :aria-label="sidebarAction" :title="sidebarAction"
        :aria-expanded="!sidebarCollapsed" aria-controls="ws-main-nav" @click="toggleSidebar">
        <UiIcon name="sidebar" :size="18" />
      </button>
      <nav id="ws-main-nav" aria-label="工作站主导航">
        <RouterLink v-for="page in workstationPages" :key="page.name" v-slot="{ href, navigate }" custom :to="destination(page.name)">
          <a :href="href" :aria-current="section === page.name ? 'page' : undefined" @click="navigate"
            :aria-label="page.title" :title="sidebarCollapsed ? page.title : undefined">
            <UiIcon :name="page.icon" :size="18" /><span class="ws-nav-label">{{ page.title }}</span>
          </a>
        </RouterLink>
      </nav>
    </aside>
    <div class="ws-content">
      <nav v-if="section === 'research'" class="ws-research" aria-label="研究导航">
        <RouterLink v-for="page in researchPages" :key="page.key" v-slot="{ href, navigate }" custom :to="page.to">
          <a :href="href" :aria-current="researchView === page.key ? 'page' : undefined" @click="navigate">{{ page.title }}</a>
        </RouterLink>
      </nav>
      <RouteErrorFallback v-if="routeError" :error="routeError" :reset="() => { routeError = null }" />
      <RouterView v-else v-slot="{ Component }"><component :is="Component" :key="String(route.name)" /></RouterView>
    </div>
  </div>
</template>
