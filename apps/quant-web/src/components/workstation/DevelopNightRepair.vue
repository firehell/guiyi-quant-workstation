<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { readDevelopNightRepair } from '@/api/dataSystem'
import { useWorkstationRead } from '@/composables/useWorkstationRead'
import { formatBeijingInstant } from '@/utils/marketDisplay'

const props = defineProps<{ refreshRevision: number }>()
const { value: snapshot, state, refresh } = useWorkstationRead(readDevelopNightRepair)
watch(() => props.refreshRevision, refresh)
const filter = ref('')
const rows = computed(() => {
  const query = filter.value.trim().toLowerCase()
  return (snapshot.value?.items ?? []).filter(item =>
    item.symbol.includes(query) || item.contract.toLowerCase().includes(query))
})
const repaired = computed(() => snapshot.value?.items.reduce((total, item) => total + item.repaired_count, 0))
const corrected = computed(() => snapshot.value?.items.reduce((total, item) => total + item.corrected_count, 0))
</script>

<template>
  <section class="ws-panel system-wide">
    <h2>Develop 夜盘修复覆盖</h2>
    <p v-if="state === 'loading'" role="status">正在读取本地修复结果</p>
    <p v-else-if="state === 'error'" role="alert">本地修复结果不可读或待核验。</p>
    <template v-else-if="snapshot">
      <p class="ws-subtle">米筐修复快照 · 交易日 {{ snapshot.trading_day }} · 截至 {{ formatBeijingInstant(snapshot.cutoff) }}</p>
      <div class="ws-metrics">
        <div><small>核验合约</small><strong>{{ snapshot.items.length }}</strong></div>
        <div><small>补齐 1m</small><strong>{{ repaired }}</strong></div>
        <div><small>校正 1m</small><strong>{{ corrected }}</strong></div>
        <div><small>重算派生 Bar</small><strong>{{ snapshot.derived_count }}</strong></div>
      </div>
      <div class="system-filters"><label>筛选品种或合约 <input v-model="filter" type="search" placeholder="JM 或 JM2701"></label></div>
      <p v-if="!rows.length" role="status">该快照中没有匹配的合约。</p>
      <div v-else class="system-scroll">
        <table aria-label="Develop 夜盘修复覆盖">
          <thead><tr><th>品种</th><th>物理合约</th><th>核验 1m</th><th>补齐</th><th>校正</th><th>末个 1m 端点</th></tr></thead>
          <tbody><tr v-for="item in rows" :key="item.contract">
            <th scope="row">{{ item.symbol.toUpperCase() }}</th><td>{{ item.contract }}</td><td>{{ item.minute_count }}</td>
            <td>{{ item.repaired_count }}</td><td>{{ item.corrected_count }}</td><td>{{ formatBeijingInstant(item.last_1m) }}</td>
          </tr></tbody>
        </table>
      </div>
    </template>
  </section>
</template>
