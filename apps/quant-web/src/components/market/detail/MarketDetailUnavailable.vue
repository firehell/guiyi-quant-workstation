<script setup lang="ts">
import MarketDetailIcon from './MarketDetailIcon.vue'

withDefaults(defineProps<{
  title?: string
  message: string
  technicalDetail?: string | null
  recoveryLabel?: string
  canRecover?: boolean
  canReturnMarket?: boolean
}>(), {
  title: '当前视角不可用',
  recoveryLabel: '恢复安全设置',
  canRecover: false,
  canReturnMarket: true,
})

const emit = defineEmits<{
  recover: []
  'return-market': []
}>()
</script>

<template>
  <section class="detail-unavailable" role="status" data-detail-section="unavailable">
    <span class="unavailable-tag"><MarketDetailIcon name="warning" :size="16" />{{ title.startsWith('正在') ? '读取中' : title.includes('地址') ? '地址无效' : '数据不可用' }}</span>
    <div>
      <h2>{{ title }}</h2>
      <p>{{ message }}</p>
      <details v-if="technicalDetail"><summary>技术详情</summary><code>{{ technicalDetail }}</code></details>
      <div class="detail-unavailable__actions">
        <button v-if="canRecover" type="button" @click="emit('recover')">{{ recoveryLabel }}</button>
        <button v-if="canReturnMarket" type="button" @click="emit('return-market')">返回市场</button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.detail-unavailable { display: grid; place-content: center; justify-items: center; gap: 9px; min-height: clamp(260px, 48vh, 540px); padding: 16px; text-align: center; color: var(--gy-text-primary); background:var(--gy-chart-bg); }
.unavailable-tag { display:inline-flex; align-items:center; gap:6px; padding:3px 8px; color:var(--gy-status-warning); background:var(--gy-status-warning-soft); border-radius:4px; font-size:12px; }
.detail-unavailable h2 { margin: 0; font-size: var(--gy-font-size-lg); }
.detail-unavailable p { margin: var(--gy-space-2) 0 var(--gy-space-3); color: var(--gy-text-secondary); line-height: 1.6; }
.detail-unavailable details { margin: 0 0 var(--gy-space-3); color: var(--gy-text-secondary); }
.detail-unavailable summary { cursor: pointer; }
.detail-unavailable code { display: block; margin-top: var(--gy-space-2); overflow-wrap: anywhere; }
.detail-unavailable__actions { justify-content:center; display: flex; flex-wrap: wrap; gap: var(--gy-space-2); }
.detail-unavailable button { min-height: 44px; padding: 0 var(--gy-space-3); border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-md); color: var(--gy-text-primary); background: var(--gy-bg-panel); font: inherit; cursor: pointer; }
.detail-unavailable button:hover { background: var(--gy-bg-hover); }
.detail-unavailable button:focus-visible { outline: 2px solid var(--gy-border-focus); outline-offset: 2px; }
</style>
