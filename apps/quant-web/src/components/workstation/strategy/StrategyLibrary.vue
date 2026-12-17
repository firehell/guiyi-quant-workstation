<script setup lang="ts">
import { computed } from 'vue'
import type { StrategyDefinition } from '@/api/strategyCenter'
import { guideFor } from './strategyGuide'
import StrategySketch from './StrategySketch.vue'

const props = defineProps<{ items: StrategyDefinition[]; table: boolean; scope: string; runtime: Record<string, string> }>()
const sorted = computed(() => props.items.map(item => ({ item, guide: guideFor(item) })))
const groups = computed(() => [
  { label: '模拟与研究', mini: false, entries: sorted.value.filter(r => r.item.domain !== 'newow') },
  { label: '牛哇系列', mini: true, entries: sorted.value.filter(r => r.item.domain === 'newow') },
].filter(group => group.entries.length))
const paths: Record<string, string> = {
  flame: 'M12 2c0 6-4 7-2 11-3 0-4-2-4-4-6 10 6 17 12 10 4-5 0-11-6-17Z',
  'layers-3': 'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  'git-fork': 'M6 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm12 0a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM6 8v2q0 3 3 3h6q3 0 3-3V8m-6 5v3m0 6a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z',
}
function target(item: StrategyDefinition, section = 'summary') {
  return { name: 'strategies', params: { strategyId: item.strategy_id },
    query: { section, layout: props.table ? 'table' : undefined } }
}
</script>

<template>
  <div class="library" aria-label="策略目录" role="region">
    <div v-if="table" class="comparison">
      <table>
        <thead><tr><th>策略</th><th>主要逻辑</th><th>周期</th><th>当前用途</th><th>运行读回</th></tr></thead>
        <tbody>
          <tr v-for="{ item, guide } in sorted" :key="item.strategy_id">
            <th scope="row"><RouterLink :to="target(item)">{{ item.domain === 'newow' ? '牛哇' : '' }}{{ item.name }}</RouterLink></th>
            <td>{{ guide.style }}</td><td>{{ guide.time }}</td><td :style="{ color: guide.color }">{{ guide.stage }}</td>
            <td>{{ runtime[item.domain] }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <template v-else>
      <section v-for="group in groups" :key="group.label" :class="{ mini: group.mini }">
        <h2>{{ group.label }} <small>{{ group.entries.length }}{{ group.mini ? ' · 图表观察' : '' }}</small></h2>
        <div class="deck">
          <article v-for="{ item, guide } in group.entries" :key="item.strategy_id" :style="{ '--tone': guide.color }">
            <header>
              <span v-if="guide.icon" class="icon" aria-hidden="true">
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path :d="paths[guide.icon]" /></svg>
              </span>
              <h3><RouterLink :to="target(item)">{{ guide.name }}</RouterLink></h3>
              <span v-if="group.mini" aria-hidden="true">↗</span>
              <span v-else class="tag">{{ guide.stage }}</span>
            </header>
            <p v-if="!group.mini">{{ guide.idea }}</p>
            <StrategySketch :guide="guide" />
            <p v-if="group.mini">{{ guide.idea }}</p>
            <template v-else>
              <dl><dt>周期</dt><dd>{{ guide.time }}</dd>
                <dt>{{ item.strategy_id === 'htdy_60m' ? '模拟' : '回测' }}</dt>
                <dd>{{ item.strategy_id === 'subing_v5' && scope ? scope : guide.scope }}</dd>
              </dl>
              <footer>
                <span>策略介绍 →</span>
                <RouterLink v-if="item.strategy_id === 'htdy_60m'" :to="target(item, 'simulation')">模拟表现</RouterLink>
                <RouterLink v-else :to="target(item, 'performance')">历史表现</RouterLink>
              </footer>
            </template>
          </article>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.library { container-type: inline-size; }
h2, header, footer { display:flex; align-items:center; gap:10px; }
h2 { font-size:15px; margin:22px 0 12px; }
h2::after { content:''; height:1px; flex:1; background:var(--gy-border); }
small, dt { font-size:12px; font-weight:400; color:var(--gy-text-muted); }
.deck { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:14px; }
.mini .deck { grid-template-columns:repeat(4,minmax(0,1fr)); }
article, .comparison { border:1px solid var(--gy-border); border-radius:var(--gy-radius-md); background:var(--gy-bg-panel); }
article { padding:18px; display:flex; flex-direction:column; gap:14px; position:relative; }
article:hover, article:focus-within { border-color:var(--tone); }
.icon { display:grid; place-items:center; width:32px; height:32px; color:var(--tone); background:color-mix(in srgb,var(--tone) 11%,transparent); border-radius:7px; }
h3 { margin:0 auto 0 0; font-size:18px; }
a, footer { text-decoration:none; color:var(--gy-link); }
h3 a { color:inherit; }
h3 a::after { position:absolute; inset:0; content:''; z-index:1; }
.tag { font-size:12px; color:var(--tone); }
.tag::before { content:'●'; margin-right:5px; font-size:10px; }
p { margin:0; color:var(--gy-text-secondary); line-height:1.8; min-height:3.6em; }
dl { display:grid; grid-template-columns:max-content 1fr; align-items:baseline; gap:8px 12px; margin:0 0 4px; font-size:13px; }
dd { margin:0; }
footer { justify-content:space-between; font-size:13px; margin-top:auto; border-top:1px solid var(--gy-border); padding-top:13px; }
footer a { position:relative; z-index:2; }
footer a:hover, th a:hover { text-decoration:underline; }
.mini article { padding:15px; }
.mini h3 { font-size:16px; }
.mini p { font-size:13px; }
.comparison { margin-top:20px; overflow:auto; }
table { width:100%; border-collapse:collapse; white-space:nowrap; }
td:last-child { white-space:normal; min-width:160px; }
th,td { text-align:left; padding:14px; border-bottom:1px solid var(--gy-border-subtle); }
thead th { background:var(--gy-table-header); font-size:13px; color:var(--gy-text-secondary); }
@container (max-width: 920px) { .mini .deck { grid-template-columns:repeat(2,minmax(0,1fr)); } article { padding:13px; } h3 { font-size:16px; } }
@container (max-width: 760px) { .deck { grid-template-columns:repeat(2,minmax(0,1fr)); } }
@container (max-width: 520px) { .deck, .mini .deck { grid-template-columns:1fr; } p { min-height:0; } }
</style>
