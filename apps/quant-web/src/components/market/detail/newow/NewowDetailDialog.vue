<script setup lang="ts">
import { ref, useId } from 'vue'
import { useDetailOverlay } from '../overlay/useDetailOverlay'
const props = defineProps<{ open: boolean; title: string; identityKey: string; wide?: boolean; variant?: 'niuwa-indicator' | 'ai-analysis' | 'chart-settings' }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement | null>(null)
const titleId = `newow-dialog-title-${useId()}`
function close() { emit('close') }
const { onNativeClose, onBackdrop } = useDetailOverlay({
  panel: dialog, open: () => props.open, identity: () => props.identityKey, native: true, close,
})
</script>
<template>
  <dialog ref="dialog" class="newow-detail-dialog gy-detail-dialog" :class="{ 'newow-detail-dialog--wide': wide, 'newow-detail-dialog--niuwa-indicator': variant === 'niuwa-indicator', 'newow-detail-dialog--ai-analysis': variant === 'ai-analysis', 'newow-detail-dialog--chart-settings': variant === 'chart-settings' }" :aria-labelledby="titleId" @cancel.prevent="close" @close="onNativeClose" @click="onBackdrop">
    <header><h2 :id="titleId">{{ title }}</h2><button type="button" :aria-label="`关闭${title}`" autofocus @click="close">×</button></header>
    <div class="newow-detail-dialog__body"><slot /></div>
    <footer><slot name="footer"><button type="button" @click="close">知道了</button></slot></footer>
  </dialog>
</template>
<style scoped>
.newow-detail-dialog {
  width: min(400px, calc(100vw - 32px));
  border: 1px solid var(--gy-border-strong);
  border-radius: var(--gy-radius-xl);
  background: var(--gy-bg-overlay);
  color: var(--gy-text-primary);
}
.newow-detail-dialog--wide { width: min(640px, calc(100vw - 32px)); }
header, footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--gy-space-3);
  padding: var(--gy-space-4) var(--gy-space-5);
  flex-shrink: 0;
}
header { border-bottom: 1px solid var(--gy-border); }
h2 { margin: 0; font-size: var(--gy-font-size-lg); font-weight: 600; }
.newow-detail-dialog__body {
  padding: var(--gy-space-4) var(--gy-space-5);
  min-height: 0;
  overflow: auto;
  overflow-wrap: anywhere;
}
button {
  min-height: var(--gy-overlay-touch-target);
  min-width: var(--gy-overlay-touch-target);
  border: 1px solid var(--gy-border-strong);
  border-radius: var(--gy-radius-md);
  background: var(--gy-bg-panel);
  color: var(--gy-text-primary);
  cursor: pointer;
}
header button:hover { background: var(--gy-bg-hover); }
footer { justify-content: center; border-top: 1px solid var(--gy-border); }
footer button {
  min-height: var(--gy-control-height);
  min-width: 108px;
  border-color: transparent;
  background: var(--gy-accent);
  color: var(--gy-text-on-accent);
  font-size: var(--gy-font-size-md);
}
footer button:hover { background: var(--gy-accent-hover); }
footer button:active { background: var(--gy-accent-pressed); }
.newow-detail-dialog--niuwa-indicator { width: min(360px, calc(100vw - 32px)); }
.newow-detail-dialog--ai-analysis { width: min(410px, calc(100vw - 32px)); --gy-ai-emphasis: #ff9a68; }
.newow-detail-dialog { --gy-newow-dialog-inset: var(--gy-bg-app); }
.newow-detail-dialog--chart-settings {
  margin: 0 0 0 auto;
  width: min(380px, 100%);
  height: 100dvh;
  max-height: 100dvh;
  border-radius: var(--gy-radius-xl) 0 0 var(--gy-radius-xl);
}
.newow-detail-dialog--chart-settings .newow-detail-dialog__body { flex: 1 1 auto; }
@media (max-width: 600px) {
  .newow-detail-dialog--chart-settings {
    margin: auto 0 0;
    width: 100%;
    max-height: 90dvh;
    border-radius: var(--gy-radius-xl) var(--gy-radius-xl) 0 0;
  }
}
</style>
