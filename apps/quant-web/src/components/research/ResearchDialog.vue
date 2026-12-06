<script setup lang="ts">
import { ref, useId, watch } from 'vue'

defineProps<{ title: string; drawer?: boolean }>()
const open = defineModel<boolean>({ required: true })
const dialog = ref<HTMLDialogElement>()
const titleId = useId()

watch([open, dialog], ([visible, element]) => {
  if (!element) return
  if (visible && !element.open) element.showModal()
  if (!visible && element.open) element.close()
}, { flush: 'post' })

function closeBackdrop(event: MouseEvent) {
  if (event.target !== dialog.value) return
  const rect = dialog.value.getBoundingClientRect()
  if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) open.value = false
}
</script>

<template>
  <dialog ref="dialog" class="research-dialog" :class="{ 'research-drawer': drawer }" :aria-labelledby="titleId"
    @close="open = false" @click="closeBackdrop">
    <header class="research-card-header">
      <h2 :id="titleId">{{ title }}</h2>
      <button class="research-button" type="button" autofocus aria-label="关闭" @click="open = false">×</button>
    </header>
    <div class="research-card-body"><slot /></div>
  </dialog>
</template>
