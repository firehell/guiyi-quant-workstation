<script setup lang="ts">
import MarketDetailIcon from './MarketDetailIcon.vue'
import type { MarketDetailIdentity } from '@/types/marketDetail'

const props = defineProps<{ identity: MarketDetailIdentity; settingsOpen?: boolean; singleChart: boolean }>()
const emit = defineEmits<{ select: [identity: MarketDetailIdentity]; settings: [] }>()
const views = [{ id: 'free', label: '自由看盘' }, { id: 'newow', label: '牛哇指标' }] as const
function chooseView(view: 'free' | 'newow') {
  if (props.identity.view === view) return
  const { symbol, frequency, seriesKind, contract } = props.identity
  emit('select', { view, symbol, frequency, seriesKind, contract })
}
</script>

<template>
  <nav class="detail-view-nav" aria-label="看盘视图" data-detail-section="view-nav">
    <div class="detail-view-nav__row">
      <div class="detail-view-nav__views" role="tablist" aria-label="看盘视图">
        <button v-for="view in views" :key="view.id" type="button" role="tab" :aria-selected="identity.view === view.id"
          :class="{ 'is-active': identity.view === view.id }" @click="chooseView(view.id)">{{ view.label }}</button>
      </div>
      <div class="detail-view-nav__display">
        <slot name="display-controls" />
        <button class="detail-view-nav__tool" type="button" :disabled="!singleChart" aria-haspopup="dialog"
          :aria-expanded="settingsOpen" @click="emit('settings')"><MarketDetailIcon name="settings" :size="16" />设置</button>
      </div>
    </div>
  </nav>
</template>
