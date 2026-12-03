<script setup lang="ts">
import { computed } from 'vue'
import { formatBeijingInstant, formatDecimalText } from '@/utils/marketDisplay'
import { recordingStateLabel } from '@/utils/newowRecording'
import type { MarketAfterCloseFrame } from '@/types/referenceTrading'

const props = defineProps<{
  frames?: MarketAfterCloseFrame[]
  inputs: { name: string; frames?: MarketAfterCloseFrame[] }[]
}>()
const emit = defineEmits<{ action: [value: Record<string, unknown>] }>()
const frame = computed(() => props.frames?.at(-1))
function frameState(frame: MarketAfterCloseFrame) {
  return recordingStateLabel({ main_state: frame.main_state, availability: frame.availability?.status })
}
const labels: Record<string, string> = {
  a: '趋势 A', b: '趋势 B', upper: '区间上沿', lower: '区间下沿',
  ma35: 'MA35', ma45: 'MA45', ma10_display_v1: 'MA10',
}
const values = computed(() => Object.entries(frame.value?.main_values ?? {}).filter(([, value]) => value != null))
const inputsAtFrame = computed(() => props.inputs.map(input => {
  const result = frame.value
  const peers = result ? (input.frames ?? []).filter(item =>
    Date.parse(item.bar_end) === Date.parse(result.bar_end) &&
    item.trading_day === result.trading_day && item.physical_contract === result.physical_contract &&
    item.frequency === result.frequency && item.product === result.product &&
    !!result.source_bar_sha256 && item.source_bar_sha256 === result.source_bar_sha256) : []
  return { name: input.name, frame: peers.length === 1 ? peers[0] : undefined, loaded: !!input.frames }
}))
</script>

<template>
  <div class="logic-evidence">
    <h4>已归档策略状态</h4>
    <p v-if="!frame">当前组合暂无可读的状态快照。</p>
    <template v-else>
      <p>{{ frame.physical_contract }} · {{ frame.frequency }} · {{ formatBeijingInstant(frame.bar_end) }}</p>
      <dl>
        <dt>策略状态</dt><dd>{{ frameState(frame) }}</dd>
        <dt>公式版本</dt><dd><code>{{ frame.formula_versions.join(' / ') }}</code></dd>
        <dt>计算分段</dt><dd><code>{{ frame.calculation_segment_id }}</code></dd>
        <template v-for="[key, value] in values" :key="key">
          <dt>{{ labels[key] ?? key }}</dt><dd>{{ formatDecimalText(value, { maximumFractionDigits: 4 }) }}</dd>
        </template>
      </dl>
      <div v-if="inputsAtFrame.length" class="inputs">
        <div v-for="input in inputsAtFrame" :key="input.name">
          <strong>{{ input.name }}</strong>
          <p>{{ input.frame ? frameState(input.frame) : input.loaded ? '同一根 K 线的证据缺失' : '等待来源读回' }}</p>
          <small v-if="input.frame">{{ input.frame.formula_versions.join(' / ') }}</small>
        </div>
      </div>
      <div v-if="frame.actions.length">
        <button v-for="(action, index) in frame.actions" :key="action.signal_id ?? action.source_signal_id ?? index"
          type="button" @click="emit('action', { ...action, bar_end: frame.bar_end,
            physical_contract: frame.physical_contract, formula_versions: frame.formula_versions })">
          查看 {{ action.kind }} 触发快照
        </button>
      </div>
      <RouterLink v-if="!frame.actions.length" to="/research">查看牛哇盘后研究</RouterLink>
    </template>
  </div>
</template>

<style scoped>
.logic-evidence { margin-block: 14px; padding: 12px; border: 1px solid var(--gy-border); border-radius: var(--gy-radius-sm); }
h4 { margin: 0; }
p { margin-block: 6px; }
dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 12px; }
dt, small { color: var(--gy-text-secondary); }
dd { margin: 0; overflow-wrap: anywhere; }
.inputs { display: flex; flex-wrap: wrap; gap: 12px; margin: 10px 0; }
.inputs > div { padding: 8px 12px; border: 1px solid var(--gy-border); border-radius: var(--gy-radius-sm); }
button { margin: 4px 7px 0 0; color: var(--gy-link); background: var(--gy-bg-canvas); border: 1px solid var(--gy-border-strong); border-radius: var(--gy-radius-sm); padding: 4px 10px; cursor: pointer; }
</style>
