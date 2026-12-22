<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { readFillInbox, type ArchiveTarget, type CalendarSource, type FillInbox } from '@/api/tradeJournal'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import { fillActions, isJournalFill, isJournalIdentity, journalAccounts, journalFillLink, journalFillTarget } from '@/utils/journalRoutes'
import { traceLabel } from '@/utils/simulationAttribution'
import JournalCaseReplay from './JournalCaseReplay.vue'

const props = defineProps<{ day: string; busy: boolean }>()
const emit = defineEmits<{
  create: [target: ArchiveTarget]
  link: [target: ArchiveTarget, caseId: string]
}>()
const route = useRoute()
const router = useRouter()
const target = computed(() => journalFillTarget(route.query, props.day))
const response = shallowRef<FillInbox>()
const focus = computed(() => target.value?.nativeId)
const selected = computed<ArchiveTarget | undefined>(() => {
  const source = target.value?.source
  const scope = response.value?.scope
  const fill = response.value?.items.find(row => row.native_id === focus.value)
  return source && scope && fill ? { source, scope, fill } : undefined
})
const matches = computed(() => response.value?.matching_cases ?? [])
const existing = ref('')
const loading = ref(false)
const message = ref('')
const retry = ref(0)
const statuses: Record<string, string> = {
  VERIFIED_EMPTY: '当前已采集的账户记录中无成交。', NO_EVIDENCE: '该交易日缺少可核验证据。',
  UNAVAILABLE: '成交来源暂时无法读取。', NOT_CONFIGURED: '该来源尚未配置。', SCOPE_REQUIRED: '请选择账户。',
}
watch([target, retry], async ([query], _, cleanup) => {
  const abort = new AbortController()
  cleanup(() => abort.abort())
  response.value = undefined
  message.value = existing.value = ''
  loading.value = false
  if (!query) {
    message.value = '指定成交缺少有效的来源、账户、交易日或成交编号。'
    return
  }
  if (!props.day) return
  loading.value = true
  try {
    const value = await readFillInbox(props.day, query.source, query.scope, abort.signal, query.nativeId)
    if (abort.signal.aborted) return
    if (query.scope && value.scope !== query.scope) {
      message.value = '成交来源与指定账户不一致，无法核对。'
      return
    }
    if (value.status !== 'AVAILABLE') {
      message.value = statuses[value.status] ?? '无法核验成交来源。'
      response.value = { ...value, items: [] }
      return
    }
    if (!isJournalIdentity(value.scope) || !value.items.length ||
      value.items.some(row => !isJournalFill(row, query.source, props.day)) ||
      new Set(value.items.map(row => row.native_id)).size !== value.items.length) {
      message.value = '成交身份或交易日无法核验。'
      return
    }
    response.value = value
  } catch {
    if (!abort.signal.aborted) message.value = '成交读取失败。'
  } finally {
    if (!abort.signal.aborted) loading.value = false
  }
}, { immediate: true })
function selectSource(value: CalendarSource, account?: string) {
  void router.push({ query: { ...route.query, fillSource: value, fillScope: account, fillId: undefined } })
}
function link() {
  if (!selected.value || !matches.value.some(row => row.id === existing.value)) return
  emit('link', selected.value, existing.value)
}
</script>

<template>
  <div class="inbox">
    <div class="controls">
      <template v-if="focus">
        <h3>成交复盘</h3>
        <RouterLink :to="{ query: { ...route.query, fillId: undefined } }">查看当日全部成交</RouterLink>
      </template>
      <template v-else-if="target">
        <label>来源 <select :value="target.source" :disabled="busy" @change="selectSource(($event.target as HTMLSelectElement).value as CalendarSource)">
          <option v-for="(label, key) in journalAccounts" :key="key" :value="key">{{ label }}</option>
        </select></label>
        <label v-if="response?.scopes.length">账户
          <select :value="response.scope ?? ''" :disabled="busy" @change="selectSource(target.source, ($event.target as HTMLSelectElement).value)">
            <option v-if="!response.scope" value="">请选择</option>
            <option v-for="id in response.scopes" :key="id" :value="id">{{ id }}</option>
          </select>
        </label>
      </template>
      <RouterLink v-else :to="{ query: { tab: 'cases', caseMode: 'fills' } }">重新选择成交</RouterLink>
    </div>
    <p v-if="loading" role="status">正在读取原生成交…</p>
    <p v-else-if="message">{{ message }} <button type="button" @click="retry++">刷新</button></p>
    <p v-else-if="focus && !selected">未找到该账户和交易日下的指定成交。</p>
    <div v-else-if="selected" class="focus">
      <section>
        <h3>成交时的行情</h3>
        <JournalCaseReplay :contract="selected.fill.contract" :at="selected.fill.occurred_at"
          :events="[{ id: selected.fill.native_id, trading_day: day, occurred_at: selected.fill.occurred_at, kind: 'FILL', evidence: selected.fill, manual: null }]" />
      </section>
      <section>
        <h3>{{ selected.fill.contract }} · {{ selected.fill.direction === 'LONG' ? '多' : '空' }}头 · {{ fillActions[selected.fill.action] ?? selected.fill.action }}</h3>
        <p>指定成交 {{ selected.fill.native_id }}</p>
        <p>交易日 {{ day }}<br>{{ formatBeijingInstant(selected.fill.occurred_at, true) }}</p>
        <p>成交价 {{ selected.fill.price ?? '未提供' }} · {{ selected.fill.quantity ?? '—' }} 手</p>
        <template v-if="selected.source === 'HTDY_LOCAL_PAPER'">
          <p>成交费用 {{ selected.fill.fee ?? '未提供' }} 元（含独立滑点）</p>
          <small>手续费 {{ selected.fill.commission ?? '未提供' }} 元 · 独立滑点 {{ selected.fill.execution_cost ?? '未提供' }} 元</small>
        </template>
        <p v-else>手续费 {{ selected.fill.fee ?? '未提供' }} 元</p>
        <p v-if="selected.fill.gross_realized != null">毛实现盈亏 {{ selected.fill.gross_realized }} 元</p>
        <h4>来源证据</h4>
        <p>{{ journalAccounts[selected.source] }} · {{ selected.scope }}</p>
        <p v-if="selected.fill.signal">信号 {{ selected.fill.signal }}</p>
        <p v-if="selected.fill.role">成交角色 {{ selected.fill.role }}</p>
        <p v-if="selected.fill.decision_id">决策 {{ selected.fill.decision_id }}</p>
        <p v-if="selected.source === 'SIMNOW'">{{ traceLabel(selected.fill.attribution) }} ·
          <RouterLink :to="{ name: 'simulation-evidence', query: { source: 'simnow', account: selected.scope, fill: selected.fill.native_id } }">核对柜台原件</RouterLink> ·
          <RouterLink :to="{ name: 'research', query: { view: 'accounts', simnow: selected.scope, day, contract: selected.fill.contract } }">研究当日该合约成交</RouterLink>
        </p>
        <RouterLink v-if="selected.fill.case_id" :to="{ name: 'trade-journal', params: { caseId: selected.fill.case_id }, query: route.query }">查看归档案例</RouterLink>
        <div v-else class="archive">
          <form v-if="matches.length" @submit.prevent="link">
            <label>归入已有案例
              <select v-model="existing" :disabled="busy" required>
                <option value="">请选择匹配案例</option>
                <option v-for="row in matches" :key="row.id" :value="row.id">{{ row.title }} · {{ row.trading_day }}{{ row.closed ? ' · 已结案' : '' }}</option>
              </select>
            </label>
            <button type="submit" class="primary" :disabled="busy || !existing">确认归入案例</button>
          </form>
          <small v-else>没有匹配此账户、合约和方向的案例。</small>
          <button type="button" :disabled="busy" @click="emit('create', selected)">建案例并归案</button>
        </div>
      </section>
    </div>
    <template v-else-if="response?.scope && target">
      <article v-for="fill in response.items" :key="fill.native_id">
        <div>
          <strong>{{ fill.contract }}</strong> · {{ fill.direction === 'LONG' ? '多' : '空' }} · {{ fillActions[fill.action] ?? fill.action }} · {{ fill.quantity ?? '—' }} 手 · {{ fill.price ?? '价格未提供' }}
          <small>{{ formatBeijingInstant(fill.occurred_at, true) }} · {{ fill.native_id }}</small>
        </div>
        <RouterLink :to="journalFillLink(target.source, response.scope, day, fill.native_id)">查看成交</RouterLink>
        <RouterLink v-if="fill.case_id" :to="{ name: 'trade-journal', params: { caseId: fill.case_id }, query: route.query }">查看归档案例</RouterLink>
        <button v-else type="button" :disabled="busy" @click="emit('create', { source: target.source, scope: response.scope, fill })">建案例并归案</button>
      </article>
    </template>
  </div>
</template>

<style scoped>
.controls, article { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.controls { margin-bottom: 12px; }
.controls h3 { margin-right: auto; }
.controls label { display: flex; align-items: center; gap: 6px; max-width: 100%; white-space: nowrap; }
article { padding: 12px 0; border-top: 1px solid var(--gy-border); }
article div { margin-right: auto; }
small { display: block; }
.focus { display: grid; grid-template-columns: minmax(0, 1.65fr) minmax(290px, 1fr); gap: 20px; border-top: 1px solid var(--gy-border); padding-top: 16px; }
section, select, form { min-width: 0; }
h3 { font-size: 16px; margin: 0; }
h4 { margin: 15px 0 0; }
p, small { color: var(--gy-text-secondary); margin: 7px 0; }
p, small, h3 { overflow-wrap: anywhere; }
.archive { display: grid; gap: 10px; margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--gy-border); }
.archive form, .archive label { display: grid; gap: 8px; }
button, select { max-width: 100%; border: 1px solid var(--gy-border-strong); background: var(--gy-bg-panel-strong); color: var(--gy-text-primary); border-radius: var(--gy-radius-md); padding: 6px 9px; }
button { cursor: pointer; }
button.primary { color: var(--gy-text-on-accent); background: var(--gy-control-active-bg); }
button:disabled { cursor: default; opacity: .5; }
a { color: var(--gy-link); }
@media(max-width: 980px) { .focus { grid-template-columns: minmax(0, 1fr); } }
</style>
