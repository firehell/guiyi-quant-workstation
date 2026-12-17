<script setup lang="ts">
import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { readHtdyStudy, type HtdyStudy } from '@/api/strategyCenter'
import { formatDecimalText } from '@/utils/marketDisplay'

const controller = new AbortController()
const study = shallowRef<HtdyStudy>()
const failed = ref(false)
const stress = ref(false)
const page = ref(0)
const size = 7
const completed = computed(() => study.value?.items.filter(item => item.status === 'COMPLETE') ?? [])
const incomplete = computed(() => study.value?.items.filter(item => item.status !== 'COMPLETE') ?? [])
const visible = computed(() => completed.value.slice(page.value * size, (page.value + 1) * size)
  .map(item => ({ ...item, account: stress.value ? item.stress : item.primary })))
void readHtdyStudy(controller.signal).then(result => {
  if (result.status === 'HISTORICAL_RESULT' && result.study === 'htdy60-43-3y-20261215') study.value = result
  else failed.value = true
}).catch(() => { failed.value = true })
onScopeDispose(() => controller.abort())
</script>

<template>
  <section aria-label="末端信号历史研究">
    <header>
      <h2>60 分钟 · 末端信号研究</h2>
      <div><button :aria-pressed="!stress" @click="stress = false">单边 1 跳</button>
        <button :aria-pressed="stress" @click="stress = true">单边 2 跳 · 压测</button></div>
    </header>
    <p v-if="failed" role="alert">历史研究归档读取或校验失败，请刷新重试。</p>
    <template v-else-if="study">
      <p>研究区间 {{ study.start }} 至 {{ study.end }} · 首个日结 {{ study.first_settlement }} · {{ study.items.length }} 个品种中 {{ completed.length }} 个完成，{{ incomplete.length }} 个未完成</p>
      <div class="scroll">
        <table>
          <thead><tr><th>品种</th><th>净损益（元）</th><th>最大回撤</th><th>已平笔数</th><th>研究 Run</th></tr></thead>
          <tbody><tr v-for="{ product, label, account } in visible" :key="product">
            <th scope="row">{{ label }}</th>
            <template v-if="account">
              <td :class="{ up: Number(account.net_pnl) > 0, down: Number(account.net_pnl) < 0 }">{{ formatDecimalText(account.net_pnl, { grouping: true, signed: true }) }}</td>
              <td>{{ account.max_drawdown_pct }}%</td><td>{{ account.closed }}</td>
              <td><details><summary>{{ account.run_id.slice(0,8) }}…</summary><code>{{ account.run_id }}</code></details></td>
            </template>
            <td v-else colspan="4">账户记录缺失</td>
          </tr></tbody>
        </table>
      </div>
      <footer>每品种独立 100 万元 · 含期末未平仓估值
        <div><button :disabled="!page" @click="page--">上一页</button>
          {{ page + 1 }} / {{ Math.ceil(completed.length / size) }}
          <button :disabled="(page + 1) * size >= completed.length" @click="page++">下一页</button></div>
      </footer>
      <details v-if="incomplete.length"><summary>未完成的 {{ incomplete.length }} 个品种</summary>
        <p v-for="item in incomplete" :key="item.product">{{ item.label }} · {{ item.status }}</p>
      </details>
      <p>最近 32 根完成线重建末端信号。原版图形会重绘，未开放通用因果回测。此处仅展示固定窗口历史研究，不能代替样本外验证。</p>
      <RouterLink to="/backtests?view=htdy-portfolios">查看六品种共享资金研究 →</RouterLink>
    </template>
    <p v-else>正在核验历史研究…</p>
  </section>
</template>

<style scoped>
header, footer { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px; }
h2 { font-size:17px; margin:0; }
button { background:var(--gy-bg-canvas); border:1px solid var(--gy-border); border-radius:5px; padding:6px 10px; color:inherit; }
button[aria-pressed="true"] { background:var(--gy-bg-selected); color:var(--gy-link); }
button:disabled { opacity:.5; }
summary, button:enabled { cursor:pointer; }
p,footer { color:var(--gy-text-secondary); margin:14px 0; }
.scroll { overflow:auto; }
table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; }
th, td { padding:11px; text-align:right; white-space:nowrap; border-bottom:1px solid var(--gy-border-subtle); }
thead { background:var(--gy-table-header); }
th:first-child, th:last-child, td:last-child { text-align:left; }
code { display:block; max-width:20ch; white-space:normal; overflow-wrap:anywhere; }
.up { color:var(--gy-up); }
.down { color:var(--gy-down); }
a { color:var(--gy-link); }
</style>
