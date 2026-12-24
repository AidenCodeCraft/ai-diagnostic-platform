<template>
  <el-drawer :model-value="modelValue" title="诊断中心" size="520px" append-to-body
    @update:model-value="emit('update:modelValue', $event)">
    <div class="tc-root">
      <div class="tc-tabs" role="tablist" aria-label="诊断任务与上传队列">
        <button type="button" role="tab" class="tc-tab" :class="{ active: activeTab === 'tasks' }" :aria-selected="activeTab === 'tasks'" data-testid="task-tab-tasks" @click="activeTab = 'tasks'">
          诊断任务<span class="tc-tab-count">{{ total }}</span>
        </button>
        <button type="button" role="tab" class="tc-tab" :class="{ active: activeTab === 'queue' }" :aria-selected="activeTab === 'queue'" data-testid="task-tab-queue" @click="activeTab = 'queue'">
          上传队列<span v-if="queueTotalCount" class="tc-tab-count">{{ queueTotalCount }}</span>
        </button>
      </div>
      <template v-if="activeTab === 'tasks'">
        <div class="tc-toolbar">
          <div class="tc-summary" data-testid="task-center-summary">未读 {{ unreadCount }} · 共 {{ total }} 项 · 已加载 {{ items.length }} 项<span v-if="paused" class="tc-paused">（后台轮询已暂停）</span></div>
          <div class="tc-tools">
            <button type="button" class="tc-btn" :disabled="loading" @click="refresh(true)">{{ loading ? '刷新中…' : '刷新' }}</button>
            <button type="button" class="tc-btn" @click="togglePause">{{ paused ? '恢复轮询' : '暂停轮询' }}</button>
          </div>
        </div>
        <div class="tc-filter-row">
          <label for="tc-status-filter">状态筛选</label>
          <select id="tc-status-filter" class="tc-filter" aria-label="按任务状态筛选" :value="statusFilter" @change="onFilterChange">
            <option value="">全部</option>
            <option value="queued">排队中</option>
            <option value="running">分析中</option>
            <option value="completed">已完成</option>
            <option value="failed">失败</option>
            <option value="cancelled">已取消</option>
          </select>
          <span v-if="statusFilter" class="tc-filter-hint">当前筛选：{{ statusLabel(statusFilter) }}（未读计数为全局）</span>
        </div>
        <div class="tc-notice">
          <template v-if="notifySupport">完成后可提醒：<button type="button" class="tc-link" :disabled="notifyPermission === 'granted'" @click="enableNotify">{{ notifyPermission === 'granted' ? '浏览器通知已启用' : notifyPermission === 'denied' ? '通知被浏览器拒绝（将仅用未读标记）' : '启用浏览器通知' }}</button></template>
          <template v-else>当前浏览器不支持系统通知，将使用未读标记和站内提示。</template>
        </div>
        <div v-if="error" class="tc-error" role="alert">{{ error }} <button type="button" class="tc-link" @click="refresh(true)">重试</button></div>
        <div v-if="!loading && !items.length && !error" class="tc-empty">暂无诊断任务。发送带附件的提问或流式提问后，会在这里出现分析进度。</div>
        <article v-for="task in items" :key="task.id" class="tc-card" :class="[`status-${task.status}`, { unread: isUnread(task) }]">
        <div class="tc-card-head">
          <span v-if="isUnread(task)" class="tc-dot" title="未读" aria-label="未读" />
          <strong class="tc-title">{{ task.title || '诊断任务' }}</strong>
          <span class="tc-status" :class="task.status">{{ statusLabel(task.status) }}</span>
        </div>
        <div class="tc-meta">
          <span>类型：{{ task.kind || '聊天诊断' }}</span>
          <span>设备/文件：{{ taskDevice(task) }}</span>
          <span v-if="task.created_at">创建：{{ formatTime(task.created_at) }}</span>
          <span>用时：{{ duration(task) }}</span>
        </div>
        <div v-if="task.status === 'running' || task.status === 'queued'" class="tc-progress-wrap">
          <div class="tc-progress"><div class="tc-progress-bar" :style="{ width: progressOf(task) + '%' }"></div></div>
          <span class="tc-progress-text">{{ progressOf(task) }}% · {{ task.stage || (task.status === 'queued' ? '排队中' : '分析中') }}</span>
        </div>
        <div v-if="task.error_message" class="tc-failure" role="alert">失败原因：{{ task.error_message }}</div>
        <div v-if="task.result_summary" class="tc-result"><strong>结果摘要：</strong>{{ task.result_summary }}</div>
        <div class="tc-actions">
          <button type="button" class="tc-btn" @click="toggleRead(task)">{{ isUnread(task) ? '标为已读' : '标为未读' }}</button>
          <button v-if="task.status === 'failed'" type="button" class="tc-btn primary" :disabled="busyId === task.id" @click="retry(task)">{{ busyId === task.id ? '重试中…' : '重试失败任务' }}</button>
          <button v-if="task.status === 'queued' || task.status === 'running'" type="button" class="tc-btn" :disabled="busyId === task.id" @click="cancel(task)">{{ busyId === task.id ? '操作中…' : task.status === 'queued' ? '取消排队' : '取消任务' }}</button>
          <button v-if="task.session_id" type="button" class="tc-btn primary" @click="openSession(task)">定位到会话</button>
        </div>
        </article>
        <div v-if="loadMoreError" class="tc-error tc-load-more-error" role="alert">{{ loadMoreError }}</div>
        <div v-if="hasMore && items.length" class="tc-load-more">
          <button type="button" class="tc-btn tc-load-more-btn" :disabled="loading || loadingMore" data-testid="task-load-more" @click="loadMore">
            {{ loadingMore ? '加载中…' : (loadMoreError ? '重试加载更多' : '加载更多') }}
          </button>
        </div>
        <div v-else-if="items.length && !loading && !error" class="tc-end-note" data-testid="task-end">已全部加载</div>
      </template>
      <template v-else>
        <UploadQueuePanel :active="modelValue && activeTab === 'queue'" @retry="onQueueRetry" @remove="onQueueRemove" @reselect="onQueueReselect" />
      </template>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getActivePinia } from 'pinia'
import { workspaceApi, type WorkspaceTask, type TaskStatus } from '@/api/workspace'
import { useTaskCenter, type TaskCenterUserKey } from '@/composables/useTaskCenter'
import { requestUploadRetry, uploadQueueState } from '@/composables/useUploadQueue'
import { useUserStore } from '@/stores/user'
import UploadQueuePanel from './UploadQueuePanel.vue'

const props = defineProps<{ modelValue: boolean; currentChatId?: number; userId?: TaskCenterUserKey }>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'selectChat', id: number): void
  (e: 'state-change', payload: { activeCount: number; unreadCount: number }): void
  (e: 'retry', id: string): void
  (e: 'remove', id: string): void
  (e: 'reselect', payload: { id: string; kind: 'file' | 'image'; name: string }): void
}>()

const pinia = getActivePinia()
const userStore = pinia ? useUserStore(pinia) : null
const taskCenter = useTaskCenter({
  userId: () => props.userId ?? userStore?.user?.id ?? userStore?.user?.username ?? null,
  isOpen: () => props.modelValue,
  intervalMs: 5000,
})
const {
  items, total, unreadCount, activeCount, loading, error, paused, notifyPermission, notifySupport,
  loadingMore, loadMoreError, hasMore, statusFilter, loadMore, setStatusFilter,
  isUnread, applyUpdated, refresh, onOpen, togglePause, enableNotify, start, stop,
} = taskCenter
const busyId = ref(0)
const activeTab = ref<'tasks' | 'queue'>('tasks')
const queueTotalCount = computed(() => uploadQueueState.items.length)

function onFilterChange(e: Event) {
  setStatusFilter(((e.target as HTMLSelectElement)?.value || '') as TaskStatus | '')
}
/**
 * 统一诊断中心内的上传重试：优先调用 ChatLayout 已注册的真实重试处理器（requestUploadRetry 返回是否处理），
 * 未注册时才广播 retry 事件兜底。这样在 ChatLayout 未额外绑定 @retry 时重试也能生效，且不会重复触发一次重试。
 */
function onQueueRetry(id: string) {
  if (!requestUploadRetry(id)) emit('retry', id)
}
function onQueueRemove(id: string) {
  // 移除需要同步输入区的附件列表与任务队列，由 ChatLayout 绑定 @remove="removeQueuedItem" 完成。
  emit('remove', id)
}
function onQueueReselect(payload: { id: string; kind: 'file' | 'image'; name: string }) {
  emit('reselect', payload)
}

function statusLabel(s: TaskStatus | ''): string {
  return ({ queued: '排队中', running: '分析中', completed: '已完成', failed: '失败', cancelled: '已取消' } as Record<string, string>)[s] || s || '未知'
}
function progressOf(t: WorkspaceTask): number {
  return Math.min(100, Math.max(0, Math.round(Number(t.progress) || (t.status === 'completed' ? 100 : 0))))
}
function formatTime(raw?: string | null): string {
  if (!raw) return '未知'
  const d = new Date(raw)
  return Number.isNaN(d.getTime()) ? String(raw) : d.toLocaleString('zh-CN')
}
function duration(t: WorkspaceTask): string {
  const start = Date.parse(t.created_at || '')
  const end = t.completed_at ? Date.parse(t.completed_at) : (['completed', 'failed', 'cancelled'].includes(t.status) ? Date.parse(t.updated_at || '') : Date.now())
  if (!Number.isFinite(start) || !Number.isFinite(end)) return '未知'
  const sec = Math.max(0, Math.round((end - start) / 1000))
  return sec >= 60 ? `${Math.floor(sec / 60)} 分 ${sec % 60} 秒` : `${sec} 秒`
}
function taskDevice(t: WorkspaceTask): string {
  return String((t as any).device_model || (t as any).filename || (t as any).file_name || t.result_summary || '未注明').slice(0, 50)
}
function describeError(e: any): string {
  const d = e?.response?.data?.detail
  return typeof d === 'string' ? d : (e?.message || '未知错误')
}
async function toggleRead(task: WorkspaceTask) {
  if (busyId.value) return
  busyId.value = task.id
  const targetRead = isUnread(task)
  try {
    const res = await workspaceApi.updateTask(task.id, { is_read: targetRead })
    applyUpdated(res.data || { ...task, is_read: targetRead })
  } catch (e: any) {
    ElMessage.error('更新已读状态失败：' + describeError(e))
  } finally { busyId.value = 0 }
}
async function retry(task: WorkspaceTask) {
  if (busyId.value) return
  busyId.value = task.id
  try {
    const res = await workspaceApi.retryTask(task.id)
    applyUpdated(res.data || { ...task, status: 'queued', error_message: null })
    ElMessage.success('已重新提交任务')
  } catch (e: any) {
    ElMessage.error('重试失败：' + describeError(e))
  } finally { busyId.value = 0 }
}
async function cancel(task: WorkspaceTask) {
  if (busyId.value) return
  busyId.value = task.id
  try {
    const res = await workspaceApi.cancelTask(task.id)
    applyUpdated(res.data || { ...task, status: 'cancelled' })
    ElMessage.success('任务已取消')
  } catch (e: any) {
    ElMessage.error('取消失败：' + describeError(e))
  } finally { busyId.value = 0 }
}
function openSession(task: WorkspaceTask) {
  if (!task.session_id) return
  emit('selectChat', task.session_id)
  emit('update:modelValue', false)
}

watch(() => props.modelValue, (isOpen) => {
  if (isOpen) void onOpen()
})
watch([activeCount, unreadCount], ([active, unread]) => {
  emit('state-change', { activeCount: active, unreadCount: unread })
}, { immediate: true })
onMounted(() => { start() })
onUnmounted(() => { stop() })
</script>

<style scoped>
.tc-root { display: flex; flex-direction: column; gap: 10px; font-size: 13px; }
.tc-tabs { display: flex; gap: 6px; border-bottom: 1px solid #e5e7eb; padding-bottom: 6px; }
.tc-tab { border: 1px solid transparent; background: transparent; color: #4b5563; border-radius: 6px 6px 0 0; padding: 5px 10px; cursor: pointer; font-size: 13px; display: inline-flex; align-items: center; gap: 5px; }
.tc-tab.active { color: #1d4ed8; background: #eff6ff; border-color: #bfdbfe; font-weight: 600; }
.tc-tab-count { font-size: 11px; background: #e5e7eb; color: #374151; border-radius: 999px; padding: 0 6px; }
.tc-tab.active .tc-tab-count { background: #dbeafe; color: #1d4ed8; }
.tc-filter-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px; font-size: 12px; color: #4b5563; }
.tc-filter { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 4px 6px; font-size: 12px; }
.tc-filter-hint { color: #6b7280; font-size: 11px; }
.tc-toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }
.tc-summary { color: #4b5563; font-size: 12px; }
.tc-paused { color: #92400e; }
.tc-tools { display: flex; gap: 6px; }
.tc-notice { font-size: 12px; color: #6b7280; background: #f8fafc; border-radius: 6px; padding: 6px 8px; line-height: 1.6; }
.tc-btn { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 4px 9px; cursor: pointer; font-size: 12px; }
.tc-btn.primary { background: #2563eb; color: #fff; border-color: #2563eb; }
.tc-btn:disabled { opacity: .55; cursor: not-allowed; }
.tc-link { border: 0; background: transparent; color: #2563eb; cursor: pointer; font-size: 12px; padding: 0 3px; }
.tc-card { border: 1px solid #e5e7eb; border-radius: 9px; padding: 10px; display: flex; flex-direction: column; gap: 6px; }
.tc-card.unread { border-color: #93c5fd; background: #f8fbff; }
.tc-card.status-failed { border-color: #fca5a5; }
.tc-card-head { display: flex; align-items: center; gap: 6px; }
.tc-dot { width: 7px; height: 7px; border-radius: 50%; background: #2563eb; flex-shrink: 0; }
.tc-title { flex: 1; min-width: 0; word-break: break-word; }
.tc-status { padding: 1px 7px; border-radius: 999px; font-size: 11px; background: #f3f4f6; color: #374151; flex-shrink: 0; }
.tc-status.queued { background: #fef3c7; color: #92400e; }
.tc-status.running { background: #dbeafe; color: #1d4ed8; }
.tc-status.completed { background: #dcfce7; color: #166534; }
.tc-status.failed { background: #fee2e2; color: #991b1b; }
.tc-status.cancelled { background: #f3f4f6; color: #4b5563; }
.tc-meta { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 11px; color: #6b7280; }
.tc-progress-wrap { display: flex; align-items: center; gap: 8px; }
.tc-progress { flex: 1; height: 6px; border-radius: 999px; background: #e5e7eb; overflow: hidden; }
.tc-progress-bar { height: 100%; background: #2563eb; border-radius: 999px; transition: width .2s; }
.tc-progress-text { font-size: 11px; color: #4b5563; flex-shrink: 0; max-width: 55%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tc-failure { color: #b91c1c; background: #fef2f2; border-radius: 6px; padding: 6px 8px; font-size: 12px; line-height: 1.6; word-break: break-word; }
.tc-result { color: #374151; font-size: 12px; line-height: 1.6; word-break: break-word; }
.tc-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 2px; }
.tc-empty, .tc-error { color: #6b7280; padding: 12px 2px; }
.tc-error { color: #b91c1c; }
.tc-load-more { display: flex; justify-content: center; padding: 2px 0 6px; }
.tc-load-more-error { padding: 4px 2px; font-size: 12px; background: none; }
.tc-end-note { text-align: center; font-size: 12px; color: #9ca3af; padding: 2px 0 4px; }
</style>
