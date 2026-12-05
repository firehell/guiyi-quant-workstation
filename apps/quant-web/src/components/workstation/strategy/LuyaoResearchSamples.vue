<script setup lang="ts">
import type { LuyaoFlowSample, LuyaoSample } from '@/api/strategyCenter'
import { classicPatternNames, classicPatternStates } from '@/utils/classicPatterns'
import { formatBeijingInstant, formatDecimalText } from '@/utils/marketDisplay'

defineProps<{ samples: LuyaoSample[]; intraday?: { status: string; sample?: LuyaoFlowSample } }>()
const triggers = { BREAKOUT: classicPatternStates.BREAKOUT, RETEST: classicPatternStates.RETEST, TOUCH: '趋势线触及' }
</script>

<template>
  <div>
    <h3>30 分钟确认形态</h3>
    <p v-if="samples.length">按物理合约及主力分段回放。一次形态可产生多次观察，参考价取观察 K 线收盘价。</p>
    <p v-else>历史形态样本暂不可读。</p>
    <section v-for="sample in samples" :key="sample.segment_id + sample.since + sample.through" class="luyao-sample">
      <h4>{{ sample.physical_contract }} · {{ sample.since }} 至 {{ sample.through }}</h4>
      <p>{{ sample.bars }} 根窗口内 K 线 · 窗口前预热 {{ sample.warmup_bars }} 根 · {{ sample.setups.length }} 次形态观察</p>
      <div v-if="sample.setups.length" class="observations">
        <table>
          <thead><tr><th>可用时间（北京）</th><th>形态</th><th>事件</th><th>方向</th><th>观察参考价</th></tr></thead>
          <tbody>
            <tr v-for="setup in sample.setups" :key="setup.pattern_id + setup.available_at + setup.trigger + setup.side">
              <td>{{ formatBeijingInstant(setup.available_at) }}</td><td>{{ classicPatternNames[setup.kind] }}</td>
              <td>{{ triggers[setup.trigger] }}</td><td>{{ setup.side === 'LONG' ? '多' : '空' }}</td>
              <td>{{ setup.reference_price }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <details><summary>输入身份</summary><p>主力分段 <code>{{ sample.segment_id }}</code></p>
        <p>行情修订 <code>{{ sample.source_revision }}</code></p></details>
    </section>
    <section v-if="intraday" class="flow-sample">
      <h3>1 分钟分时反转探针</h3>
      <p>归一的研究筛选仅使用价格、成交量与持仓量变化。课程要求的绝对区位和市场情绪尚待核验。</p>
      <template v-if="intraday.status === 'RESEARCH_SAMPLE' && intraday.sample">
        <h4>{{ intraday.sample.physical_contract }} · {{ intraday.sample.since }} 至 {{ intraday.sample.through }}</h4>
        <p>{{ intraday.sample.observed_sessions }} 个交易时段 · {{ intraday.sample.bars }} 根分钟 K 线 · {{ intraday.sample.count }} 次筛选命中
          （多向 {{ intraday.sample.counts_by_side.LONG ?? 0 }} 次，空向 {{ intraday.sample.counts_by_side.SHORT ?? 0 }} 次）</p>
        <div v-if="intraday.sample.examples.length" class="observations">
          <table>
            <caption>分时样例（{{ intraday.sample.examples.length }} 条）</caption>
            <thead><tr><th>收盘时间（北京）</th><th>方向</th><th>收盘价</th><th>成交量</th><th>持仓量变化</th></tr></thead>
            <tbody>
              <tr v-for="item in intraday.sample.examples" :key="item.bar_end + item.side">
                <td>{{ formatBeijingInstant(item.bar_end) }}</td><td>{{ item.side === 'LONG' ? '多' : '空' }}</td>
                <td>{{ formatDecimalText(item.close, { minimumFractionDigits: 0, maximumFractionDigits: 8 }) }}</td>
                <td>{{ formatDecimalText(item.volume, { maximumFractionDigits: 0 }) }}</td>
                <td>{{ formatDecimalText(item.open_interest_change, { maximumFractionDigits: 0, signed: true }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <details><summary>探针来源与版本</summary><p>{{ intraday.sample.source }}</p>
          <p>探针配置 <code>{{ intraday.sample.profile_id }}</code></p>
          <p>行情修订 <code>{{ intraday.sample.source_revision }}</code></p></details>
      </template>
      <p v-else>分时样本暂不可读。</p>
    </section>
  </div>
</template>

<style scoped>
.luyao-sample { margin-block: 16px; }
.luyao-sample h4, .luyao-sample p { margin-block: 6px; }
.observations { overflow: auto; }
table { border-collapse: collapse; width: 100%; }
th, td { padding: 5px 10px; text-align: left; white-space: nowrap; border-bottom: 1px solid var(--gy-border-subtle); }
details { margin-block: 8px; color: var(--gy-text-secondary); }
.flow-sample { border-top: 1px solid var(--gy-border); margin-top: 16px; padding-top: 8px; }
caption { text-align: left; }
summary { cursor: pointer; }
code { overflow-wrap: anywhere; }
</style>
