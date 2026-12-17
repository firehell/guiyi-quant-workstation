<script setup lang="ts">
import type { StrategyGuide } from './strategyGuide'
import StrategySketch from './StrategySketch.vue'
defineProps<{ guide: StrategyGuide; diagram?: boolean }>()
</script>

<template>
  <div class="walkthrough" :style="{ '--tone': guide.color }">
    <div v-if="diagram" class="walk-panel">
      <h2>{{ guide.style }} · 逻辑示意</h2>
      <StrategySketch :guide="guide" large />
      <strong>{{ guide.steps.map(step => step[0]).join('　→　') }}</strong>
      <p>仅展示策略逻辑，图中没有账户成交或收益。</p>
    </div>
    <div v-else class="focus">
      <h2>{{ guide.focus }}</h2>
      <p>{{ guide.explain }}</p>
    </div>
    <div class="steps">
      <div v-for="([title, description], index) in guide.steps" :key="title" class="walk-panel">
        <h3><b>0{{ index + 1 }}</b>{{ title }}</h3>
        <p>{{ description }}</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.walkthrough { display:grid; gap:16px; min-width:0; }
.focus { border-left:3px solid var(--tone); padding:10px 16px; background:color-mix(in srgb,var(--tone) 5%,transparent); }
.walk-panel { border:1px solid var(--gy-border); border-radius:var(--gy-radius-md); padding:18px; background:var(--gy-bg-panel); }
.steps { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr)); gap:12px; }
h2, h3 { font-size:16px; margin:0 0 8px; }
p { margin:4px 0 0; color:var(--gy-text-secondary); line-height:1.8; }
b { color:var(--tone); margin-right:12px; font-family:var(--gy-font-mono); }
strong { display:block; margin-top:14px; }
</style>
