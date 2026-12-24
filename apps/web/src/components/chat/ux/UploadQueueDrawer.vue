<template>
  <el-drawer :model-value="modelValue" title="上传队列" size="480px" append-to-body
    @update:model-value="emit('update:modelValue', $event)">
    <UploadQueuePanel :active="modelValue" @retry="id => emit('retry', id)" @remove="id => emit('remove', id)" @reselect="payload => emit('reselect', payload)" />
  </el-drawer>
</template>

<script setup lang="ts">
import UploadQueuePanel from './UploadQueuePanel.vue'

defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'retry', id: string): void
  (e: 'remove', id: string): void
  (e: 'reselect', payload: { id: string; kind: 'file' | 'image'; name: string }): void
}>()
</script>
