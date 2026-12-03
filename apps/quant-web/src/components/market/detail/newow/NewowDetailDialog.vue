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
    <header><h2 :id="titleId">{{ title }}</h2><button v-if="!variant || variant === 'chart-settings'" type="button" :aria-label="variant === 'chart-settings' ? '关闭图表设置' : '关闭解释'" autofocus @click="close">×</button></header>
    <div class="newow-detail-dialog__body"><slot /></div>
    <footer><slot name="footer"><button type="button" @click="close">知道了</button></slot></footer>
  </dialog>
</template>
<style scoped>
.newow-detail-dialog { width:min(400px, calc(100vw - 32px)); border:1px solid var(--gy-newow-overlay-border); border-radius:12px; background:var(--gy-newow-overlay-bg); color:var(--gy-newow-overlay-text); }
.newow-detail-dialog--wide { width:min(640px, calc(100vw - 32px)); }
header, footer { display:flex; align-items:center; justify-content:space-between; padding:16px 20px; flex-shrink:0; }
h2 { margin:0; font-size:18px; }
.newow-detail-dialog__body { padding:0 20px; min-height:0; overflow:auto; overflow-wrap:anywhere; }
button { min-height:var(--gy-overlay-touch-target); min-width:var(--gy-overlay-touch-target); border:0; border-radius:7px; background:var(--gy-newow-overlay-control-bg); color:var(--gy-newow-overlay-control-text); cursor:pointer; }
footer { justify-content:center; } footer button { width:108px; background:var(--gy-newow-overlay-action); color:var(--gy-bg-panel); border-radius:999px; font-size:14px; }
.newow-detail-dialog--niuwa-indicator { width:min(360px, calc(100vw - 24px)); max-height:calc(100dvh - 24px); border:0; border-radius:22px; color:#373b42; }
.newow-detail-dialog--niuwa-indicator header { justify-content:center; padding:24px 24px 14px; }
.newow-detail-dialog--niuwa-indicator h2 { font-size:17px; font-weight:750; line-height:1.35; text-align:center; }
.newow-detail-dialog--niuwa-indicator .newow-detail-dialog__body { padding:0 24px; }
.newow-detail-dialog--niuwa-indicator footer { padding:16px 24px 24px; }
.newow-detail-dialog--niuwa-indicator footer button { width:108px; min-height:38px; border-radius:999px; background:var(--gy-newow-overlay-action); font-size:14px; font-weight:650; }
.newow-detail-dialog--ai-analysis,
.newow-detail-dialog--chart-settings {
  --gy-bg-panel: #182330;
  --gy-bg-elevated: #222f3f;
  --gy-newow-dialog-inset: #121c28;
  --gy-border: #3c4b5e;
  --gy-text-primary: #eef3fa;
  --gy-text-muted: #aebdd0;
  --gy-accent: #a3c6ff;
  color-scheme: dark;
  background: var(--gy-bg-panel);
  color: var(--gy-text-primary);
}
.newow-detail-dialog--ai-analysis {
  --gy-ai-emphasis: #ff9a68;
  --gy-bg-panel: #202933;
  --gy-bg-elevated: #2a3541;
  --gy-newow-dialog-inset: #17212a;
  width: min(410px, calc(100vw - 24px));
  max-height: min(1080px, calc(100dvh - 40px));
  border: 1px solid var(--gy-border);
  border-radius: 16px;
  box-shadow: var(--gy-newow-ai-overlay-shadow);
}
.newow-detail-dialog--ai-analysis::backdrop { background: rgb(7 13 21 / .78); }
.newow-detail-dialog--ai-analysis header { padding: 16px 20px 12px; }
.newow-detail-dialog--ai-analysis h2 { font-size: 18px; font-weight: 700; }
.newow-detail-dialog--ai-analysis .newow-detail-dialog__body { padding: 0 20px 10px; scrollbar-color: #52657e transparent; }
.newow-detail-dialog--ai-analysis footer { padding: 12px 20px; border-top: 1px solid var(--gy-border); }
.newow-detail-dialog--chart-settings {
  margin: auto;
  width: min(700px, calc(100vw - 24px));
  max-height: min(88dvh, 860px);
  border-radius: var(--gy-radius-lg);
