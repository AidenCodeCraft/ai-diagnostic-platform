<template>
  <div class="uq-root" data-testid="upload-queue">
    <div class="uq-scope" role="note">本地上传队列：仅显示当前浏览器内的文件上传、校验与重传，以及上传链路的日志导入预处理；不计入诊断任务，也不代表服务器诊断任务状态。</div>
    <div v-if="!queue.online" class="uq-offline" role="status">离线期间已保存进度；恢复网络后，仍保留文件句柄且可重试的上传会自动继续</div>
    <div v-if="queue.paused" class="uq-paused" role="status">已暂停本地上传；正在传输的分片会先完成，随后停在这里。</div>
    <div v-if="(hasActive || hasReselectable) && queue.savedAt" class="uq-saved" role="status">本地上传进度已保存 · {{ formatTime(queue.savedAt) }}。刷新后需重新选择文件继续，已完整上传的日志会自动找回。</div>
    <div class="uq-toolbar">
      <span class="uq-summary">本地 {{ queue.items.length }} 项 · 进行中 {{ activeCount }} · 失败 {{ failedCount }}</span>
      <div class="uq-tools">
        <button v-if="!queue.paused" type="button" class="uq-btn" :disabled="!hasActive" @click="pauseUploadQueue">暂停全部</button>
        <button v-else type="button" class="uq-btn primary" @click="resumeUploadQueue">恢复全部</button>
      </div>
    </div>
    <div v-if="!queue.items.length" class="uq-empty">暂无本地上传项。选择日志文件或截图后，会在这里显示上传、校验与日志导入预处理进度；它们不计入诊断任务。</div>
    <article v-for="item in queue.items" :key="item.id" class="uq-card" :class="`status-${item.status}`">
      <div class="uq-card-head">
        <span class="uq-kind">{{ item.kind === 'file' ? '日志' : '截图' }}</span>
        <strong class="uq-name" :title="item.name">{{ item.name }}</strong>
        <span class="uq-status">{{ statusLabel(item) }}</span>
      </div>
      <div class="uq-progress-row">
        <div class="uq-progress"><div class="uq-progress-bar" :style="{ width: barWidth(item) + '%' }"></div></div>
        <span class="uq-percent">{{ barWidth(item) }}%</span>
      </div>
      <div class="uq-meta">
        <span>{{ formatBytes(item.size) }}</span>
        <span v-if="item.status === 'uploading' && item.speedBps > 0">速度 {{ formatBytes(item.speedBps) }}/s</span>
        <span v-if="item.stage">{{ item.stage }}</span>
        <span v-if="item.status === 'queued_parse'">上传链路的日志导入预处理（进度来自上传/导入阶段，不计入诊断任务）</span>
        <span v-if="item.status === 'analyzing'">日志导入预处理已完成；诊断分析进度请查看“诊断任务”页签</span>
        <span v-if="item.lowConfidence">识别文本为空或较短，建议打开输入区截图校对</span>
        <span v-if="item.retryCount > 0">已重试 {{ item.retryCount }} 次</span>
        <span v-if="item.nextRetryAt > 0">，{{ countdown(item.nextRetryAt) }} 秒后自动重试</span>
      </div>
      <div v-if="item.error" class="uq-error" role="alert">{{ item.error }}</div>
      <div class="uq-actions">
        <button v-if="item.status === 'failed'" type="button" class="uq-btn"
          :title="canRetry(item) ? '使用已保留的文件句柄重试' : '页面刷新后原文件句柄已丢失，重新选择文件后才能继续；已完整上传的日志会自动找回'"
          @click="onAction(item)">
          {{ canRetry(item) ? '重试此项' : '重新选择文件' }}
        </button>
        <button v-if="item.status === 'failed' || item.status === 'completed' || item.status === 'pending'" type="button" class="uq-link" @click="emit('remove', item.id)">移除</button>
      </div>
    </article>
  </div>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import {
  uploadQueueState, pauseUploadQueue, resumeUploadQueue, getQueuedRaw,
  requestUploadReselect,
  type UploadQueueItem,
} from '@/composables/useUploadQueue'

const props = withDefaults(defineProps<{ active?: boolean }>(), { active: true })
const emit = defineEmits<{
  (e: 'retry', id: string): void
  (e: 'remove', id: string): void
  (e: 'reselect', payload: { id: string; kind: 'file' | 'image'; name: string }): void
}>()
const queue = uploadQueueState
const tick = ref(Date.now())
let timer: ReturnType<typeof setInterval> | null = null

const activeCount = computed(() => queue.items.filter(i => ['uploading', 'verifying', 'queued_parse', 'analyzing'].includes(i.status)).length)
const hasActive = computed(() => activeCount.value > 0 || queue.items.some(i => i.status === 'pending'))
const failedCount = computed(() => queue.items.filter(i => i.status === 'failed').length)
const hasReselectable = computed(() => queue.items.some(i => i.status === 'failed' && !getQueuedRaw(i.id)))

function onAction(item: UploadQueueItem) {
  if (canRetry(item)) {
    emit('retry', item.id)
    return
  }
  // 刷新后 File 句柄不在内存中：优先触发接线方注册的重新选择处理器，同时广播事件供父级兜底。
  requestUploadReselect(item.id)
  emit('reselect', { id: item.id, kind: item.kind, name: item.name })
}

function startTicker() {
  tick.value = Date.now()
  if (timer) clearInterval(timer)
  timer = setInterval(() => { tick.value = Date.now() }, 500)
}
function stopTicker() { if (timer) { clearInterval(timer); timer = null } }

// 面板可见（抽屉打开且当前页签为上传队列）时才走秒表计时，隐藏时停止。
watch(() => props.active, (visible) => {
  if (visible) startTicker()
  else stopTicker()
}, { immediate: true })
onUnmounted(stopTicker)

function statusLabel(item: UploadQueueItem): string {
  if (item.lowConfidence) return '上传完成 · 待校对'
  switch (item.status) {
    case 'pending': return '待上传'
    case 'uploading': return `上传中 ${item.progress}%`
    case 'verifying': return '校验中'
    case 'queued_parse': return '日志预处理'
    case 'analyzing': return '导入预处理完成'
    case 'failed': return '上传失败'
    case 'completed': return '上传完成'
    default: return item.status
  }
}
function barWidth(item: UploadQueueItem): number {
  if (item.status === 'completed') return 100
  return Math.max(0, Math.min(100, Math.round(item.progress || 0)))
}
function canRetry(item: UploadQueueItem): boolean { return !!getQueuedRaw(item.id) }
function countdown(until: number): number {
  return Math.max(0, Math.ceil((until - tick.value) / 1000))
}
function formatTime(at: number): string {
  return new Date(at).toLocaleTimeString('zh-CN', { hour12: false })
}
function formatBytes(bytes: number): string {
  const n = Number(bytes) || 0
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`
}
</script>

<style scoped>
.uq-root { display: flex; flex-direction: column; gap: 10px; font-size: 13px; }
.uq-offline { background: #fff7ed; color: #9a3412; border: 1px solid #fed7aa; border-radius: 7px; padding: 7px 9px; line-height: 1.6; }
.uq-scope { font-size: 12px; color: #6b7280; line-height: 1.6; }
.uq-paused { background: #eff6ff; color: #1d4ed8; border-radius: 7px; padding: 7px 9px; font-size: 12px; }
.uq-saved { font-size: 12px; color: #166534; background: #f0fdf4; border-radius: 7px; padding: 6px 9px; }
.uq-toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 7px; }
.uq-summary { font-size: 12px; color: #6b7280; }
.uq-btn { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 4px 10px; cursor: pointer; font-size: 12px; }
.uq-btn.primary { background: #2563eb; border-color: #2563eb; color: #fff; }
.uq-btn:disabled { opacity: .55; cursor: not-allowed; }
.uq-link { border: 0; background: transparent; color: #2563eb; cursor: pointer; padding: 3px 5px; font-size: 12px; }
.uq-card { border: 1px solid #e5e7eb; border-radius: 9px; padding: 10px; display: flex; flex-direction: column; gap: 6px; }
.uq-card.status-failed { border-color: #fca5a5; }
.uq-card-head { display: flex; align-items: center; gap: 6px; }
.uq-kind { font-size: 11px; background: #eef2ff; color: #4338ca; border-radius: 4px; padding: 1px 5px; flex-shrink: 0; }
.uq-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.uq-status { font-size: 11px; color: #2563eb; flex-shrink: 0; }
.status-completed .uq-status { color: #15803d; }
.status-failed .uq-status { color: #b91c1c; }
.uq-progress-row { display: flex; align-items: center; gap: 8px; }
.uq-progress { flex: 1; height: 5px; background: #e5e7eb; border-radius: 999px; overflow: hidden; }
.uq-progress-bar { height: 100%; background: #2563eb; border-radius: 999px; transition: width .25s; }
.status-failed .uq-progress-bar { background: #ef4444; }
.status-completed .uq-progress-bar { background: #22c55e; }
.uq-percent { font-size: 11px; color: #6b7280; min-width: 34px; text-align: right; }
.uq-meta { display: flex; flex-wrap: wrap; gap: 3px 8px; font-size: 11px; color: #6b7280; line-height: 1.5; }
.uq-error { font-size: 12px; color: #b91c1c; word-break: break-word; line-height: 1.5; }
.uq-actions { display: flex; gap: 6px; align-items: center; }
.uq-empty { color: #6b7280; padding: 14px 2px; line-height: 1.7; }
</style>
