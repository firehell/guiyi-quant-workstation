<script setup lang="ts">
import { computed } from 'vue'
import { formatChartTimeInShanghai } from '@/utils/barTime'
import { formatKlineHoverValue } from '@/utils/klineViewModel'
import type { SubingChartEvent } from '@/utils/subingCrossVolume'
import { SUBING_ACTIONS, subingRatioText } from './subingCrossPrimitive'
import { SUBING_VOLUME_TIER_COLORS } from './subingVolumeTierPrimitive'

const props = defineProps<{ event: SubingChartEvent; period: string; alignRight: boolean }>()
const periods = { '15m': '15分', '30m': '30分', '60m': '60分', '1d': '日线' }
const directions = { UP: 'DIF > DEA', DOWN: 'DIF < DEA', FLAT: 'DIF = DEA', UNKNOWN: '未知' }
const action = computed(() => SUBING_ACTIONS[props.event.action])
const side = computed(() => {
  if (props.event.ema21 === null) return '均线未知'
  if (props.event.action === 'NEUTRAL') return '收盘在均线'
  return ['LONG', 'REDUCE_LONG'].includes(props.event.action) ? '收盘在线上' : '收盘在线下'
})
const volumeColor = computed(() => {
  const tier = props.event.volumeTier
  return tier === 2 || tier === 3 ? SUBING_VOLUME_TIER_COLORS.dark[tier] : undefined
})
</script>

<template>
  <div class="subing-cross" :class="{ right: alignRight }" data-testid="subing-cross-legend" aria-live="polite">
    <header>
      <strong>苏冰量价共振</strong>
      <b :style="{ color: action.color }">{{ event.cross === 'GOLDEN' ? '▲ 金叉' : '▼ 死叉' }} · {{ action.label }}</b>
    </header>
    <div>{{ event.physicalContract }} · {{ side }} · EMA21 {{ formatKlineHoverValue(event.ema21) }}</div>
    <div>苏冰 DIF {{ formatKlineHoverValue(event.dif) }} · DEA {{ formatKlineHoverValue(event.dea) }}</div>
    <div>
      现量 {{ event.volume }} / 前量 {{ event.previousVolume ?? '—' }}
      <b :style="{ color: volumeColor }">{{ subingRatioText(event.volumeRatio) }}</b>
    </div>
    <div class="consensus">MACD 同向 {{ event.sameCount }}/4 · {{ period in periods ? '含本周期' : '参考周期' }} · 收盘时间</div>
    <div v-for="p in event.periods" :key="p.frequency" class="period">
      <span>{{ periods[p.frequency] }}{{ p.frequency === period ? '（当前）' : '' }}</span>
      <span :style="{ color: p.direction === (event.cross === 'GOLDEN' ? 'UP' : 'DOWN') ? action.color : undefined }">
        {{ directions[p.direction] }}
      </span>
      <span>{{ p.barEnd ? formatChartTimeInShanghai(p.barEnd).slice(5) : '—' }}</span>
    </div>
  </div>
</template>

<style scoped>
.subing-cross {
  position: absolute;
  z-index: 4;
  top: 74px;
  left: 12px;
  pointer-events: none;
  box-sizing: border-box;
  width: min(280px, calc(100% - 24px));
  padding: 8px 11px;
  border: 1px solid var(--gy-border-strong);
  border-radius: 6px;
  background: var(--gy-bg-panel);
  color: var(--gy-text-secondary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  line-height: 1.65;
}
.right { left: auto; right: min(72px, 7%); }
header, .period { display: flex; justify-content: space-between; gap: 4px; }
header, .consensus { color: var(--gy-text-primary); }
.consensus { margin-top: 5px; padding-top: 5px; border-top: 1px solid var(--gy-border); }
.period span:first-child { width: 32%; }
.period span:last-child { width: 38%; text-align: right; color: var(--gy-text-muted); }
</style>
