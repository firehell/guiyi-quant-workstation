<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from 'vue'
import request from '@/api/request'

type Row = Record<string, string>
type Report = Record<'fit' | 'factors' | 'loss' | 'causes' | 'exit' | 'capital' | 'extension' | 'pair' | 'parts' | 'contributions', Row[]>
const report = ref<Report>()
const error = ref(false)
const controller = new AbortController()
onScopeDispose(() => controller.abort())
onMounted(async () => {
  try {
    report.value = await request.get<unknown, Report>('/statistics-research/product-matrix/sprint9', { signal: controller.signal })
  } catch { if (!controller.signal.aborted) error.value = true }
})

const views = { fit: '品种与亏损', exit: '回吐保护', capital: '共享资金', extension: '12 月回测', pair: '模拟对账' }
const causes: Row = { cost: '费用转亏', roll: '换月退出', delivery: '交割处置', giveback: '浮盈回吐', early_reversal: '早期不利', long_hold: '长持亏损', other: '其他' }
const view = ref<keyof typeof views>('fit')
const tick = ref('1')
const windowDays = ref('165')
const search = ref('')
const status = ref('')
const selected = ref('UR')
const period = ref('60m')
const regime = ref('全部')
const fit = computed(() => report.value?.fit.filter(r => (!status.value || status.value === r.verdict)
  && (r.product + r.name).includes(search.value.trim().toUpperCase())) ?? [])
const item = computed(() => fit.value.find(r => r.product === selected.value) ?? fit.value[0])
const factors = computed(() => report.value?.factors.filter(r =>
  r.product === item.value?.product && r.period === period.value && r.regime === regime.value))
const loss = computed(() => report.value?.loss.find(r => r.product === item.value?.product && r.tick === tick.value))
const split = computed(() => report.value?.causes.filter(r => r.product === item.value?.product && r.tick === tick.value)
  .sort((a, b) => Number(b.loss) - Number(a.loss)))
const rows = computed(() => report.value?.[view.value].filter(r =>
  (view.value === 'pair' || r.tick === tick.value) && (view.value !== 'capital' || r.window === windowDays.value)))
const money = (n: string) => Number(n).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
function contributions(row: Row) {
  return report.value?.contributions.filter(r => r.run_id === row.run_id)
}
function delta(row: Row) {
  return report.value?.parts.filter(r => r.group === row.group && r.day === row.day && Number(r.delta) !== 0)
    .map(r => r.product.toUpperCase() + ' ' + money(r.delta)).join(' · ') || '各品种一致'
}
const legacy = 'htdy_range_v1'
</script>

<template>
  <p v-if="error" role="status">第九批结果尚未齐备或原件校验失败。</p>
  <p v-else-if="!report" role="status">正在校验第九批结果…</p>
  <section v-else class="research-stack ninth" aria-label="第九批研究">
    <div class="research-subnav">
      <button v-for="(name, id) in views" :key="id" type="button" :aria-current="view === id ? 'page' : undefined" @click="view = id">{{ name }}</button>
      <label v-if="view !== 'pair'">单边滑点 <select v-model="tick"><option value="1">1 跳</option><option value="2">2 跳</option></select></label>
    </div>
    <template v-if="view === 'fit'">
      <p>火天大有 · 每品种独立 100 万 · 60 分钟。42 个品种 726 日，PS 单列 461 日。方向与环境来自交易分组，仅用于安排复验。</p>
      <div class="research-subnav">
        <input v-model="search" aria-label="查找品种" type="search" placeholder="代码或中文名">
        <select v-model="status" aria-label="复验分类">
          <option value="">全部分类</option>
          <option v-for="k in ['优先复验', '观察', '暂缓']" :key="k">{{ k }}</option>
        </select>
        <span>{{ fit.length }} / 43 个品种</span>
      </div>
      <article v-if="item && loss">
        <h3>{{ item.product }} · {{ item.name }}　{{ item.verdict }}</h3>
        <p>{{ item.reason }}　{{ item.flags }}</p>
        <p>{{ item.direction }}　{{ item.regime }}　留出复核 · {{ item.holdout }}　15 分钟 · {{ item.entry15 }}</p>
        <template v-if="item.entry15 === '主窗全量可复核'">
          <p>15 分钟入场 · 主窗双档净利增加且回撤减少的组别为 {{ item.entry_improved || '无' }}。B 逆势过滤，C 趋势强度，D 偏离均线，E 延后确认，F 极端位置。</p>
          <p>通过主窗稳健初筛后再查早期短窗 · {{ item.entry_history }}。历史均已见，不能视为独立盲验。</p>
        </template>
        <p>已平 {{ loss.closed }} 笔，亏损 {{ loss.losses }} 笔，亏损合计 {{ money(loss.loss_total) }} 元。下列原因互斥，金额按绝对值计。</p>
        <div class="losses">
          <div v-for="row in split" :key="row.cause">
            <small>{{ causes[row.cause] }} · {{ row.count }} 笔</small>
            <strong>{{ money(row.loss) }}</strong>
            <meter min="0" :max="Number(loss.loss_total) || 1" :value="Number(row.loss)" :aria-label="causes[row.cause]" />
          </div>
        </div>
        <details>
          <summary>查看独立因子检验</summary>
          <p>各检验族分别统计，方向与波动幅度分列。通过检验只说明历史关联。不能据此推算交易净收益。</p>
          <div class="research-subnav">
            <label>因子周期 <select v-model="period"><option v-for="v in ['5m','15m','30m','60m']" :key="v">{{ v }}</option></select></label>
            <label>因子环境 <select v-model="regime"><option v-for="v in ['全部','往返低波','往返高波','趋势低波','趋势高波']" :key="v">{{ v }}</option></select></label>
          </div>
          <div class="research-table-wrap">
            <table class="research-table" aria-label="独立因子检验">
              <thead><tr><th>检验族</th><th>目标</th><th>交易日</th><th>总项</th><th>不足</th><th>主检通过</th><th>严格通过</th><th>主检通过项</th></tr></thead>
              <tbody><tr v-for="r in factors" :key="r.study + r.target">
                <th>{{ r.study }}</th><td>{{ r.target }}</td><td>{{ r.days }}</td><td>{{ r.total }}</td><td>{{ r.insufficient }}</td>
                <td>{{ r.main }}</td><td>{{ r.strict }}</td><td>{{ r.passed || '—' }}</td>
              </tr></tbody>
            </table>
          </div>
        </details>
        <details><summary>查看口径与回测原件 ID</summary>
          <p>依次识别费用转亏、换月、交割处置、曾顺行至少 2 ATR、前三根内无顺行即退出、持有至少 20 根与其余亏损。亏损金额无法直接当作改规则后可节省的损失。</p>
          <code>{{ loss.run_id }}</code>
        </details>
      </article>
      <div class="research-table-wrap">
        <table class="research-table" aria-label="第九批品种适配">
          <thead><tr><th>选择品种</th><th>复验分类</th><th>交易日</th><th>1 跳净额</th><th>2 跳净额</th><th>2 跳日结回撤</th><th>2 跳最大单亏</th><th>成交手数</th><th>日结保证金峰值</th></tr></thead>
          <tbody><tr v-for="r in fit" :key="r.product">
            <th><button type="button" :aria-pressed="item?.product === r.product" @click="selected = r.product">{{ r.product }} · {{ r.name }}</button></th>
            <td>{{ r.verdict }}</td><td>{{ r.days }}</td><td>{{ money(r.net1) }}</td><td>{{ money(r.net2) }}</td><td>{{ money(r.dd2) }}%</td>
            <td>{{ money(r.worst2) }}</td><td>{{ r.lots }}</td><td>{{ money(r.peak_margin) }}</td>
          </tr></tbody>
        </table>
      </div>
    </template>
    <template v-else>
      <p v-if="view === 'exit'">火天 A 六品种 · 20 万元 · 726 日。开仓后顺行收盘价差达到 2 ATR，回吐至少一半时申请退出。原反向与换月优先。</p>
      <template v-if="view === 'capital'">
        <label>独立窗口 <select v-model="windowDays">
          <option value="165">2026-04-01 至 12-02 · 165 日</option>
          <option value="561">2023-12-04 至 2026-03-31 · 561 日</option>
        </select></label>
        <p>20 万元共享账户。先确定焦煤目标手数再检查准入，4 手沿用原版。30% 仅限制新增风险，持仓中可超出。两个窗口均从空仓启动。</p>
      </template>
      <p v-if="view === 'extension'">12 月 3 日至 18 日共 12 个交易日，A 全部 60 分钟，B 沪锌用 5 分钟。申报费低档沿用前窗假设。17 日另从空仓启动 2 日对照，窗口有重叠。</p>
      <p v-if="view === 'pair'">12 月 17、18 日 · 旧版价内滑点 1 跳。按相同实月、信号、角色和方向关联成交。执行一致要求提交时间、成交分钟、手数、价格及费用相同，另查信号确认时间。启动和缺口影响样本。差额为模拟减回测。尿素两日的盘中费率与盘后费率有差异，两边均无该品种成交。</p>
      <div class="research-table-wrap">
        <table class="research-table" :aria-label="views[view] + '对照'">
          <thead><tr>
            <template v-if="view === 'pair'"><th>组别与交易日</th><th>模拟净额</th><th>回测净额</th><th>差额</th><th>模拟成交</th><th>回测成交</th><th>已关联</th><th>执行一致</th><th>含确认时间一致</th><th>日末持仓相同</th></template>
            <template v-else>
              <th>场景</th><th>净损益</th><th>日结最大回撤</th>
              <template v-if="view === 'exit'"><th>分钟最大回撤</th><th>净增量</th><th>已平笔数</th></template>
              <template v-if="view === 'capital'"><th>火天净额</th><th>焦煤净额</th><th>焦煤开仓</th><th>焦煤拒绝</th><th>占用冲突</th><th>保证金峰值</th><th>同亏日</th></template>
              <template v-if="view === 'extension'"><th>起始日</th><th>成交笔数</th><th>已平笔数</th></template>
            </template>
            <th v-if="view === 'pair'">分品种差额</th>
          <th v-if="view === 'extension'">净额拆分</th>
          <th>回测原件 ID</th>
          </tr></thead>
          <tbody><tr v-for="r in rows" :key="r.run_id + (r.day ?? '')">
            <template v-if="view === 'pair'"><th>{{ r.group }} · {{ r.day }}</th><td>{{ money(r.paper_net) }}</td><td>{{ money(r.native_net) }}</td>
              <td>{{ money(r.delta) }}</td><td>{{ r.paper_fills }}</td><td>{{ r.native_fills }}</td><td>{{ r.aligned }}</td><td>{{ r.same_execution }}</td><td>{{ r.same_fields }}</td><td>{{ r.position_match === '1' ? '是' : '否' }}</td></template>
            <template v-else>
              <th v-if="view === 'exit'">{{ r.case === 'A' ? '原版 A' : '回吐保护' }}</th>
              <th v-if="view === 'capital'">{{ r.lots }} 手 · {{ r.cap === '30' ? '30% 限开' : '不限开' }}</th>
              <th v-if="view === 'extension'">{{ r.group }} · {{ r.policy === legacy ? '滑点计入价格' : '独立扣费' }}</th>
              <td>{{ money(r.net) }}</td><td>{{ money(r.dd_pct) }}%</td>
              <template v-if="view === 'exit'"><td>{{ money(r.minute_dd_pct) }}%</td><td>{{ money(r.delta) }}</td><td>{{ r.closed }}</td></template>
              <template v-if="view === 'capital'"><td>{{ money(r.ht_net) }}</td><td>{{ money(r.jm_net) }}</td><td>{{ r.jm_opens }}</td><td>{{ r.jm_rejected }}</td>
                <td>{{ r.jm_competition }}</td><td>{{ money(r.peak_margin_pct) }}%</td><td>{{ r.both_loss_days }}</td></template>
              <template v-if="view === 'extension'"><td>{{ r.start }}</td><td>{{ r.fills }}</td><td>{{ r.closed }}</td></template>
            </template>
            <td v-if="view === 'pair'">{{ delta(r) }}</td>
            <td v-if="view === 'extension'">
              <details><summary>查看六品种</summary>
                <p v-for="part in contributions(r)" :key="part.product">{{ part.product.toUpperCase() }} · {{ money(part.net) }} 元 · {{ part.fills }} 笔成交</p>
              </details>
            </td>
            <td><details><summary>{{ r.run_id.slice(0, 10) }}…</summary><code>{{ r.run_id }}</code></details></td>
          </tr></tbody>
        </table>
      </div>
    </template>
    <small>仅供已见历史研究。独立账户净额不可相加，研究结论不改变当前账户或策略。</small>
  </section>
</template>

<style scoped>
.ninth article { padding: 12px 16px; background: var(--el-fill-color-light); border-radius: 8px; }
.ninth p { margin: 6px 0; line-height: 1.65; }
.losses { display: grid; grid-template-columns: repeat(auto-fit, minmax(128px, 1fr)); gap: 12px; margin: 12px 0; }
.losses strong, meter { display: block; width: 100%; font-variant-numeric: tabular-nums; }
.losses strong { margin-top: 4px; }
button[aria-pressed=true] { font-weight: bold; text-decoration: underline; }
code { overflow-wrap: anywhere; white-space: normal; }
</style>
