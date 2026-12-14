<script setup lang="ts">
import { ref } from 'vue'
import { diagnosticCode } from '@/api/backtestCenter'
import { diagnosticLabel } from './backtestDisplay'
import { prepareBlindStudy, sampleBlindStudy, type BlindWindow } from '@/api/luyaoBlind'

const emit = defineEmits<{ created: [id: string] }>()
const blank = (cohort: BlindWindow['cohort'] = 'discovery'): BlindWindow =>
  ({ product: '', since: '', cutoff: '', through: '', cohort, sampling_arm: 'natural' })
const initial = () => [...Array.from({ length: 3 }, () => blank()), ...Array.from({ length: 3 }, () => blank('replication'))]
const windows = ref(initial())
const busy = ref(false)
const failure = ref('')
let attempt: { key: string; input: string } | undefined

async function autoSample() {
  if (busy.value) return
  failure.value = ''
  busy.value = true
  try {
    const study = await sampleBlindStudy()
    emit('created', study.study_id)
  } catch (error) {
    failure.value = diagnosticCode(error) ?? '预登记采样未完成。'
  } finally {
    busy.value = false
  }
}

async function submit() {
  if (busy.value) return
  failure.value = ''
  const input = windows.value.map(row => ({
    cohort: row.cohort, sampling_arm: row.sampling_arm, product: row.product.trim().toLowerCase(), since: row.since,
    cutoff: row.cutoff + 'T15:00:00+08:00', through: row.through,
  }))
  if (input.some(row => row.since > row.cutoff.slice(0, 10) || row.cutoff.slice(0, 10) > row.through)) {
    failure.value = '请将截断时间设在前缀开始与揭盲结束之间。'
    return
  }
  const discovery = input.filter(row => row.cohort === 'discovery')
  const replication = input.filter(row => row.cohort === 'replication')
  if (discovery.length < 3 || replication.length < 3) {
    failure.value = '发现组与复验组各需至少三个窗口。'
    return
  }
  if (discovery.some(row => replication.some(other => other.product === row.product))) {
    failure.value = '发现组与复验组须使用不同品种。'
    return
  }
  const signature = JSON.stringify(input)
  if (attempt?.input !== signature) attempt = { key: crypto.randomUUID(), input: signature }
  busy.value = true
  try {
    const study = await prepareBlindStudy(attempt.key, input)
    windows.value = initial()
    attempt = undefined
    emit('created', study.study_id)
  } catch (error) {
    failure.value = diagnosticCode(error) ?? '批次创建状态待核对，可刷新列表或用原窗口重试。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <details class="bt-evidence">
    <summary>新建盲标批次</summary>
    <button type="button" class="bt-button" :disabled="busy" @click="autoSample">按预登记方案抽取自然组和机会组</button>
    <form @submit.prevent="submit">
      <fieldset class="blind-windows" :disabled="busy">
        <legend>研究窗口（北京时间）</legend>
        <div v-for="(row, i) in windows" :key="i" class="bt-filters">
          <label>分组 <select v-model="row.cohort"><option value="discovery">发现组</option><option value="replication">复验组</option></select></label>
          <label>抽样类型 <select v-model="row.sampling_arm"><option value="natural">自然窗口</option><option value="opportunity">机会窗口</option></select></label>
          <label>品种 <input v-model.trim="row.product" required pattern="[a-zA-Z]{1,8}" maxlength="8" /></label>
          <label>前缀开始交易日 <input v-model="row.since" required type="date" /></label>
          <label>截断交易日（15:00）<input v-model="row.cutoff" required type="date" /></label>
          <label>揭盲结束交易日 <input v-model="row.through" required type="date" /></label>
          <button type="button" class="bt-button" :disabled="windows.length <= 6" @click="windows.splice(i, 1)">移除窗口</button>
        </div>
        <div class="bt-actions">
          <button type="button" class="bt-button" :disabled="windows.length >= 32" @click="windows.push(blank())">添加窗口</button>
          <button type="submit" class="bt-button bt-primary">{{ busy ? '正在准备前缀…' : '保存批次与盲标前缀' }}</button>
        </div>
      </fieldset>
      <p v-if="failure" role="alert" class="bt-alert">{{ diagnosticLabel(failure) }}</p>
    </form>
  </details>
</template>
