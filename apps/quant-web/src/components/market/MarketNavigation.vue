<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

defineProps<{ activeTab?: string | null }>()
const route = useRoute()
const selected = computed(() => {
  if (route.name === 'market-chart') return 'chart'
  if (route.query.panel === 'scan') return 'scan'
  if (route.query.panel === 'messages' || (!route.query.panel && route.query.tab === 'messages')) return 'messages'
  return 'overview'
})
const destinations = [
  { id: 'overview', label: '行情总览', to: '/market' },
  { id: 'chart', label: '图表工作台', to: '/market/chart' },
  { id: 'scan', label: '市场扫描', to: '/market?panel=scan' },
  { id: 'messages', label: '消息与信号', to: '/market?panel=messages' },
]
</script>

<template>
  <div class="market-context">
    <nav v-if="route.name === 'market' || route.name === 'market-chart'" class="market-sections" aria-label="我的看盘功能导航">
      <RouterLink v-for="item in destinations" :key="item.id"
        :to="item.id === 'chart' && selected === 'chart' ? route.fullPath : item.to"
        :aria-current="item.id === selected ? 'page' : 'false'">{{ item.label }}</RouterLink>
    </nav>
    <div v-if="$slots.search || $slots.actions" class="market-navigation" role="group" aria-label="页面工具">
      <div v-if="$slots.search" class="market-navigation__search"><slot name="search" /></div>
      <div v-if="$slots.actions" class="market-navigation__actions"><slot name="actions" /></div>
    </div>
  </div>
</template>

<style scoped>
.market-context { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 0 12px; min-width: 0; background: var(--gy-bg-panel); border-bottom: 1px solid var(--gy-border); }
.market-sections { display: flex; flex: 0 1 400px; flex-wrap: wrap; align-items: stretch; min-width: 0; padding-inline: 6px; }
.market-sections a { display: inline-flex; align-items: center; min-height: 38px; padding: 0 clamp(7px, 1vw, 16px); border-bottom: 2px solid transparent; color: var(--gy-text-secondary); text-decoration: none; font-size: var(--gy-font-size-md); white-space: nowrap; }
.market-sections a[aria-current=page] { color: var(--gy-link); border-color: var(--gy-accent); font-weight: 600; }
.market-sections a:hover { background: var(--gy-bg-hover); color: var(--gy-text-primary); }
.market-sections a:focus-visible { outline: 2px solid var(--gy-border-focus); outline-offset: -2px; }
.market-navigation { position: relative; z-index: 20; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 4px 10px; min-width: 0; }
.market-sections + .market-navigation { flex: 0 1 444px; }
.market-navigation__search { max-width: 280px; min-width: 0; flex: 1 1 140px; }
.market-navigation__search :deep(.product-selector) { min-width: 0; }
.market-navigation__actions { display: flex; align-items: center; gap: 8px; margin-inline-start: auto; }
/* Reserve the same toolbar space on the chart, where Refresh is absent. */
.market-sections + .market-navigation .market-navigation__actions { min-width: calc(6em + 52px); justify-content: flex-end; }
.market-navigation__actions :deep(:is(button, a)) { display:inline-flex; align-items:center; justify-content:center; min-height:30px; padding:0 10px; border:1px solid var(--gy-border-strong); border-radius:var(--gy-radius-md); background:var(--gy-bg-panel); color:var(--gy-text-primary); font:inherit; text-decoration:none; white-space:nowrap; cursor:pointer; }
.market-navigation__actions :deep(:is(button, a):hover) { background:var(--gy-bg-hover); }
.market-navigation__actions :deep(button:disabled) { color:var(--gy-text-muted); cursor:default; }
</style>
