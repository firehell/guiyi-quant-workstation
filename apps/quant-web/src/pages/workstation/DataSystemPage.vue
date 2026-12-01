<script setup lang="ts">
import { computed, nextTick, watch } from 'vue'
import { useRoute } from 'vue-router'
import request from '@/api/request'
import ContractHourCoverage from '@/components/workstation/ContractHourCoverage.vue'
import { readWorkstationHealth } from '@/api/runtime'
import { getMarketProductDirectory } from '@/api/market'
import { readStrategies } from '@/api/strategyCenter'
import { useWorkstationRead } from '@/composables/useWorkstationRead'
import { systemOperationsVersion, coverageWindowLink, componentRows, healthLabel, marketGapGroups, needsAttention } from '@/utils/workstationHealth'
import { marketCenterVersion } from '@/utils/workstationRoutes'
import { workstationUiVersion } from '@/utils/workstationNavigation'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const { value: health, state: healthState, refresh: refreshHealth } = useWorkstationRead(readWorkstationHealth)
const { value: api, state: apiState, refresh: refreshApi } = useWorkstationRead(signal =>
  request.get<unknown, { version: string; status: string; preview?: boolean }>('/api/health', { signal }))
const { value: directory, state: directoryState, refresh: refreshDirectory } = useWorkstationRead(getMarketProductDirectory)
const { value: strategies, state: strategyState, refresh: refreshStrategies } = useWorkstationRead(readStrategies)
const dependencies = computed(() => componentRows(health.value).filter(row => row.key === 'db' || row.key === 'redis'))
const live = computed(() => health.value?.components.live_market)
const archive = computed(() => health.value?.components.after_market)
const audit = computed(() => health.value?.components.weekly_audit)
const referenceStage = computed(() => health.value?.components.reference_worker?.receipt_stage)
const coverage = computed(() => Object.entries(live.value?.coverage ?? {}).sort(([a], [b]) => a.localeCompare(b)))
const gaps = computed(() => marketGapGroups(health.value))
const appVersion = import.meta.env.VITE_APP_VERSION
const serviceNames: Record<string, string> = {
  api: 'Quant API', web: '工作台 Web', 'market-feed': 'Market Feed', live_market: '盘中行情 Runtime',
  after_market: '盘后归档', reference_worker: '策略参考计算',
  late_provider_recovery: '延迟行情恢复', weekly_audit: '历史质量审计',
  'home-projection': '首页行情投影', 'log-rotate': '日志轮转',
}
const diagnosticLabels: Record<string, string> = {
  runtime_binding_registry_invalid: '服务绑定无法读取或校验失败',
  runtime_binding_registry_drift: '读取期间服务绑定发生变化',
  runtime_identity_unavailable: '服务身份待核验',
  runtime_identity_mismatch: '已加载服务与部署身份不一致',
  live_heartbeat_stale: '盘中行情心跳已过期',
  market_feed_heartbeat_stale: '行情接收心跳已过期',
  market_feed_heartbeat_missing: '缺少行情接收心跳',
  market_feed_heartbeat_unavailable: '行情接收心跳不可读',
  market_feed_heartbeat_identity_mismatch: '行情接收心跳与部署身份不一致',
  market_feed_input_unavailable: '行情接收报告数据源不可用',
  reference_owner_proof_stale: '策略参考计算心跳已过期',
  after_market_run_missed: '应执行的盘后归档缺少完成记录',
}
const services = computed(() => {
  const snapshot = health.value
  if (!snapshot) return []
  const identities = snapshot.runtime_identity?.services ?? {}
  const facts = { ...snapshot.components, 'market-feed': snapshot.components.market_feed }
  const serviceIds = [...new Set([
    ...Object.keys(identities),
    ...Object.keys(serviceNames).filter(id => facts[id as keyof typeof facts] != null),
  ])]
  return serviceIds.map(id => {
    const identity = identities[id]
    const fact = facts[id as keyof typeof facts]
    const diagnostics = [identity?.error_type, fact?.error_type]
    if (id === 'after_market') diagnostics.push(archive.value?.last_run?.error_code)
    let process = '待核验'
    if (identity?.status === 'disabled') process = '已停用'
    else if (identity?.process_state === 'idle') process = '等待调度'
    else if (identity?.process_state === 'unloaded') process = '未加载'
    else if (identity?.process_state === 'running' || identity?.loaded_pid) process = '运行中'
    return {
      id, title: serviceNames[id] ?? id, identity, process,
      business: identity?.status === 'disabled' ? 'disabled' : fact?.status,
      heartbeatAt: fact && 'last_heartbeat_at' in fact ? fact.last_heartbeat_at : null,
      diagnostics: [...new Set(diagnostics.filter((code): code is string => !!code))],
    }
  })
})
const attentionCount = computed(() => services.value.filter(row => needsAttention(row.identity?.status)
  || (row.business && needsAttention(row.business))).length)
const route = useRoute()
watch([() => route.hash, healthState], async ([hash]) => {
  if (!['#versions', '#quality', '#runtime'].includes(hash)) return
  await nextTick()
  document.getElementById(hash.slice(1))?.scrollIntoView({ block: 'start' })
}, { immediate: true })
function refresh() {
  void refreshHealth()
  void refreshApi()
  void refreshDirectory()
  void refreshStrategies()
}
function sourceState(state: string) { return state === 'error' ? '读取失败' : state === 'loading' ? '正在读取' : '暂无读回' }
</script>

<template>
  <main class="ws-system">
    <header class="ws-heading">
      <h1>系统状态</h1>
      <div class="ws-actions"><span class="ws-subtle">正式工作站<span v-if="api"> · v{{ api.version }}</span><span v-if="health"> · {{ formatBeijingInstant(health.generated_at) }}</span></span><button class="ws-button" type="button" @click="refresh">刷新读回</button></div>
    </header>
    <div class="ws-metrics" aria-label="系统摘要">
      <div><small>Runtime 健康</small><strong :class="{ 'ws-attention': healthState === 'error' || (health && needsAttention(health.status)) }">{{ health ? healthLabel(health.status) : healthState === 'error' ? '快照不可用' : '正在读取' }}</strong></div>
      <div><small>服务部署身份</small><strong>{{ health?.runtime_identity ? healthLabel(health.runtime_identity.status) : '待核验' }}</strong></div>
      <div><small>需关注服务</small><strong>{{ health ? attentionCount : '—' }}</strong></div>
    </div>
    <div class="system-grid">
      <section id="runtime" class="ws-panel system-wide">
        <h2>服务运行情况</h2>
        <p v-if="!health" :role="healthState === 'error' ? 'alert' : 'status'">{{ healthState === 'error' ? '正式 Runtime 状态来源不可用' : '正在读取 Runtime 快照' }}</p>
        <p v-else-if="!services.length" class="ws-subtle">服务状态待核验。</p>
        <div v-else class="service-table">
          <table aria-label="服务运行情况">
            <thead><tr><th>服务</th><th>进程状态</th><th>PID</th><th>业务健康</th><th>最近心跳</th><th>部署身份与诊断</th></tr></thead>
            <tbody>
              <tr v-for="row in services" :key="row.id">
                <th scope="row">{{ row.title }}</th>
                <td>{{ row.process }}</td>
                <td>{{ row.identity?.loaded_pid ?? '—' }}</td>
                <td :class="{ 'ws-attention': !!row.business && needsAttention(row.business), 'ws-good': row.business === 'ok' }">{{ row.id === 'reference_worker' && referenceStage === 'waiting_archive' ? '等待归档凭证' : row.business ? healthLabel(row.business) : '业务待核验' }}</td>
                <td>{{ formatBeijingInstant(row.heartbeatAt) }}</td>
                <td>
                  <details class="service-detail">
                    <summary :aria-label="row.title + ' 部署身份与诊断'">
                      {{ row.identity ? healthLabel(row.identity.status) : '待核验' }}
                      <code v-if="row.diagnostics.length">{{ row.diagnostics[0] }}</code>
                    </summary>
                    <dl>
                      <dt>Tag</dt><dd><code>{{ row.identity?.runtime_tag ?? '—' }}</code></dd>
                      <dt>Commit</dt><dd><code>{{ row.identity?.runtime_commit ?? '—' }}</code></dd>
                      <dt>Generation</dt><dd>{{ row.identity?.runtime_generation ?? '—' }}</dd>
                      <template v-if="row.id === 'after_market' && archive?.last_run">
                        <dt>最近归档</dt><dd>{{ archive.last_run.trading_day }} · {{ healthLabel(archive.last_run.status) }}</dd>
                        <dt>归档结束</dt><dd>{{ formatBeijingInstant(archive.last_run.finished_at) }}</dd>
                      </template>
                    </dl>
                    <ul v-if="row.diagnostics.length" class="diagnostics">
                      <li v-for="code in row.diagnostics" :key="code"><code>{{ code }}</code><span v-if="diagnosticLabels[code]"> · {{ diagnosticLabels[code] }}</span></li>
                    </ul>
                  </details>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section class="ws-panel">
        <h2>依赖状态</h2>
        <p v-if="!health" class="ws-subtle">{{ sourceState(healthState) }}</p>
        <table v-else><thead><tr><th>依赖</th><th>状态</th><th>诊断</th></tr></thead><tbody>
          <tr v-for="row in dependencies" :key="row.key"><th scope="row">{{ row.title }}</th>
            <td :class="{ 'ws-attention': needsAttention(row.status), 'ws-good': row.status === 'ok' }">{{ healthLabel(row.status) }}</td>
            <td><code>{{ row.diagnostic ?? '—' }}</code></td></tr>
        </tbody></table>
      </section>
      <section id="quality" class="ws-panel">
        <h2>行情与数据质量</h2>
        <ContractHourCoverage />
        <dl><dt>品种目录</dt><dd>{{ directory ? directory.items.length + ' 个品种' : sourceState(directoryState) }}</dd>
          <dt>已订阅 / 运行范围</dt><dd>{{ live?.subscribed_count ?? '—' }} / {{ live?.operational_count ?? '—' }}</dd>
          <dt>盘中覆盖</dt><dd>{{ healthLabel(live?.coverage_state) }}</dd>
          <dt>最新完成分钟</dt><dd>{{ formatBeijingInstant(live?.last_bar_at) }}</dd>
          <template v-if="gaps.length"><dt>本交易日首个缺口</dt><dd><ul><li v-for="[at, count] in gaps" :key="at">{{ formatBeijingInstant(at) }} · {{ count }} 个品种</li></ul></dd></template>
          <dt>盘后归档</dt><dd>{{ healthLabel(archive?.run_state) }} · 应归档 {{ archive?.expected_trading_day ?? '—' }}</dd>
          <dt>最近归档成功交易日</dt><dd>{{ archive?.last_successful_trading_day ?? '—' }}</dd>
          <dt>最近一次归档</dt><dd>{{ archive?.last_run?.trading_day ?? '—' }} · {{ healthLabel(archive?.last_run?.status) }}</dd>
          <dt>全历史审计</dt><dd>{{ healthLabel(audit?.status) }} · 截至 {{ audit?.through ?? '—' }}</dd>
          <dt>审计问题数</dt><dd>{{ audit?.finding_count ?? '—' }}</dd>
        </dl>
        <details v-if="coverage.length"><summary>按品种查看覆盖（{{ coverage.length }}）</summary>
          <div class="system-scroll"><table><thead><tr><th>品种</th><th>状态</th><th>首个缺失 Bar</th></tr></thead><tbody>
            <tr v-for="[product, fact] in coverage" :key="product"><th>{{ product.toUpperCase() }}</th>
              <td>{{ healthLabel(fact.state) }}</td><td><RouterLink v-if="coverageWindowLink(product, fact)" :to="coverageWindowLink(product, fact)!">{{ formatBeijingInstant(fact.first_missing_bar_end) }} · 核对历史窗口</RouterLink><template v-else>{{ formatBeijingInstant(fact.first_missing_bar_end) }}<small v-if="fact.first_missing_bar_end"> · 交易日或合约待核验</small></template></td></tr>
          </tbody></table></div>
        </details>
      </section>
      <section id="versions" class="ws-panel system-wide">
        <h2>组件与运行版本</h2>
        <table><thead><tr><th>组件</th><th>版本</th><th>来源</th></tr></thead><tbody>
          <tr><th scope="row">行情中心</th><td><code>{{ marketCenterVersion }}</code></td><td>当前前端构建</td></tr>
          <tr><th scope="row">系统运行中心</th><td><code>{{ systemOperationsVersion }}</code></td><td>当前前端构建</td></tr>
          <tr><th scope="row">工作站界面</th><td><code>{{ workstationUiVersion }}</code></td><td>当前前端构建</td></tr>
          <tr><th scope="row">工作站应用</th><td><code>{{ appVersion || '未注入版本' }}</code></td><td>当前浏览器加载的 Web 构建</td></tr>
          <tr><th scope="row">Quant API</th><td><code>{{ api?.version || sourceState(apiState) }}</code></td><td>{{ api?.preview ? '隔离预览 API 存活探针' : 'API 存活探针' }}</td></tr>
          <tr><th scope="row">策略中心</th><td><code>{{ strategies?.version || sourceState(strategyState) }}</code></td><td><RouterLink to="/strategies">策略目录</RouterLink></td></tr>
        </tbody></table>
      </section>
    </div>
  </main>
</template>

<style scoped>
.system-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.system-wide { grid-column: 1 / -1; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
td, th { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--gy-border-subtle); overflow-wrap: anywhere; }
thead th, dt { color: var(--gy-text-muted); font-size: 12px; }
tbody th { font-weight: 500; }
dl { display: grid; grid-template-columns: auto 1fr; gap: 9px 16px; margin: 5px 0 14px; }
dd { margin: 0; font-variant-numeric: tabular-nums; }
details, .system-wide p { margin-top: 10px; }
summary { cursor: pointer; color: var(--gy-link); }
.service-table { overflow-x: auto; }
.service-table table { min-width: 660px; }
.service-table td { vertical-align: top; }
.service-detail { margin-top: 0; }
.service-detail dl { margin: 8px 0 0; }
.service-detail summary code { margin-left: 6px; }
.diagnostics { margin: 6px 0 0; padding-left: 16px; color: var(--gy-text-secondary); }
.system-scroll { max-height: 320px; overflow: auto; }
@media(max-width: 840px) { .system-grid { grid-template-columns: minmax(0, 1fr); } }
</style>
