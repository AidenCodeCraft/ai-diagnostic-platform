<template>
  <div class="conv-preview" v-loading="loading">
    <div
      v-for="msg in messages"
      :key="msg.id"
      class="message-row"
      :class="msg.role"
    >
      <div class="message-body">
        <div v-if="msg.image_ids && msg.image_ids.length" class="msg-image-strip">
          <button
            v-for="imgId in msg.image_ids"
            :key="imgId"
            type="button"
            class="uimg-thumb"
            :title="'点击查看大图'"
            @click="emit('openImage', imgId)"
          >
            <img v-if="imageUrls[imgId]" :src="imageUrls[imgId]" alt="提问截图" />
            <span v-else class="uimg-skeleton" />
          </button>
        </div>

        <div v-if="msg.attachment" class="msg-files">
          <button type="button" class="msg-file-card" @click="emit('downloadAttachment', msg)">
            <span class="msg-file-icon">{{ attachmentIcon(msg.attachment.filename) }}</span>
            <span class="msg-file-name">{{ msg.attachment.filename }}</span>
            <span class="msg-file-size">{{ formatBytes(msg.attachment.size) }}</span>
          </button>
        </div>

        <div class="message-bubble">
          <div
            v-if="msg.role === 'assistant'"
            class="msg-content"
            v-html="renderMarkdown(msg.content || '')"
          ></div>
          <div v-else class="msg-content is-plain">{{ stripAttachment(msg.content) }}</div>
        </div>

        <div v-if="msg.status === 'failed'" class="msg-failed">
          {{ msg.error_message || '该回答生成失败' }}
        </div>

        <div class="message-actions">
          <el-tooltip :content="copiedId === msg.id ? '已复制' : '复制'" placement="bottom" :show-after="0">
            <button
              class="action-btn"
              :class="{ active: copiedId === msg.id }"
              @click="copyMessage(msg)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <rect x="9" y="9" width="13" height="13" rx="2" />
                <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
              </svg>
            </button>
          </el-tooltip>
          <span class="msg-time">{{ formatClock(msg.created_at) }}</span>
        </div>
      </div>
    </div>

    <div v-if="!messages.length && !loading" class="preview-empty">该对话没有消息</div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { renderMarkdown } from '@/utils/markdown'
import { formatBytes } from '@/utils/format'
import type { AdminConversationMessage } from '@/api/adminConversations'

defineProps<{
  messages: AdminConversationMessage[]
  imageUrls: Record<number, string>
  loading: boolean
}>()

const emit = defineEmits<{
  (e: 'openImage', imageId: number): void
  (e: 'downloadAttachment', msg: AdminConversationMessage): void
}>()

const copiedId = ref<number | null>(null)
const ATTACHMENT_RE = /\n?\[上传文件:.*?\]/g

function stripAttachment(content: string): string {
  return (content || '').replace(ATTACHMENT_RE, '').trim()
}

/** 附件图标：按扩展名给一个近似 emoji，与对话界面的附件卡片观感一致。 */
function attachmentIcon(name: string): string {
  const ext = (name.split('.').pop() || '').toLowerCase()
  if (ext === 'zip' || ext === 'rar' || ext === '7z' || ext === 'gz') return '🗜️'
  if (ext === 'log' || ext === 'txt') return '📄'
  return '📎'
}

/** 与对话界面一致：只显示到分钟、不带时区后缀；时间统一按北京时间（UTC+08:00）。 */
function formatClock(ts: string | null | undefined): string {
  if (!ts) return ''
  const normalized = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(ts) ? ts : `${ts}Z`
  const parsed = new Date(normalized)
  if (Number.isNaN(parsed.getTime())) return ts
  const bj = new Date(parsed.getTime() + 8 * 60 * 60 * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${bj.getUTCFullYear()}-${pad(bj.getUTCMonth() + 1)}-${pad(bj.getUTCDate())} ${pad(bj.getUTCHours())}:${pad(bj.getUTCMinutes())}`
}

async function copyMessage(msg: AdminConversationMessage) {
  const text = msg.role === 'assistant' ? msg.content || '' : stripAttachment(msg.content)
  try {
    await navigator.clipboard.writeText(text)
    copiedId.value = msg.id
    window.setTimeout(() => {
      if (copiedId.value === msg.id) copiedId.value = null
    }, 1600)
    ElMessage.success('已复制')
  } catch {
    ElMessage.error('复制失败，请手动选择文本')
  }
}
</script>

<style scoped>
/* 复用 chat-theme.css 的会话气泡变量，与对话界面保持同一套视觉 */
.conv-preview {
  padding: 4px 2px 24px;
  min-height: 200px;
}

.message-row {
  display: flex;
  gap: 10px;
  margin-bottom: 24px;
  width: 100%;
}

.message-row.user {
  justify-content: flex-end;
}

.message-row.assistant {
  justify-content: flex-start;
}

.message-body {
  flex: 1;
  max-width: 100%;
  min-width: 0;
}

.message-row.user .message-body {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  max-width: 85%;
}

.message-bubble {
  padding: 0;
  border-radius: 14px;
  line-height: 1.7;
  font-size: 15px;
  color: var(--chat-msg-text);
  max-width: 100%;
}

.message-row.user .message-bubble {
  max-width: 72%;
  padding: 6px 12px;
  background: var(--chat-msg-user-bg);
  border: 1px solid transparent;
  border-radius: 18px;
  border-bottom-right-radius: 6px;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.04);
  font-size: 15px;
  line-height: 1.5;
}

.message-row.assistant .message-bubble {
  background: transparent;
}

.msg-content {
  word-break: break-word;
}

.msg-content.is-plain {
  white-space: pre-wrap;
}

/* 与对话界面的 Markdown 排版保持一致 */
.msg-content :deep(h2) {
  font-size: 17px;
  font-weight: 600;
  margin: 12px 0 6px;
}

.msg-content :deep(h3) {
  font-size: 15px;
  font-weight: 600;
  margin: 10px 0 4px;
}

.msg-content :deep(p) {
  margin: 4px 0;
}

.msg-content :deep(ul),
.msg-content :deep(ol) {
  padding-left: 20px;
  margin: 4px 0;
}

.msg-content :deep(li) {
  margin: 2px 0;
}

.msg-content :deep(code) {
  background: var(--chat-msg-code-bg);
  padding: 2px 6px;
  border-radius: 4px;
  font-size: 13px;
  font-family: 'Consolas', 'Monaco', 'Courier New', monospace;
}

.msg-content :deep(.code-block-wrapper) {
  position: relative;
  margin: 12px 0;
  border-radius: 8px;
  overflow: hidden;
  background: var(--chat-msg-pre-bg);
  border: 1px solid var(--chat-msg-pre-border);
}

.msg-content :deep(.code-block-header) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  background: rgba(0, 0, 0, 0.05);
  border-bottom: 1px solid var(--chat-msg-pre-border);
}

.msg-content :deep(.code-block-lang) {
  font-size: 11px;
  font-weight: 600;
  color: var(--chat-msg-pre-text);
  opacity: 0.7;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.msg-content :deep(.code-block-copy) {
  padding: 4px 8px;
  border: 1px solid transparent;
  border-radius: 4px;
  background: transparent;
  color: var(--chat-msg-pre-text);
  font-size: 12px;
  cursor: pointer;
  opacity: 0.6;
  transition: all 0.15s;
}

.msg-content :deep(.code-block-copy:hover) {
  opacity: 1;
  background: rgba(255, 255, 255, 0.1);
}

.msg-content :deep(.code-block-copy.copied) {
  color: #10b981;
}

.msg-content :deep(.code-block-wrapper pre) {
  margin: 0;
  padding: 14px 16px;
  background: var(--chat-msg-pre-bg);
  color: var(--chat-msg-pre-text);
  overflow-x: auto;
  font-size: 13px;
  line-height: 1.6;
}

.msg-content :deep(.code-block-wrapper pre code) {
  background: none;
  padding: 0;
  color: inherit;
  font-family: 'Consolas', 'Monaco', 'Courier New', monospace;
}

.msg-content :deep(pre:not(.code-block-wrapper pre)) {
  background: var(--chat-msg-pre-bg);
  color: var(--chat-msg-pre-text);
  border: 1px solid var(--chat-msg-pre-border);
  padding: 14px 16px;
  border-radius: 8px;
  overflow-x: auto;
  margin: 10px 0;
  font-size: 13px;
  line-height: 1.6;
}

.msg-content :deep(blockquote) {
  border-left: 3px solid var(--chat-msg-blockquote-border);
  padding-left: 10px;
  color: var(--chat-msg-blockquote-text);
  margin: 6px 0;
}

.msg-content :deep(.table-wrapper) {
  overflow-x: auto;
  margin: 12px 0;
  border-radius: 8px;
  border: 1px solid var(--chat-msg-table-border);
}

.msg-content :deep(table) {
  border-collapse: collapse;
  width: 100%;
  margin: 0;
  font-size: 13px;
}

.msg-content :deep(thead) {
  background: var(--chat-msg-table-head-bg);
}

.msg-content :deep(th) {
  padding: 10px 12px;
  font-weight: 600;
  text-align: left;
  border: 1px solid var(--chat-msg-table-border);
  white-space: nowrap;
}

.msg-content :deep(td) {
  padding: 8px 12px;
  border: 1px solid var(--chat-msg-table-border);
}

.msg-content :deep(strong) {
  font-weight: 600;
}

.msg-content :deep(a) {
  color: var(--chat-source-link);
  text-decoration: none;
}

.msg-content :deep(a:hover) {
  text-decoration: underline;
}

.message-row.user .msg-content :deep(p) {
  margin: 0;
  padding: 5px 8px;
  white-space: pre-wrap;
  word-break: break-word;
}

.message-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
  opacity: 0.75;
  transition: opacity 0.2s;
}

.message-row.user .message-actions {
  justify-content: flex-end;
}

.message-row:hover .message-actions {
  opacity: 1;
}

.action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  padding: 0;
  color: var(--chat-copy-text);
  background: transparent;
  border: 0;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.15s;
}

.action-btn:hover {
  background: var(--chat-copy-hover-bg);
  color: var(--chat-copy-hover-text);
}

.action-btn.active {
  color: var(--chat-source-link);
  background: var(--chat-citation-hover-bg);
}

.msg-time {
  font-size: 12px;
  color: var(--chat-source-muted);
  font-variant-numeric: tabular-nums;
}

.msg-image-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}

.uimg-thumb {
  position: relative;
  width: 148px;
  height: 100px;
  padding: 0;
  border: 1px solid var(--chat-source-border);
  border-radius: 8px;
  background: var(--chat-source-bg);
  overflow: hidden;
  cursor: zoom-in;
}

.uimg-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.uimg-skeleton {
  position: absolute;
  inset: 0;
  background: linear-gradient(
    90deg,
    var(--chat-upload-area-bg) 25%,
    var(--chat-upload-area-border) 50%,
    var(--chat-upload-area-bg) 75%
  );
  background-size: 200% 100%;
  animation: uimg-shimmer 1.2s infinite;
}

@keyframes uimg-shimmer {
  to { background-position: -200% 0; }
}

.msg-files {
  margin-bottom: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.message-row.user .msg-files {
  justify-content: flex-end;
}

.msg-file-card {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 320px;
  padding: 6px 10px;
  border: 1px solid var(--chat-source-border);
  border-radius: 8px;
  background: var(--chat-source-bg);
  font-size: 12px;
  color: var(--chat-source-text);
  cursor: pointer;
  transition: border-color 0.15s;
}

.msg-file-card:hover {
  border-color: var(--chat-source-link);
}

.msg-file-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.msg-file-size {
  color: var(--chat-source-muted);
  flex-shrink: 0;
}

.msg-failed {
  margin-top: 8px;
  padding: 8px 12px;
  border: 1px solid #f3c2c2;
  border-radius: 8px;
  background: #fff5f5;
  color: #b42318;
  font-size: 13px;
  line-height: 1.5;
}

.preview-empty {
  padding: 32px;
  text-align: center;
  color: var(--chat-source-muted);
  font-size: 13px;
}
</style>
