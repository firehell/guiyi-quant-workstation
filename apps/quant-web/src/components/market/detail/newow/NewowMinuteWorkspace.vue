<script setup lang="ts">
import { computed } from 'vue'
import type { MarketDetailIdentity } from '@/types/marketDetail'
import { useNewowMinuteMarket } from '@/composables/useNewowMinuteMarket'
import { formatChartTimeInShanghai } from '@/utils/barTime'
import NewowMinuteChart from './NewowMinuteChart.vue'

const props = defineProps<{identity: MarketDetailIdentity; asOf?: string | null}>()
const { result, message, loading, disconnected, preview, refresh } = useNewowMinuteMarket(
  computed(() => props.identity), computed(() => props.asOf ?? null))
</script>

<template>
  <section class="minute-workspace" data-testid="newow-minute-workspace" aria-label="牛哇分时">
    <div v-if="message" class="minute-status" role="status">
      {{ message }}
      <button v-if="!loading" type="button" @click="refresh">重新读取</button>
    </div>
    <template v-else-if="result && result.baseline">
      <header class="minute-source">
        <b>{{ result.contract }}</b><span>交易日 {{ result.day }}</span>
        <span>{{ result.live ? '含已完成的实时分钟' : '历史分钟' }}</span>
        <span v-if="result.asOf">截至 {{ formatChartTimeInShanghai(result.asOf) }}</span>
        <span>页面参考 · 买卖标记随新分钟重算</span>
        <span v-if="disconnected">实时连接待恢复</span>
        <span v-if="result.missing">缺 {{ result.missing }} 个已到分钟，分时公式暂停</span>
        <span v-if="result.noTrade">{{ result.noTrade }} 个分钟无成交价</span>
        <span v-if="result.fallback">{{ result.baselineRestricted ? '预览范围内无合约昨收' : '昨收缺失' }} · 以首分钟价为参考</span>
      </header>
      <NewowMinuteChart :key="result.contract + result.day" :points="result.points" :previous-close="result.baseline"
        :upper-limit="result.priceLimits?.upper" :lower-limit="result.priceLimits?.lower"
        :total-slots="result.times.length" :session-times="result.times" :incomplete="result.missing > 0" />
    </template>
    <p v-if="preview" class="minute-source" data-testid="minute-active-preview">
      未完成分钟预览 · {{ formatChartTimeInShanghai(preview.time) }} · {{ preview.price }}
    </p>
  </section>
</template>

<style scoped>
.minute-workspace { min-width: 0; }
.minute-source, .minute-status { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 14px; padding: 8px 12px; font-size: 12px; }
.minute-source { color: var(--text-secondary, #657180); }
.minute-source b { color: var(--text-primary, inherit); }
.minute-status { min-height: 110px; justify-content: center; }
.minute-status button { cursor: pointer; }
</style>
