<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import request from '@/api/request'
import DataSystemAssets from '@/components/workstation/DataSystemAssets.vue'
import DataSystemCoverage from '@/components/workstation/DataSystemCoverage.vue'
import DataSystemMaintenance from '@/components/workstation/DataSystemMaintenance.vue'
import { readWorkstationHealth } from '@/api/runtime'
import { readStrategies } from '@/api/strategyCenter'
import { useWorkstationRead } from '@/composables/useWorkstationRead'
import { listedService } from '@/utils/operationsProgress'
import { systemOperationsVersion, componentRows, healthLabel, marketGapGroups, needsAttention } from '@/utils/workstationHealth'
import { marketCenterVersion } from '@/utils/workstationRoutes'
import { workstationUiVersion } from '@/utils/workstationNavigation'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const { value: health, state: healthState, refresh: refreshHealth } = useWorkstationRead(readWorkstationHealth)
const { value: api, state: apiState, refresh: refreshApi } = useWorkstationRead(signal =>
  request.get<unknown, { version: string; status: string; preview?: boolean; checkout_commit?: string }>('/api/health', { signal }))
const { value: strategies, state: strategyState, refresh: refreshStrategies } = useWorkstationRead(readStrategies)
const dependencies = computed(() => componentRows(health.value).filter(row => row.key === 'db' || row.key === 'redis'))
const gaps = computed(() => marketGapGroups(health.value))
const live = computed(() => health.value?.components.live_market)
const prepared = computed(() => live.value?.contract_preparation?.current)
const archive = computed(() => health.value?.components.after_market)
const audit = computed(() => health.value?.components.weekly_audit)
const priorAudit = computed(() => audit.value?.status === 'not_run' ? audit.value.predecessor : null)
const auditResult = computed(() => priorAudit.value ?? audit.value)
const appVersion = import.meta.env.VITE_APP_VERSION
const serviceNames: Record<string, string> = {
  api: 'Quant API', web: '工作台 Web', 'market-feed': 'Market Feed', live_market: '盘中行情 Runtime',
  after_market: '盘后归档',
  late_provider_recovery: '延迟行情恢复', weekly_audit: '历史质量审计',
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
  after_market_run_missed: '应执行的盘后归档缺少完成记录',
  after_market_predecessor_scope_archived: '当日旧范围已归档，现范围暂无完成凭证',
  WEEKLY_AUDIT_PREDECESSOR_ATTEMPT: '本周已有旧版本的审计记录，当前版本不重复执行',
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
const runtimeRows = computed(() => services.value.filter(row => listedService(row.id)))
const isAppService = (id: string) => id === 'api' || id === 'web'
const tableRows = computed(() => runtimeRows.value.filter(row => !isAppService(row.id)))
const attentionRows = computed(() => runtimeRows.value.filter(row => needsAttention(row.identity?.status)
  || (row.business && needsAttention(row.business))
  || (isAppService(row.id) && row.identity?.status !== 'disabled'
    && (row.identity?.process_state === 'unloaded' || row.diagnostics.length > 0))))
const appAlerts = computed(() => attentionRows.value.filter(row => isAppService(row.id)))
const route = useRoute()
const tabs = [
  { id: 'assets', title: '数据资产' },
  { id: 'quality', title: '数据质量' },
  { id: 'maintenance', title: '数据维护' },
  { id: 'runtime', title: '系统服务' },
  { id: 'versions', title: '版本管理' },
  { id: 'logs', title: '日志审计' },
] as const
const activeTab = computed(() => tabs.find(tab => route.hash === '#' + tab.id)?.id ?? 'assets')
const contractTabs = ['assets', 'quality', 'maintenance']
function tabQuery(tab: typeof tabs[number]['id']) {
  if (tab === activeTab.value) return route.query
  const { symbol, contract, month, coverage_day, coverage_frequency, live_coverage, live_search } = route.query
  if (contractTabs.includes(tab) && typeof month === 'string') {
    return { symbol, contract, month, coverage_day, coverage_frequency, live_coverage, live_search }
  }
  return { live_coverage, live_search }
}
const pageStart = useTemplateRef<HTMLElement>('pageStart')
const assets = useTemplateRef<InstanceType<typeof DataSystemAssets>>('assets')
const refreshRevision = ref(0)
const coverageScroll = ref(0)
const runtimeIdentities = computed(() => services.value.filter(row => row.identity))
const findings = computed(() => services.value.flatMap(row => row.diagnostics.map(code => ({
  service: row.title, key: row.id + ':' + code, code, description: diagnosticLabels[code],
}))))
watch(activeTab, () => {
  pageStart.value?.scrollIntoView({ block: 'start' })
}, { flush: 'post' })
function refresh() {
  refreshRevision.value += 1
  void refreshHealth()
  void refreshApi()
  assets.value?.refresh()
  void refreshStrategies()
}
function sourceState(state: string) { return state === 'error' ? '读取失败' : state === 'loading' ? '正在读取' : '暂无读回' }
</script>

<template>
  <main ref="pageStart" class="ws-system">
    <header class="ws-heading">
      <h1>数据与系统</h1>
      <div class="ws-actions">
        <span class="ws-subtle"><span v-if="api">{{ api.preview ? '预览 API' : 'API' }} v{{ api.version }}</span><span v-if="health">{{ api ? ' · ' : '' }}快照 {{ formatBeijingInstant(health.generated_at) }}</span></span>
        <button class="ws-button" type="button" @click="refresh">刷新读回</button>
      </div>
    </header>
    <nav class="system-tabs" aria-label="数据与系统导航">
      <RouterLink v-for="tab in tabs" :key="tab.id" :to="{ name: 'system', hash: '#' + tab.id, query: tabQuery(tab.id) }"
        :aria-current="tab.id === activeTab ? 'page' : 'false'">{{ tab.title }}</RouterLink>
    </nav>
    <div v-if="activeTab === 'assets'" id="assets"><DataSystemAssets ref="assets" :refresh-revision="refreshRevision" /></div>
    <div v-else-if="activeTab === 'quality'" id="quality"><DataSystemCoverage v-model:scroll-top="coverageScroll" :gaps="gaps" :audit="audit"
      :live="live" :refresh-revision="refreshRevision" :loading="healthState === 'loading'" /></div>
    <div v-else-if="activeTab === 'maintenance'" id="maintenance"><DataSystemMaintenance :archive="archive" :loading="healthState === 'loading'" :refresh-revision="refreshRevision" /></div>
    <div v-else-if="activeTab === 'runtime'" id="runtime">
      <div class="ws-metrics" aria-label="系统摘要">
        <div><small>Runtime 健康</small><strong :class="{ 'ws-attention': healthState === 'error' || (health && needsAttention(health.status)) }">{{ health ? healthLabel(health.status) : healthState === 'error' ? '快照不可用' : '正在读取' }}</strong></div>
        <div><small>服务部署身份</small><strong>{{ health?.runtime_identity ? healthLabel(health.runtime_identity.status) : '待核验' }}</strong></div>
        <div><small>需关注服务</small><strong>{{ health ? attentionRows.length : '—' }}</strong></div>
      </div>
      <div v-if="appAlerts.length" role="alert" class="ws-panel ws-attention">
        <p v-for="row in appAlerts" :key="row.id">
          {{ row.title }} 需关注 · {{ row.process }} · {{ healthLabel(row.identity?.status) }}
          <span v-if="row.business"> · {{ healthLabel(row.business) }}</span>
          <span v-for="code in row.diagnostics" :key="code"> · {{ diagnosticLabels[code] ?? code }}</span>
        </p>
        <RouterLink to="/system#versions">查看部署版本</RouterLink>
      </div>
      <div class="system-grid">
        <section class="ws-panel system-wide">
          <h2>服务运行情况</h2>
          <p v-if="!health" :role="healthState === 'error' ? 'alert' : 'status'">{{ healthState === 'error' ? '正式 Runtime 状态来源不可用' : '正在读取 Runtime 快照' }}</p>
          <p v-else-if="!tableRows.length" class="ws-subtle">服务状态待核验。</p>
          <div v-else class="service-table">
            <table aria-label="服务运行情况">
              <thead><tr><th>服务</th><th>进程状态</th><th>PID</th><th>业务健康</th><th>最近心跳</th><th>部署身份与诊断</th></tr></thead>
              <tbody>
                <tr v-for="row in tableRows" :key="row.id">
                  <th scope="row">{{ row.title }}</th>
                  <td>{{ row.process }}</td>
                  <td>{{ row.identity?.loaded_pid ?? '—' }}</td>
                  <td :class="{ 'ws-attention': !!row.business && needsAttention(row.business), 'ws-good': row.business === 'ok' }">
                    {{ row.business ? healthLabel(row.business) : '业务待核验' }}
                  </td>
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
        <section class="ws-panel system-wide">
          <h2>基础设施 · 依赖状态</h2>
          <p v-if="!health" class="ws-subtle">{{ sourceState(healthState) }}</p>
          <table v-else><thead><tr><th>依赖</th><th>状态</th><th>诊断</th></tr></thead><tbody>
            <tr v-for="row in dependencies" :key="row.key"><th scope="row">{{ row.title }}</th>
              <td :class="{ 'ws-attention': needsAttention(row.status), 'ws-good': row.status === 'ok' }">{{ healthLabel(row.status) }}</td>
              <td><code>{{ row.diagnostic ?? '—' }}</code></td></tr>
          </tbody></table>
        </section>
        <section class="ws-panel system-wide">
          <h2>数据链路</h2>
          <p class="ws-subtle">盘中观察与盘后归档各自读回。</p>
          <dl><dt>盘中行情 Runtime</dt><dd>{{ healthLabel(live?.status) }} · <RouterLink :to="{ name: 'system', hash: '#quality' }">查看实时覆盖</RouterLink></dd>
            <dt>主力历史准备</dt><dd><template v-if="prepared">{{ prepared.ready }} / {{ live?.operational_count }} 已就绪 · {{ prepared.blocked }} 待处理</template><template v-else>待核验</template> · <RouterLink :to="{ name: 'system', hash: '#maintenance' }">查看合约</RouterLink></dd>
            <dt>盘后归档</dt><dd>{{ healthLabel(archive?.run_state) }} · <RouterLink :to="{ name: 'system', hash: '#maintenance' }">查看维护任务</RouterLink></dd>
          </dl>
        </section>
      </div>
    </div>
    <div v-else-if="activeTab === 'versions'" id="versions" class="system-grid">
      <section class="ws-panel">
        <h2>当前 Web 构建</h2>
        <table><thead><tr><th>组件</th><th>版本</th><th>来源</th></tr></thead><tbody>
          <tr><th scope="row">工作站应用</th><td><code>{{ appVersion || '未注入版本' }}</code></td><td>当前浏览器加载的 Web 构建</td></tr>
          <tr><th scope="row">行情中心</th><td><code>{{ marketCenterVersion }}</code></td><td>当前前端构建</td></tr>
          <tr><th scope="row">系统运行中心</th><td><code>{{ systemOperationsVersion }}</code></td><td>当前前端构建</td></tr>
          <tr><th scope="row">工作站界面</th><td><code>{{ workstationUiVersion }}</code></td><td>当前前端构建</td></tr>
        </tbody></table>
      </section>
      <section class="ws-panel">
        <h2>当前连接的 API</h2>
        <table><thead><tr><th>来源</th><th>版本</th><th>读回位置</th></tr></thead><tbody>
          <tr><th scope="row">Quant API</th><td><code>{{ api?.version || sourceState(apiState) }}</code></td><td>{{ api?.preview ? '隔离预览 API 存活探针' : 'API 存活探针' }}</td></tr>
          <tr v-if="api?.preview && api.checkout_commit"><th scope="row">开发工作区</th><td><code :title="api.checkout_commit">{{ api.checkout_commit.slice(0, 12) }}</code></td><td>预览 API 启动时的 Git 提交，工作区可能另有未提交修改</td></tr>
          <tr><th scope="row">策略中心</th><td><code>{{ strategies?.version || sourceState(strategyState) }}</code></td><td><RouterLink to="/strategies">策略目录</RouterLink></td></tr>
        </tbody></table>
      </section>
      <section class="ws-panel system-wide">
        <h2>Runtime 部署</h2>
        <p v-if="!runtimeIdentities.length" role="status">{{ sourceState(healthState) }}</p>
        <div v-else class="system-scroll">
          <table aria-label="Runtime 部署"><thead><tr><th>服务</th><th>身份</th><th>Tag</th><th>Commit</th><th>Generation</th></tr></thead>
            <tbody><tr v-for="row in runtimeIdentities" :key="row.id"><th scope="row">{{ row.title }}</th>
              <td>{{ healthLabel(row.identity?.status) }}</td><td><code>{{ row.identity?.runtime_tag ?? '—' }}</code></td>
              <td><code>{{ row.identity?.runtime_commit ?? '—' }}</code></td><td>{{ row.identity?.runtime_generation ?? '—' }}</td>
            </tr></tbody>
          </table>
        </div>
      </section>
    </div>
    <div v-else id="logs" class="system-grid">
      <section class="ws-panel system-wide">
        <h2>可查记录</h2>
        <dl class="system-log-sources">
          <dt>本页可查</dt><dd>最近一次 Runtime 诊断快照、最近一次历史质量审计结果</dd>
          <dt>页面尚未接入</dt><dd>服务原始日志、操作审计、备份与恢复记录</dd>
        </dl>
      </section>
      <section class="ws-panel system-wide">
        <h2>运行诊断</h2>
        <p class="ws-subtle">Runtime 快照 · {{ formatBeijingInstant(health?.generated_at) }}</p>
        <p v-if="!health" role="status">{{ sourceState(healthState) }}</p>
        <p v-else-if="!findings.length" role="status">此快照暂无诊断代码。</p>
        <div v-else class="system-scroll"><table aria-label="Runtime 诊断">
          <thead><tr><th>服务</th><th>诊断代码</th><th>说明</th></tr></thead>
          <tbody><tr v-for="row in findings" :key="row.key"><th scope="row">{{ row.service }}</th>
            <td><code>{{ row.code }}</code></td><td>{{ row.description ?? '—' }}</td>
          </tr></tbody>
        </table></div>
      </section>
      <section class="ws-panel">
        <h2>历史质量审计</h2>
        <dl><dt>{{ priorAudit ? '本周结果（旧版本）' : '结果' }}</dt><dd>{{ healthLabel(auditResult?.status) }}</dd>
          <template v-if="priorAudit">
            <dt>当前版本</dt><dd>{{ healthLabel(audit?.status) }}</dd>
            <dt v-if="priorAudit.runtime_commit">审计提交</dt>
            <dd v-if="priorAudit.runtime_commit"><code>{{ priorAudit.runtime_commit.slice(0, 9) }}</code></dd>
            <dt>已审计品种</dt><dd>{{ priorAudit.completed }} / {{ priorAudit.total }}</dd>
          </template>
          <dt>覆盖截至</dt><dd>{{ auditResult?.through ?? '—' }}</dd>
          <dt>问题数</dt><dd>{{ auditResult?.finding_count ?? '—' }}</dd><dt>完成时刻（北京）</dt><dd>{{ formatBeijingInstant(auditResult?.finished_at) }}</dd>
        </dl>
        <RouterLink :to="{ name: 'system', hash: '#quality' }">查看历史质量</RouterLink>
      </section>
    </div>
  </main>
</template>

<style src="@/styles/dataSystem.css"></style>
