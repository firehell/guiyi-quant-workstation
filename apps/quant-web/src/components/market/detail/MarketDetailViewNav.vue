<script setup lang="ts">
import MarketDetailIcon from './MarketDetailIcon.vue'
import DetailChartToolbar from './DetailChartToolbar.vue'
import { computed, ref, watch } from 'vue'

import { type MarketProductDirectoryItem, MARKET_FREQUENCIES, type MarketFrequency, type SeriesKind } from '@/types/market'
import {
  type MarketDetailIdentity,
  type MarketDetailView,
  type MarketDetailViewRestore,
  type NewowStrategy,
} from '@/types/marketDetail'
import { resolveViewSwitchIdentity } from '@/utils/marketDetailRoute'
import { workstationNewowMode } from '@/utils/workstationRoutes'

const props = withDefaults(defineProps<{
  products?: readonly MarketProductDirectoryItem[]
  identity: MarketDetailIdentity
  restore: MarketDetailViewRestore
  seriesKinds?: readonly SeriesKind[]
  frequencies?: readonly MarketFrequency[]
  newowFrequencies: readonly MarketFrequency[]
  targetPrice?: string | null
  absorbPrice?: string | null
  referencePriceStatus?: string
  referencePriceSource?: string
  afterMarket?: boolean
  marketFoundation?: boolean
  showReferencePrices?: boolean
  frequencyInWorkspace?: boolean
  settingsOpen?: boolean
  aiAvailable?: boolean
        <span class="reference-tag">仅供参考</span>
        <button class="detail-view-nav__ai" type="button" :disabled="minuteView || aiAvailable === false" aria-haspopup="dialog"
          :title="aiAvailable === false ? '当前运行环境未开放页面比较' : '比较各策略与周期的页面参考结果'" @click="openAiAnalysis">页面比较</button>
        <small v-if="aiAvailable === false" class="detail-view-nav__label">当前环境未开放</small>
