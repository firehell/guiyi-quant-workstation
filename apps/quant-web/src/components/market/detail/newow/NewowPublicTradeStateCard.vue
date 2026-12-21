<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue'
import { newowPublicTradeCard, workstationTradeCard, type NewowPublicTradeFacts } from '@/utils/newowPublicTradeState'

import { formatBeijingInstant } from '@/utils/marketDisplay'

const props = defineProps<{ facts: NewowPublicTradeFacts; separateMark?: boolean }>()
const state = computed(() => props.separateMark ? workstationTradeCard(props.facts) : newowPublicTradeCard(props.facts))
const expanded = ref(false)
const detailId = useId()
watch(() => [props.facts.kind, props.facts.period, props.facts.clock?.tradingDay, state.value.id], () => { expanded.value = false })
</script>

<template>
  <section class="trade-card" data-testid="newow-public-trade-state"
    :data-state="state.id" :aria-label="facts.kind === 'trend' ? '趋势操盘提醒' : '震荡操盘提醒'">
    <header>
      <strong class="badge" :data-tone="state.tone">{{ state.badge }}</strong>
      <strong v-if="state.action" class="action">{{ state.action }}</strong>
      <strong v-if="!separateMark && state.floatingReturn !== undefined" class="pnl" :class="{ loss: state.floatingReturn < 0 }">
        {{ state.floatingReturn >= 0 ? '+' : '' }}{{ state.floatingReturn.toFixed(2) }}% 浮动
      </strong>
      <small v-if="state.scope" class="tag">{{ state.scope }}</small>
      <small v-if="state.volume" class="volume tag" :class="{ weak: state.volume.weak }">{{ state.volume.label }}</small>
    </header>
    <p>观察交易日 {{ facts.tradingDay ?? '待确认' }}<template v-if="facts.chartDay && facts.chartDay !== facts.tradingDay"> · 图表交易日 {{ facts.chartDay }}</template></p>
    <p v-if="facts.missingMinuteEnds?.length">缺 {{ facts.missingMinuteEnds.length }} 根已完成分钟线（北京时间） · {{ facts.missingMinuteEnds.map(end => formatBeijingInstant(end).replace(' 北京时间', '')).join('、') }}</p>
    <p v-if="state.line" class="state-line">{{ state.line }}</p>
    <p v-if="facts.kind === 'trend' && /^S[1-6]$/.test(state.id)" class="preview-basis">盘中预览 · 当日已完成分钟线合成日线状态，按分钟收盘价判定是否上穿上一交易日的趋势判定线。</p>
    <p v-if="facts.week?.at">首次触发 · {{ formatBeijingInstant(facts.week.at) }}</p>
    <p v-if="state.scopeHint">{{ state.scopeHint }}</p>
    <div v-for="row in state.prices" :key="row.label" class="price">
      <span>{{ row.label }}</span>
      <b :class="{ entry: row.label === '建仓价' }">{{ row.value?.toFixed(2) ?? '—' }}</b>
      <small class="tag">{{ row.note }}</small>
    </div>
    <p v-if="state.cycle" class="cycle" data-testid="newow-osc-day-week">{{ state.cycle }}</p>
    <p v-if="state.volumeHint">{{ state.volumeHint }}</p>
    <footer>{{ separateMark ? '信号观察' : '页面参考' }} · {{ facts.kind === 'trend' ? '趋势' : '震荡' }}
      <button type="button" :aria-expanded="expanded" :aria-controls="detailId" @click="expanded = !expanded">{{ expanded ? '收起说明' : '说明' }}</button>
    </footer>
    <p v-show="expanded" :id="detailId" class="detail">{{ state.detail }}</p>
  </section>
</template>

<style scoped>
.trade-card { min-width:0; padding:12px 14px; border:1px solid var(--gy-border); border-radius:10px; background:var(--gy-bg-panel); color:var(--gy-text-primary); }
header, .price { display:flex; align-items:center; flex-wrap:wrap; gap:8px; }
.badge { font-size:11px; padding:3px 8px; color:white; border-radius:4px; background:#76767b; }
.badge[data-tone=warning] { background:#ac6200; }
.badge[data-tone=info] { background:#006cce; }
.badge[data-tone=holding] { background:#cc392f; }
.action, .pnl, .entry { color:var(--gy-up, #d83830); }
.pnl.loss { color:var(--gy-down, #17824a); }
.action, .pnl, .state-line { font-size:13px; }
.price { margin-top:8px; align-items:baseline; font-size:12px; color:var(--gy-text-muted); }
.price b { font-size:16px; font-variant-numeric:tabular-nums; color:var(--gy-text-primary); }
.price .entry { color:var(--gy-up, #d83830); }
.tag { padding:1px 6px; border-radius:4px; background:color-mix(in srgb,var(--gy-text-muted) 13%,transparent); color:var(--gy-text-muted); font-size:11px; }
.volume { margin-inline-start:auto; }
.weak { color:#9d6a19; }
p, footer { margin:6px 0 0; color:var(--gy-text-muted); font-size:12px; line-height:1.55; overflow-wrap:anywhere; }
.state-line { color:var(--gy-text-primary); font-weight:600; }
footer { display:flex; gap:8px; align-items:baseline; }
button { border:0; background:transparent; color:var(--gy-accent); cursor:pointer; padding:0; font:inherit; }
button:focus-visible { outline:2px solid var(--gy-accent); outline-offset:2px; }
.detail { padding:8px 10px; background:color-mix(in srgb,var(--gy-text-muted) 8%,transparent); border-radius:6px; }
</style>
