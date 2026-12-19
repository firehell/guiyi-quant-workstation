<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import request from '@/api/request'
import { formatBeijingInstant } from '@/utils/marketDisplay'

interface ProgressStage {
  status: 'verified' | 'scope_verified' | 'unknown' | 'missing'
  at: string | null
  reason: string | null
}

interface Coverage {
  contract: string
  end: string
  partition_available: boolean
  expected: string[]
  verified: string[]
  missing: string[]
  first_missing: string | null
  observation_issue?: string
  hour_observations?: {capture_id: string; comparison_id: string | null; observed_at: string; status: string; captured_sha256: string;
    source_revision: string | null; differences: Record<string, {observed: string; canonical: string}>}[]
  window_input_sha256: string
  progress?: {
    endpoint: string
    source: ProgressStage
    received: ProgressStage
    completed: ProgressStage
    archive: ProgressStage
    canonical: ProgressStage
    consumers: {consumer: string; status: 'reached' | 'behind' | 'unknown'}[] | null
  }
}
const stageLabels = {
  source: '供应商行情证据', received: '采集写入', completed: '分钟确认',
  archive: '当日归档', canonical: '历史端点读回',
} as const
const stageStatus = { verified: '已核验', scope_verified: '已核验当日归档范围', unknown: '缺少证据', missing: '缺失端点' }
const cursorStatus = { reached: '游标已到达', behind: '游标尚未到达', unknown: '游标待核验' }
const props = defineProps<{ refreshRevision?: number }>()
const route = useRoute()
const router = useRouter()
const fields = reactive({ symbol: '', contract: '', trading_day: '', endpoint: '', endpoint_kind: 'hour', observed_at: '' })
const result = ref<Coverage | null>(null)
const issue = ref('')
const busy = ref(false)
function windowFromRoute() {
  const read = (key: keyof typeof fields, fallback = '') => {
    const value = route.query[key]
    return typeof value === 'string' ? value : fallback
  }
  return {
    symbol: read('symbol'), contract: read('contract'), trading_day: read('trading_day'),
    endpoint: read('endpoint'), endpoint_kind: read('endpoint_kind', 'hour'), observed_at: read('observed_at'),
  }
}
function selectWindow() {
  const window = { name: 'system', hash: '#quality', query: {
    symbol: fields.symbol.trim().toLowerCase(), contract: fields.contract.trim().toUpperCase(),
    trading_day: fields.trading_day, endpoint: fields.endpoint.trim(), endpoint_kind: fields.endpoint_kind,
    observed_at: fields.observed_at.trim() || undefined,
    live_coverage: route.query.live_coverage, live_search: route.query.live_search,
  } }
  // Filter parameters and query order do not change the requested historical window.
  const current = windowFromRoute()
  const sameWindow = (Object.keys(current) as Array<keyof typeof current>)
    .every(key => current[key] === (window.query[key] ?? ''))
  if (sameWindow && route.hash === '#quality' && route.query.frequency == null) retry.value += 1
  else void router.push(window)
}
const retry = ref(0)
const windowKey = computed(() => JSON.stringify(windowFromRoute()))
watch(windowKey, () => Object.assign(fields, windowFromRoute()), { immediate: true })
watch([windowKey, () => route.hash, () => route.query.frequency, () => props.refreshRevision, retry], async (_, __, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  result.value = null
  issue.value = ''
  busy.value = false
  if (route.hash !== '#quality') return
  if (typeof route.query.frequency === 'string' && route.query.frequency !== '60m') {
    issue.value = `原端点周期为 ${route.query.frequency}。此处可另行查询 60 分钟窗口的分钟覆盖。`
    return
  }
  const window = windowFromRoute()
  if (!window.symbol || !window.contract || !window.trading_day || !window.endpoint || !window.endpoint_kind) return
  busy.value = true
  try {
    const response = await request.get<unknown, Coverage>('/market/contract-hour-coverage', {
      params: { ...window, observed_at: window.observed_at || undefined, include_progress: true }, signal: controller.signal,
    })
    if (!controller.signal.aborted) result.value = response
  } catch (error) {
    if (!controller.signal.aborted) {
      const code = (error as { response?: { data?: { detail?: { code?: string } } } })?.response?.data?.detail?.code
      issue.value = code || '窗口证据读取失败'
    }
  } finally {
    if (!controller.signal.aborted) busy.value = false
  }
}, { immediate: true })
</script>

<template>
  <section>
    <h3>60 分钟窗口核对</h3>
    <form class="system-filters" @submit.prevent="selectWindow">
      <label>品种 <input v-model="fields.symbol" required maxlength="8" placeholder="rb"></label>
      <label>物理合约 <input v-model="fields.contract" required maxlength="12" placeholder="RB2701"></label>
      <label>交易日 <input v-model="fields.trading_day" required type="date"></label>
      <label>定位方式 <select v-model="fields.endpoint_kind"><option value="hour">60m 收线</option><option value="minute">窗口内分钟</option></select></label>
      <label>端点时刻（含时区） <input v-model="fields.endpoint" required placeholder="2026-12-01T10:00:00+08:00"></label>
      <label>原观察时刻（可选，含时区） <input v-model="fields.observed_at"></label>
      <button class="ws-button">查询分钟覆盖</button>
    </form>
    <p v-if="busy" role="status">正在核对历史分钟</p>
    <p v-else-if="issue" role="alert">{{ issue }}</p>
    <template v-else-if="result">
      <p v-if="!result.partition_available" role="status">历史窗口缺少已发布分区，分钟完整性待核验。</p>
      <p>{{ result.contract }} · {{ formatBeijingInstant(result.end) }} · Canonical 1m
        · 已核验 {{ result.verified.length }} / {{ result.expected.length }}
        <span v-if="result.first_missing"> · 首缺 {{ formatBeijingInstant(result.first_missing) }}</span></p>
      <details v-if="result.progress">
        <summary>{{ formatBeijingInstant(result.progress.endpoint) }} 分钟端点处理进度</summary>
        <dl>
          <template v-for="(label, stage) in stageLabels" :key="stage">
            <dt>{{ label }}</dt>
            <dd>{{ stageStatus[result.progress[stage].status] }}
              <span v-if="result.progress[stage].at"> · {{ formatBeijingInstant(result.progress[stage].at!) }}</span>
              <code v-if="result.progress[stage].reason">{{ result.progress[stage].reason }}</code>
            </dd>
          </template>
        </dl>
        <p v-if="result.progress.consumers === null">消费游标待核验</p>
        <ul v-else>
          <li v-for="row in result.progress.consumers" :key="row.consumer">{{ row.consumer }} · {{ cursorStatus[row.status] }}</li>
        </ul>
      </details>
      <details><summary>分钟端点及窗口输入指纹</summary>
        <ul><li v-for="point in result.expected" :key="point">{{ formatBeijingInstant(point) }} · {{ !result.partition_available ? '缺分区' : result.missing.includes(point) ? '缺失' : '已核验' }}</li></ul>
        <code>{{ result.window_input_sha256 }}</code>
      </details>
      <details><summary>60m 盘中观察与盘后修订</summary>
        <p v-if="!result.hour_observations?.length">{{ result.observation_issue || '缺少可核验的原观察，无法对照' }}</p>
        <article v-for="item in result.hour_observations" :key="item.capture_id + (item.comparison_id ?? '')">
          <p>{{ formatBeijingInstant(item.observed_at) }} · {{ item.status }} · 原观察 <code>{{ item.captured_sha256 }}</code></p>
          <p v-if="item.source_revision">历史修订 <code>{{ item.source_revision }}</code></p>
          <ul><li v-for="(change, field) in item.differences" :key="field">{{ field }}：{{ change.observed }} → {{ change.canonical }}</li></ul>
        </article>
      </details>
    </template>
  </section>
</template>
