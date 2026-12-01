<script setup lang="ts">
import { computed } from 'vue'
import { newowLevelTimeframes, renderLevelCard, type NewowLevelInput } from '@/utils/newowLevelCard'

const props = defineProps<NewowLevelInput>()
const level = computed(() => renderLevelCard(newowLevelTimeframes(props)))
</script>

<template>
  <section v-if="level" class="level-card" aria-label="多周期级别" data-testid="newow-level-card">
    <strong class="level-badge" :class="level.cls" :data-level="level.key">{{ level.text }}</strong>
    <div class="level-cells">
      <div v-for="cell in level.cells" :key="cell.key" class="level-cell">
        <span>{{ cell.label }}</span>
        <b :class="cell.status">{{ cell.state }}</b>
        <small v-if="cell.detail">{{ cell.detail }}</small>
      </div>
    </div>
    <div class="level-exit"><b>{{ level.exitKey }}</b> {{ level.exitWho }}</div>
  </section>
</template>

<style scoped>
.level-card { font-size: 12px; padding: 6px 0; }
.level-badge { display: inline-block; padding: 1px 7px; border: 1px solid currentColor; border-radius: 4px; line-height: 1.5; background: color-mix(in srgb, currentColor 10%, transparent); }
.lvl-week { color: #491d7c; }
.lvl-day { color: #196b63; }
.lvl-min60 { color: #a23f94; }
.lvl-none { color: #6f6c7a; }
:global([data-theme="dark"]) .lvl-week { color: #cfaff3; }
:global([data-theme="dark"]) .lvl-day { color: #76dbd1; }
:global([data-theme="dark"]) .lvl-min60 { color: #cc5cbd; }
:global([data-theme="dark"]) .lvl-none { color: #9c99a6; }
.level-cells { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 4px; margin: 6px 0; }
.level-cell { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 4px; font-size: 11px; }
.level-cell small { flex-basis: 100%; font-variant-numeric: tabular-nums; }
.level-cell .holding { color: var(--gy-chart-rise, #c33435); }
.level-cell .cleared { color: var(--gy-chart-fall, #198148); }
.level-exit { line-height: 1.5; }
.level-exit b { margin-right: 4px; }
</style>
