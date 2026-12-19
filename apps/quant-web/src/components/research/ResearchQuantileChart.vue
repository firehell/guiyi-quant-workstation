<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ quantiles: Record<string, { mean_label: number | null }> }>()
const values = computed(() => Object.entries(props.quantiles).map(([label, item]) => ({
  label, value: item.mean_label === null ? null : item.mean_label * 10_000,
})))
const maxMagnitude = computed(() => Math.max(...values.value.map(({ value }) => Math.abs(value ?? 0)), 1))
</script>

<template>
  <figure v-if="values.length" class="research-chart">
    <figcaption><strong>分位平均标签收益</strong><small>基点（bp）</small></figcaption>
    <div class="research-chart-bars">
      <div v-for="{ label, value } in values" :key="label" class="research-chart-column">
        <div class="research-chart-area" aria-hidden="true">
          <div v-if="value !== null" class="research-chart-bar" :class="{ 'is-negative': value < 0 }"
            :style="{ '--research-bar-height': Math.abs(value) / maxMagnitude * 44 + '%' }"></div>
        </div>
        <span>Q{{ label }}</span><strong>{{ value === null ? '—' : (value > 0 ? '+' : '') + value.toFixed(2) }}</strong>
      </div>
    </div>
  </figure>
</template>
