<script setup lang="ts">
import { ref, shallowRef, watch } from 'vue'
import { observationDecisions, saveObservationDecision, type DecisionKind, type DecisionRow } from '@/api/journalObservations'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const props = defineProps<{ observationId: string; tradingDay: string }>()
const labels = { WAIT: '等待', PASS: '放弃', PARTICIPATE: '参与', COMMENT: '补充说明' }
const kind = ref<DecisionKind>('WAIT')
const day = ref(props.tradingDay)
const reason = ref('')
const backfill = ref(false)
const occurred = ref('')
const offset = ref(0)
const next = ref<number | null>(null)
const revision = ref(0)
const rows = shallowRef<DecisionRow[]>([])
const readError = ref(false)
const loading = ref(false)
const saving = ref(false)
const message = ref('')
let pending: { key: string; body: string } | undefined

watch([offset, revision], async (_, __, cleanup) => {
  const controller = new AbortController()
  cleanup(() => controller.abort())
  loading.value = true
  readError.value = false
  try {
    const page = await observationDecisions(props.observationId, offset.value, controller.signal)
    if (!controller.signal.aborted) { rows.value = page.items; next.value = page.next_offset }
  } catch { if (!controller.signal.aborted) readError.value = true }
  finally { if (!controller.signal.aborted) loading.value = false }
}, { immediate: true })

async function save() {
  if (saving.value || !reason.value.trim()) return
  const data = { kind: kind.value, trading_day: day.value, reason: reason.value.trim(),
    occurred_at: backfill.value ? new Date(occurred.value + '+08:00').toISOString() : null }
  const body = JSON.stringify(data)
  if (!pending || pending.body !== body) pending = { body, key: crypto.randomUUID() }
  saving.value = true
  try {
    await saveObservationDecision(props.observationId, pending.key, data)
    pending = undefined
    reason.value = ''
    message.value = '决定已保存。'
    revision.value++
  } catch { message.value = '保存未确认，重试会核对同一条记录。' }
  finally { saving.value = false }
}
</script>

<template>
  <section aria-label="观察决定">
    <h4>决定与补记</h4>
    <p v-if="readError" role="alert">决定记录暂时无法读取。<button @click="revision++">重试</button></p>
    <p v-else-if="loading">正在读取决定…</p>
    <ol v-else-if="rows.length">
      <li v-for="row in rows" :key="row.id"><strong>{{ labels[row.kind] }}</strong> · {{ row.trading_day }}
        · {{ row.retrospective ? '事后补记' : '当时记录' }}
        <p>{{ row.reason }}</p>
        <p v-for="plan in row.plans" :key="plan.id + plan.version">决定发生时已关联计划 · {{ plan.title }} · v{{ plan.version }}</p>
        <small>发生 {{ formatBeijingInstant(row.occurred_at) }} · 录入 {{ formatBeijingInstant(row.recorded_at) }}</small>
      </li>
    </ol>
    <p v-else>尚无决定记录。</p>
    <button v-if="offset" @click="offset -= 30">上一页决定</button>
    <button v-if="next !== null" @click="offset = next">下一页决定</button>
    <form @submit.prevent="save">
      <fieldset :disabled="saving">
        <legend>记录人工决定</legend>
        <label>交易日 <input v-model="day" type="date" required></label>
        <label>决定 <select v-model="kind"><option v-for="(label, k) in labels" :key="k" :value="k">{{ label }}</option></select></label>
        <label><input v-model="backfill" type="checkbox">事后补记</label>
        <label v-if="backfill">发生时间（北京时间）<input v-model="occurred" type="datetime-local" required></label>
        <label>理由 <textarea v-model="reason" maxlength="8000" required /></label>
        <button type="submit" :disabled="!reason.trim()">保存记录</button>
      </fieldset>
    </form>
    <p role="status">{{ message }}</p>
  </section>
</template>
