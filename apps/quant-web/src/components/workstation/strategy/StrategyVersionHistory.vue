<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { readRuns } from '@/api/backtestCenter'
import { getReferenceStreams } from '@/api/referenceTrading'
import type { VersionReference } from '@/api/strategyCenter'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const props = defineProps<{
  strategy: string
  references: VersionReference[]
  kinds: Record<string, string>
  stream?: { code: string; product: string; frequency: string }
}>()

type Snapshot = { id: string; kind: 'current' | 'archive' | 'run'; name: string; values: Record<string, string[]> }
const snapshots = shallowRef<Snapshot[]>([])
const left = ref('')
const right = ref('current')
const open = ref(false)
const busy = ref(false)
const errors = ref<string[]>([])

function group(references: VersionReference[]) {
  const fields: Record<string, string[]> = {}
  for (const { kind, value } of references) if (value) {
    const known = fields[kind] ?? []
    if (!known.includes(value)) fields[kind] = [...known, value].sort()
  }
  return fields
}

const choices = computed<Snapshot[]>(() => [
  { id: 'current', kind: 'current', name: '当前来源引用', values: group(props.references) }, ...snapshots.value,
])
const rows = computed(() => {
  const first = choices.value.find(item => item.id === left.value)
  const second = choices.value.find(item => item.id === right.value)
  if (!first || !second) return []
  return [...new Set([...Object.keys(first.values), ...Object.keys(second.values)])].map(kind => {
    const a = first.values[kind], b = second.values[kind]
    return { kind, a: a?.join(' / '), b: b?.join(' / '), comparable: !!(a && b), equal: JSON.stringify(a) === JSON.stringify(b) }
  })
})

watch(() => [props.strategy, props.stream?.code, props.stream?.product, props.stream?.frequency, open.value] as const,
  async ([strategy, code, product, frequency, visible], _, onCleanup) => {
    snapshots.value = []
    left.value = ''
    right.value = 'current'
    errors.value = []
    busy.value = false
    if (!visible) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    busy.value = true
    const results = await Promise.allSettled([
      code && product && frequency ? getReferenceStreams({ strategy: code, product, frequency }, { signal: controller.signal }) : Promise.resolve([]),
      readRuns({ strategy_id: strategy, sample_type: strategy === 'bd_luyao' ? 'historical' : undefined, status: 'SUCCEEDED', product: '', signal_frequency: '', start: '', end: '' }, 0, 15, controller.signal),
    ] as const)
    if (controller.signal.aborted) return
    const [archives, runs] = results
    if (archives.status === 'rejected') errors.value.push('参考归档版本')
    else for (const stream of archives.value) snapshots.value = [...snapshots.value, {
      id: stream.stream_id, kind: 'archive', name: `归档 ${stream.profile_id} · 修订 ${stream.active_revision_id ?? '—'}`,
      values: { formula: [...stream.formula_versions].sort(), profile: [stream.profile_id], reference_model: [stream.reference_model_version] },
    }]
    if (runs.status === 'rejected') errors.value.push('回测 Run 版本')
    else for (const run of runs.value.items) {
      const version = run.config
      snapshots.value = [...snapshots.value, { id: run.run_id, kind: 'run',
        name: `Run ${run.run_id} · ${formatBeijingInstant(run.updated_at)}`,
        values: { ...(version.formula_version ? { formula: [version.formula_version] } : {}),
          ...(version.profile_id ? { profile: [version.profile_id] } : {}) },
      }]
    }
    left.value = snapshots.value[0]?.id ?? ''
    busy.value = false
  })
</script>

<template>
  <div class="version-history">
    <button type="button" :aria-expanded="open" @click="open = !open">{{ open ? '收起版本历史' : '查看版本历史与对比' }}</button>
    <template v-if="open">
      <p v-if="busy" role="status">正在读取已登记版本和近期归档 Run…</p>
      <p v-if="errors.length" role="alert">{{ errors.join('、') }}读取失败。</p>
      <p v-if="!busy && !snapshots.length && !errors.length">当前来源暂无可对比的历史版本。</p>
      <template v-if="snapshots.length">
        <div class="selectors">
          <label>左侧版本
            <select v-model="left"><option v-for="item in choices" :key="item.id" :value="item.id">{{ item.name }}</option></select>
          </label>
          <label>右侧版本
            <select v-model="right"><option v-for="item in choices" :key="item.id" :value="item.id">{{ item.name }}</option></select>
          </label>
        </div>
        <div class="scroll">
          <table v-if="rows.length">
            <thead><tr><th>版本身份</th><th>左侧</th><th>右侧</th><th>比较</th></tr></thead>
            <tbody><tr v-for="row in rows" :key="row.kind">
              <th scope="row">{{ kinds[row.kind] ?? row.kind }}</th><td><code>{{ row.a ?? '无引用' }}</code></td>
              <td><code>{{ row.b ?? '无引用' }}</code></td><td>{{ !row.comparable ? '缺少可比引用' : row.equal ? '相同' : '已改变' }}</td>
            </tr></tbody>
          </table>
          <p v-else>这两个记录没有可读的版本引用。</p>
        </div>
        <ul>
          <li v-for="item in choices.filter(row => row.kind === 'run' && (row.id === left || row.id === right))" :key="item.id">
            <RouterLink :to="{ name: 'backtests', params: { runId: item.id } }">{{ item.name }}</RouterLink>
          </li>
        </ul>
      </template>
    </template>
  </div>
</template>

<style scoped>
.version-history { margin-block: 12px; }
.selectors { display: flex; flex-wrap: wrap; gap: 10px 16px; margin-block: 10px; }
label { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; min-width: 0; }
select { max-width: min(420px, 78vw); }
button, select { min-height: var(--gy-control-height); background: var(--gy-bg-canvas); color: var(--gy-text-primary); border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-sm); padding: 4px 8px; cursor: pointer; }
.scroll { overflow: auto; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 8px 10px; text-align: left; border-bottom: 1px solid var(--gy-border); }
thead th { background: var(--gy-table-header); }
code { overflow-wrap: anywhere; }
</style>
