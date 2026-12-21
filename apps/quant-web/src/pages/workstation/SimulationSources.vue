<script setup lang="ts">
import { htdyPaperLink } from '@/utils/workstationNavigation'
import './simulationWorkspace.css'

defineProps<{ active: 'htdy' | 'subing' | 'options' | 'simnow'; view?: string }>()
</script>

<template>
  <nav class="sim-segments" aria-label="模拟来源">
    <RouterLink :to="htdyPaperLink(view)" :aria-current="active === 'htdy' ? 'page' : undefined">火天大有 Paper</RouterLink>
    <RouterLink :to="{ name: 'subing-decision' }" :aria-current="active === 'subing' ? 'page' : undefined">苏冰 Paper</RouterLink>
    <RouterLink :to="{ name: 'simulations', query: { source: 'option-paper' } }"
      :aria-current="active === 'options' ? 'page' : undefined">期权买方</RouterLink>
    <RouterLink :to="{ name: 'simulations', query: { view } }"
      :aria-current="active === 'simnow' ? 'page' : undefined">SimNow</RouterLink>
  </nav>
</template>
