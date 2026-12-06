<script lang="ts">
export type { NewowChartLayers } from '@/utils/newowVisualOverlays'
</script>

<script setup lang="ts">
import { ref, watch } from 'vue'
import NewowDetailDialog from './NewowDetailDialog.vue'
import {
  validDonchianWindow, type ChartAnnotationPreferences, type VisualOverlayPreferences, type NewowChartLayers,
} from '@/utils/newowVisualOverlays'

const props = defineProps<{
  open: boolean
  identityKey: string
  annotations: ChartAnnotationPreferences
  overlays: VisualOverlayPreferences
  layers: NewowChartLayers
  dual: boolean
  oscillation: boolean
  contextLabel?: string
  workstation?: boolean
  trackControls?: boolean
}>()
const emit = defineEmits<{
  close: []
  'update:annotations': [value: ChartAnnotationPreferences]
  'update:overlays': [value: VisualOverlayPreferences]
  'update:layers': [value: NewowChartLayers]
  analyze: []
  reset: []
}>()
const draft = ref('')
const invalid = ref(false)
watch(() => [props.open, props.overlays.window] as const, ([open, value]) => {
  if (open) { draft.value = String(value); invalid.value = false }
}, { immediate: true })
function editWindow(event: Event) {
  draft.value = (event.target as HTMLInputElement).value
  invalid.value = false
}
function applyWindow() {
  const value = Number(draft.value)
  invalid.value = !validDonchianWindow(value)
  if (!invalid.value) emit('update:overlays', { ...props.overlays, window: value })
}
function toggle<K extends keyof NewowChartLayers>(key: K) {
  emit('update:layers', { ...props.layers, [key]: !props.layers[key] })
}
</script>

<template>
  <NewowDetailDialog :open="open" :identity-key="identityKey" title="图表设置" variant="chart-settings" @close="emit('close')">
    <p v-if="contextLabel" class="settings-context">{{ contextLabel }}</p>
    <div class="chart-settings" :class="{ 'workstation-settings': workstation }">
      <label class="setting-row" :class="{ 'pure-setting': workstation }"><span>纯净模式<small v-if="workstation">只保留 K 线和成交量</small></span><input type="checkbox" aria-label="纯净模式" :checked="annotations.pure" @change="emit('update:annotations', { ...annotations, pure: !annotations.pure })" /></label>
      <fieldset :disabled="annotations.pure">
        <legend>主图与标注</legend>
        <label class="setting-row"><span>策略线 / 趋势带</span><input type="checkbox" :checked="layers.structure" @change="toggle('structure')" /></label>
        <label class="setting-row"><span>{{ workstation ? (dual ? '量能评分 / 主导切换' : '量能评分') : '建仓 / 清仓' }}</span><input type="checkbox" :checked="layers.actions" @change="toggle('actions')" /></label>
        <label v-if="!dual && !workstation" class="setting-row"><span>详细标记</span><input type="checkbox" :checked="layers.detail" @change="toggle('detail')" /></label>
        <label class="setting-row"><span>{{ workstation ? '小心 / 破位标记' : dual ? '小心标记' : '过程提示 / 小心标记' }}</span><input type="checkbox" :checked="layers.hints" @change="toggle('hints')" /></label>
      <label class="setting-row"><span>高低点标注（±10）</span><input type="checkbox" :disabled="workstation && annotations.pure" :checked="annotations.extrema" @change="emit('update:annotations', { ...annotations, extrema: !annotations.extrema })" /></label>
      <label class="setting-row"><span>九转序列</span><input type="checkbox" :disabled="annotations.pure" :checked="annotations.nineTurn" @change="emit('update:annotations', { ...annotations, nineTurn: !annotations.nineTurn })" /></label>
      <label class="setting-row"><span>MACD 钝化／结构</span><input type="checkbox" :disabled="annotations.pure" :checked="annotations.macdStructure" @change="emit('update:annotations', { ...annotations, macdStructure: !annotations.macdStructure })" /></label>
      <label class="setting-row"><span>抄底逃顶 ★B／★S</span><input type="checkbox" :disabled="annotations.pure" :checked="annotations.starMarks" @change="emit('update:annotations', { ...annotations, starMarks: !annotations.starMarks })" /></label>
        <template v-if="oscillation || workstation">
          <label class="setting-row"><span>{{ workstation ? '真假突破 / 跌破' : '突破形态' }}</span><input type="checkbox" :disabled="workstation && !oscillation" :checked="layers.breakouts" @change="toggle('breakouts')" /></label>
          <label class="setting-row"><span>{{ workstation ? '上影诱多 / 下影诱空' : '影线提示' }}</span><input type="checkbox" :disabled="workstation && !oscillation" :checked="layers.wicks" @change="toggle('wicks')" /></label>
        </template>
        <div v-if="dual && !workstation" class="setting-row">
          <span>{{ dual ? '双策略标注密度' : '标注密度' }}</span>
          <div role="group" :aria-label="dual ? '双策略标注密度' : '标注密度'" class="density">
            <button type="button" :aria-pressed="layers.detail" @click="emit('update:layers', { ...layers, detail: true })">详</button>
            <button type="button" :aria-pressed="!layers.detail" @click="emit('update:layers', { ...layers, detail: false })">简</button>
          </div>
        </div>
        <template v-if="dual && (!workstation || trackControls)">
          <label class="setting-row"><span>趋势标记</span><input type="checkbox" :checked="layers.trendTrack" @change="toggle('trendTrack')" /></label>
          <label class="setting-row"><span>震荡标记</span><input type="checkbox" :checked="layers.oscillationTrack" @change="toggle('oscillationTrack')" /></label>
          <label class="setting-row"><span>双策略背景着色</span><input type="checkbox" :checked="layers.comparisonBackground" @change="toggle('comparisonBackground')" /></label>
        </template>
      </fieldset>
      <fieldset :disabled="annotations.pure">
        <legend>参考叠加</legend>
        <template v-if="workstation">
          <label class="setting-row"><span>目标价 / 吸筹价 / 止损价线</span><input type="checkbox" :checked="layers.priceLevels" @change="toggle('priceLevels')" /></label>
          <label class="setting-row"><span>目标 / 吸筹点线</span><input type="checkbox" :checked="layers.channel" @change="toggle('channel')" /></label>
        </template>
        <label class="setting-row"><span>唐奇安通道</span><input type="checkbox" aria-label="唐奇安通道" :checked="overlays.donchian" @change="emit('update:overlays', { ...overlays, donchian: !overlays.donchian })" /></label>
        <form class="window" @submit.prevent="applyWindow">
          <label>唐奇安窗口 <input :value="draft" inputmode="numeric" :aria-invalid="invalid || undefined" @input="editWindow" /></label>
          <span>根 K 线</span><button>应用</button>
        </form>
        <p v-if="invalid" role="alert">请输入 5–120 的整数。</p>
        <button v-if="!workstation" class="analysis" type="button" @click="emit('analyze')">分析最佳目标价与吸筹价周期</button>
      </fieldset>
    </div>
    <template #footer>
      <div class="settings-actions">
        <button v-if="workstation" type="button" @click="emit('reset')">恢复默认</button>
        <button type="button" @click="emit('close')">完成</button>
      </div>
    </template>
  </NewowDetailDialog>
</template>

<style scoped>
@media (min-width:620px) {
  .workstation-settings { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); column-gap:24px; }
  .workstation-settings .pure-setting { grid-column:1/-1; margin-bottom:10px; }
}

.settings-context { color:var(--gy-text-secondary); margin:0 0 12px; }
.chart-settings { padding-bottom: 8px; font-size: 14px; line-height: 1.5; }
.setting-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 42px; }
label.setting-row:has(input:not(:disabled)) { cursor: pointer; }
label.setting-row:hover:has(input:not(:disabled)) { color: var(--gy-accent); }
.setting-row input[type="checkbox"] {
  appearance: none;
  display: grid;
  align-items: center;
  flex: none;
  inline-size: 36px;
  block-size: 21px;
  margin: 0;
  padding-inline: 3px;
  border: 1px solid var(--gy-border);
  border-radius: 999px;
  background: var(--gy-newow-dialog-inset);
  color: var(--gy-text-muted);
  cursor: inherit;
}
.setting-row input[type="checkbox"]::before {
  content: '';
  width: 13px;
  height: 13px;
  border-radius: 50%;
  background: currentColor;
}
.setting-row input[type="checkbox"]:checked {
  justify-items: end;
  color: var(--gy-newow-dialog-inset);
  border-color: var(--gy-accent);
  background: var(--gy-accent);
}
.pure-setting { padding: 10px 12px; background: var(--gy-bg-elevated); border: 1px solid var(--gy-border); border-radius: 10px; font-weight: 650; }
.pure-setting:has(input:checked) { border-color: var(--gy-accent); }
.pure-setting small { display: block; margin-top: 3px; color: var(--gy-text-muted); font-size: 12px; font-weight: 400; }
fieldset { margin: 12px 0 0; padding: 4px 0; border: 0; border-top: 1px solid var(--gy-border); }
legend { font-size: 12px; font-weight: 650; color: var(--gy-text-muted); padding-right: 8px; }
.window, .window label, .density { display: flex; align-items: center; gap: 8px; }
.window { flex-wrap: wrap; padding: 3px 0 8px; }
.window input { width: 52px; text-align: center; min-height: 34px; border-radius: var(--gy-radius-md); border: 1px solid var(--gy-border-strong); background: var(--gy-newow-dialog-inset); color: inherit; font: inherit; }
.window input[aria-invalid="true"] { border-color: #ffaaa2; }
button { min-height: 34px; padding: 0 10px; color: var(--gy-text-primary); background: var(--gy-bg-elevated); border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-md); font: inherit; cursor: pointer; }
button:not(:disabled):hover { border-color: var(--gy-accent); color: var(--gy-accent); }
button[aria-pressed="true"]:not(:disabled) { border-color: var(--gy-accent); background: var(--gy-newow-dialog-inset); color: var(--gy-accent); }
button:disabled, input:disabled, fieldset:disabled { opacity: .55; cursor: default; }
button:focus-visible, input:focus-visible { outline: 2px solid var(--gy-border-focus); outline-offset: 2px; }
.analysis { min-height: 36px; }
.settings-actions { display: flex; justify-content: flex-end; gap: 8px; width: 100%; font-size: 14px; }
.settings-actions button { min-height: 42px; padding-inline: 14px; font-weight: 600; }
.settings-actions button:last-child { background: var(--gy-accent); color: var(--gy-text-on-accent); }
.settings-actions button:last-child:hover { background: var(--gy-accent-hover); color: var(--gy-text-on-accent); }
.settings-actions button:last-child:active { background: var(--gy-accent-pressed); }
p { margin: 2px 0 8px; font-size: 12px; color: #ffb7b1; }
@media (forced-colors: active) {
  .setting-row input[type="checkbox"] { appearance: auto; inline-size: 20px; }
  .setting-row input[type="checkbox"]::before { content: none; }
}
</style>
