<script setup lang="ts">
import type { FoldConfig } from '@/api/backtestCenter'
import { researchAmount } from '@/utils/researchPresentation'

export interface ResearchExecution {
  contract?: string
  strategy_id?: string
  formula_version?: string
  profile_id?: string
  frequency?: string
  execution_frequency?: string
  commission_multiplier?: string | number
  slippage_ticks?: string | number
  cost_revision?: string
  base_end?: string
}

defineProps<{ taskId: string; runId: string; folds: FoldConfig[]; delays: number[]; budget?: unknown; seed?: unknown;
  runLimit?: unknown; execution?: ResearchExecution; origin?: { task_id: string; through: string } }>()

function text(value: unknown) { return typeof value === 'number' || typeof value === 'string' ? String(value) : '旧方案未记录' }
</script>

<template>
  <div class="research-plan">
    <p>候选仅按训练窗口已完成的结算净收益排序。每折测试从空仓和独立初始资金开始，只运行训练选出的候选。</p>
    <dl>
      <dt>基础 Run</dt><dd><RouterLink :to="{ name: 'backtests', params: { runId } }">查看基础 Run · {{ runId }}</RouterLink></dd>
      <dt v-if="execution?.base_end">基础 Run 截止</dt><dd v-if="execution?.base_end">{{ execution.base_end }}</dd>
      <dt>计划任务</dt><dd>{{ taskId }}</dd>
      <template v-if="origin"><dt>上游研究</dt><dd><RouterLink :to="{ name: 'statistics-research', params: { taskId: origin.task_id } }">查看截止 {{ origin.through }} 的证据</RouterLink></dd></template>
      <dt>延迟候选</dt><dd>{{ delays.join('、') }} 分钟</dd>
      <dt>候选预算</dt><dd>每折 {{ text(budget) }} 个训练候选，另有 1 次独立测试，最多 {{ text(runLimit) }} 个 Run</dd>
      <dt>随机种子</dt><dd>{{ text(seed) }}</dd>
    </dl>
    <h3>训练、隔离与测试窗口</h3>
    <div v-for="(fold, index) in folds" :key="index" class="research-fold-preview">
      <h4>第 {{ index + 1 }} 折</h4>
      <dl>
        <dt>训练窗口</dt><dd>{{ fold.train_start }} 至 {{ fold.train_end }}<small>预热从 {{ fold.train_warmup_start }} 开始</small></dd>
        <dt>隔离条件</dt><dd>训练结算先于测试执行。测试预热仅提供指标输入，测试评价从 {{ fold.test_start }} 开始。</dd>
        <dt>测试窗口</dt><dd>{{ fold.test_start }} 至 {{ fold.test_end }}<small>预热从 {{ fold.test_warmup_start }} 开始</small></dd>
      </dl>
    </div>
    <p v-if="!folds.length">旧方案缺少结算与测试窗口记录。</p>
    <h3>策略与执行口径</h3>
    <dl>
      <dt>物理合约</dt><dd>{{ text(execution?.contract) }}</dd>
      <dt>策略与公式</dt><dd>{{ text(execution?.strategy_id) }} · {{ text(execution?.formula_version) }}</dd>
      <dt>参数配置版本</dt><dd>{{ text(execution?.profile_id) }}</dd>
      <dt>信号／执行周期</dt><dd>{{ text(execution?.frequency) }} / {{ text(execution?.execution_frequency) }}</dd>
      <dt>手续费倍率</dt><dd>{{ execution?.commission_multiplier == null ? '旧方案未记录' : researchAmount(execution.commission_multiplier) + ' 倍' }}</dd>
      <dt>滑点</dt><dd>{{ execution?.slippage_ticks == null ? '旧方案未记录' : researchAmount(execution.slippage_ticks) + ' 跳' }}</dd>
      <dt>基础费用证据版本</dt><dd>{{ text(execution?.cost_revision) }}</dd>
    </dl>
    <p v-if="!execution" class="research-muted">重新生成方案可查看原始执行口径。</p>
  </div>
</template>
