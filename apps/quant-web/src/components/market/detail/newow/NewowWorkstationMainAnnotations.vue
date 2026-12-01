<script setup lang="ts">
import { computed, shallowRef, watch } from 'vue'
import NewowBreakoutOverlay from './NewowBreakoutOverlay.vue'
import NewowDetailDialog from './NewowDetailDialog.vue'
import { CHART_CAUTION_TITLE, CHART_CAUTION_HELP, type ChartCautionMark } from '@/utils/newowChartCaution'
import type { NewowDisplayEvent } from '@/utils/newowDisplayEvents'
import { breakoutTitle, type BreakoutLabelBox, type BreakoutPoint, type NewowBreakoutEvent } from '@/utils/newowBreakoutEvents'
import { formatBeijingInstant, formatMarketDecimal } from '@/utils/marketDisplay'
import type { KlineReferenceCallout } from '@/types/referenceCallout'
import type { WorkstationNewowVolume } from '@/utils/newowWorkstationOverlays'

const props = defineProps<{
  identityKey: string
  width: number
  height: number
  breakouts: BreakoutPoint[]
  badges: { x: number; y: number; caution?: ChartCautionMark; event?: NewowDisplayEvent }[]
  hints: { id: string; x: number; y: number; text: string; color: string }[]
  switches: { time: string; from: 'trend' | 'oscillation'; to: 'trend' | 'oscillation'; x: number }[]
  reserved: readonly BreakoutLabelBox[]
}>()
const selection = shallowRef<ChartCautionMark | NewowDisplayEvent | NewowBreakoutEvent | null>(null)
const trade = defineModel<KlineReferenceCallout | null>('trade', { required: true })
const volume = defineModel<WorkstationNewowVolume | null>('volume', { required: true })
const close = () => { selection.value = null; trade.value = null; volume.value = null }
watch(() => props.identityKey, close)
watch(() => props.badges, badges => {
  const chosen = selection.value
  if (chosen?.kind === 'geometry_peak' && !badges.some(b => b.caution?.event_id === chosen.event_id)) selection.value = null
})

function eventTitle(event: NewowDisplayEvent) {
  return event.kind === 'OSC_BREAKDOWN' ? '破位提示' : event.kind === 'MAIN_RISE_J' ? '主升浪 J 风险提示' : '主力攻击 J 提示'
}
const trackName = (track: 'trend' | 'oscillation') => track === 'trend' ? '趋势' : '震荡'
const detail = computed(() => {
  const selectedTrade = trade.value
  if (selectedTrade) return { title: selectedTrade.title, rows: [
    { label: '物理合约', value: selectedTrade.physicalContract },
    { label: '参考时点', value: formatBeijingInstant(selectedTrade.time) },
    { label: '参考价', value: formatMarketDecimal(selectedTrade.price) },
    ...(selectedTrade.referenceReturn ? [{ label: '参考收益率', value: selectedTrade.referenceReturn }] : []),
    { label: '来源', value: selectedTrade.sourceLabel ?? '历史参考' },
  ] }
  const selectedVolume = volume.value
  if (selectedVolume) return { title: '成交量标记说明', rows: [
    { label: '物理合约', value: selectedVolume.contract },
    { label: 'K 线时点', value: formatBeijingInstant(selectedVolume.time) },
    ...selectedVolume.scores.map(score => ({
      label: score.kind === 'BUILD' ? '参考建仓' : '参考清仓',
      value: `${score.total} 分 · 量比 ${score.volumeRatio.toFixed(2)} · 实体占比 ${(score.bodyRatio * 100).toFixed(1)}% · 穿透率 ${(score.penetrationRatio * 100).toFixed(1)}%`,
    })),
  ] }
  const event = selection.value
  if (!event) return null
  if (event.kind === 'geometry_peak') return { title: CHART_CAUTION_TITLE, rows: [
    { label: '说明', value: CHART_CAUTION_HELP },
    { label: '峰位时点', value: formatBeijingInstant(event.bar_end) },
    { label: '物理合约', value: event.physical_contract },
  ] }
  if ('occur_bar_end' in event) return { title: breakoutTitle(event), rows: [
    { label: '物理合约', value: event.physical_contract },
    { label: '形态发生', value: formatBeijingInstant(event.occur_bar_end) },
    { label: '形态确认', value: event.confirmed_at ? formatBeijingInstant(event.confirmed_at) : '待确认' },
    { label: '参考价位', value: formatMarketDecimal(event.level) },
    { label: '量比', value: formatMarketDecimal(event.volume_ratio) },
  ] }
  return { title: eventTitle(event), rows: [
    { label: '物理合约', value: event.physical_contract },
    { label: '观察时点', value: formatBeijingInstant(event.bar_end) },
    { label: '收盘价', value: formatMarketDecimal(event.observed_close) },
  ] }
})

const labels = computed(() => {
  const placed = [...props.reserved]
  return props.badges.flatMap(badge => {
    const fact = badge.caution ?? badge.event
    if (!fact) return []
    const breakdown = badge.event?.kind === 'OSC_BREAKDOWN'
    const text = badge.caution ? '小心' : breakdown ? '破位' : 'J'
    const title = badge.caution ? CHART_CAUTION_TITLE : eventTitle(badge.event!)
    const width = badge.caution ? 32 : text === 'J' ? 18 : 38
    const height = badge.caution ? 16 : 18
    const left = Math.max(0, Math.min(props.width - width, badge.x - width / 2))
    const y = breakdown ? badge.y + 5 : badge.y - height - 6
    const top = badge.caution ? Math.max(0, badge.y - 26) : [0, 1, 2].map(step => y + step * (breakdown ? 20 : -20))
      .find(top => top >= 0 && top + height <= props.height && !placed.some(rect =>
        left < rect.left + rect.width && left + width > rect.left && top < rect.top + rect.height && top + height > rect.top))
    if (top === undefined) return []
    const placement = { top, left, width, height }
    placed.push(placement)
    return [{ fact, text, title, placement, breakdown, caution: !!badge.caution, stemX: badge.x-left, stem: badge.y-top-height }]
  })
})
</script>

<template>
  <NewowBreakoutOverlay v-if="breakouts.length" workstation :points="breakouts" :width="width" :height="height"
    shapes wicks :reserved="[...reserved, ...labels.map(label => label.placement)]" @select-breakout="selection = $event" />
  <div v-if="labels.length" class="newow-main-badges" :style="{ width: width + 'px', height: height + 'px' }">
    <button v-for="label in labels" :key="label.fact.event_id" type="button"
      :class="{ 'risk-breakdown': label.breakdown, 'risk-caution': label.caution }"
      :style="{ left: label.placement.left + 'px', top: label.placement.top + 'px', width: label.placement.width + 'px', height: label.placement.height + 'px' }"
      :aria-label="label.title" aria-haspopup="dialog" @pointerdown.stop @click.stop="selection = label.fact">{{ label.text }}
      <svg v-if="label.caution" class="caution-leader" aria-hidden="true" width="32" height="10"><line :x1="label.stemX" :x2="label.stemX" y1="0" :y2="label.stem" stroke="#00ff00" stroke-dasharray="3 3" /></svg>
    </button>
  </div>
  <div v-if="hints.length" class="newow-main-hints" :style="{ width: width + 'px', height: height + 'px' }" aria-label="主升浪过程标记">
    <span v-for="hint in hints" :key="hint.id" :style="{ left: hint.x + 'px', top: hint.y + 'px', color: hint.color }">{{ hint.text }}</span>
  </div>
  <div v-if="switches.length" class="newow-main-switches" :style="{ width: width + 'px', height: height + 'px' }" aria-label="双策略主导切换">
    <div v-for="item in switches" :key="item.time" :style="{ left: item.x + 'px' }">
      <span>{{ trackName(item.from) }} → {{ trackName(item.to) }}</span>
    </div>
  </div>
  <NewowDetailDialog :open="!!detail" :title="detail?.title ?? '图上参考'" :identity-key="identityKey" @close="close">
    <dl v-if="detail" class="newow-main-facts">
      <div v-for="row in detail.rows" :key="row.label"><dt>{{ row.label }}</dt><dd>{{ row.value }}</dd></div>
    </dl>
    <p class="newow-main-note">图上参考 · 非成交</p>
  </NewowDetailDialog>
</template>

<style scoped>
.newow-main-badges { position: absolute; inset: 0 auto auto 0; pointer-events: none; z-index: 6; overflow: hidden; }
.newow-main-badges button {
  position: absolute; height: 18px; min-height: 0; padding: 0 2px; pointer-events: auto; cursor: pointer;
  border: 1px solid #459984; border-radius: 4px; background: #203e39; color: #b8f2db; font: 650 10px/1 system-ui, sans-serif;
}
.newow-main-badges button.risk-breakdown { border-color: #9e6943; background: #472e27; color: #ffd5a6; }
.newow-main-badges button.risk-caution { border: 0; border-radius: 8px; padding: 0; background: #00ff00; color: #003300; font: 700 10px/16px -apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif; }
.caution-leader { position: absolute; top: 16px; left: 0; overflow: visible; pointer-events: none; }
.newow-main-facts { display: grid; gap: 10px; margin: 0; }
.newow-main-facts div { display: grid; grid-template-columns: 5em 1fr; gap: 8px; }
.newow-main-facts dt, .newow-main-note { color: var(--gy-text-muted); }
.newow-main-facts dd { margin: 0; }
.newow-main-note { font-size: 12px; }
.newow-main-hints { position: absolute; inset: 0 auto auto 0; pointer-events: none; z-index: 2; overflow: hidden; }
.newow-main-hints span { position: absolute; transform: translate(-50%, -50%); font: 650 11px/1 system-ui, sans-serif; }
.newow-main-switches { position: absolute; inset: 0 auto auto 0; pointer-events: none; overflow: hidden; z-index: 2; }
.newow-main-switches > div { position: absolute; top: 8px; bottom: 0; border-inline-start: 1px dashed #78859780; }
.newow-main-switches span {
  display: block; transform: translateX(-50%); padding: 3px 5px; white-space: nowrap;
  background: var(--gy-bg-elevated); color: var(--gy-text-secondary); border-radius: 3px; font-size: 10px;
}
</style>
