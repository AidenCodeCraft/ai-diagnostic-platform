<template>
  <div class="admin-page admin-conversations">
    <div class="page-head">
      <h2 class="page-title">对话内容</h2>
      <div v-if="failedTotal > 0" class="head-actions">
        <el-tag type="danger" effect="plain" size="small">
          {{ failedTotal }} 条回答生成失败
        </el-tag>
      </div>
    </div>
    <p class="page-hint">
      左侧菜单上的数字角标表示<strong>回答生成失败的消息条数</strong>（对话状态无误、但该轮回答没生成成功）。
      这类消息在下方列表里以「失败消息」列标出，打开对应会话即可看到并重试；重试成功或会话被弃用后角标自动减少，
      计数为 0 时角标隐藏。
    </p>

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
      <el-button type="primary" @click="refresh">刷新</el-button>
    </div>

    <div ref="tableWrapRef" class="conv-table-wrap">
      <el-table
        ref="tableRef"
        :data="items"
        stripe
        row-key="id"
        v-loading="loading"
        style="width: 100%"
        @selection-change="onSelectionChange"
      >
        <el-table-column type="selection" :width="colWidths.selection" />
        <el-table-column prop="id" label="ID" :width="colWidths.id" />
        <el-table-column prop="username" label="用户名" :width="colWidths.username" show-overflow-tooltip />
        <el-table-column prop="title" label="对话标题" :width="colWidths.title" show-overflow-tooltip>
          <template #default="{ row }">
            <!-- 点标题直接查看：与行内「更多 → 查看」共用 handleRowAction，只有一处实现 -->
            <span class="cell-link" role="button" tabindex="0" @click="handleRowAction('view', row)"
              @keydown.enter.prevent="handleRowAction('view', row)"
              @keydown.space.prevent="handleRowAction('view', row)">{{ row.title }}</span>
          </template>
        </el-table-column>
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
            <span class="time-cell">{{ formatBeijingTime(row.last_active_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="附件" :width="colWidths.attach">
          <template #default="{ row }">{{ row.has_attachment ? '是' : '否' }}</template>
        </el-table-column>
        <el-table-column label="失败消息" :width="colWidths.failed" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.failed_message_count > 0" type="danger" size="small" effect="plain">
              {{ row.failed_message_count }} 条
            </el-tag>
            <span v-else class="muted-cell">—</span>
          </template>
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
                    :disabled="!row.is_deleted"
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

    <div class="conv-pager">
      <span class="snapshot-time">快照时间：{{ formatUtcDateTime(snapshotAt) }}</span>
      <el-pagination
        background
        layout="slot, prev, pager, sizes, next"
        :total="total"
        :page-size="pageSize"
        :page-sizes="PAGE_SIZES"
        :current-page="page"
        :pager-count="7"
        @size-change="onPageSizeChange"
        @current-change="onPageChange"
      >
        <span class="pager-total">共 {{ total }} 个对话</span>
      </el-pagination>
    </div>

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
import { formatUtcDateTime } from '@/utils/format'
import {
  adminConversationApi,
  type AdminConversationDetail,
  type AdminConversationItem,
  type AdminConversationMessage,
} from '@/api/adminConversations'

const items = ref<AdminConversationItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(10)
const PAGE_SIZES = [10, 50, 100]
/** 本次列表查询的数据快照时间（后端返回的 UTC ISO 串） */
const snapshotAt = ref<string | null>(null)
/** 当前筛选结果里的失败消息总数（仅用于页头提示条） */
const failedTotal = computed(() =>
  items.value.reduce((sum, row) => sum + (Number(row.failed_message_count) || 0), 0),
)
const loading = ref(false)
const keyword = ref('')
const statusFilter = ref<'active' | 'deleted' | ''>('')
const hardDeleteAllowed = ref(false)
const tableRef = ref<any>(null)
const selectedRows = ref<AdminConversationItem[]>([])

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

/**
 * 表格里的时间统一按北京时间（UTC+08:00）展示，格式 YYYY-MM-DD HH:mm:ss。
 *
 * 后端 `/admin/conversations` 返回的 `last_active_at` 是显式带时区的 UTC
 * （见 `backend/app/api/admin/conversations.py::_iso_utc`）；这里先解析成
 * Date，再整体 +8 小时按 UTC 字段渲染，避免依赖浏览器本地时区。
 */
function formatBeijingTime(ts: string | null | undefined): string {
  if (!ts) return '—'
  const normalized = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(ts) ? ts : `${ts}Z`
  const parsed = new Date(normalized)
  if (Number.isNaN(parsed.getTime())) return ts
  const bj = new Date(parsed.getTime() + 8 * 60 * 60 * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${bj.getUTCFullYear()}-${pad(bj.getUTCMonth() + 1)}-${pad(bj.getUTCDate())} ${pad(bj.getUTCHours())}:${pad(bj.getUTCMinutes())}:${pad(bj.getUTCSeconds())}`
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
  const selection = 44
  const id = 64
  const status = 104
  const attach = 72
  const failed = 84
  const action = 64
  const time = 168
  const fixed = selection + id + status + attach + failed + action + time
  const remaining = total - fixed
  /* 标题列：总宽 26%，限制 220~300；同时给用户名与模型列留出下限，避免模型名被挤没 */
  const title = Math.min(Math.max(Math.round(total * 0.26), 220), 300, remaining - 310)
  const rest = remaining - title
  const username = Math.max(120, Math.round(rest * 0.34))
  const model = rest - username
  return { selection, id, username, title, model, status, time, attach, failed, action }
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
    snapshotAt.value = (data as any)?.snapshot_at || null
    lastRequest = { page: page.value, size: pageSize.value }
    selectedRows.value = []
    tableRef.value?.clearSelection?.()
  } catch (e: any) {
    items.value = []
    total.value = 0
    reportRequestError('POST /admin/conversations 列表加载失败', e, {
      page: targetPage,
      page_size: pageSize.value,
      keyword: keyword.value,
      status: statusFilter.value,
    })
  } finally {
    loading.value = false
  }
}

/** 保留当前关键词、页码与每页条数，仅重新拉当前页。 */
function refresh() {
  fetchList(page.value)
}

/**
 * el-pagination 在「每页条数变化导致页码被夹紧」时会额外抛一次 current-change，
 * 记下最近一次真正发出的请求，避免同一页被重复请求。
 */
let lastRequest: { page: number; size: number } | null = null

function onPageChange(next: number) {
  if (lastRequest && lastRequest.size === pageSize.value && lastRequest.page === next) {
    return
  }
  page.value = next
  fetchList(next)
}

function onPageSizeChange(next: number) {
  pageSize.value = next
  /* 保留当前搜索条件；原页码越界时回退到最后一页 */
  const maxPage = Math.max(1, Math.ceil(total.value / next))
  const target = Math.min(Math.max(1, page.value), maxPage)
  page.value = target
  fetchList(target)
}

function onSelectionChange(rows: AdminConversationItem[]) {
  /* 当前只做勾选展示，不实现批量操作 */
  selectedRows.value = rows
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

/**
 * 统一把失败请求打出来，方便用户按控制台信息排查。
 * 前端提示保持可读，控制台保留接口地址、请求参数与响应体原文。
 */
function reportRequestError(label: string, e: any, params?: Record<string, unknown>) {
  const status = e?.response?.status
  const detail =
    e?.response?.data?.detail ||
    e?.response?.data?.message ||
    e?.message ||
    '未知错误'
  console.error('[' + label + ']', {
    url: e?.config?.baseURL
      ? e.config.baseURL + (e.config.url || '')
      : e?.config?.url || label,
    method: e?.config?.method,
    params: params || e?.config?.params,
    status,
    response: e?.response?.data,
  })
  if (status === 500) {
    ElMessage.error(label + '：服务端内部错误（HTTP 500），已记录请求信息到控制台')
    return
  }
  if (status === 403 || status === 409) {
    ElMessage.warning(label + '：' + String(detail))
    return
  }
  ElMessage.error(label + '：' + String(detail))
}

async function removeConversation(row: AdminConversationItem) {
  if (!hardDeleteAllowed.value) {
    ElMessage.warning('系统参数未开启「允许删除对话」')
    return
  }
  if (!row.is_deleted) {
    ElMessage.warning('该对话仍在进行中，只有用户在对话界面删除后才能物理删除')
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
    /* 删除后仍停留在当前页与当前搜索条件；当前页被删空时回到上一页 */
    const remaining = items.value.length - 1
    const target = remaining <= 0 && page.value > 1 ? page.value - 1 : page.value
    await fetchList(target)
  } catch (e: any) {
    reportRequestError('删除对话失败', e, { session_id: row.id })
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

/* 分页区：左侧快照时间、右侧分页控件（与「运行监控」「黄金集」同一版式） */
.conv-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 16px;
  flex-wrap: wrap;
}

/* 快照时间：数据查询时刻，格式与「运行监控」一致（YYYY-MM-DD HH:mm:ss，无时区后缀） */
.snapshot-time {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 32px;
}

.pager-total {
  margin-right: 12px;
  font-size: 13px;
  color: var(--chat-source-muted);
  line-height: 32px;
}

/* 「失败消息」列的空值占位 */
.muted-cell {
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
