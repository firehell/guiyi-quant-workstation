<script setup lang="ts">
import { ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { isAxiosError } from 'axios'
import { readNativeFillSample, readNativeSample, readPortfolioCommit, type NativeSample, type PortfolioCommit } from '@/api/simulationCenter'
import { formatBeijingInstant } from '@/utils/marketDisplay'
import './simulationWorkspace.css'

const route = useRoute()
const native = shallowRef<NativeSample>()
const paper = shallowRef<PortfolioCommit>()
const error = ref('')
watch(() => route.query, async (q, _, onCleanup) => {
  const pending = new AbortController()
  onCleanup(() => pending.abort())
  native.value = undefined
  paper.value = undefined
  error.value = ''
  try {
    if (q.source === 'simnow' && typeof q.account === 'string' && typeof q.fill === 'string' && q.at === undefined) {
      const result = await readNativeFillSample(q.account, q.fill, pending.signal)
      if (result.source !== 'SIMNOW_CTP' || result.alias !== q.account || !result.sample.fills.some(f => f.id === q.fill)) throw Error()
      if (!pending.signal.aborted) native.value = result
    } else if (q.source === 'simnow' && typeof q.account === 'string' && typeof q.at === 'string' && q.fill === undefined) {
      const result = await readNativeSample(q.account, q.at, pending.signal)
      if (result.source !== 'SIMNOW_CTP' || result.alias !== q.account || Date.parse(result.sample.observed_at) !== Date.parse(q.at)) throw Error()
      if (!pending.signal.aborted) native.value = result
    } else if (q.source === 'paper' && typeof q.run === 'string' && typeof q.seq === 'string' && /^[1-9]\d*$/.test(q.seq)) {
      const result = await readPortfolioCommit(q.run, Number(q.seq), pending.signal)
      if (result.source !== 'SUBING_PORTFOLIO_JOURNAL' || result.run_id !== q.run || result.sequence !== Number(q.seq)) throw Error()
      if (!pending.signal.aborted) paper.value = result
    } else throw Error()
  } catch (reason) {
    if (pending.signal.aborted) return
    const code = isAxiosError(reason) ? reason.response?.data?.detail?.code : undefined
    if (code === 'SIMULATION_FILL_LINK_UNVERIFIED') error.value = '本次采样的委托与成交关联核验失败。'
    else if (code === 'SIMULATION_SAMPLE_NOT_FOUND' || code === 'PORTFOLIO_COMMIT_NOT_FOUND') error.value = '指定账户下未找到该条记录。'
    else error.value = '无法核验所选账户记录，请核对来源、账户与采样身份。'
  }
}, { immediate: true })
</script>

<template>
  <main class="simulation-workspace">
    <RouterLink v-if="route.query.source === 'paper'" :to="{ name: 'subing-decision', query: { mode: 'history' } }">返回苏冰历史回放</RouterLink>
    <RouterLink v-else :to="{ name: 'simulations', query: { account: native?.alias, view: 'evidence' } }">返回模拟交易中心</RouterLink>
    <h1>账户证据</h1>
    <section v-if="native || paper" class="sim-context" aria-label="账户来源与快照">
      <dl class="sim-snapshot">
        <div><dt>账户来源</dt><dd>{{ native ? 'SimNow 柜台 · VeighNa CTP' : '苏冰共享 Paper · 本地独立账本' }}</dd></div>
        <div><dt>{{ native ? '账户' : '模型 Run' }}</dt><dd>{{ native?.alias ?? paper?.run_id }}</dd></div>
        <div><dt>{{ native ? '柜台采样时间' : '账本提交时间' }}</dt>
          <dd><time :datetime="native?.sample.observed_at ?? paper?.observed_at">{{ formatBeijingInstant(native?.sample.observed_at ?? paper?.observed_at, true) }}</time></dd>
        </div>
        <div><dt>快照状态</dt><dd>历史留存原件</dd></div>
      </dl>
    </section>
    <section v-if="native" class="sim-panel">
      <h2>{{ native.alias }} · SimNow 完整采样</h2>
      <p>交易日 {{ native.sample.trading_day }} · 代次 {{ native.sample.generation }} · {{ formatBeijingInstant(native.sample.observed_at) }}</p>
      <p>权益 {{ native.sample.account.equity }} · 可用 {{ native.sample.account.available }} · 保证金 {{ native.sample.account.margin }}</p>
      <h3>持仓（{{ native.sample.positions.length }}）</h3>
      <p v-if="!native.sample.positions.length">该次采样为空仓。<small> 快照 {{ formatBeijingInstant(native.sample.observed_at, true) }}</small></p>
      <p v-for="p in native.sample.positions" :key="p.id">{{ p.contract }} · {{ p.direction }} · {{ p.quantity }} 手</p>
      <h3>委托（{{ native.sample.orders.length }}）</h3>
      <p v-if="!native.sample.orders.length">该次采样无柜台委托。<small> 快照 {{ formatBeijingInstant(native.sample.observed_at, true) }}</small></p>
      <p v-for="o in native.sample.orders" :key="o.id">{{ o.id }} · {{ o.contract }} · 已成交 {{ o.filled }} / {{ o.quantity }}</p>
      <h3>成交（{{ native.sample.fills.length }}）</h3>
      <p v-for="f in native.sample.fills" :key="f.id"><strong v-if="route.query.fill === f.id">所选成交 · </strong>{{ f.id }} · 原生委托 {{ f.order_id }} · {{ f.contract }} · {{ f.quantity }} 手 × {{ f.price }}</p>
    </section>
    <section v-else-if="paper" class="sim-panel">
      <h2>苏冰共享 Paper 组合</h2>
      <p>Run {{ paper.run_id }} · 账本序号 {{ paper.sequence }} · 交易日 {{ paper.trading_day }}</p>
      <p>{{ formatBeijingInstant(paper.observed_at) }} · {{ paper.event_id }}</p>
      <p v-if="paper.account">组合权益 {{ paper.account.valuation_unproven?.length ? '待核验' : paper.account.equity ?? '未提供' }}
        · 组合保证金 {{ paper.account.valuation_unproven?.length ? '待核验' : paper.account.margin ?? '未提供' }}
        <span v-if="paper.account.valuation_unproven?.length"> · 估值待核验 {{ paper.account.valuation_unproven.join('、') }}</span></p>
      <p v-else>该序号的原始事件可核验，历史账户投影未单独保存。</p>
      <details><summary>账本事件哈希</summary><code>{{ paper.event_hash }}</code></details>
      <RouterLink to="/research/subing-decision">打开共享组合工作台</RouterLink>
    </section>
    <p v-else role="status">{{ error || '正在读取指定记录…' }}</p>
  </main>
</template>
