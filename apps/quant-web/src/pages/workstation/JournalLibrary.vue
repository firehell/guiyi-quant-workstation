<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { readLibrary, writeJournal, type JournalLibrary, type LibraryEntry, type LibraryKind } from '@/api/tradeJournal'

const route = useRoute()
const router = useRouter()
const kinds: [LibraryKind, string][] = [['GOOD_CASE', '优质案例'], ['MISTAKE', '错误案例'], ['PATTERN', '典型图形'], ['RULE', '交易规则']]
const section = ref<LibraryKind | 'tags'>('GOOD_CASE')
const result = shallowRef<JournalLibrary>()
const editor = ref<LibraryEntry>()
const busy = ref(false)
const error = ref('')
const reload = ref(0)
const entries = computed(() => result.value?.entries.filter(entry => entry.content.kind === section.value) ?? [])
const tagDrafts = ref<JournalLibrary['tags']>([])
const requests = new Map<string, string>()

watch(reload, async (_, __, cleanup) => {
  const controller = new AbortController()
  cleanup(() => controller.abort())
  try {
    const response = await readLibrary(controller.signal)
    if (controller.signal.aborted) return
    result.value = response
    tagDrafts.value = response.tags.map(tag => ({ ...tag }))
  } catch {
    if (!controller.signal.aborted) error.value = '经验库读取失败。'
  }
}, { immediate: true })
watch(() => [route.query.fromCase, route.query.fromObservation], ([caseId, observationId]) => {
  if (typeof caseId !== 'string' && typeof observationId !== 'string') return
  editor.value = {
    id: crypto.randomUUID(), version: 0, case_id: typeof caseId === 'string' ? caseId : null,
    observation_id: typeof observationId === 'string' ? observationId : null,
    content: { kind: observationId ? 'PATTERN' : 'GOOD_CASE', title: '', note: '' },
  }
  section.value = editor.value.content.kind
}, { immediate: true })
function edit(entry: LibraryEntry) {
  editor.value = { ...entry, content: { ...entry.content } }
}
async function persist(path: string, payload: object, done?: () => void) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  const identity = JSON.stringify([path, payload])
  const key = requests.get(identity) ?? crypto.randomUUID()
  requests.set(identity, key)
  try {
    await writeJournal(path, payload, key)
    requests.delete(identity)
    done?.()
    reload.value++
  } catch {
    error.value = '保存失败。可重试，或重新打开后查看最新内容。'
  } finally {
    busy.value = false
  }
}
function saveEntry() {
  const row = editor.value
  if (!row) return
  void persist('/library/' + row.id, {
    expected_version: row.version, case_id: row.case_id, observation_id: row.observation_id, ...row.content,
  }, () => {
    section.value = row.content.kind
    closeEditor()
  })
}
function closeEditor() {
  editor.value = undefined
  const { fromCase, fromObservation, ...query } = route.query
  if (fromCase || fromObservation) void router.replace({ query })
}
function saveTag(row: JournalLibrary['tags'][number]) {
  void persist('/library-tag-preferences', row)
}
</script>

<template>
  <section class="library">
    <h2>经验库</h2>
    <nav aria-label="经验库分类">
      <button v-for="[kind, label] in kinds" :key="kind" :aria-pressed="section === kind" @click="section = kind">{{ label }}</button>
      <button :aria-pressed="section === 'tags'" @click="section = 'tags'">标签管理</button>
    </nav>
    <p v-if="error" role="alert">{{ error }} <button @click="reload++">重新读取</button></p>
    <form v-if="editor" @submit.prevent="saveEntry">
      <h3>{{ editor.version ? '编辑经验' : '摘录经验' }}</h3>
      <label>类型<select v-model="editor.content.kind"><option v-for="[kind, label] in kinds" :key="kind" :value="kind">{{ label }}</option></select></label>
      <label>标题<input v-model="editor.content.title" maxlength="160" required></label>
      <label>复盘经验<textarea v-model="editor.content.note" maxlength="8000" required rows="4" /></label>
      <div><button class="primary" :disabled="busy">保存经验</button> <button type="button" @click="closeEditor">取消</button></div>
    </form>
    <template v-if="section === 'tags'">
      <p v-if="result && !tagDrafts.length">为案例添加标签后，可在这里管理显示名称和启用状态。</p>
      <form v-for="row in tagDrafts" :key="row.tag" @submit.prevent="saveTag(row)">
        <label>{{ row.tag }}<input v-model="row.label" maxlength="40" required></label>
        <label class="check"><input v-model="row.disabled" type="checkbox">停用</label>
        <button :disabled="busy">保存标签</button>
      </form>
    </template>
    <template v-else>
      <p v-if="result && !entries.length">暂无经验条目。可从案例复盘或观察笔记摘录。</p>
      <article v-for="row in entries" :key="row.id">
        <h3>{{ row.content.title }}</h3><p>{{ row.content.note }}</p>
        <RouterLink v-if="row.case_id" :to="{ name: 'trade-journal', params: { caseId: row.case_id }, query: { tab: 'library', day: route.query.day, period: route.query.period } }">查看来源案例</RouterLink>
        <RouterLink v-else :to="{ name: 'trade-journal', query: { tab: 'observations', observation: row.observation_id, day: route.query.day, period: route.query.period } }">查看来源笔记</RouterLink>
        <button @click="edit(row)">编辑</button>
      </article>
    </template>
  </section>
</template>

<style scoped>
.library { background: var(--gy-bg-panel); border: 1px solid var(--gy-border); border-radius: var(--gy-radius-md); padding: 16px; }
h2, h3 { margin: 0 0 8px; }
nav { display: flex; flex-wrap: wrap; gap: 6px; }
form, article { display: grid; gap: 8px; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--gy-border); }
label { display: grid; gap: 4px; color: var(--gy-text-secondary); }
.check { display: flex; }
button, input:not([type=checkbox]), select, textarea { background: var(--gy-bg-canvas); border: 1px solid var(--gy-border-strong); color: var(--gy-text-primary); border-radius: var(--gy-radius-md); padding: 6px 9px; }
button { width: fit-content; cursor: pointer; }
button:hover, [aria-pressed=true] { background: var(--gy-bg-selected); color: var(--gy-link); }
.primary { background: var(--gy-accent); color: var(--gy-text-on-accent); }
p { white-space: pre-wrap; overflow-wrap: anywhere; color: var(--gy-text-secondary); }
a { color: var(--gy-link); }
</style>
