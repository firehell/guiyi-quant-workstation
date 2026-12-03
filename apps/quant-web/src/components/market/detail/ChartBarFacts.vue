<script setup lang="ts">
import type { BarData } from '@/types/market'
defineProps<{ bar?: BarData; period: string }>()
</script>
<template>
    <header v-if="bar" class="chart-bar-facts" aria-label="最近完成 K 线">
      <strong>{{ bar.physicalContract ?? '合约待核验' }} · {{ period }}</strong>
      <span v-for="(label, field) in { open: '开', high: '高', low: '低', close: '收' }" :key="field">{{ label }} <b>{{ bar[field] }}</b></span>
    </header>
</template>
<style scoped>
.chart-bar-facts { display:flex; align-items:center; gap:10px; flex-wrap:wrap; padding:5px 9px; background:var(--gy-chart-bg); color:var(--gy-text-muted); font:11px var(--gy-font-mono); border-bottom:1px solid var(--gy-border); }
.chart-bar-facts strong { color:var(--gy-text-primary); } .chart-bar-facts b { font-weight:500; color:var(--gy-text-secondary); }
</style>
