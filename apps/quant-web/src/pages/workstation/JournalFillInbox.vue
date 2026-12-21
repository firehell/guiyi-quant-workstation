<script setup lang="ts">
import { isJournalDay } from '@/utils/journalRoutes'
import { traceLabel } from '@/utils/simulationAttribution'
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { readFillInbox, type CalendarSource, type FillInbox } from '@/api/tradeJournal'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const props = defineProps<{ day: string }>()
const route = useRoute()
const router = useRouter()
const source = computed<CalendarSource>(() => route.query.fillSource === 'SIMNOW' ? 'SIMNOW' : 'SUBING_PAPER')
const scope = computed(() => typeof route.query.fillScope === 'string' ? route.query.fillScope : '')
const response = shallowRef<FillInbox>()
const focus = computed(() => typeof route.query.fillId === 'string' ? route.query.fillId : '')
const invalidTarget = computed(() => {
  const query = route.query
  return query.fillId !== undefined && (!focus.value.trim() || !scope.value.trim() ||
    !isJournalDay(query.day) || query.day !== props.day || query.fillSource !== source.value)
})
const shown = computed(() => (response.value?.items ?? []).filter(row => !focus.value || row.native_id === focus.value))
const loading = ref(false)
const message = ref('')
const retry = ref(0)
const statuses: Record<string, string> = {
  VERIFIED_EMPTY: '当前已采集的账户记录中无成交。', NO_EVIDENCE: '该交易日缺少可核验证据。',
  UNAVAILABLE: '成交来源暂时无法读取。', NOT_CONFIGURED: '该来源尚未配置。', SCOPE_REQUIRED: '请选择账户。',
}
watch([() => props.day, source, scope, invalidTarget, retry], async (_, __, cleanup) => {
  const abort = new AbortController()
  cleanup(() => abort.abort())
  response.value = undefined
  message.value = ''
  loading.value = false
  if (invalidTarget.value) {
    message.value = '指定成交缺少有效的来源、账户、交易日或成交编号。'
    return
  }
  if (!props.day) return
  loading.value = true
  try {
    const value = await readFillInbox(props.day, source.value, scope.value, abort.signal)
    if (abort.signal.aborted) return
    if (scope.value && value.scope !== scope.value) {
      message.value = '成交来源与指定账户不一致，无法核对。'
      return
    }
    response.value = value
    message.value = statuses[value.status] ?? ''
  } catch {
    if (!abort.signal.aborted) message.value = '成交读取失败。'
  } finally {
    if (!abort.signal.aborted) loading.value = false
  }
}, { immediate: true })
function selectSource(value: CalendarSource, account?: string) {
  void router.push({ query: { ...route.query, fillSource: value === 'SIMNOW' ? value : undefined, fillScope: account, fillId: undefined } })
}
function archive(fill: FillInbox['items'][number]) {
  void router.push({ query: { ...route.query, archiveSource: source.value, archiveScope: response.value?.scope,
    archiveId: fill.native_id, archiveContract: fill.contract, archiveDirection: fill.direction } })
}
</script>

<template>
  <div class="inbox">
    <div class="controls">
      <label>来源 <select :value="source" @change="selectSource(($event.target as HTMLSelectElement).value as CalendarSource)"><option value="SUBING_PAPER">苏冰共享 Paper</option><option value="SIMNOW">SimNow</option></select></label>
      <label v-if="response?.scopes.length">账户 <select :value="response?.scope ?? ''" @change="selectSource(source, ($event.target as HTMLSelectElement).value)">
        <option v-if="!response.scope" value="">请选择</option><option v-for="id in response.scopes" :key="id" :value="id">{{ id }}</option>
      </select></label>
      <small>实盘待接入</small>
    </div>
    <p v-if="loading" role="status">正在读取原生成交…</p>
    <p v-else-if="message">{{ message }} <button @click="retry++">刷新</button></p>
    <p v-if="focus && !invalidTarget">指定成交 {{ focus }} ·
      <RouterLink :to="{ query: { ...route.query, fillId: undefined } }">查看当日全部成交</RouterLink>
      <span v-if="!loading && !message && !shown.length">未找到该账户和交易日下的指定成交。</span>
    </p>
    <article v-for="fill in shown" :key="fill.native_id">
      <div><strong>{{ fill.contract }}</strong> · {{ fill.direction === 'LONG' ? '多' : '空' }} · {{ fill.quantity }} 手 · {{ fill.price ?? '价格未提供' }}
        <small>{{ formatBeijingInstant(fill.occurred_at) }} · {{ fill.action }}</small>
        <small v-if="source === 'SIMNOW'">{{ traceLabel(fill.attribution) }} · {{ fill.native_id }}
          <RouterLink :to="{ name: 'simulation-evidence', query: { source: 'simnow', account: response?.scope, fill: fill.native_id } }">核对柜台原件</RouterLink> ·
          <RouterLink v-if="response?.scope" :to="{ name: 'research', query: { view: 'accounts', simnow: response.scope, day, contract: fill.contract } }">研究当日该合约成交</RouterLink>
        </small>
      </div>
      <RouterLink v-if="fill.case_id" :to="{ name: 'trade-journal', params: { caseId: fill.case_id }, query: route.query }">查看归档案例</RouterLink>
      <button v-else @click="archive(fill)">建案例并归案</button>
    </article>
    <p v-if="response?.items.some(row => !row.case_id)">同一案例继续添加多笔成交，可在案例的「成交记录」查询并关联。</p>
  </div>
</template>

<style scoped>
.controls, article { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
article { justify-content: space-between; padding: 12px 0; border-top: 1px solid var(--gy-border); }
article small { display: block; }
p, small { color: var(--gy-text-secondary); }
button, select { border: 1px solid var(--gy-border-strong); background: var(--gy-bg-panel-strong); color: var(--gy-text-primary); border-radius: var(--gy-radius-md); padding: 5px 9px; }
button { cursor: pointer; }
a { color: var(--gy-link); }
</style>
