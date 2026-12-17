<script setup lang="ts">
import type { StrategyGuide } from './strategyGuide'

defineProps<{ guide: StrategyGuide; large?: boolean }>()
</script>

<template>
  <div v-if="guide.paths.length" class="sketch" :class="{ large }" aria-hidden="true">
    <svg viewBox="0 0 240 62" preserveAspectRatio="none" fill="none">
      <path d="M0 15H240 M0 31H240 M0 47H240 M40 0V62 M80 0V62 M120 0V62 M160 0V62 M200 0V62" stroke="var(--gy-border-subtle)" />
      <path v-for="(line, i) in guide.paths" :key="line" :d="line" vector-effect="non-scaling-stroke"
        :stroke="i === 0 ? guide.color : i === 1 ? '#76a6ed' : '#65d5ba'" :opacity="i === 1 ? .8 : 1"
        :stroke-width="i ? 1.5 : 2" :stroke-dasharray="i === 1 && guide.dashed ? '4 4' : undefined" stroke-linejoin="round" />
      <g v-if="guide.icon === 'flame'">
        <circle cx="57" cy="29" r="3.6" fill="#ff9394"/><circle cx="184" cy="27" r="3.6" fill="#63d4b2"/>
      </g>
      <g v-if="guide.icon === 'git-fork'" :fill="guide.color">
        <circle cx="80" cy="30" r="3"/><circle cx="225" cy="12" r="3.5" fill="#7bdac1"/><circle cx="225" cy="29" r="3.5"/>
      </g>
    </svg>
    <small>示意</small>
  </div>
</template>

<style scoped>
.sketch { position:relative; background:var(--gy-bg-canvas); border-radius:5px; overflow:hidden; }
svg { display:block; width:100%; height:62px; }
.large svg { height:clamp(110px, 17vw, 200px); }
small { position:absolute; left:5px; top:2px; padding:0 3px; background:var(--gy-bg-canvas); color:var(--gy-text-muted); font-size:11px; }
</style>
