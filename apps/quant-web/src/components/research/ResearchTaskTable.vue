<script setup lang="ts">
import type { ResearchTaskSummary } from '@/api/statisticsResearch'
import { researchKindLabels, researchStatus, type ResearchKind } from '@/utils/researchNavigation'

defineProps<{ tasks: ResearchTaskSummary[]; error?: string; loading?: boolean; history?: boolean }>()
defineEmits<{ replay: [task: ResearchTaskSummary] }>()
</script>

<template>
  <p v-if="error" class="research-empty" role="status">读取研究任务失败 · {{ error }}</p>
  <p v-else-if="loading" class="research-empty" role="status">正在读取研究任务…</p>
  <p v-else-if="!tasks.length" class="research-empty">暂无研究任务。</p>
  <div v-else class="research-table-wrap">
    <table class="research-table">
      <thead><tr><th>研究任务</th><th>类型</th><th>进度</th><th>开始时间</th><th>证据</th></tr></thead>
      <tbody><tr v-for="task in tasks" :key="task.id">
        <td class="research-wrap">{{ task.request.source.question || task.request.source.contract || task.request.source.product || task.request.source.book || task.request.source.run_id?.slice(0, 12) || task.request.source.case_id?.slice(0, 12) || task.id.slice(0, 12) }}
          <small v-if="history" class="research-task-id" :title="task.id">{{ task.id.slice(0, 12) }}</small></td>
        <td>{{ researchKindLabels[task.request.source.kind as ResearchKind] ?? task.request.source.kind }}</td>
        <td><span class="research-status" :data-status="task.status">{{ researchStatus(task.status) }}</span><small v-if="task.reason" class="research-task-id">{{ task.reason }}</small></td>
        <td><time v-if="task.started_at" :datetime="task.started_at">{{ task.started_at.slice(0, 16).replace('T', ' ') }}</time><span v-else>—</span></td>
        <td><RouterLink :to="{ name: 'statistics-research', params: { taskId: task.id } }">查看{{ task.status === 'SUCCEEDED' ? '结果' : '任务' }}</RouterLink>
          <button v-if="history && task.request.rerun_of" class="research-text-button" type="button" @click="$emit('replay', task)">复算记录</button></td>
      </tr></tbody>
    </table>
  </div>
</template>
