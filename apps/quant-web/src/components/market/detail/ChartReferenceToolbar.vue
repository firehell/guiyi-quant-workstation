<script setup lang="ts">
import { newowReferencePrice } from '../../../utils/newowPagePresentation.ts'
withDefaults(defineProps<{ targetPrice?: string | null; absorbPrice?: string | null; status?: string; showReferencePrices?: boolean; referencePriceSource?: string }>(), { targetPrice: null, absorbPrice: null, status: '不可用', showReferencePrices: true })
</script>
<template>
  <div class="chart-reference-toolbar newow-product-chart-stage__reference-prices" :aria-label="showReferencePrices ? '主图参考价格' : undefined">
    <span v-if="showReferencePrices" class="is-target" :title="targetPrice == null ? status : '牛哇页面目标参考，非委托价格'">目标价: {{ newowReferencePrice(targetPrice) }}<small v-if="targetPrice == null"> · {{ status }}</small></span>
    <span v-if="showReferencePrices" class="is-absorb" :title="absorbPrice == null ? status : '牛哇页面吸筹参考，非委托价格'">吸筹价: {{ newowReferencePrice(absorbPrice) }}<small v-if="absorbPrice == null"> · {{ status }}</small></span>
    <small v-if="showReferencePrices && referencePriceSource" class="reference-price-source">{{ referencePriceSource }}</small>
    <div class="newow-product-chart-stage__reference-controls"><slot /></div>
  </div>
</template>
<style scoped>
.chart-reference-toolbar{display:flex;flex-wrap:wrap;align-items:center;gap:4px 12px;min-width:0;min-height:36px;box-sizing:border-box;padding:4px 12px;border-bottom:1px solid var(--gy-border);background:var(--gy-bg-panel);font-size:11px;font-weight:600}
.is-target{color:#ff6935}.is-absorb{color:var(--gy-down)}small{font-weight:400}
.reference-price-source{color:var(--gy-text-muted)}
.newow-product-chart-stage__reference-controls{margin-left:auto;display:flex;align-items:center;gap:8px;min-width:0;max-width:100%}
.chart-reference-toolbar :deep(.newow-chart-frequency){display:flex;align-items:center;gap:0;padding:2px;border-radius:6px;background:var(--gy-bg-panel-strong);max-width:100%;overflow-x:auto}
.chart-reference-toolbar :deep(.newow-chart-frequency button){min-height:var(--gy-toolbar-height);border:0;border-radius:var(--gy-radius-md);padding:0 8px;color:var(--gy-text-secondary);background:transparent;font-size:11px;line-height:22px;font-weight:500;cursor:pointer;white-space:nowrap}
.chart-reference-toolbar :deep(.newow-chart-frequency button:hover){color:var(--gy-text-primary)}
.chart-reference-toolbar :deep(.newow-chart-frequency button.is-active){color:var(--gy-link);background:var(--gy-bg-selected);box-shadow:inset 0 -2px var(--gy-accent)}
</style>
