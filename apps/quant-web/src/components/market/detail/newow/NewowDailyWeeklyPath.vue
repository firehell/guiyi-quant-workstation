<script setup lang="ts">
import { computed, ref, watch, useId, onMounted, onBeforeUnmount } from 'vue'
import type { NewowDecisionV2 } from '@/types/newowDecisionV2'
import { newowReferencePrice } from '@/utils/newowPagePresentation'
import { historicalPathGeometry } from '@/utils/newowDailyWeeklyPath'
const props=defineProps<{decision:NewowDecisionV2|null;loading:boolean;error:string;chartFrequency?:string}>()
const expanded=ref(true),host=ref<HTMLElement|null>(null),width=ref(480),id=useId()
const data=computed(()=>props.decision?.daily_weekly_path?.history)
const graph=computed(()=>data.value?.status==='ready'?historicalPathGeometry(data.value,width.value):null)
let observer:ResizeObserver|null=null, resizeTimer:ReturnType<typeof setTimeout>|undefined
function measure() { width.value=Math.max(480,Math.min(1200,(host.value?.clientWidth??504)-24)) }
onMounted(()=>{measure();if(typeof ResizeObserver==='undefined')return;observer=new ResizeObserver(()=>{clearTimeout(resizeTimer);resizeTimer=setTimeout(measure,200)});if(host.value)observer.observe(host.value)})
onBeforeUnmount(()=>{observer?.disconnect();clearTimeout(resizeTimer)})
const reasons:Record<string,string>={BACKTEST_SCOPE_UNAVAILABLE:'当前图表没有同合约、同周期且覆盖截止的回测路径',TRADING_DAY_UNAVAILABLE:'参考动作缺少交易日',SNAPSHOT_TRADING_DAY_UNAVAILABLE:'快照交易日未核验',FUSION_CONTEXT_UNAVAILABLE:'融合对照缺失',TRADE_SAMPLES_MISSING:'至少需要两个参考建仓点和一个非强制清仓点',CURRENT_CONTEXT_UNAVAILABLE:'当前合约段或价格未就绪',CALENDAR_MISSING:'同合约交易日序列缺失',SAMPLES_MISSING:'历史区间样本不足两笔',PRICE_OR_START_MISSING:'起点或目标价格缺失',CALENDAR_PREFIX_MISSING:'历史交易日序列前缀不足'}
const dateReason=computed(()=>({HISTORICAL_CALENDAR_PROOF_MISSING:'历史快照未保留对应日历身份',CALENDAR_INCOMPLETE:'权威日历区间不完整',SESSION_INCOMPLETE:'交易时段信息不完整',CALENDAR_HORIZON_EXCEEDED:'估算超出366个自然日的查询范围',CALENDAR_SOURCE_CHANGED:'日历或交易时段来源已变化',CALENDAR_PROOF_UNAVAILABLE:'日历或 Session 证明不足'} as Record<string,string>)[eta.value?.date_reason??'']??'日历或 Session 证明不足')
const native = computed(() => data.value?.version === 'guiyi_backtest_path_v1')
const frequencyLabel=computed(()=>({'1d':'日K','1w':'周K','60m':'60分','5m':'5分','15m':'15分','30m':'30分'} as Record<string,string>)[data.value?.source?.frequency??'']??'当前周期')
const distance=computed(()=>{
 const current=Number(data.value?.current),reference=Number(data.value?.eta?.to_price??(data.value?.holding?data.value?.target:data.value?.cost))
 return current>0&&reference>0&&Number.isFinite(reference)?((reference-current)/current*100):null
})
const eta=computed(()=>data.value?.eta)
const periods=computed(()=>props.decision?.daily_weekly_path?.periods??[])
const selected=ref<{date:string;price:string;kind:string}|null>(null)
watch([data, () => props.chartFrequency, () => props.loading, () => props.error],()=>{selected.value=null})
const destination = computed(() => data.value?.source?.destinations?.[data.value?.holding ? 'target' : 'cost'])
const stateLabel = (state:string|null) => ({ buy:'建仓', hold:'持有', sell:'清仓', wait:'空仓' }[state ?? ''] ?? '状态缺失')
const price=newowReferencePrice
const periodName=(frequency:string)=>({'1w':'周线','1d':'日线','60m':'60分'} as Record<string,string>)[frequency]??frequency

</script>
<template>
  <section ref="host" class="period-path" :aria-label="native ? '历史波段路径，回测成交' : '历史波段路径：页面参考，不可执行'" >
    <button class="period-path__toggle" :aria-expanded="expanded" :aria-controls="id" @click="expanded=!expanded"><strong>多周期嵌套波段路径</strong><span>{{expanded?'收起 ⌃':'展开 ⌄'}}</span></button>
    <div v-show="expanded" :id="id" class="period-path__body">
      <div v-if="!loading && !error && periods.length" class="period-path__summary">
        <b v-if="native">回测成交路径 · 各周期趋势信号与通道目标</b>
        <b v-else>趋势参考 · 各周期独立建仓价 → 同周期通道目标</b>
        <span v-for="period in periods" :key="period.frequency">
          {{periodName(period.frequency)}} · {{stateLabel(period.state)}}
          <template v-if="!native"> · {{period.state === 'sell' ? '前笔成本' : '成本'}}
          <b>{{price(period.cost?.raw)}}</b></template> → 目标 <b>{{price(period.target?.raw)}}</b>
          <small v-if="period.status !== 'ready'">{{ period.status === 'partial' ? '部分缺值' : '不可用' }}</small>
        </span>
        <small v-if="periods.some(period => period.stop_reason === 'EVIDENCE_REQUIRED')">60 分钟止损价缺少可验证来源，留空。</small>
      </div>
      <p v-if="loading" role="status">读取同一截止的历史路径…</p>
      <p v-else-if="error" role="alert">{{ error }}</p>
      <p v-else-if="!data || !graph" role="status">{{ native && data?.reason === 'TRADE_SAMPLES_MISSING' ? '同一合约计算段内至少需要两笔回测开仓和一笔平仓。' : reasons[data?.reason??'']??'历史路径暂不可用' }}</p>
      <template v-else>
        <p class="period-path__summary">
          <span v-if="chartFrequency && chartFrequency !== data.source?.frequency">{{chartFrequency}} 主图 · 使用同截止 {{frequencyLabel}} 背景</span>
          <span>{{data.source?.physical_contract}} · {{frequencyLabel}} · {{data.source?.trading_day}}</span>
          <span>收盘 <b>{{price(data.current)}}</b></span>
          <span v-if="destination">路径{{data.holding?'目标':'吸筹'}} <b>{{price(destination.raw)}}</b> · {{periodName(destination.frequency)}} {{ data.holding ? 'HHV10' : 'LLV10' }}（日优先，缺值取周）</span>
          <span v-if="data.source?.background_status !== 'ready'">周背景不可用</span>
        </p>
        <p v-if="eta?.date_status === 'ready' && eta.date_source" class="period-path__note">由 {{ eta.date_source.origin_trading_day }} 起按已核验交易日与时段推算 · 日历 {{ eta.date_source.identity.slice(0,12) }}</p>
        <div class="period-path__estimate" role="status"><template v-if="eta?.status==='ready'"><p><strong>历史周期估算</strong> 预计{{data.holding?'清仓':'建仓'}} <b class="sell">{{price(eta.to_price??(data.holding?data.target:data.cost))}}</b> · 剩余约 {{eta.remain?.toFixed(2)}} {{eta.unit}}<template v-if="eta.date_status==='ready'">（{{eta.date}}前后）</template></p><p class="period-path__estimate-detail">历史 {{eta.samples}} 笔 · 平均 {{eta.base?.toFixed(2)}} {{eta.unit}} × 剩余幅度 {{((eta.ratio??0)*100).toFixed(2)}}% · 剩余估算约 {{eta.remain?.toFixed(2)}} {{eta.unit}} · 本段已用 {{eta.elapsed==null?'待确认':eta.elapsed.toFixed(2)+' '+eta.unit}}。历史统计，仅供参考。</p></template><p v-else>时间估算不可用：{{reasons[eta?.reason??'']??'样本或交易日序列不足'}}</p></div>
        <p v-if="eta?.status==='ready' && eta.overdue" class="limitation">本段已超过历史平均周期；剩余时长仍是历史统计估算。</p>
        <p v-if="eta?.status==='ready' && eta.date_status!=='ready'" class="limitation">{{dateReason}}，仅展示剩余时长，不提供预计日期。</p>
        <p v-if="distance!==null" class="period-path__note">{{data.holding?'距清仓目标':'距开仓点'}} {{distance>=0?'+':''}}{{distance.toFixed(2)}}%</p>
        <p class="period-path__chart-caption">开仓价／平仓价 · {{frequencyLabel}}（{{data.buys.length+data.sells.length}} 个历史点）</p>
        <div class="canvas"><svg :viewBox="`0 0 ${width} 320`" role="img" aria-label="历史买卖双线与参考路径">
          <defs><linearGradient :id="id+'fill'" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2e9e8f" stop-opacity=".2"/><stop offset="1" stop-color="#1f5fa9" stop-opacity=".05"/></linearGradient></defs>
          <rect v-for="(b,i) in graph.background" :key="'bg'+i" :x="b.x" y="32" :width="b.width" height="240" :fill="b.state==='hold'?'#ff950e':'#8e8e93'" opacity=".08"/>
          <g v-for="(tick,i) in graph.yTicks" :key="'y'+i"><line x1="44" :x2="width-40" :y1="tick.y" :y2="tick.y" stroke="#eeeef1"/><text x="38" :y="tick.y+4" text-anchor="end">{{tick.label}}</text></g>
          <polygon :points="graph.envelope" :fill="`url(#${id}fill)`"/>
          <line v-for="(s,i) in graph.segments" :key="'segment'+i" :x1="s.x1" :y1="s.y1" :x2="s.x2" :y2="s.y2" :stroke="s.color" :stroke-width="s.holding?1.8:1.2" :stroke-dasharray="s.holding?undefined:'2 3'" :opacity="s.holding?1:.45"/><text v-for="(l,i) in graph.labels" :key="'label'+i" :x="l.x" :y="l.y" :style="{fill:l.color}" font-weight="600">{{l.text}}</text>
          <g v-for="(p,i) in graph.buy" :key="'buy'+i"><circle :cx="p.x" :cy="p.y" r="3.5" class="buy-point" tabindex="0" role="button" :aria-label="`${p.date} 开仓点 ${price(p.price)}`" @click="selected={...p,kind:'开仓点'}" @keydown.enter="selected={...p,kind:'开仓点'}"/><title>{{p.date}} 建仓 {{price(p.price)}}</title></g>
          <g v-for="(p,i) in graph.sell" :key="'sell'+i"><rect :x="p.x-3" :y="p.y-3" width="6" height="6" class="sell-point" tabindex="0" role="button" :aria-label="`${p.date} 平仓点 ${price(p.price)}`" @click="selected={...p,kind:'平仓点'}" @keydown.enter="selected={...p,kind:'平仓点'}"/><title>{{p.date}} 清仓 {{price(p.price)}}</title></g>
          <g v-if="graph.forecast"><line v-for="(p,i) in [graph.buy.at(-1),graph.sell.at(-1)]" :key="'future'+i" :x1="p?.x" :y1="p?.y" :x2="graph.forecast.x" :y2="graph.forecast.y" :stroke="i?'#2e9e8f':'#1f5fa9'" stroke-dasharray="5 4" opacity=".6"/><text :x="graph.forecast.x" :y="graph.forecast.y-10" text-anchor="end">{{eta?.status==='ready' ? (data.holding?'预计清仓':'预计建仓') : (data.holding?'平仓点':'开仓点')}} {{price(graph.forecast.price)}}</text></g>
          <g v-if="!graph.forecast && graph.reference"><line x1="44" :x2="width-40" :y1="graph.reference.y" :y2="graph.reference.y" stroke="#2e9e8f" stroke-dasharray="2 4"/><text :x="width-40" :y="graph.reference.y-10" text-anchor="end">{{data.holding?'清仓目标参考':'建仓吸筹参考'}} {{price(graph.reference.price)}}</text></g>
          <g v-if="graph.current"><line x1="44" :y1="graph.current.y" :x2="width-40" :y2="graph.current.y" stroke="#8e8e93" stroke-dasharray="2 4"/><circle :cx="graph.current.x" :cy="graph.current.y" r="4" fill="#ff950e"/><text x="46" :y="Math.max(18,graph.current.y-8)">现价 {{price(data.current)}}</text></g>
          <text v-for="(t,i) in graph.ticks" :key="'tick'+i" :x="t.x" y="300" text-anchor="middle">{{t.date.slice(5)}}</text>
        </svg></div>
        <p v-if="selected" class="period-path__readout" aria-live="polite">{{selected.date}} · {{selected.kind}} {{price(selected.price)}} <button @click="selected=null" aria-label="清除点位读数">×</button></p>
        <p class="legend"><span class="buy">○ 建仓价（蓝）</span><span class="sell">□ 清仓价（绿）</span><span v-if="graph.forecast">┄ 虚线＝预计区间</span><span v-if="data.background.length">琥珀＝周持有 · 灰＝周空仓</span></p>
        <p class="period-path__note">两条线各自连接同类点，之间区域为价格空间。目标／吸筹来自 Canonical 通道；期货历史周期估算，不代表成交承诺或触发概率。</p>

      </template>
    </div>
  </section>
</template>
<style scoped>
.period-path{margin:8px 0;background:var(--gy-bg-panel);border:1px solid #ff950055;border-radius:8px;color:var(--gy-text-primary);min-width:0}.period-path__toggle{width:100%;display:flex;justify-content:space-between;gap:8px;padding:12px;border:0;background:transparent;color:inherit;cursor:pointer}.period-path__body{padding:0 12px 12px}.canvas{min-width:0}svg{width:100%;height:auto;display:block}svg text{font-size:11px;fill:var(--gy-text-primary)}.legend{display:flex;gap:14px;flex-wrap:wrap}.buy{color:#1f5fa9}.sell{color:#2e9e8f}.buy-line,.sell-line{fill:none;stroke-width:1.8}.buy-line{stroke:#1f5fa9}.sell-line{stroke:#2e9e8f}.buy-point{fill:var(--gy-bg-panel);stroke:#1f5fa9}.sell-point{fill:var(--gy-bg-panel);stroke:#2e9e8f}p,summary{font-size:12px;line-height:1.6}.limitation{color:#996000}
</style>

<style scoped>
.period-path__toggle { color:#b56d00; padding:10px 14px; font-size:13px; }
.period-path__toggle[aria-expanded="true"] { border-bottom:1px solid #ff950033; }
.period-path__body { padding:0 14px 12px; }
.period-path__summary { display:flex; flex-wrap:wrap; gap:4px 10px; margin:8px 0; color:#888; font-size:11px; }
.period-path__summary b { color:var(--gy-text-primary); font-weight:600; }
.period-path__estimate { max-width:720px; margin:8px auto 12px; padding:7px 10px; border-radius:7px; background:var(--gy-status-info-soft); font-size:12px; }
.period-path__estimate p { margin:0; }
.period-path__estimate strong { padding:2px 5px; border-radius:3px; background:var(--gy-status-warning-soft);color:var(--gy-status-warning); font-size:11px; }
.period-path__estimate-detail { color:#888; font-size:11px; }
.period-path__chart-caption,.period-path__note { color:#888; font-size:11px; margin:4px 0; }
.canvas svg { max-height:290px; }
svg text { fill:#888; font-size:10px; }
.buy-point,.sell-point { cursor:pointer; }
.buy-point:focus,.sell-point:focus { outline:2px solid #ff9500; }
.legend { border-top:1px solid #f1f1f4; padding-top:8px; margin:4px 0; color:#888; font-size:11px; gap:8px 14px; }
.period-path__readout { color:var(--gy-text-secondary); margin:0; }
.period-path__readout button { border:0; background:transparent; cursor:pointer; }
</style>
