<script setup lang="ts">
import { computed } from 'vue'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import type { AuxiliaryReference } from '@/utils/newowAuxiliaryReference'

const props = defineProps<{ value: AuxiliaryReference }>()
const fib = computed(() => props.value.fibonacci)
const waves = computed(() => props.value.waves)
const ratios = ['38.2%', '50%', '61.8%']
const zones = ['低于 38.2%', '38.2% 至 50% 之间', '50% 至 61.8% 之间', '不低于 61.8%']
const price = (s: string) => s.includes('.') ? s.replace(/0+$/, '').replace(/\.$/, '') : s
function missing(reason: string, min: number) {
  return reason === 'FLAT_RANGE' ? '区间无价差' : reason === 'INVALID_PRICE' ? '价格无效' :
    '同合约计算段需 ' + min + ' 根，当前 ' + props.value.count + ' 根'
}
</script>
<template>
  <details open class="aux">
    <summary>辅助参考 · {{ value.physical_contract }} · {{ value.frequency }} · 已完成 {{ formatBeijingInstant(value.bar_end) }}</summary>
    <div class="pair">
      <section>
        <h4>斐波那契 · 近 10 根最高与最低价</h4>
        <p v-if="fib.reason">{{ missing(fib.reason, 10) }}</p>
        <template v-else>
          <p>期货收盘 {{ price(fib.current) }}（非实时价） · 位置 <b>{{ Number(fib.position).toFixed(2) }}%</b> · {{ zones[fib.zone] }}</p>
          <div class="scale"><i :style="{ left: fib.position + '%' }" /></div>
          <div class="limits"><span>低 {{ price(fib.low) }}</span><span>高 {{ price(fib.high) }}</span></div>
          <div class="levels">
            <span v-for="(level,i) in fib.levels" :key="i" :class="{ near: fib.near === i }">
              {{ ratios[i] }} <b>{{ price(level) }}</b><strong v-if="fib.near === i"> 接近</strong>
            </span>
          </div>
        </template>
      </section>
      <section>
        <h4>机械八浪 · 近 {{ value.count }} 根 · 收盘反转 5%</h4>
        <p v-if="waves.reason">{{ missing(waves.reason, 20) }}</p>
        <template v-else>
          <div class="legs">
            <details v-for="leg in waves.legs" :key="leg.label + leg.end.bar_end" :class="[leg.direction, { pending: !leg.end.confirmed_at }]">
              <summary>{{ leg.label }} {{ leg.direction === 'up' ? '↑' : '↓' }} {{ Number(leg.change_pct).toFixed(2) }}% {{ leg.end.confirmed_at ? '' : '暂定' }}</summary>
              {{ formatBeijingInstant(leg.start.bar_end) }} · {{ price(leg.start.price) }} →
              {{ formatBeijingInstant(leg.end.bar_end) }} · {{ price(leg.end.price) }}
              <br>{{ leg.end.confirmed_at ? '确认于 ' + formatBeijingInstant(leg.end.confirmed_at) : '尚未确认' }}
            </details>
          </div>
          <p><span v-if="waves.leg_count > 8">共 {{ waves.leg_count }} 段，仅标前八段。 </span>
            暂定{{ waves.tentative.kind === 'high' ? '峰' : '谷' }} {{ price(waves.tentative.price) }} · {{ formatBeijingInstant(waves.tentative.bar_end) }}
          </p>
          <small>点开浪号查看端点。末端可重绘，滚动窗口会重新编号，仅供回看。</small>
        </template>
      </section>
    </div>
  </details>
</template>
<style scoped>
.aux { padding:10px 14px; font-size:12px; border:1px solid var(--gy-border); background:var(--gy-bg-panel); border-radius:8px; line-height:1.6; }
summary { cursor:pointer; }
.pair { display:grid; grid-template-columns: repeat(auto-fit,minmax(min(100%,320px),1fr)); gap:14px; }
h4,p { margin:5px 0; }
.scale { position:relative; height:7px; border-radius:4px; background:linear-gradient(to right,#4b9a91 38.2%,#93c7bd 38.2% 50%,#f4c57c 50% 61.8%,#da8351 61.8%); margin:12px 3px 6px; }
.scale i { position:absolute; top:-4px; width:3px; height:15px; background:var(--gy-text-primary); transform:translateX(-50%); }
.limits,.levels,.legs { display:flex; flex-wrap:wrap; gap:6px; }
.limits { justify-content:space-between; color:var(--gy-text-muted); }
.levels span,.legs details { border:1px solid var(--gy-border); border-radius:5px; padding:3px 6px; }
.levels .near { background:var(--gy-status-warning-soft); }
.legs details.pending { border:1px dashed currentColor; }
.up summary { color:#cc493d; }
.down summary { color:#218474; }
</style>
