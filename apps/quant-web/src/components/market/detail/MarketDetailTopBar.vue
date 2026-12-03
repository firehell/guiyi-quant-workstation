<script setup lang="ts">
import MarketDetailIcon from './MarketDetailIcon.vue'

defineProps<{
  productName: string
  symbol: string
  displayContract: string | null
  historyLabel?: string
  hideBack?: boolean
  selectable?: boolean
  seriesLabel?: string
  staticIdentity?: boolean
  displayDate?: string | null
  actions: {
    canOpenHistory: boolean
  }
}>()

const emit = defineEmits<{
  back: []
  'select-symbol': []
  'open-history': []
}>()
</script>

<template>
  <header class="detail-topbar" :class="{ 'detail-topbar--without-back': hideBack, 'detail-topbar--stock-title': staticIdentity }" data-detail-section="topbar">
    <button v-if="!hideBack" class="detail-topbar__back" type="button" aria-label="返回市场" @click="emit('back')">
      <MarketDetailIcon name="back" />
      <span>返回市场</span>
    </button>

    <button v-if="selectable" class="detail-topbar__identity" type="button" aria-label="选择物理合约" @click="emit('select-symbol')">
      <span class="detail-topbar__name">{{ productName }}</span><span class="detail-topbar__contract">{{ displayContract || symbol.toUpperCase() }}</span>
      <MarketDetailIcon name="chevron-down" :size="16" />
    </button>
    <div v-else-if="staticIdentity" class="detail-topbar__identity detail-topbar__identity--static">
      <span class="detail-topbar__name">{{ productName }}</span>
      <span class="detail-topbar__contract">{{ displayContract || symbol.toUpperCase() }}</span>
    </div>
    <button v-else class="detail-topbar__identity" type="button" aria-label="切换品种或合约" @click="emit('select-symbol')">
      <span class="detail-topbar__name">{{ productName }}</span>
      <span class="detail-topbar__contract">{{ displayContract || symbol.toUpperCase() }}</span>
      <MarketDetailIcon name="chevron-down" :size="18" />
    </button>

    <div class="detail-topbar__actions" role="group" aria-label="详情页操作">
      <span v-if="seriesLabel" class="detail-topbar__date">{{ seriesLabel }}</span><span v-else-if="staticIdentity" class="detail-topbar__date">日期：{{ displayDate || '—' }}</span>
      <button
        v-if="actions.canOpenHistory"
        class="detail-topbar__action detail-topbar__history"
        type="button"
        :aria-label="historyLabel ?? '历史记录'"
        @click="emit('open-history')"
      >
        <MarketDetailIcon name="history" />
        <span>{{ historyLabel ?? '历史记录' }}</span>
      </button>
    </div>
  </header>
</template>

<style scoped>
.detail-topbar {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--gy-space-2);
  min-height: 48px;
  border-bottom: 1px solid var(--gy-border-subtle);
  background: var(--gy-bg-header);
}
.detail-topbar--without-back { grid-template-columns: minmax(0, 1fr) auto; }
.detail-topbar button { color: var(--gy-text-primary); font: inherit; }
.detail-topbar__back,
.detail-topbar__action,
.detail-topbar__identity {
  min-width: 44px;
  min-height: 36px;
  border: 0;
  border-radius: var(--gy-radius-md);
  background: transparent;
  cursor: pointer;
}
.detail-topbar__back { display: inline-flex; align-items: center; gap: var(--gy-space-1); padding: 0 var(--gy-space-2); white-space: nowrap; }
.detail-topbar__identity--static { cursor: default; }
.detail-topbar__identity { display: flex; align-items: center; gap: var(--gy-space-2); min-width: 0; padding: 0 var(--gy-space-2); text-align: left; }
button.detail-topbar__identity:hover,
.detail-topbar__action:hover,
.detail-topbar__back:hover { background: var(--gy-bg-hover); }
.detail-topbar button:focus-visible { outline: 2px solid var(--gy-border-focus); outline-offset: 2px; }
.detail-topbar__name { overflow: hidden; font-size: var(--gy-font-size-lg); font-weight: 700; text-overflow: ellipsis; white-space: nowrap; }
.detail-topbar__contract { color: var(--gy-text-muted); font-size: var(--gy-font-size-sm); white-space: nowrap; }
.detail-topbar__actions { display: flex; align-items: center; gap: var(--gy-space-1); }
.detail-topbar__action { display: inline-flex; align-items: center; justify-content: center; gap: var(--gy-space-1); padding: 0 var(--gy-space-3); }

@media (max-width: 640px) {
  .detail-topbar { min-height: 56px; }
  .detail-topbar__back,
  .detail-topbar__action,
  .detail-topbar__identity { min-height: 44px; }
  .detail-topbar__back span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
  .detail-topbar__history span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
  .detail-topbar__action { padding: 0 var(--gy-space-2); }
  .detail-topbar__contract { display: none; }
}
.detail-topbar--stock-title { min-height: 30px; border-bottom: 0; background: transparent; gap: 12px; }
.detail-topbar--stock-title .detail-topbar__identity { min-height: 24px; padding: 0; gap: 8px; }
.detail-topbar--stock-title .detail-topbar__name { color: #161616; font-size: 18px; font-weight: 700; line-height: 24px; }
.detail-topbar--stock-title .detail-topbar__contract { display: inline; color: #888; font-size: 13px; line-height: 24px; }
.detail-topbar__date { order: 2; color: #aaa; font-size: 11px; white-space: nowrap; }
@media (max-width: 640px) {
  .detail-topbar--stock-title { min-height: 30px; gap: 8px; }
  .detail-topbar--stock-title .detail-topbar__name { font-size: 16px; }
  .detail-topbar--stock-title .detail-topbar__contract { font-size: 12px; }
  .detail-topbar__date { font-size: 10px; }
}
</style>
