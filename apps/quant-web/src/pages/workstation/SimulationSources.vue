<script setup lang="ts">
import { htdyPaperLink } from '@/utils/workstationNavigation'
import { accountViews, type AccountView } from './paperSnapshot'
import './simulationWorkspace.css'

defineProps<{ active: 'htdy' | 'subing' | 'simnow'; view?: AccountView }>()
</script>

<template>
  <header class="sim-header">
    <slot />
    <nav class="sim-segments" aria-label="模拟来源">
      <RouterLink :to="{ name: 'simulations', query: { source: 'overview' } }" :aria-current="undefined">全部账户</RouterLink>
      <RouterLink :to="{ name: 'subing-decision', query: { view } }"
        :aria-current="active === 'subing' ? 'page' : undefined">苏冰</RouterLink>
      <RouterLink :to="htdyPaperLink(view)"
        :aria-current="active === 'htdy' ? 'page' : undefined">火天大有</RouterLink>
    </nav>
  </header>
  <nav v-if="active !== 'simnow'" class="sim-tabs" aria-label="模拟交易中心导航">
    <RouterLink v-for="[key, label] in accountViews" :key="key"
      :to="{ query: { ...$route.query, view: key === 'overview' ? undefined : key } }"
      :aria-current="(view ?? 'overview') === key ? 'page' : undefined">{{ label }}</RouterLink>
  </nav>
</template>
