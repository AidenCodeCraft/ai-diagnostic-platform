<template>
  <div class="admin-page admin-conversations">
    <div class="page-head">
      <h2 class="page-title">日志</h2>
      <div class="head-actions">
        <el-select v-model="statusFilter" size="small" style="width:120px" @change="fetchList(1)">
          <el-option label="全部状态" value="" />
          <el-option label="进行中" value="active" />
          <el-option label="已弃用" value="deleted" />
        </el-select>
        <el-input
          v-model="keyword"
          size="small"
          placeholder="搜索标题或用户名"
          clearable
          style="width:220px"
          @keyup.enter="fetchList(1)"
          @clear="fetchList(1)"
        />
        <el-button size="small" type="primary" :loading="loading" @click="fetchList(1)">查询</el-button>
        <el-button size="small" :loading="loading" @click="fetchList(page)">刷新</el-button>
      </div>
    </div>

    <el-card>
      <el-table :data="items" stripe v-loading="loading">
        <el-table-column prop="username" label="用户名" width="140" show-overflow-tooltip />
        <el-table-column prop="title" label="对话标题" min-width="220" show-overflow-tooltip />
        <el-table-column prop="model" label="LLM模型" width="170" show-overflow-tooltip />
        <el-table-column label="对话状态" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_deleted ? 'info' : 'success'">
              {{ row.status_label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="最后对话时间(UTC)" width="200">
          <template #default="{ row }">
            <span class="time-cell">{{ formatUtcDateTime(row.last_active_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="附件" width="80">
          <template #default="{ row }">{{ row.has_attachment ? '是' : '否' }}</template>
        </el-table-column>
        <el-table-column label="操作" width="150" fixed="right">
          <template #default="{ row }">
            <el-button size="small" @click="openDetail(row)">查看</el-button>
            <el-button
              size="small"
              type="danger"
              :disabled="!hardDeleteAllowed"
              @click="removeConversation(row)"
            >
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!loading && items.length === 0" class="empty-hint">暂无对话记录</div>
      <div class="pager">
        <el-pagination
          background
          layout="total, prev, pager, next"
          :total="total"
          :page-size="pageSize"
          :current-page="page"
          @current-change="onPageChange"
        />
      </div>
      <p v-if="!hardDeleteAllowed" class="page-hint">
        当前系统参数「允许删除对话」未开启，仅支持将对话标记为已弃用；如需物理删除请在「系统配置 → 系统参数」中开启。
      </p>
    </el-card>

    <el-drawer
      v-model="detailVisible"
      size="72%"
      :title="detailTitle"
      class="conversation-drawer"
      @closed="closeDetail"
    >
      <div v-loading="detailLoading" class="conversation-body">
        <div v-if="detail" class="conversation-meta">
          <span>用户：{{ detail.session.username }}</span>
          <span>模型：{{ detail.session.model || '—' }}</span>
          <span>状态：{{ detail.session.status_label }}</span>
          <span>最后对话：{{ formatUtcDateTime(detail.session.last_active_at) }}</span>
        </div>

        <div
          v-for="msg in detail?.messages || []"
          :key="msg.id"
          class="bubble-row"
          :class="bubbleSide(msg)"
        >
          <div class="bubble-avatar">{{ msg.role === 'user' ? 'U' : 'AI' }}</div>
          <div class="bubble-main">
            <div class="bubble-meta">
              <span>{{ msg.role === 'user' ? '用户' : '模型' }}</span>
              <span class="bubble-time">{{ formatUtcDateTime(msg.created_at) }}</span>
              <el-button link size="small" @click="copyMessage(msg)">复制</el-button>
            </div>

            <div class="bubble-card">
              <div
                v-if="msg.role === 'assistant'"
                class="bubble-content markdown-body"
                v-html="renderMarkdown(msg.content || '')"
              />
              <div v-else class="bubble-content plain">{{ stripAttachment(msg.content) }}</div>

              <div v-if="msg.status === 'failed'" class="bubble-failed">
                {{ msg.error_message || '该回答生成失败' }}
              </div>

              <div v-if="msg.image_ids && msg.image_ids.length" class="bubble-images">
                <button
                  v-for="imgId in msg.image_ids"
                  :key="imgId"
                  type="button"
                  class="thumb-btn"
                  @click="openImage(imgId)"
                >
                  <img :src="imageUrl(imgId)" :alt="'截图 ' + imgId" />
                </button>
              </div>

              <div v-if="msg.attachment" class="bubble-attachments">
                <button type="button" class="attach-chip" @click="downloadAttachment(msg)">
                  <span class="attach-name">{{ msg.attachment.filename }}</span>
                  <span class="attach-size">{{ formatBytes(msg.attachment.size) }}</span>
                  <span class="attach-action">下载</span>
                </button>
              </div>
            </div>
          </div>
        </div>

        <div v-if="detail && !detail.messages.length" class="empty-hint">该对话没有消息</div>
      </div>
    </el-drawer>

    <teleport to="body">
      <div v-if="previewImage" class="img-lightbox" @click.self="previewImage = null">
        <div class="img-lightbox-inner">
          <img :src="previewImage.url" :alt="previewImage.filename" />
          <div class="img-lightbox-actions">
            <a :href="previewImage.url" :download="previewImage.filename" class="lb-btn">下载</a>
            <button type="button" class="lb-btn" @click="previewImage = null">关闭</button>
          </div>
        </div>
      </div>
    </teleport>
  </div>
</template>

<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  adminConversationApi,
  type AdminConversationDetail,
  type AdminConversationItem,
  type AdminConversationMessage,
} from '@/api/adminConversations'
import { formatBytes, formatUtcDateTime } from '@/utils/format'
import { renderMarkdown } from '@/utils/markdown'

const items = ref<AdminConversationItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const loading = ref(false)
const keyword = ref('')
const statusFilter = ref<'' | 'active' | 'deleted'>('')
const hardDeleteAllowed = ref(false)

const detailVisible = ref(false)
const detailLoading = ref(false)
const detail = ref<AdminConversationDetail | null>(null)
const detailTitle = ref('对话详情')

const imageBlobs = ref<Record<number, string>>({})
const previewImage = ref<{ url: string; filename: string } | null>(null)

const ATTACHMENT_RE = /\n?\[上传文件:.*?\]/g

function stripAttachment(content: string): string {
  return (content || '').replace(ATTACHMENT_RE, '').trim()
}

function bubbleSide(msg: AdminConversationMessage) {
  return msg.role === 'user' ? 'is-user' : 'is-assistant'
}

async function fetchList(targetPage = page.value) {
  loading.value = true
  try {
    const { data } = await adminConversationApi.list({
      page: targetPage,
      page_size: pageSize.value,
      keyword: keyword.value.trim() || undefined,
      status: (statusFilter.value || undefined) as 'active' | 'deleted' | undefined,
    })
    items.value = data?.items || []
    total.value = data?.total || 0
    page.value = data?.page || targetPage
    hardDeleteAllowed.value = items.value.some((it) => it.id === -1) ? hardDeleteAllowed.value : hardDeleteAllowed.value
  } catch (e: any) {
    items.value = []
    total.value = 0
    ElMessage.error('获取对话列表失败：' + (e.response?.data?.detail || e.message))
  } finally {
    loading.value = false
  }
}

function onPageChange(next: number) {
  fetchList(next)
}

async function openDetail(row: AdminConversationItem) {
  detailVisible.value = true
  detailLoading.value = true
  detail.value = null
  detailTitle.value = row.title || '对话详情'
  revokeImages()
  try {
    const { data } = await adminConversationApi.detail(row.id)
    detail.value = data
    hardDeleteAllowed.value = !!data.hard_delete_allowed
    await loadImages(data)
  } catch (e: any) {
    ElMessage.error('获取对话详情失败：' + (e.response?.data?.detail || e.message))
    detailVisible.value = false
  } finally {
    detailLoading.value = false
  }
}

async function loadImages(data: AdminConversationDetail) {
  for (const img of data.images || []) {
    try {
      const blob = await adminConversationApi.fetchFileBlob(img.url)
      imageBlobs.value[img.id] = URL.createObjectURL(blob)
    } catch {
      /* 单张图片读取失败不阻断对话展示 */
    }
  }
}

function imageUrl(imageId: number): string {
  return imageBlobs.value[imageId] || ''
}

function revokeImages() {
  Object.values(imageBlobs.value).forEach((url) => URL.revokeObjectURL(url))
  imageBlobs.value = {}
}

function closeDetail() {
  revokeImages()
  detail.value = null
  previewImage.value = null
}

function openImage(imageId: number) {
  const url = imageBlobs.value[imageId]
  if (!url) return
  const image = detail.value?.images.find((it) => it.id === imageId)
  previewImage.value = { url, filename: image?.filename || 'screenshot-' + imageId + '.png' }
}

async function downloadAttachment(msg: AdminConversationMessage) {
  if (!msg.attachment || !detail.value) return
  const path = '/api/v1/admin/conversations/' + detail.value.session.id +
    '/attachments/' + msg.attachment.log_id + '/file'
  try {
    const blob = await adminConversationApi.fetchFileBlob(path)
    triggerDownload(blob, msg.attachment.filename)
  } catch (e: any) {
    ElMessage.error('附件下载失败：' + (e.response?.data?.detail || e.message))
  }
}

function triggerDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}

async function copyMessage(msg: AdminConversationMessage) {
  const text = msg.role === 'assistant' ? msg.content : stripAttachment(msg.content)
  try {
    await navigator.clipboard.writeText(text || '')
    ElMessage.success('已复制')
  } catch {
    ElMessage.error('复制失败，请手动选择文本')
  }
}

async function removeConversation(row: AdminConversationItem) {
  if (!hardDeleteAllowed.value) {
    ElMessage.warning('系统参数未开启「允许删除对话」')
    return
  }
  try {
    await ElMessageBox.confirm(
      '确定删除对话「' + row.title + '」？该操作会物理删除对话及其全部消息，不可恢复。',
      '确认删除',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await adminConversationApi.remove(row.id)
    if (detail.value?.session.id === row.id) {
      detailVisible.value = false
    }
    ElMessage.success('已删除')
    await fetchList(page.value)
  } catch (e: any) {
    ElMessage.error('删除失败：' + (e.response?.data?.detail || e.message))
  }
}

function onKeydown(ev: KeyboardEvent) {
  if (ev.key === 'Escape' && previewImage.value) previewImage.value = null
}

onMounted(() => {
  fetchList(1)
  window.addEventListener('keydown', onKeydown)
})

onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
  revokeImages()
})
</script>

<style scoped>
.time-cell { font-variant-numeric: tabular-nums; }
.empty-hint { padding: 24px; text-align: center; color: var(--chat-source-muted); font-size: 13px; }
.pager { display: flex; justify-content: flex-end; margin-top: 12px; }

.conversation-body { min-height: 240px; }
.conversation-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  padding: 10px 12px;
  margin-bottom: 16px;
  border-radius: 8px;
  background: var(--chat-msg-pre-bg, #f5f7fa);
  font-size: 12px;
  color: var(--chat-source-muted);
}

.bubble-row { display: flex; gap: 10px; margin-bottom: 20px; }
.bubble-row.is-user { flex-direction: row-reverse; }
.bubble-avatar {
  flex: 0 0 30px;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  background: var(--chat-msg-pre-bg, #eef2f7);
  color: var(--chat-layout-text);
}
.bubble-row.is-user .bubble-avatar { background: #2f6feb; color: #fff; }
.bubble-main { flex: 1; min-width: 0; max-width: 82%; }
.bubble-row.is-user .bubble-main { display: flex; flex-direction: column; align-items: flex-end; }
.bubble-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 6px;
  font-size: 12px;
  color: var(--chat-source-muted);
}
.bubble-time { font-variant-numeric: tabular-nums; }
.bubble-card {
  border-radius: 10px;
  padding: 10px 12px;
  background: var(--chat-msg-bg, #fff);
  border: 1px solid var(--chat-border-color, #e5e7eb);
  overflow: hidden;
}
.bubble-row.is-user .bubble-card { background: #eef4ff; border-color: #cddcff; }
.bubble-content { font-size: 13px; line-height: 1.75; color: var(--chat-msg-text, #1f2329); word-break: break-word; }
.bubble-content.plain { white-space: pre-wrap; }
.bubble-failed { margin-top: 8px; font-size: 12px; color: #b42318; }

.bubble-images { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.thumb-btn {
  padding: 0;
  border: 1px solid var(--chat-border-color, #e5e7eb);
  border-radius: 8px;
  overflow: hidden;
  cursor: zoom-in;
  background: none;
}
.thumb-btn img { display: block; width: 148px; height: 100px; object-fit: cover; }

.bubble-attachments { margin-top: 10px; display: flex; flex-wrap: wrap; gap: 8px; }
.attach-chip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--chat-border-color, #e5e7eb);
  background: var(--chat-msg-pre-bg, #f5f7fa);
  font-size: 12px;
  cursor: pointer;
  color: inherit;
}
.attach-chip:hover { border-color: #2f6feb; color: #2f6feb; }
.attach-size { color: var(--chat-source-muted); }
.attach-action { color: #2f6feb; }
</style>

<style>
.img-lightbox {
  position: fixed;
  inset: 0;
  z-index: 4000;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.72);
}
.img-lightbox-inner {
  max-width: 92vw;
  max-height: 92vh;
  display: flex;
  flex-direction: column;
  gap: 12px;
  align-items: center;
}
.img-lightbox-inner img {
  max-width: 92vw;
  max-height: 82vh;
  object-fit: contain;
  border-radius: 6px;
  background: #fff;
}
.img-lightbox-actions { display: flex; gap: 12px; }
.lb-btn {
  padding: 6px 16px;
  border-radius: 6px;
  border: 1px solid rgba(255, 255, 255, 0.5);
  background: rgba(255, 255, 255, 0.12);
  color: #fff;
  font-size: 13px;
  cursor: pointer;
  text-decoration: none;
}
.lb-btn:hover { background: rgba(255, 255, 255, 0.24); }
</style>
