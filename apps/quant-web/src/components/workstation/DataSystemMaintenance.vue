<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import type { RuntimeAfterMarketHealth } from '@/api/runtime'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { healthLabel } from '@/utils/workstationHealth'
import ContractPreparation from './ContractPreparation.vue'
import DataSystemContractMonth from './DataSystemContractMonth.vue'

const props = defineProps<{ archive?: RuntimeAfterMarketHealth; loading: boolean; refreshRevision: number }>()
const route = useRoute()
const current = computed(() => props.archive?.current_run)
const last = computed(() => props.archive?.last_run)
const origin = computed(() => {
  const { symbol, contract, trading_day, endpoint, endpoint_kind, live_coverage, live_search } = route.query
  if (typeof symbol !== 'string' || typeof contract !== 'string' || typeof trading_day !== 'string'
    || typeof endpoint !== 'string' || endpoint_kind !== 'minute') return
  return { symbol, contract, trading_day, endpoint, endpoint_kind, live_coverage, live_search }
})
const lastRunTargetsOrigin = computed(() => {
  const context = origin.value
  return !!context && last.value?.trading_day === context.trading_day
    && last.value.products?.includes(context.symbol)
})
const retainedRuns = computed(() => [props.archive?.retained_success, props.archive?.retained_failure]
  .filter(run => run != null))
</script>

<template>
  <div class="system-grid">
    <ContractPreparation :refresh-revision="refreshRevision" />
    <section v-if="origin" class="ws-panel system-wide">
      <h2>待核对端点</h2>
      <p>{{ origin.contract }} · 交易日 {{ origin.trading_day }} · 首缺 {{ formatBeijingInstant(origin.endpoint) }}</p>
      <p v-if="lastRunTargetsOrigin" class="ws-subtle">
        最近一次归档的任务范围包含该品种和交易日。任务结果为「{{ healthLabel(last?.status) }}」，端点覆盖以历史窗口核对为准。
      </p>
      <p v-else class="ws-subtle">当前快照暂无任务范围匹配该品种和交易日的最近归档记录。</p>
      <RouterLink :to="{ name: 'system', hash: '#quality', query: { ...origin, month: origin.trading_day.slice(0, 7), coverage_day: origin.trading_day, coverage_frequency: '1m' } }">返回历史窗口核对</RouterLink>
    </section>
    <section class="ws-panel system-wide">
      <h2>更新任务 · 盘后归档</h2>
      <p v-if="!archive" role="status">{{ loading ? '正在读取归档任务' : '归档任务读回不可用。' }}</p>
      <template v-else>
        <dl>
          <dt>调度状态</dt><dd>{{ healthLabel(archive.run_state) }}</dd>
          <dt>应归档交易日</dt><dd>{{ archive.expected_trading_day ?? '—' }}</dd>
          <dt>最近归档成功交易日</dt><dd>{{ archive.last_successful_trading_day ?? '—' }}</dd>
          <template v-if="archive.retained_archive">
            <dt>正式归档凭证</dt>
            <dd>{{ formatBeijingInstant(archive.retained_archive.finished_at) }} · {{ archive.retained_archive.product_count }} 个品种</dd>
          </template>
          <template v-if="archive.error_type"><dt>任务诊断</dt><dd><code>{{ archive.error_type }}</code></dd></template>
        </dl>
        <div v-if="current" class="system-fact">
          <h3>最近记录的进度 · {{ current.scheduled_date }}</h3>
          <dl>
            <dt>尝试次数</dt><dd>{{ current.attempt ?? '—' }}</dd>
            <dt>最后记录的阶段</dt><dd><code>{{ current.stage ?? '—' }}</code></dd>
            <dt>最后记录的品种</dt><dd>{{ current.current_symbol?.toUpperCase() ?? '—' }}</dd>
            <dt>任务范围</dt><dd>{{ current.products?.map(item => item.toUpperCase()).join('、') || '—' }}</dd>
            <dt>更新时间（北京）</dt><dd>{{ formatBeijingInstant(current.updated_at ?? current.started_at) }}</dd>
            <dt v-if="current.retry_at">计划重试（北京）</dt><dd v-if="current.retry_at">{{ formatBeijingInstant(current.retry_at) }}</dd>
            <template v-for="(count, key) in current.counters" :key="key"><dt><code>{{ key }}</code></dt><dd>{{ count.completed }} / {{ count.total ?? '—' }}</dd></template>
          </dl>
        </div>
        <p v-else class="ws-subtle">暂无归档进度记录。</p>
      </template>
    </section>
    <section class="ws-panel system-wide">
      <h2>任务结果与历史凭证</h2>
      <template v-if="last">
        <dl>
          <dt>最近一次归档</dt><dd>{{ last.trading_day }} · {{ healthLabel(last.status) }}</dd>
          <dt>任务范围</dt><dd>{{ last.products?.map(item => item.toUpperCase()).join('、') || '—' }}</dd>
          <dt>尝试次数</dt><dd>{{ last.attempts ?? '—' }}</dd>
          <dt>开始时刻（北京）</dt><dd>{{ formatBeijingInstant(last.started_at) }}</dd>
          <dt>结束时刻（北京）</dt><dd>{{ formatBeijingInstant(last.finished_at) }}</dd>
          <template v-if="last.error_code"><dt>失败代码</dt><dd class="ws-attention"><code>{{ last.error_code }}</code></dd></template>
        </dl>
      </template>
      <p v-else class="ws-subtle">暂无最近一次归档记录。</p>
      <p v-if="archive?.last_interruption">最近中断 · {{ archive.last_interruption.trading_day }} · {{ archive.last_interruption.reconciliation_verified ? '已核对快照' : '快照待核验' }}</p>
      <details v-for="run in retainedRuns" :key="run.source_status_sha256">
        <summary>{{ run.trading_day }} · {{ healthLabel(run.source_run_status) }} · 留存凭证</summary>
        <dl>
          <dt>源 Commit</dt><dd><code>{{ run.source_commit }}</code></dd>
          <dt>状态文件 SHA-256</dt><dd><code>{{ run.source_status_sha256 }}</code></dd>
          <dt>留存时刻（北京）</dt><dd>{{ formatBeijingInstant(run.retained_at) }}</dd>
          <template v-if="run.error_code"><dt>诊断代码</dt><dd><code>{{ run.error_code }}</code></dd></template>
        </dl>
      </details>
    </section>
    <DataSystemContractMonth view="maintenance" :refresh-revision="refreshRevision" />
  </div>
</template>
