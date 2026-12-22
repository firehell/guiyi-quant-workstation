<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from 'vue'
import request from '@/api/request'

const studies = {
  extension: '共享资金延伸', capital: '手数与限开', universe: '火天 A 成分',
  factors: '因子过滤', dated: '唐奇安补证',
}
const windows = {
  extension: '2026-04-01 至 12-02 · 165 日独立空仓启动，不能拼接前段。30% 组两档均拒绝全部 16 次焦煤开仓申请。',
  capital: '2023-12-04 至 2026-03-31 · 561 日。焦煤通过原四手资格检查后再缩量。限额只在开仓前检查。',
  universe: '2023-12-04 至 2026-12-02 · 726 日。最多同时六个品种。增加 PP 的优势集中在少数交易。',
  factors: '包含 8 个已见对照 Run。焦煤 783 日，其他 726 日。铁矿石与焦煤独立账户本金各 100 万，火天 A 为 20 万。仅在同组内比较。',
  dated: '2026-11-16 至 12-01 · 12 日。少量成交仅用于确认可复算。',
}
type Study = keyof typeof studies
type Row = Record<string, string>
type Grid = { strategy: string; product: string; current: string; reason: string; ticks: string }
type Report = Record<Study, Row[]> & { coverage: Grid[] }
const report = ref<Report>()
const error = ref(false)
const study = ref<Study>('extension')
const tick = ref('1')
const strategies = { htdy: '火天大有', subing: '苏冰 V5（已归档）', donchian: '唐奇安' }
const coverage = computed(() => Object.entries(strategies).map(([id, name]) => {
  const rows = report.value?.coverage.filter(r => r.strategy === id) ?? []
  return { name, total: rows.length, done: rows.filter(r => r.current === 'COMPLETED').length,
    gaps: rows.filter(r => r.current !== 'COMPLETED' && r.ticks === tick.value) }
}))
const rows = computed(() => report.value?.[study.value].filter(r => (r.tick ?? r.ticks) === tick.value) ?? [])
const gates: Row = { base: '基准', atr: 'ATR14', efficiency: '路径效率', width: '通道宽度', stddev: '标准差', volume: '量比', channel20: '区间位置', ur_volume: '尿素量比' }
function label(r: Row) {
  if (r.case) return r.case === 'A' ? '原六品种' : r.case.replace('drop_', '剔除 ').replace('add_', '增加 ').replace('both', 'PP + MA').toUpperCase()
  if (r.gate) return r.group + ' · ' + (gates[r.gate] ?? r.gate)
  if (r.product) return r.product.toUpperCase()
  return (r.lots ?? '4') + ' 手 · ' + (r.group === 'both' || r.cap === '100' ? '不限开' : (r.cap ?? '30') + '% 限开')
}
const fmt = (v?: string, suffix = '') => v ? Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + suffix : '—'
const abort = new AbortController()
onScopeDispose(() => abort.abort())
onMounted(async () => {
  try { report.value = await request.get<unknown, Report>('/statistics-research/product-matrix/sprint8', { signal: abort.signal }) }
  catch { if (!abort.signal.aborted) error.value = true }
})
</script>

<template>
  <p v-if="error" role="status">第八批原件缺失或未通过核验。</p>
  <p v-else-if="!report">正在核验回测结果…</p>
  <section v-else class="research-stack" aria-label="第八批历史复核">
    <h3>43 品种 · 164 / 258 格完成 · 本批补证 10 格</h3>
    <p class="research-muted">沿用原矩阵窗口。下列补证单独展示，原矩阵保留当时结果。已见历史不作为新增样本外验证。</p>
    <details v-for="item in coverage" :key="item.name">
      <summary>{{ item.name }} · 双档完成 {{ item.done }} / {{ item.total }} · 查看所选成本档缺口</summary>
      <p v-for="r in item.gaps" :key="r.product">{{ r.product }} · {{ r.reason }}</p>
    </details>
    <div class="research-subnav">
      <label>实验 <select v-model="study"><option v-for="(name, id) in studies" :key="id" :value="id">{{ name }}</option></select></label>
      <label>单边滑点 <select v-model="tick"><option value="1">1 跳</option><option value="2">2 跳</option></select></label>
    </div>
    <p>{{ windows[study] }}</p>
    <div class="research-table-wrap">
      <table class="research-table" aria-label="第八批回测账户">
        <thead><tr><th>场景</th><th>净损益</th><th>日结最大回撤</th><th>成交</th>
          <template v-if="study === 'extension' || study === 'capital'"><th>火天净额</th><th>焦煤净额</th><th>保证金峰值</th><th>拒绝</th></template>
          <template v-if="study === 'factors' || study === 'universe'"><th>净增量</th><th>领先段数</th></template>
          <th>回测原件 ID</th></tr></thead>
        <tbody><tr v-for="r in rows" :key="r.run_id">
          <th scope="row">{{ label(r) }}</th><td>{{ fmt(r.net) }}</td><td>{{ fmt(r.dd_pct, '%') }}</td><td>{{ r.fills }}</td>
          <template v-if="study === 'extension' || study === 'capital'"><td>{{ fmt(r.ht_net) }}</td><td>{{ fmt(r.jm_net) }}</td><td>{{ fmt(r.peak_margin_pct, '%') }}</td><td>{{ r.rejected }}</td></template>
          <template v-if="study === 'factors' || study === 'universe'"><td>{{ fmt(r.delta) }}</td><td>{{ r.improved_folds || r.positive_folds || '—' }}</td></template>
          <td><details><summary>{{ r.run_id?.slice(0, 10) }}…</summary><code>{{ r.run_id }}</code></details></td>
        </tr></tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
summary { cursor: pointer; }
code { display: block; width: 18ch; overflow-wrap: anywhere; white-space: normal; }
select { color: inherit; background: var(--gy-bg-panel); border: 1px solid var(--gy-border); padding: 5px; }
</style>
