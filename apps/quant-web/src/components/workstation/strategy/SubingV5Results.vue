<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SubingV5Item } from '@/api/strategyCenter'
import { formatDecimalText } from '@/utils/marketDisplay'

const props = defineProps<{ items: SubingV5Item[]; scopeOnly?: boolean }>()
const stress = ref(false)
const page = ref(0)
const pageSize = 7
const complete = computed(() => props.items.filter(row => row.status === 'COMPLETE'))
const reasons: Record<string, string> = {
  LIMIT_ONLY: '仅核实限价委托', ORDER_RULES_UNVERIFIED: '市价委托规则待核实', WARMUP: '预热数据不足',
  INDEX_NOT_ADMITTED: '股指组合暂不支持', ROLL_EXIT_UNFILLED: '换月未平旧仓',
}
const incomplete = computed(() => props.items.filter(row => row.status !== 'COMPLETE'))
const windows = computed(() => {
  const groups = new Map<string, SubingV5Item[]>()
  const visible = props.scopeOnly ? complete.value : complete.value.slice(page.value * pageSize, (page.value + 1) * pageSize)
  for (const item of visible) {
    const window = item.start + ' 至 ' + item.end
    if (!groups.has(window)) groups.set(window, [])
    groups.get(window)!.push(item)
  }
  return groups
})
function amount(value: string) {
  return formatDecimalText(value, { grouping: true, maximumFractionDigits: 2 })
}
</script>

<template>
  <div class="v5">
    <p><strong>{{ items.length - incomplete.length }} / {{ items.length }} 个品种完成</strong> · 每个品种独立 100 万元起步，按日结权益计算回撤。尚未完成独立样本外验证。</p>
    <template v-if="!scopeOnly">
      <p>各窗口按每边 1 跳净损益排序，含逐日手续费和期末未平仓估值。2 跳使用独立账户。</p>
      <label><input v-model="stress" type="checkbox"> 同时显示每边 2 跳压力测试</label>
    </template>
    <section v-for="[window, group] in windows" :key="window">
      <h4>{{ window }} · {{ group.length }} 个品种{{ !scopeOnly && complete.length > pageSize ? '（本页）' : '' }}</h4>
      <p v-if="scopeOnly">{{ group.map(row => row.label).join('　') }}</p>
      <div v-else class="results">
        <table>
          <thead><tr><th>品种</th><th>每边滑点</th><th>净损益（元）</th><th>最大回撤</th><th>已平 / 未平</th><th>研究 Run</th></tr></thead>
          <tbody v-for="row in group" :key="row.product">
            <template v-for="account in stress ? [row.primary, row.stress] : [row.primary]" :key="account?.run_id">
              <tr v-if="account" :class="{ stress: account === row.stress }">
                <th scope="row">{{ row.label }}</th>
                <td>{{ account.slippage_ticks }} 跳{{ account === row.stress ? ' · 压测' : '' }}</td>
                <td :class="{ gain: Number(account.net_pnl) > 0, loss: Number(account.net_pnl) < 0 }">{{ amount(account.net_pnl) }}</td><td>{{ account.max_drawdown_pct }}%</td>
                <td>{{ account.closed }} / {{ account.open }}</td>
                <td><details><summary>{{ account.run_id.slice(0, 8) }}…</summary><code>{{ account.run_id }}</code></details></td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>
    </section>
    <footer v-if="!scopeOnly && complete.length > pageSize">
      <button :disabled="page === 0" @click="page--">上一页</button>
      {{ page + 1 }} / {{ Math.ceil(complete.length / pageSize) }}
      <button :disabled="(page + 1) * pageSize >= complete.length" @click="page++">下一页</button>
    </footer>
    <details v-if="incomplete.length" class="blocked">
      <summary>未完成的 {{ incomplete.length }} 个品种 · 不计入收益比较</summary>
      <p v-for="item in incomplete" :key="item.product">{{ item.label }} · {{ reasons[item.status] ?? item.status }} · {{ item.start }} 至 {{ item.end }}</p>
    </details>
  </div>
</template>

<style scoped>
.v5 { min-width: 0; }
h4, .blocked { margin: 18px 0 8px; }
.results { overflow-x: auto; }
thead { background:var(--gy-table-header); }
.gain { color:var(--gy-up); }
.loss { color:var(--gy-down); }
footer { display:flex; align-items:center; justify-content:flex-end; gap:10px; margin:12px 0; }
button { background:var(--gy-bg-canvas); border:1px solid var(--gy-border); padding:6px 10px; color:inherit; border-radius:5px; }
button:enabled { cursor:pointer; }
button:disabled { opacity:.5; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { white-space: nowrap; padding: 9px 12px; border-bottom: 1px solid currentColor; border-color: color-mix(in srgb, currentColor 14%, transparent); text-align: right; }
th:first-child, td:last-child { text-align: left; }
.stress { background: color-mix(in srgb, currentColor 4%, transparent); }
summary, label { cursor: pointer; }
code { display: block; max-width: 20ch; white-space: normal; overflow-wrap: anywhere; user-select: all; }
</style>
