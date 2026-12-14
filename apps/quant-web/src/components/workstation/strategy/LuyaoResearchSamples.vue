<script setup lang="ts">
import type { LuyaoBlindArchive, LuyaoFlowSample, LuyaoSample } from '@/api/strategyCenter'
import { classicPatternNames, classicPatternStates } from '@/utils/classicPatterns'
import { formatBeijingInstant, formatDecimalText } from '@/utils/marketDisplay'

defineProps<{ archive?: LuyaoBlindArchive; samples: LuyaoSample[]; intraday?: { status: string; sample?: LuyaoFlowSample } }>()
const triggers = { BREAKOUT: classicPatternStates.BREAKOUT, RETEST: classicPatternStates.RETEST, TOUCH: '趋势线触及' }
</script>

<template>
  <div>
    <section v-if="archive">
      <h3>盲标入场验证</h3>
      <p v-if="archive.status !== 'AVAILABLE'">回测中心盲标档案暂不可读。</p>
      <p v-else-if="!archive.studies.length">暂无已揭盲批次。</p>
      <section v-for="study in archive.studies" :key="study.study_id">
        <h4><RouterLink :to="{ name: 'backtests', query: { view: 'luyao-blind', study: study.study_id } }">
          {{ formatBeijingInstant(study.revealed_at) }} · 查看双评与逐窗走势
        </RouterLink></h4>
        <p v-if="study.protocol === 'luyao_blind_close_30m_v1'">早期对照批，窗口与历史回测重叠。</p>
        <div class="observations"><table>
          <thead><tr><th>样本</th><th>后续可评分 / 窗口</th><th>同向做</th><th>仅一方做</th><th>反向做</th><th>均放弃</th>
            <th>同锚线 / 同分时路线</th><th>同路线同触发时点</th><th>同向做中空间不足 / 达标 / 未知</th></tr></thead>
          <tbody><tr v-for="g in study.groups" :key="g.sampling_arm + g.cohort">
            <td>{{ g.cohort === 'discovery' ? '发现' : '复验' }} · {{ g.sampling_arm === 'natural' ? '自然' : g.sampling_arm === 'opportunity' ? '机会' : '原始批次' }}</td>
            <td>{{ g.scored }} / {{ g.cases }}</td><td>{{ g.joint_take }}</td><td>{{ g.one_take }}</td><td>{{ g.opposite_take }}</td><td>{{ g.both_skip }}</td>
            <td>{{ g.anchor }} / {{ g.reversal }}</td><td>{{ g.same_trigger }}</td><td>{{ g.vetoed }} / {{ g.space_clear }} / {{ g.space_unknown }}</td>
          </tr></tbody>
        </table></div>
      </section>
      <p>空间按截点收盘价与当时已确认的最近对侧拐点复核。开仓数为评者意向。净收益与回撤待独立成交回测。</p>
    </section>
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
