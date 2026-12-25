<template>
  <div class="qa-wrap" :class="{ 'qa-wrap-embedded': embedded }" @click.stop>
    <template v-if="!embedded">
      <button type="button" class="qa-trigger action-btn" :class="{ active: menuOpen, loading: !!loadingAction }"
        :title="loadingAction ? progressLabel(loadingAction) : '快捷动作'" aria-haspopup="menu"
        :aria-expanded="menuOpen" :aria-busy="!!loadingAction" :disabled="!!loadingAction" @click="menuOpen = !menuOpen">
        {{ loadingAction ? progressLabel(loadingAction) : '⚡ 快捷动作' }}
      </button>
      <div v-if="menuOpen" class="qa-menu" role="menu">
        <button v-for="item in menuItems" :key="item.key" type="button" role="menuitem" class="qa-menu-item"
          :aria-busy="loadingAction === item.key" :disabled="loadingAction !== ''" @click="choose(item.key)">
          {{ loadingAction === item.key ? progressLabel(item.key) : item.label }}
        </button>
      </div>
    </template>
    <!-- embedded：作为外部“更多”菜单的一组，直接渲染三项快捷动作，不再叠一层触发器/菜单。 -->
    <div v-else class="qa-section" role="group" aria-label="快捷动作">
      <div class="qa-section-label" aria-hidden="true">快捷动作</div>
      <button v-for="item in menuItems" :key="item.key" type="button" role="menuitem" class="qa-embedded-item"
        :data-testid="`quick-action-${item.key}`" :aria-busy="loadingAction === item.key"
        :disabled="loadingAction !== ''" @click="choose(item.key)">
        {{ loadingAction === item.key ? progressLabel(item.key) : item.label }}
      </button>
    </div>
    <div v-if="menuError" class="qa-inline-error" role="alert" data-testid="quick-action-error">
      <span class="qa-error-text">{{ menuError }}</span>
      <button v-if="lastFailedAction" type="button" class="qa-retry-btn" :disabled="!!loadingAction"
        @click="retryFailed">{{ loadingAction ? '重试中…' : '重试' }}</button>
    </div>

    <el-dialog :model-value="previewOpen" :title="dialogTitle" width="min(620px, 94vw)" append-to-body
      @update:model-value="closePreview">
      <div v-if="result" class="qa-preview" data-testid="quick-action-preview">
        <div class="qa-warning" role="status">
          <template v-if="result.action === 'knowledge_draft'">知识草稿预览：需管理员审核；当前仅生成草稿，不会写入知识库。</template>
          <template v-else-if="result.action === 'customer_reply'">客户回复草稿：请核实并编辑后，由你复制发送给客户；不会发送给 AI，也不会自动发送给客户。</template>
          <template v-else>AI 生成草稿：请核对并编辑后，明确选择复制、填入输入框或发送给 AI。</template>
        </div>
        <textarea v-model="draftText" class="qa-content" data-testid="quick-action-editor"
          aria-label="可编辑的草稿内容" rows="8"></textarea>
        <div v-if="result.action === 'knowledge_draft' && result.requires_admin" class="qa-badge">需管理员审核</div>
        <div class="qa-confirm-actions">
          <button type="button" class="qa-btn primary" :disabled="!draftText.trim()" @click="confirmCopy">{{ copyLabel }}</button>
          <template v-if="canUseInChat">
            <button type="button" class="qa-btn" :disabled="!draftText.trim()" @click="confirmFill">填入输入框</button>
            <button type="button" class="qa-btn" :disabled="!draftText.trim()" @click="confirmSend">发送给 AI</button>
          </template>
          <button type="button" class="qa-btn" @click="closePreview()">取消</button>
        </div>
      </div>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { workspaceApi, type QuickActionType, type QuickActionResult } from '@/api/workspace'

const props = defineProps<{
  sessionId?: number
  messageId?: number | string | null
  question?: string
  /** 嵌入回答操作栏“更多”菜单：只渲染三项动作，不渲染自己的触发器和浮层。 */
  embedded?: boolean
}>()
const emit = defineEmits<{
  (e: 'fill', text: string): void
  (e: 'send', text: string): void
  (e: 'done'): void
}>()

type ActionKey = QuickActionType
const menuOpen = ref(false)
const loadingAction = ref<'' | ActionKey>('')
const menuError = ref('')
const lastFailedAction = ref<ActionKey | null>(null)
let errorToast: { close?: () => void } | null = null
const previewOpen = ref(false)
const result = ref<QuickActionResult | null>(null)
/** 所有快捷动作结果都只是草稿；允许在明确复制/填入/发送前先修订。 */
const draftText = ref('')
const dialogTitle = computed(() => result.value?.title || '快捷动作预览')

const menuItems: Array<{ key: ActionKey; label: string }> = [
  { key: 'checklist', label: '生成排查清单' },
  { key: 'customer_reply', label: '客户可读回复' },
  { key: 'knowledge_draft', label: '知识草稿（需管理员审核）' },
]
/** 只有面向 AI 的排查清单草稿才允许填回聊天输入框或发送给 AI。 */
const canUseInChat = computed(() => !!result.value && result.value.action === 'checklist')
const copyLabel = computed(() => {
  const action = result.value?.action
  if (action === 'customer_reply') return '复制给客户的回复'
  if (action === 'knowledge_draft') return '复制知识草稿'
  return '复制草稿'
})
const progressLabels: Record<ActionKey, string> = {
  checklist: '正在生成排查清单…',
  customer_reply: '正在生成客户回复…',
  knowledge_draft: '正在生成知识草稿…',
}
function progressLabel(key: ActionKey): string {
  return progressLabels[key] || '正在生成…'
}
function clearErrorToast() {
  try { errorToast?.close?.() } catch { /* 已关闭 */ }
  errorToast = null
}
function showStableError(message: string) {
  clearErrorToast()
  try {
    // 失败信息不自动消失，用户可主动关闭；回答动作区同时保留内联错误和重试。
    errorToast = ElMessage.error({ message, duration: 0, showClose: true }) as unknown as { close?: () => void } | null
  } catch {
    errorToast = null
  }
}

function describeError(e: any): string {
  const d = e?.response?.data?.detail
  return typeof d === 'string' ? d : (e?.message || '未知错误')
}
/** 关闭草稿预览；嵌入模式通知父级“更多”菜单随之收起。 */
function finishPreview() {
  previewOpen.value = false
  if (props.embedded) emit('done')
}
function closePreview() {
  finishPreview()
}
async function choose(key: ActionKey) {
  if (loadingAction.value) return
  menuError.value = ''
  lastFailedAction.value = null
  clearErrorToast()
  if (!props.sessionId || props.messageId === null || props.messageId === undefined) {
    menuError.value = '快捷动作不可用：消息尚未保存到会话'
    return
  }
  loadingAction.value = key
  try {
    const res = await workspaceApi.runAction(props.sessionId, props.messageId, key, props.question)
    const r = res.data
    if (!r || typeof r.content !== 'string' || !r.content.trim()) {
      throw new Error('服务未返回可用的生成内容')
    }
    result.value = r
    draftText.value = r.content
    previewOpen.value = true
    // 成功拿到可预览草稿后才收起菜单；请求期间菜单保持打开以展示进行中文案。
    menuOpen.value = false
  } catch (e: any) {
    const message = '快捷动作生成失败：' + describeError(e)
    menuError.value = message
    lastFailedAction.value = key
    showStableError(message)
  } finally {
    loadingAction.value = ''
  }
}
function retryFailed() {
  if (!lastFailedAction.value || loadingAction.value) return
  void choose(lastFailedAction.value)
}
function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).then(() => true).catch(() => legacyCopy(text))
  }
  return Promise.resolve(legacyCopy(text))
}
function legacyCopy(text: string): boolean {
  const ta = document.createElement('textarea')
  ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0'
  document.body.appendChild(ta); ta.select()
  let ok = false
  try { ok = document.execCommand('copy') } catch { ok = false }
  document.body.removeChild(ta)
  return ok
}
async function confirmCopy() {
  const text = draftText.value
  if (!result.value || !text.trim()) return
  const ok = await copyText(text)
  if (!ok) { ElMessage.error('复制失败，请手动选择编辑框里的内容'); return }
  if (result.value.action === 'knowledge_draft') ElMessage.success('已复制知识草稿（尚未写入知识库，需管理员审核）')
  else if (result.value.action === 'customer_reply') ElMessage.success('已复制给客户的回复；不会自动发送给客户')
  else ElMessage.success('草稿已复制到剪贴板')
  finishPreview()
}
function confirmFill() {
  if (!result.value || !canUseInChat.value || !draftText.value.trim()) return
  emit('fill', draftText.value)
  finishPreview()
  ElMessage.success('已填入输入框，可继续编辑后发送')
}
function confirmSend() {
  if (!result.value || !canUseInChat.value || !draftText.value.trim()) return
  const text = draftText.value
  finishPreview()
  emit('send', text)
}
onBeforeUnmount(clearErrorToast)
</script>

<style scoped>
.qa-wrap { position: relative; display: inline-flex; align-items: center; flex-wrap: wrap; }
.qa-wrap-embedded { position: static; display: flex; flex-direction: column; align-items: stretch; }
.qa-section { display: flex; flex-direction: column; min-width: 100%; }
.qa-section-label { padding: 6px 10px 2px; font-size: 11px; color: var(--chat-source-muted, #6b7280); white-space: nowrap; }
.qa-embedded-item { width: 100%; display: flex; border: 0; background: transparent; text-align: left; font-size: 12px; color: inherit; padding: 7px 10px; border-radius: 6px; cursor: pointer; white-space: nowrap; }
.qa-embedded-item:hover { background: var(--chat-popup-hover, #f3f4f6); }
.qa-embedded-item:focus-visible { outline: none; background: var(--chat-popup-hover, #f3f4f6); box-shadow: inset 0 0 0 2px rgba(37, 99, 235, 0.45); }
.qa-embedded-item:disabled { opacity: .55; cursor: not-allowed; }
.qa-trigger { width: auto !important; padding: 0 8px; gap: 4px; font-size: 12px; white-space: nowrap; }
.qa-trigger:disabled { cursor: progress; opacity: .75; }
.qa-menu { position: absolute; left: 0; top: 100%; z-index: 40; min-width: 210px; background: var(--el-bg-color-overlay, #fff); border: 1px solid #d1d5db; border-radius: 8px; padding: 4px; box-shadow: 0 8px 24px rgba(0, 0, 0, .14); display: flex; flex-direction: column; }
.qa-menu-item { border: 0; background: transparent; text-align: left; font-size: 12px; color: inherit; padding: 7px 10px; border-radius: 5px; cursor: pointer; white-space: nowrap; }
.qa-menu-item:hover { background: #eff6ff; }
.qa-menu-item:disabled { opacity: .5; }
.qa-inline-error { display: inline-flex; align-items: center; gap: 6px; margin-left: 6px; background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; border-radius: 6px; padding: 5px 8px; font-size: 12px; max-width: 360px; }
.qa-error-text { line-height: 1.5; }
.qa-retry-btn { flex: none; border: 1px solid #fca5a5; background: #fff; color: #b91c1c; border-radius: 5px; padding: 2px 8px; cursor: pointer; font-size: 12px; }
.qa-retry-btn:disabled { opacity: .55; cursor: not-allowed; }
.qa-preview { display: flex; flex-direction: column; gap: 10px; font-size: 13px; }
.qa-warning { font-size: 12px; color: #92400e; background: #fffbeb; border-radius: 6px; padding: 7px 9px; line-height: 1.6; }
.qa-content { box-sizing: border-box; width: 100%; min-height: 160px; max-height: 45vh; resize: vertical; padding: 10px; background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 6px; color: inherit; font-family: inherit; font-size: 13px; line-height: 1.65; }
.qa-content:focus { outline: 2px solid #93c5fd; outline-offset: 1px; border-color: #60a5fa; }
.qa-badge { align-self: flex-start; font-size: 11px; background: #fef3c7; color: #92400e; padding: 2px 7px; border-radius: 999px; }
.qa-confirm-actions { display: flex; flex-wrap: wrap; gap: 7px; }
.qa-btn { border: 1px solid #d1d5db; background: var(--el-bg-color, #fff); color: inherit; border-radius: 6px; padding: 6px 11px; cursor: pointer; font-size: 12px; }
.qa-btn.primary { background: #2563eb; border-color: #2563eb; color: #fff; }
.qa-btn:disabled { opacity: .5; cursor: not-allowed; }
</style>
