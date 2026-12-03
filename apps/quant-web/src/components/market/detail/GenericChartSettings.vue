<script setup lang="ts">
import { computed, ref } from 'vue'
import type { FreeDetailPreferences } from '@/utils/marketDetailPreferences'
import { strokeOptions, type Stroke, type StrokeId } from '@/utils/workstationChartPanes'

const props = defineProps<{ profile: 'free' | 'htdy'; settings: FreeDetailPreferences; macd: boolean }>()
const emit = defineEmits<{ update: [value: FreeDetailPreferences]; toggleMacd: [] }>()
const emas = ['ema_10', 'ema_21', 'ema_60'] as const
const selected = ref<StrokeId>('ema_21')
const enabledStyles = computed(() => strokeOptions.filter(([id]) =>
  emas.some(ema => ema === id && props.settings.optionalEmaIndicators.includes(ema))
  || (props.profile === 'free' && props.settings.showBoll && id.startsWith('boll_'))
  || (props.macd && id.startsWith('macd_'))))
const style = computed(() => enabledStyles.value.find(([id]) => id === selected.value) ?? enabledStyles.value[0])
function update(patch: Partial<FreeDetailPreferences>) { emit('update', { ...props.settings, ...patch }) }
function toggleEma(id: typeof emas[number]) {
  const ids = props.settings.optionalEmaIndicators
  update({ optionalEmaIndicators: ids.includes(id) ? ids.filter(i => i !== id) : [...ids, id] })
}
function editStroke(patch: Stroke) {
  const id = style.value?.[0]
  if (id) update({ strokes: { ...props.settings.strokes, [id]: { ...props.settings.strokes?.[id], ...patch } } })
}
</script>
<template>
  <div class="generic-settings">
    <fieldset><legend>主图指标</legend>
      <label v-for="id in emas" :key="id"><input type="checkbox" :checked="settings.optionalEmaIndicators.includes(id)" @change="toggleEma(id)">{{ id.replace('_', '').toUpperCase() }}</label>
      <label v-if="profile === 'free'"><input type="checkbox" :checked="settings.showBoll" @change="update({ showBoll: settings.showBoll ? undefined : true })">BOLL (20, 2)</label>
      <label><input type="checkbox" :checked="settings.showRangeDetector" @change="update({ showRangeDetector: !settings.showRangeDetector })">箱体识别</label>
      <label v-if="profile === 'free'"><input type="checkbox" :checked="settings.showDynamicRange" @change="update({ showDynamicRange: settings.showDynamicRange ? undefined : true })">震荡 / 趋势（研究）</label>
    </fieldset>
    <fieldset><legend>副图及价格轴</legend>
      <label><input type="checkbox" :checked="macd" @change="emit('toggleMacd')">MACD (12, 26, 9)</label>
      <label><input type="checkbox" :checked="settings.logPrice" @change="update({ logPrice: settings.logPrice ? undefined : true })">对数价格轴</label>
    </fieldset>
    <fieldset v-if="style" class="styles"><legend>线条样式</legend>
      <label>线条<select :value="style[0]" @change="selected = ($event.target as HTMLSelectElement).value as StrokeId"><option v-for="s in enabledStyles" :key="s[0]" :value="s[0]">{{ s[1] }}</option></select></label>
      <label>线宽<select :value="settings.strokes?.[style[0]]?.lineWidth ?? (style[0] === 'ema_21' ? 2 : 1)" @change="editStroke({ lineWidth: Number(($event.target as HTMLSelectElement).value) as Stroke['lineWidth'] })"><option v-for="n in [1,2,3,4]" :key="n" :value="n">{{ n }} px</option></select></label>
      <label>颜色<input type="color" :value="settings.strokes?.[style[0]]?.color ?? style[2]" @input="editStroke({ color: ($event.target as HTMLInputElement).value })"></label>
    </fieldset>
  </div>
</template>
<style scoped>
.generic-settings { display: grid; gap: 10px; font-size: 13px; }
fieldset { min-width: 0; padding: 4px 0; border: 0; border-top: 1px solid var(--gy-border); margin: 0; }
legend { color: var(--gy-text-secondary); font-size: 12px; font-weight: 650; padding: 0 6px 0 0; }
label { display: flex; align-items: center; gap: 7px; padding: 5px 0; cursor: pointer; }
input[type=checkbox] { width: auto; accent-color: var(--gy-accent); }
.styles label { justify-content: space-between; }
select, input[type=color] { background: var(--gy-bg-app); color: inherit; border: 1px solid var(--gy-border); border-radius: 4px; }
</style>
