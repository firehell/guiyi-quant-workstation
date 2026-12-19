<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { readContractPreparation, type PreparationRow, type PreparationUnit } from '@/api/runtime'
import { useWorkstationRead } from '@/composables/useWorkstationRead'
import { MARKET_FREQUENCIES } from '@/types/market'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { orderPreparation, preparationStatus } from '@/utils/workstationHealth'

const props = defineProps<{ refreshRevision: number }>()
const { value: snapshot, state, refresh } = useWorkstationRead(readContractPreparation)
const summary = computed(() => snapshot.value?.current)
const showAll = ref(false)
const selected = ref('')
const ordered = computed(() => orderPreparation(snapshot.value?.rows ?? []))
const details = computed(() => {
  const row = ordered.value.find(item => item.contract === selected.value)
  return row ? MARKET_FREQUENCIES.map(frequency => ({ frequency, unit: row.units[frequency] })) : []
})
const gaps = computed(() => ordered.value.filter(row => Object.values(row.units)
  .some(unit => unit.status !== 'READY' && (unit.missing_bars ?? 0) > 0)).length)
const focus = computed(() => ordered.value.filter(row => preparationStatus(row) !== 'ready'
  || (row.previous && row.previous !== row.contract)))
const visible = computed(() => showAll.value ? ordered.value : focus.value)
watch(() => props.refreshRevision, () => { selected.value = ''; void refresh() })
const labels: Record<string, string> = {
  READY: '就绪', PENDING: '待检查', WAITING_LEASE: '等维护锁', INFLIGHT: '准备中', WAITING_SOURCE: '等来源',
  READBACK_REQUIRED: '待核验', WAITING_DEPENDENCY: '等依赖', BUDGET_EXCEEDED: '超预算',
  ADMISSION_TIME_EXCEEDED: '超时', PLAN: '生成计划', APPLY: '执行补齐', ADMISSION: '执行前检查',
  RESERVATION: '预留预算', READBACK: '读回', ready: '已就绪', pending: '准备中', blocked: '待处理',
}
function priceIssue(row: PreparationRow, frequency: string) {
  const daily = row.units['1d']
  if (daily?.status !== 'READBACK_REQUIRED' || daily.reason !== 'PRICE_UNAVAILABLE') return
  if (frequency === '1d') return '源价异常'
  if (frequency === '1w' && row.units['1w']?.status === 'WAITING_DEPENDENCY'
    && row.units['1w'].reason === 'PRIOR_ATTEMPT_UNRESOLVED') return '等日线核验'
}
function unitLabel(row: PreparationRow, frequency: string) {
  const status = row.units[frequency]?.status
  return priceIssue(row, frequency) ?? labels[status ?? ''] ?? status ?? '待确认'
}
function action(row: PreparationRow, frequency: string, unit: PreparationUnit) {
  if (priceIssue(row, frequency)) {
    return frequency === '1d'
      ? 'RQData 交易所日行情的价格不可用，待源端更正后重新核验'
      : '受影响的周缺少有效日线，暂不能生成完整周线'
  }
  if (unit.retry_at && ['PENDING', 'WAITING_SOURCE'].includes(unit.status)) return '下次检查 ' + formatBeijingInstant(unit.retry_at)
  if (unit.status === 'WAITING_DEPENDENCY') return '等待同源周期核验'
  if (unit.status === 'READBACK_REQUIRED') return '先核对已有分区和维护回执'
  if (unit.status === 'BUDGET_EXCEEDED') return '核对当日剩余额度'
  if (unit.status === 'ADMISSION_TIME_EXCEEDED') return '重新检查准备窗口'
  if (unit.status === 'WAITING_LEASE') return '等待其他维护结束'
  return unit.recovered_at ? '已核销' : ''
}
</script>

<template>
  <section class="ws-panel system-wide prep">
    <div class="system-panel-heading">
      <div>
        <h2>主力合约准备</h2>
        <p v-if="summary" class="ws-subtle">交易日 {{ summary.trading_day ?? '待确认' }} · 最近心跳 {{ formatBeijingInstant(snapshot?.as_of) }}</p>
      </div>
      <button v-if="ordered.length" type="button" class="ws-button" :aria-pressed="showAll"
        @click="showAll = !showAll">{{ showAll ? '只看异常和换月' : '查看全部 ' + ordered.length + ' 个合约' }}</button>
    </div>
    <p v-if="!summary" role="status" class="ws-subtle">{{ state === 'loading' ? '正在读取历史准备状态' : '暂未取得有效的主力历史准备快照' }} {{ snapshot?.error ?? '' }}</p>
    <template v-else>
      <dl class="prep-totals">
        <div><dt>主力已确认</dt><dd>{{ summary.confirmed }} / {{ snapshot?.operational_count }}</dd></div>
        <div><dt>换月</dt><dd>{{ summary.changed }}</dd></div>
        <div><dt>七周期就绪</dt><dd class="ws-good">{{ summary.ready }}</dd></div>
        <div><dt>计划有缺口</dt><dd>{{ gaps }}</dd></div>
        <div><dt>等待或补齐中</dt><dd>{{ summary.pending }}</dd></div>
        <div><dt>待处理</dt><dd :class="{ 'ws-attention': summary.blocked }">{{ summary.blocked }}</dd></div>
      </dl>
      <p v-if="snapshot?.waiting.length" class="ws-attention">主力或交易时段待确认 ·
        <span v-for="item in snapshot.waiting" :key="item.product">{{ item.product.toUpperCase() }} {{ item.reason }}　</span>
        <span v-if="snapshot.waiting_truncated">等</span>
      </p>
      <p v-if="!visible.length" class="ws-subtle">已确认范围内暂无待处理或换月合约。</p>
      <div v-else class="prep-scroll">
        <table>
          <thead><tr><th>品种</th><th>原主力</th><th>当前主力</th><th v-for="f in MARKET_FREQUENCIES" :key="f">{{ f }}</th><th>进度</th></tr></thead>
          <tbody v-for="row in visible" :key="row.contract">
            <tr>
              <th scope="row">{{ row.product.toUpperCase() }}</th>
              <td class="ws-subtle">{{ row.previous ?? '—' }}</td>
              <td>{{ row.contract }}</td>
              <td v-for="f in MARKET_FREQUENCIES" :key="f" :class="{ 'ws-good': row.units[f]?.status === 'READY',
                'ws-attention': ['READBACK_REQUIRED', 'BUDGET_EXCEEDED', 'ADMISSION_TIME_EXCEEDED'].includes(row.units[f]?.status ?? '') }">
                {{ unitLabel(row, f) }}
              </td>
              <td><button type="button" class="ws-button" :aria-expanded="selected === row.contract"
                :aria-label="'查看 ' + row.contract + ' 准备详情'" @click="selected = selected === row.contract ? '' : row.contract">
                {{ labels[preparationStatus(row)] }} {{ selected === row.contract ? '▴' : '▾' }}</button></td>
            </tr>
            <tr v-if="selected === row.contract"><td colspan="11" class="prep-detail">
              <p>历史截止 {{ row.through }} · 已核验 {{ Object.values(row.units).filter(unit => unit.status === 'READY').length }} / 7 周期 ·
                <RouterLink :to="{ name: 'system', hash: '#maintenance', query: { symbol: row.product, contract: row.contract, month: row.through.slice(0, 7) } }">查询维护回执</RouterLink>
              </p>
              <div v-for="{ frequency, unit } in details" :key="frequency" class="prep-unit">
                <strong>{{ frequency }}</strong>
                <template v-if="unit">
                  <span>{{ unitLabel(row, frequency) }} {{ labels[unit.stage ?? ''] ?? '' }}</span>
                  <span v-if="unit.validated_at">核验 {{ formatBeijingInstant(unit.validated_at) }}</span>
                  <span v-if="unit.checked_at">复查 {{ formatBeijingInstant(unit.checked_at) }}</span>
                  <span v-if="unit.missing_months?.length">计划缺 {{ unit.missing_bars?.toLocaleString() }} 根 · {{ unit.missing_months.join('、') }}</span>
                  <span v-if="unit.reason || unit.inspection_error" class="ws-attention">{{ unit.inspection_error ?? unit.reason }}</span>
                  <span>{{ action(row, frequency, unit) }}</span>
                  <span v-if="unit.receipt_sha256" :title="unit.receipt_sha256">回执 {{ unit.receipt_sha256.slice(0, 12) }}</span>
                </template>
              </div>
            </td></tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>

<style scoped>
.prep { min-width: 0; }
.prep-totals { display: flex; flex-wrap: wrap; gap: 1rem 2rem; margin: 1rem 0; }
.prep-totals dd { margin: .25rem 0 0; font-size: 1.15rem; font-weight: 600; font-variant-numeric: tabular-nums; }
.prep-scroll { overflow: auto; max-height: 32rem; }
.prep-scroll table { width: 100%; white-space: nowrap; font-size: .84rem; }
.prep-scroll :is(td, th) { padding: .55rem; text-align: left; }
.prep-scroll td.prep-detail { white-space: normal; padding: .75rem 1rem; background: #789acf0a; }
.prep-unit { display: flex; flex-wrap: wrap; gap: .25rem .85rem; padding: .32rem 0; overflow-wrap: anywhere; }
.prep-unit strong { width: 2.2rem; }
</style>
