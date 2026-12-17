<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { readArchivedLuyao, type FusionStudy, type StrategyProjection } from '@/api/strategyCenter'
import { diagnosticLabel } from '@/components/backtest/backtestDisplay'
import LuyaoResearchSamples from './LuyaoResearchSamples.vue'

const props = defineProps<{ study?: FusionStudy | null }>()
const stages = { A: 'BD 基准', B: '路遥机械基准', C: '加锚线筛选', D: '加止损定仓', E: '加 1R 保本', F: '完整融合' }
const directions = { BOTH: '双向', LONG: '仅多', SHORT: '仅空' }
const labels: Record<string, string> = { rb: '螺纹钢', ur: '尿素', i: '铁矿石', jm: '焦煤' }
const ticks = ref(1)
const stage = ref('F')
const product = ref('')
const direction = ref('BOTH')
const rows = computed(() => props.study?.items.filter(item =>
  item.slippage_ticks === ticks.value && (!stage.value || stage.value === item.stage)
    && (!direction.value || direction.value === item.direction)
    && (!product.value || product.value === item.product)) ?? [])
const money = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
function format(value?: string | null, unit = '') {
  return value != null && value !== '' && Number.isFinite(Number(value)) ? money.format(Number(value)) + unit : '—'
}
const archive = shallowRef<StrategyProjection>()
const controller = new AbortController()
const failed = ref(false)
const loading = ref(false)
async function loadArchive(event: Event) {
  if (!(event.target as HTMLDetailsElement).open || archive.value || loading.value) return
  failed.value = false
  loading.value = true
  try {
    const result = await readArchivedLuyao(controller.signal)
    if (result.status === 'UNAVAILABLE') failed.value = true
    else archive.value = result
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}
onScopeDispose(() => controller.abort())
</script>

<template>
  <section aria-label="BD 路遥分步对照">
    <h4>分品种表现与分步对照</h4>
    <template v-if="study">
      <p>{{ study.start }} 至 {{ study.end }} · 已见开发窗口 · 每品种独立 100 万元 · 金额单位为元。仅 F 组为完整融合策略。</p>
      <div class="filters">
        <label>方案
          <select v-model="stage">
            <option value="">全部对照</option>
            <option v-for="(name, key) in stages" :key="key" :value="key">{{ key }} · {{ name }}</option>
          </select>
        </label>
        <label>方向
          <select v-model="direction">
            <option value="">全部方向</option>
            <option v-for="(name, key) in directions" :key="key" :value="key">{{ name }}</option>
          </select>
        </label>
        <label>品种
          <select v-model="product">
            <option value="">全部品种</option>
            <option v-for="(name, key) in labels" :key="key" :value="key">{{ name }}</option>
          </select>
        </label>
        <label>单边滑点
          <select v-model.number="ticks"><option :value="1">1 跳</option><option :value="2">2 跳压力测试</option></select>
        </label>
      </div>
      <div v-if="rows.length" class="results">
        <table>
          <thead><tr><th>品种</th><th>方案</th><th>方向</th><th>净盈亏</th><th>净收益率</th><th>最大回撤</th><th>胜率</th>
            <th>交易数</th><th>手续费</th><th>核心仓净额</th><th>机动仓净额</th><th>回测记录</th></tr></thead>
          <tbody><tr v-for="row in rows" :key="[row.product, row.stage, row.direction, row.slippage_ticks].join('/')">
            <th>{{ labels[row.product] }} · {{ row.product.toUpperCase() }}</th>
            <td>{{ row.stage }} · {{ stages[row.stage] }}</td><td>{{ directions[row.direction] }}</td>
            <template v-if="row.status === 'COMPLETE'">
              <td :class="{ gain: Number(row.net_pnl) > 0, loss: Number(row.net_pnl) < 0 }">{{ format(row.net_pnl) }}</td><td>{{ format(row.return_pct, '%') }}</td>
              <td>{{ format(row.max_drawdown_pct, '%') }}</td><td>{{ format(row.win_rate_pct, '%') }}</td>
              <td>{{ row.trade_count ?? '—' }}</td><td>{{ format(row.fees) }}</td>
              <td>{{ format(row.core_net) }}</td><td>{{ format(row.tactical_net) }}</td>
            </template>
            <td v-else colspan="8" class="reason">受阻 · {{ row.contract }} {{ row.trading_day }} {{ row.reason ? diagnosticLabel(row.reason) : '缺少执行证据' }}</td>
            <td><RouterLink v-if="row.linked && row.run_id" :to="{ name: 'backtests', params: { runId: row.run_id } }">逐笔复盘</RouterLink>
              <code v-else-if="row.run_id">{{ row.run_id }}</code><span v-else>—</span></td>
          </tr></tbody>
        </table>
      </div>
      <p v-else>当前选择暂无归档结果。</p>
    </template>
    <p v-else>分步研究结果尚未载入。</p>
    <h4>原策略历史归档</h4>
    <div class="filters">
      <RouterLink :to="{ name: 'backtests', query: { view: 'workbench', strategy: 'bd_dual_tranche' } }">BD 双仓历史回测</RouterLink>
      <RouterLink :to="{ name: 'backtests', query: { view: 'workbench', strategy: 'luyao_mechanical' } }">路遥机械历史回测</RouterLink>
      <RouterLink :to="{ name: 'backtests', query: { view: 'luyao-blind' } }">路遥盲标回放</RouterLink>
      <RouterLink :to="{ name: 'backtests', query: { view: 'luyao-pair' } }">触发与收盘配对盲评</RouterLink>
    </div>
    <details @toggle="loadArchive">
      <summary>原路遥形态与分时研究样本</summary>
      <p v-if="failed" role="alert">原研究样本暂不可读，重新展开可重试。</p>
      <p v-if="loading">正在读取历史样本</p>
      <LuyaoResearchSamples v-if="archive" :samples="archive.samples ?? []"
        :intraday="archive.intraday_research" :archive="archive.blind_archive" />
    </details>
  </section>
</template>

<style scoped>
section { min-width: 0; }
h4, details { margin: 18px 0 8px; }
.filters { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin: 12px 0; }
.results { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { white-space: nowrap; padding: 9px 12px; border-bottom: 1px solid color-mix(in srgb, currentColor 14%, transparent); text-align: right; }
thead { background:var(--gy-table-header); }
.gain { color:var(--gy-up); }
.loss { color:var(--gy-down); }
th:first-child, .reason { text-align: left; }
.reason { white-space: normal; overflow-wrap: anywhere; }
summary, select { cursor: pointer; }
select { background:var(--gy-bg-canvas); border:1px solid var(--gy-border); padding:6px; color:inherit; border-radius:5px; }
code { display:block; max-width:18ch; white-space:normal; overflow-wrap:anywhere; }
</style>
