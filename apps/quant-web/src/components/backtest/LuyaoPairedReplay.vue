<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { listPairs, readPair, type PairStudy, type PairSummary,
  type Stage, type Condition, type Transition, type PairPacket } from '@/api/luyaoPair'
import type { Reviewer } from '@/api/luyaoBlind'
import { diagnosticCode } from '@/api/backtestCenter'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import BacktestChart from './BacktestChart.vue'

const route = useRoute()
const id = computed(() => typeof route.query.study === 'string' ? route.query.study : '')
const link = (study?: string) => ({name:'backtests', query:{view:'luyao-pair',study}})
const study = shallowRef<PairStudy>()
const list = ref<PairSummary[]>([])
const error = ref(''), loading = ref(false)
const caseId = ref('')
const chartStage = ref<Stage>('trigger'), freq = ref<'bars'|'minute_bars'|'daily'>('bars')
const revealed = computed(() => study.value?.status === 'REVEALED')
const routes = { ANCHOR: '有锚线', ABSOLUTE_REVERSAL: '分时反转' }
const directions = { LONG:'多', SHORT:'空', NEUTRAL:'中性' }
const states = { TRIGGER:'触发当根盲评', CLOSE_PENDING:'触发判断已锁定，收盘行情待载入', CLOSE:'收盘盲评', REVEALED:'两阶段已揭盲' }
const conditions: Record<Condition,string> = {direction:'方向',structure:'结构有效',trigger_valid:'触发有效',liquidity:'持仓量',stop:'失效距离',space:'对侧空间'}
const transitions: Record<Transition,string> = {take_to_skip:'做 → 放弃',take_to_take:'做 → 做',skip_to_take:'放弃 → 做',skip_to_skip:'均放弃'}
const reviewers = ['A','B'] as const
const yesNo = (v?: boolean | null) => v === true ? '通过' : v === false ? '未通过' : '未知'
const text = (v?: string | null) => v ?? '—'
const packets = computed((): PairPacket[] => revealed.value ? (study.value?.cases ?? []).map(c=>c[chartStage.value]) : study.value?.packets ?? [])
const packet = computed(() => packets.value.find(p=>p.case_id===caseId.value))
const selected = computed(() => study.value?.result?.cases.find(c=>c.case_id===caseId.value))
const candles = computed(() => ({kind:'blind' as const,bars:packet.value?.[freq.value] ?? []}))
const locked = (s: Stage) => Object.keys(study.value?.locks?.[s] ?? {}).join('、') || '无'
const pressureLines = computed(() => {
  const grouped = new Map<number,string[]>()
  function add(source:string, value?:string|null) {
    if (!value || !validPx(value)) return
    const price = Number(value)
    if (!Number.isFinite(price)) return
    grouped.set(price, [...grouped.get(price) ?? [], source])
  }
  if (revealed.value) {
    const s = chartStage.value
    const comparison = selected.value?.pressure_comparison?.[s]
    for (const r of reviewers) add(r, comparison?.reviewers[r].pressure ?? label(s,r)?.pressure)
    add('引擎', comparison?.engine.pressure)
    add('近端候选', comparison?.candidate.pressure)
  }
  return [...grouped].map(([price,sources]) => ({price, label:sources.join('／')}))
})
function apply(s: PairStudy) {
  study.value=s
  if (!packets.value.some(p=>p.case_id===caseId.value)) caseId.value=packets.value[0]?.case_id ?? ''
  freq.value='bars'
}
watch(id, async (target,_,clean) => {
  const abort=new AbortController(); clean(()=>abort.abort())
  study.value=undefined; error.value=''; list.value=[]; loading.value=true; caseId.value=''; chartStage.value='trigger'
  try {
    if (target) { const value=await readPair(target,abort.signal); if(!abort.signal.aborted)apply(value) }
    else { const data=await listPairs(abort.signal); if(!abort.signal.aborted)list.value=data.items }
  } catch(e){ if(!abort.signal.aborted)error.value=diagnosticCode(e) ?? '读取配对批次失败' }
  finally { if(!abort.signal.aborted)loading.value=false }
},{immediate:true})
const validPx=(x:string)=>!x || /^\d+(\.\d{1,8})?$/.test(x)&&Number(x)>0
function label(s: Stage,r:Reviewer) {return study.value?.labels?.[s]?.[r].find(l=>l.case_id===caseId.value)}
</script>

<template>
  <section class="bt-panel" aria-label="路遥双时点盲评">
    <h2>路遥双时点盲评</h2>
    <p class="bt-note">历史研究归档 · 只读</p>
    <RouterLink v-if="id" :to="link()">返回配对批次</RouterLink>
    <p v-if="loading">正在读取批次…</p>
    <p v-if="error" role="alert" class="bt-alert">{{ error }}</p>
    <template v-if="!id">
      <p>每个机会先在触发 K 线完成时判断。两份判断锁定后，再看同一交易日的收盘行情。</p>
      <p v-if="!list.length && !loading && !error">暂无归档批次。</p>
      <table v-if="list.length" class="bt-table"><thead><tr><th>批次</th><th>创建时间（北京）</th><th>窗口</th><th>阶段</th></tr></thead>
        <tbody><tr v-for="s in list" :key="s.study_id"><td><RouterLink :to="link(s.study_id)">{{ s.study_id }}</RouterLink></td>
          <td>{{ formatBeijingInstant(s.created_at) }}</td><td>{{ s.case_count }}</td><td>{{ states[s.status] }}</td></tr></tbody></table>
    </template>
    <template v-if="study">
      <p>{{ states[study.status] }} · {{ study.case_count }} 个机会 · 触发已锁 {{ locked('trigger') }} · 收盘已锁 {{ locked('close') }}</p>
      <div v-if="revealed && study.result" class="bt-table-scroll">
        <table class="bt-table"><caption>触发至收盘的判断变化</caption><thead><tr><th>路线</th><th>机会</th><th>评者</th><th v-for="name in transitions" :key="name">{{ name }}</th><th>两人均做转放弃</th></tr></thead>
          <tbody v-for="(group,key) in study.result.routes" :key="key"><tr v-for="r in reviewers" :key="r"><th>{{ routes[key] }}</th><td>{{ group.cases }}</td><td>{{ r }}</td>
            <td v-for="(_,k) in transitions" :key="k">{{ group.reviewers[r][k] }}</td><td>{{ group.joint_take_to_skip }}</td></tr></tbody></table>
      </div>
      <template v-if="packet">
        <div class="bt-filters">
          <label>回放机会<select v-model="caseId"><option v-for="p in packets" :key="p.case_id">{{ p.case_id }}</option></select></label>
          <label v-if="revealed">观察时点<select v-model="chartStage"><option value="trigger">触发当根</option><option value="close">收盘时</option></select></label>
          <label>行情周期<select v-model="freq"><option value="bars">30 分钟</option><option v-if="packet.minute_bars?.length" value="minute_bars">1 分钟</option><option value="daily">日线</option></select></label>
        </div>
        <p>{{ routes[packet.route] }} · 机会方向 {{ directions[packet.direction] }} · 当前价 {{ packet.current }} · 持仓量 {{ packet.minute_bars?.at(-1)?.oi ?? '—' }}</p>
        <p v-if="packet.direction !== 'NEUTRAL'">1R 距离 {{ text(packet.risk_distance[packet.direction]) }} · 2R 所需 {{ text(packet.reward_distance[packet.direction]) }} · 最小跳动 {{ packet.tick }}</p>
        <BacktestChart v-if="candles.bars.length" label="当前时点匿名行情" :series="candles" :blind-levels="pressureLines" />
        <details class="bt-evidence"><summary>当前时点可见的价量与形态</summary>
          <p v-for="o in packet.observations" :key="o.i+o.kind+o.trigger">30m 第 {{ o.i }} 根 · {{ o.kind }} · {{ o.trigger }} · {{ o.level }}</p>
          <p v-for="f in packet.flow_observations" :key="f.i">1m 第 {{ f.i }} 根 · {{ f.side }} · 收 {{ f.close }} · 量 {{ f.volume }} · 增减仓 {{ f.oi_change }}</p>
          <div class="bt-table-scroll"><table class="bt-table"><thead><tr><th>序号</th><th>开</th><th>高</th><th>低</th><th>收</th><th>量</th><th>持仓量</th></tr></thead>
            <tbody><tr v-for="b in candles.bars" :key="b.i"><td>{{ b.i }}</td><td>{{ b.o }}</td><td>{{ b.h }}</td><td>{{ b.l }}</td><td>{{ b.c }}</td><td>{{ b.v }}</td><td>{{ b.oi }}</td></tr></tbody></table></div>
        </details>
        <section v-if="revealed && selected" aria-label="逐例条件变化">
          <h3>{{ selected.contract }} · {{ routes[selected.route] }}</h3>
          <p>触发 {{ formatBeijingInstant(selected.trigger_at) }} · 收盘 {{ formatBeijingInstant(selected.cutoff) }}</p>
          <section v-if="selected.pressure_comparison" aria-label="压力位对照" class="bt-table-scroll">
            <h4>压力位对照</h4>
            <p>价差按（评者标价 − 引擎标价）÷ 最小跳动计算。空间按原机会方向计算，达到 2R 即通过。</p>
            <table v-for="s in (['trigger','close'] as const)" :key="s" class="bt-table">
              <caption>{{ s==='trigger'?'触发当根':'收盘重评' }} · 参考价 {{ selected.pressure_comparison[s].reference }} · 2R 所需 {{ text(selected.pressure_comparison[s].required_space) }} · 最小跳动 {{ selected.pressure_comparison[s].tick }}</caption>
              <thead><tr><th>来源</th><th>阻挡价</th><th>顺向空间</th><th>2R</th><th>与引擎价差（跳）</th><th>是否做</th></tr></thead>
              <tbody>
                <tr v-for="k in (['engine','candidate'] as const)" :key="k"><th>{{ k==='engine'?'引擎确认枢轴':'近端阻挡候选' }}</th>
                  <td>{{ text(selected.pressure_comparison[s][k].pressure) }}</td><td>{{ text(selected.pressure_comparison[s][k].distance) }}</td>
                  <td>{{ yesNo(selected.pressure_comparison[s][k].passes_2r) }}</td><td>—</td><td>—</td></tr>
                <tr v-for="r in reviewers" :key="r"><th>评者 {{ r }}</th><td>{{ text(selected.pressure_comparison[s].reviewers[r].pressure) }}</td>
                  <td>{{ text(selected.pressure_comparison[s].reviewers[r].distance) }}</td><td>{{ yesNo(selected.pressure_comparison[s].reviewers[r].passes_2r) }}</td>
                  <td>{{ text(selected.pressure_comparison[s].reviewers[r].price_delta_ticks) }}</td><td>{{ selected.pressure_comparison[s].reviewers[r].take?'做':'放弃' }}</td></tr>
              </tbody>
            </table>
          </section>
          <section v-for="r in reviewers" :key="r" class="bt-evidence">
            <h4>评者 {{ r }} · {{ transitions[selected.reviews[r].transition] }}</h4>
            <p>触发判断 · {{ label('trigger',r)?.direction }} · {{ selected.reviews[r].trigger_reason }}</p>
            <p>收盘判断 · {{ label('close',r)?.direction }} · {{ selected.reviews[r].close_reason }}</p>
            <p>变化条件：{{ selected.reviews[r].changes.map(change=>conditions[change.condition]).join('、') || '各项通过状态相同' }}</p>
            <p>沿用标线列保留触发时的失效位与阻挡，按收盘价和收盘风险预算重新计算。结构与触发有效性由评者分别判断。</p>
            <table class="bt-table"><thead><tr><th>条件</th><th>触发当根</th><th>收盘重评</th><th>收盘沿用触发标线</th></tr></thead><tbody>
              <tr v-for="(name,k) in conditions" :key="k"><th>{{ name }}</th>
                <td v-for="s in (['trigger','close','frozen_levels_at_close'] as const)" :key="s">{{ s==='frozen_levels_at_close' && !['space','stop'].includes(k) ? '—' : yesNo(selected.reviews[r][s].checks[k]) }}</td></tr>
              <tr v-for="(name,k) in {reference:'参考价',open_interest:'持仓量',stop_distance:'至失效位',risk_budget:'1R 预算距离',remaining_space:'至顺向阻挡',required_space:'2R 所需距离'}" :key="k">
                <th>{{ name }}</th><td v-for="s in (['trigger','close','frozen_levels_at_close'] as const)" :key="s">{{ text(selected.reviews[r][s][k]) }}</td></tr>
              <tr v-for="(name,k) in {anchor:'锚定线',invalidation:'失效位',pressure:'顺向阻挡'}" :key="k"><th>{{ name }}</th><td>{{ text(label('trigger',r)?.[k]) }}</td><td>{{ text(label('close',r)?.[k]) }}</td><td>{{ text(label('trigger',r)?.[k]) }}</td></tr>
            </tbody></table>
          </section>
        </section>
      </template>
    </template>
  </section>
</template>
