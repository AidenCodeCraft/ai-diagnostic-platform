<template>
  <div class="admin-page admin-conversations">
    <div class="page-head">
      <h2 class="page-title">对话内容</h2>
    </div>

    <div class="conv-toolbar">
      <el-select
        v-model="statusFilter"
        placeholder="请选择对话状态"
        clearable
        style="width: 200px"
        @change="fetchList(1)"
      >
        <el-option label="进行中" value="active" />
        <el-option label="已弃用" value="deleted" />
      </el-select>
      <el-input
        v-model="keyword"
        placeholder="搜索对话标题或用户名..."
        clearable
        style="width: 240px"
        @keyup.enter="fetchList(1)"
        @clear="fetchList(1)"
      >
        <template #prefix><el-icon><Search /></el-icon></template>
      </el-input>
      <div class="toolbar-total">共 {{ total }} 个对话</div>
    </div>

    <div ref="tableWrapRef" class="conv-table-wrap">
      <el-table :data="items" stripe v-loading="loading" style="width: 100%">
        <el-table-column prop="id" label="ID" :width="colWidths.id" />
        <el-table-column prop="username" label="用户名" :width="colWidths.username" show-overflow-tooltip />
        <el-table-column prop="title" label="对话标题" :width="colWidths.title" show-overflow-tooltip />
        <el-table-column prop="model" label="LLM模型" :width="colWidths.model" show-overflow-tooltip />
        <el-table-column label="对话状态" :width="colWidths.status">
          <template #default="{ row }">
            <el-tag size="small" :type="row.is_deleted ? 'info' : 'success'">
              {{ row.status_label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="最近对话时间" :width="colWidths.time">
          <template #default="{ row }">
            <span class="time-cell">{{ formatUtcShort(row.last_active_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="附件" :width="colWidths.attach">
          <template #default="{ row }">{{ row.has_attachment ? '是' : '否' }}</template>
        </el-table-column>
        <el-table-column label="操作" :width="colWidths.action" fixed="right" align="center">
          <template #default="{ row }">
            <el-dropdown trigger="click" @command="(cmd: string) => handleRowAction(cmd, row)">
              <button class="row-more-btn">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="5" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="12" cy="19" r="1"/></svg>
              </button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="view">🔍 查看</el-dropdown-item>
                  <el-dropdown-item
                    command="delete"
                    divided
                    style="color:var(--chat-popup-danger-hover-text)"
                  >🗑️ 删除</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <div v-if="!loading && items.length === 0" class="empty-hint">暂无对话记录</div>

    <el-pagination
      v-if="total > pageSize"
      style="margin-top: 16px; justify-content: center"
      background
      layout="prev, pager, next"
      :total="total"
      :page-size="pageSize"
      v-model:current-page="page"
      @change="fetchList(page)"
    />

    <el-drawer
      v-model="detailVisible"
      :size="drawerSize"
      class="conv-drawer"
      :with-header="false"
      resizable
      :close-on-click-modal="true"
      @resize-end="onResizeEnd"
      @closed="closeDetail"
    >
      <div class="conv-drawer-inner">
        <div class="conv-drawer-head">
          <div class="conv-head-main">
            <div class="conv-head-title">{{ detailTitle || '对话详情' }}</div>
          </div>
          <button type="button" class="conv-close" title="关闭" @click="detailVisible = false">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>

        <div class="conv-drawer-body">
          <ConversationPreview
            :messages="detail?.messages || []"
            :image-urls="imageBlobs"
            :loading="detailLoading"
            @open-image="openImage"
            @download-attachment="downloadAttachment"
          />
        </div>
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
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import ConversationPreview from '@/components/admin/ConversationPreview.vue'
import { adminApi } from '@/api/admin'
import {
  adminConversationApi,
  type AdminConversationDetail,
  type AdminConversationItem,
  type AdminConversationMessage,
} from '@/api/adminConversations'

const items = ref<AdminConversationItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const loading = ref(false)
const keyword = ref('')
const statusFilter = ref<'active' | 'deleted' | ''>('')
const hardDeleteAllowed = ref(false)

const detailVisible = ref(false)
const detailLoading = ref(false)
const detail = ref<AdminConversationDetail | null>(null)
const detailTitle = ref('')

/* 抽屉初始占屏幕一半，横向可拖动拉伸；宽度记在 localStorage 里 */
const DRAWER_WIDTH_KEY = 'dsh:conversationDrawerWidth'
const DRAWER_MIN = 420
const drawerWidth = ref(loadDrawerWidth())
const drawerSize = computed(() => drawerWidth.value + 'px')

function loadDrawerWidth(): number {
  const fallback = Math.max(DRAWER_MIN, Math.round(window.innerWidth / 2))
  try {
    const saved = Number(window.localStorage.getItem(DRAWER_WIDTH_KEY))
    if (Number.isFinite(saved) && saved >= DRAWER_MIN) {
      return Math.min(saved, Math.round(window.innerWidth - 120))
    }
  } catch {
    /* 忽略隐私模式等 localStorage 异常 */
  }
  return fallback
}

/** el-drawer 的 resizable 拖拽结束时回传实际宽度，落盘并同步绑定值 */
function onResizeEnd(_evt: MouseEvent, size: number) {
  if (!Number.isFinite(size) || size < DRAWER_MIN) return
  drawerWidth.value = Math.round(size)
  try {
    window.localStorage.setItem(DRAWER_WIDTH_KEY, String(drawerWidth.value))
  } catch {
    /* 忽略 */
  }
}

const imageBlobs = ref<Record<number, string>>({})
const previewImage = ref<{ url: string; filename: string } | null>(null)

/** 表格里的 UTC 时间，带秒，不带时区后缀。 */
function formatUtcShort(ts: string | null | undefined): string {
  if (!ts) return '—'
  const normalized = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(ts) ? ts : `${ts}Z`
  const d = new Date(normalized)
  if (Number.isNaN(d.getTime())) return ts
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`
}

/* 列宽按容器宽度分配并铺满整个表格：
 * - 标题列收窄到总宽 26%（200~300px），超出省略号截断；
 * - LLM 模型列与最近对话时间列给足宽度，保证模型名与 YYYY-MM-DD HH:mm:ss 完整显示；
 * - 操作列只留给三点按钮（80px）；
 * - 剩余空间全部给用户名与模型列，表格不会右侧留白。 */
/* 列宽分配（总和严格等于可用宽度，避免右侧留白）：
 * - 固定窄列：ID 72、状态 104、附件 72、操作 64（仅容纳 28px 三点按钮 + 内边距）；
 * - 时间列固定 180，保证 YYYY-MM-DD HH:mm:ss 完整显示；
 * - 标题列限制在 220~300 且不超过总宽 26%，超出用省略号截断；
 * - 剩余空间按 34/66 分给用户名与 LLM 模型列，模型名优先拿更多宽度；
 * - 可用宽度不足 1040 时按 1040 计算，表格横向滚动而不是把列压到截断。 */
const COL_MIN_TOTAL = 1040
const tableWrapRef = ref<HTMLElement | null>(null)
const tableWidth = ref(0)
const colWidths = computed(() => {
  const total = Math.max(tableWidth.value || 1200, COL_MIN_TOTAL)
  const id = 72
  const status = 104
  const attach = 72
  const action = 64
  const time = 180
  const fixed = id + status + attach + action + time
  const remaining = total - fixed
  /* 标题列：总宽 26%，限制 220~300；同时给用户名与模型列留出下限，避免模型名被挤没 */
  const title = Math.min(Math.max(Math.round(total * 0.26), 220), 300, remaining - 310)
  const rest = remaining - title
  const username = Math.max(120, Math.round(rest * 0.34))
  const model = rest - username
  return { id, username, title, model, status, time, attach, action }
})

let tableResizeObserver: ResizeObserver | null = null

function watchTableWidth() {
  const el = tableWrapRef.value
  if (!el) return
  tableWidth.value = el.clientWidth
  if (typeof ResizeObserver === 'undefined') return
  tableResizeObserver = new ResizeObserver((entries) => {
    const width = entries[0]?.contentRect?.width
    if (width) tableWidth.value = Math.round(width)
  })
  tableResizeObserver.observe(el)
}

async function loadHardDeleteFlag() {
  try {
    const { data } = await adminApi.getSystemConfig()
    hardDeleteAllowed.value = !!(data as any)?.allow_session_hard_delete
  } catch {
    /* 读取失败时保持默认（不允许物理删除） */
  }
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
  } catch (e: any) {
    items.value = []
    total.value = 0
    ElMessage.error('获取对话列表失败：' + (e.response?.data?.detail || e.message))
  } finally {
    loading.value = false
  }
}

/* 输入停止 1s 自动查询；回车立即查询 */
let searchTimer: number | undefined
watch(keyword, () => {
  if (searchTimer) window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => fetchList(1), 1000)
})

async function openDetail(row: AdminConversationItem) {
  detailVisible.value = true
  detailLoading.value = true
  detail.value = null
  detailTitle.value = row.title || ''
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
  const path =
    '/api/v1/admin/conversations/' + detail.value.session.id +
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

function handleRowAction(cmd: string, row: AdminConversationItem) {
  if (cmd === 'view') {
    openDetail(row)
  } else if (cmd === 'delete') {
    removeConversation(row)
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
    if (detail.value?.session.id === row.id) detailVisible.value = false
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
  loadHardDeleteFlag()
  fetchList(1)
  watchTableWidth()
  window.addEventListener('keydown', onKeydown)
})

onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
  if (searchTimer) window.clearTimeout(searchTimer)
  tableResizeObserver?.disconnect()
  tableResizeObserver = null
  revokeImages()
})
</script>

<style scoped>
.conv-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}

.toolbar-total {
  margin-left: auto;
  font-size: 13px;
  color: var(--chat-source-muted);
}

.conv-table-wrap {
  width: 100%;
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  overflow: hidden;
}

/* 「更多」操作按钮：与用户管理页一致 */
.row-more-btn {
  width: 28px;
  height: 28px;
  border-radius: 6px;
  border: none;
  background: transparent;
  color: var(--chat-copy-text);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.12s;
}

.row-more-btn:hover {
  background: var(--chat-sidebar-icon-hover-bg);
  color: var(--chat-sidebar-icon-hover);
}

.time-cell {
  font-variant-numeric: tabular-nums;
}

.empty-hint {
  padding: 24px;
  text-align: center;
  color: var(--chat-source-muted);
  font-size: 13px;
}

/* 抽屉：去掉默认边框与内边距，按对话界面铺满 */
.conv-drawer-inner {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--chat-main-bg);
}

.conv-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 24px;
  border-bottom: 1px solid var(--chat-sidebar-border);
  flex-shrink: 0;
}

.conv-head-main {
  min-width: 0;
}

.conv-head-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--chat-layout-text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conv-head-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 4px;
  font-size: 12px;
  color: var(--chat-source-muted);
}

.meta-dot {
  opacity: 0.6;
}

.conv-close {
  flex-shrink: 0;
  width: 30px;
  height: 30px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--chat-copy-text);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.15s;
}

.conv-close:hover {
  background: var(--chat-copy-hover-bg);
  color: var(--chat-copy-hover-text);
}

/* 与对话界面一致：消息区居中、左右留白、宽度受 --chat-content-width 约束 */
.conv-drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 42px 24px 24px;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.conv-drawer-body > * {
  width: 100%;
  max-width: var(--chat-content-width);
}
</style>

<style>
/* 抽屉本身按设定宽度展示、无骨架线，让内部按对话界面渲染 */
.conv-drawer .el-drawer__body {
  padding: 0;
  overflow: hidden;
  position: relative;
}

/* Element Plus 的 resizable 拖拽手柄：贴左边框，加宽便于抓取 */
.conv-drawer .el-drawer__dragger {
  width: 8px;
  left: 0;
  background: transparent;
  transition: background 0.15s;
}

.conv-drawer .el-drawer__dragger:hover {
  background: var(--chat-sidebar-icon-hover-bg);
}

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

.img-lightbox-actions {
  display: flex;
  gap: 12px;
}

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

.lb-btn:hover {
  background: rgba(255, 255, 255, 0.24);
}
</style>
