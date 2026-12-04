<template>
  <div class="admin-page audit-page">
    <div class="page-head">
      <h2 class="page-title">用户反馈</h2>
    </div>

    <!-- 工具栏 -->
    <div class="audit-toolbar">
      <el-select v-model="filters.status" placeholder="全部状态" clearable style="width:140px" @change="reload">
        <el-option label="待审核" value="pending" />
        <el-option label="已通过" value="approved" />
        <el-option label="已驳回" value="rejected" />
      </el-select>
      <el-select v-model="filters.type_code" placeholder="全部类型" clearable style="width:150px" @change="reload">
        <el-option v-for="t in typeOptions" :key="t.code" :label="t.label" :value="t.code" />
      </el-select>
      <el-input v-model="filters.keyword" placeholder="搜索提问或内容..." clearable style="width:240px" @clear="reload"
        @keyup.enter="reload">
        <template #prefix><el-icon>
            <Search />
          </el-icon></template>
      </el-input>
      <!-- 与「用户管理」的「新建用户」按钮同款：primary + 默认尺寸 -->
      <el-button type="primary" :loading="loading" @click="fetchItems">刷新</el-button>
      <el-button v-if="selection.length" size="small" type="primary" plain @click="openBatchApprove">
        批量通过（{{ selection.length }}）
      </el-button>
      <el-button v-if="selection.length" size="small" type="danger" plain @click="openBatchReject">
        批量驳回（{{ selection.length }}）
      </el-button>
    </div>

    <!-- 审核队列 -->
    <div ref="tableWrapRef" class="audit-table-wrap">
      <el-table :data="items" row-key="id" stripe v-loading="loading" @selection-change="onSelectionChange">
        <el-table-column type="selection" :width="colWidths.selection" reserve-selection />
        <el-table-column label="ID" :width="colWidths.id">
          <template #default="{ row }">{{ row.id }}</template>
        </el-table-column>
        <el-table-column label="类型" :width="colWidths.type">
          <template #default="{ row }">{{ row.type_label || '—' }}</template>
        </el-table-column>
        <el-table-column prop="title" label="会话" :width="colWidths.title" show-overflow-tooltip>
          <template #default="{ row }">
            <!-- 点文本直接查看：与行内「更多 → 查看」共用 handleRowAction，只有一处实现 -->
            <span class="cell-link" role="button" tabindex="0" @click="handleRowAction('view', row)"
              @keydown.enter.prevent="handleRowAction('view', row)"
              @keydown.space.prevent="handleRowAction('view', row)">{{ row.title }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="username" label="提交人" :width="colWidths.username" show-overflow-tooltip />
        <el-table-column label="状态" :width="colWidths.status">
          <template #default="{ row }">
            <el-tag :type="statusTagType(row.status)" size="small">{{ row.status_label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="提交时间" :width="colWidths.time">
          <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" :width="colWidths.action" fixed="right">
          <template #default="{ row }">
            <el-dropdown trigger="click" @command="(cmd: string) => handleRowAction(cmd, row)">
              <button class="row-more-btn">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                  <circle cx="12" cy="5" r="1" />
                  <circle cx="12" cy="12" r="1" />
                  <circle cx="12" cy="19" r="1" />
                </svg>
              </button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="view">🔍 查看</el-dropdown-item>
                  <el-dropdown-item command="edit">✏️ 编辑</el-dropdown-item>
                  <el-dropdown-item command="approve" divided>✅ 通过</el-dropdown-item>
                  <el-dropdown-item command="reject" style="color:var(--chat-popup-danger-hover-text)">🚫
                    驳回</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="!loading && items.length === 0" class="empty-hint">{{ emptyHint }}</div>
    </div>

    <!-- 分页：位于表格右下角，顺序固定为 共 N 个对话 / 上一页 / 页码 / 每页条数 / 下一页 -->
    <div class="conv-pager">
      <el-pagination background layout="slot, prev, pager, sizes, next" :total="total" :page-size="pageSize"
        :page-sizes="PAGE_SIZES" :current-page="page" :pager-count="7" @size-change="onPageSizeChange"
        @current-change="onPageChange">
        <span class="pager-total">共 {{ total }} 个对话</span>
      </el-pagination>
    </div>

    <!-- 查看：与「对话内容」一致，右侧滑出页面内详情区（不使用弹窗） -->
    <AdminDetailDrawer v-model="viewVisible" title="审核详情" :subtitle="viewSubtitle"
      storage-key="dsh:auditDetailDrawerWidth" :loading="viewLoading" :preferred-width="720" @closed="onViewClosed">
      <template v-if="current">
        <div class="detail-meta">
          <span>类型：{{ current.type_label || '—' }}</span>
          <span>提交人：{{ current.username }}</span>
          <span>状态：{{ current.status_label }}</span>
        </div>
        <div class="detail-block">
          <div class="detail-label">用户提问</div>
          <div class="detail-text">{{ current.question || '—' }}</div>
        </div>
        <div class="detail-block">
          <div class="detail-label">当时的回答</div>
          <div v-if="current.answer_excerpt" class="md-body" v-html="renderMarkdown(current.answer_excerpt)"></div>
          <div v-else class="detail-text">—</div>
        </div>
        <div v-if="current.content" class="detail-block">
          <div class="detail-label">用户补充说明</div>
          <div class="detail-text">{{ current.content }}</div>
        </div>
        <div v-if="current.reject_reason" class="detail-block">
          <div class="detail-label">驳回原因</div>
          <div class="detail-text">{{ current.reject_reason }}</div>
        </div>
        <div v-if="current.knowledge_path_label" class="detail-block">
          <div class="detail-label">入库路径</div>
          <div class="detail-text">{{ current.knowledge_path_label }}</div>
        </div>
      </template>
    </AdminDetailDrawer>

    <!-- 编辑 -->
    <el-dialog v-model="editVisible" class="admin-dialog" title="编辑审核内容" width="680px" top="6vh">
      <el-form label-width="90px" v-if="editForm">
        <el-form-item label="反馈类型">
          <el-select v-model="editForm.type_code" placeholder="选择类型" style="width:100%">
            <el-option v-for="t in typeOptions" :key="t.code" :label="t.label" :value="t.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="用户提问">
          <el-input v-model="editForm.question" type="textarea" :rows="3" />
        </el-form-item>
        <el-form-item label="补充说明">
          <el-input v-model="editForm.content" type="textarea" :rows="6" placeholder="用户反馈的问题说明，会作为「原因」章节参与入库校验" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>

    <!-- 通过：选择知识库路径 + 格式校验 -->
    <el-dialog v-model="approveVisible" class="admin-dialog" title="通过审核" width="720px" top="5vh"
      :close-on-click-modal="false">
      <div class="approve-hint">
        通过前会按所选「文件类型」的模板校验内容，格式不符合要求时不能通过。
      </div>
      <el-form label-width="90px">
        <el-form-item label="文件类型">
          <el-select v-model="approveForm.doc_type" style="width:100%" @change="runCheck">
            <el-option label="现场问题（case）" value="case" />
            <el-option label="FAQ（faq）" value="faq" />
            <el-option label="代码逻辑（code_logic）" value="code_logic" />
            <el-option label="基础知识（knowledge）" value="knowledge" />
          </el-select>
        </el-form-item>
        <el-form-item label="知识库路径">
          <div class="path-picker">
            <el-tree :data="pathTree" node-key="id" :props="{ label: 'title', children: 'children' }"
              :expand-on-click-node="false" highlight-current default-expand-all @node-click="onPathSelect" />
            <div v-if="pathTree.length === 0" class="path-empty">知识库暂无文件夹，将入库到根目录</div>
          </div>
        </el-form-item>
        <el-form-item label="入库路径">
          <span class="path-label">{{ approveForm.path_label || '（根目录）' }}</span>
        </el-form-item>
        <el-form-item label="校验结果" v-if="checkResult">
          <div class="check-result">
            <div class="check-score">
              质量分：{{ checkResult.quality_score != null ? Math.round(checkResult.quality_score) : '—' }}
            </div>
            <div v-if="checkResult.issues.length" class="check-issues">
              <div v-for="(it, i) in checkResult.issues" :key="i" :class="['check-issue', it.level]">
                {{ it.level === 'error' ? '✕' : '⚠' }} {{ it.message }}
              </div>
            </div>
            <div v-if="!checkResult.ok" class="check-block">
              内容不符合「{{ docTypeLabel(approveForm.doc_type) }}」的格式要求，请先在「编辑」中补全必填章节。
            </div>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="approveVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="!approveForm.parent_id && pathTree.length > 0"
          @click="submitApprove">确认通过</el-button>
      </template>
    </el-dialog>

    <!-- 驳回 -->
    <el-dialog v-model="rejectVisible" class="admin-dialog" title="驳回" width="520px">
      <el-form label-width="90px">
        <el-form-item label="驳回原因">
          <el-input v-model="rejectForm.reason" type="textarea" :rows="4" placeholder="选填，记录驳回原因" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="rejectVisible = false">取消</el-button>
        <el-button type="danger" :loading="saving" @click="submitReject">确认驳回</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import {
  listReviewItems, getReviewItem, updateReviewItem, listKnowledgePaths,
  checkApproval, approveReviewItem, rejectReviewItem, batchReviewItems,
  type ApprovalCheck, type FeedbackType, type KnowledgePathNode, type ReviewItem,
} from '@/api/feedback'
import { renderMarkdown } from '@/utils/markdown'
import { distributeWidth, type ColumnSpec } from '@/utils/tableLayout'
import AdminDetailDrawer from '@/components/admin/AdminDetailDrawer.vue'

const items = ref<ReviewItem[]>([])
const total = ref(0)
const page = ref(1)
const PAGE_SIZES = [10, 50, 100]
const pageSize = ref(10)
const loading = ref(false)
const saving = ref(false)
const typeOptions = ref<FeedbackType[]>([])
const selection = ref<ReviewItem[]>([])

/* 列宽：多选框与 ID 固定（保持原有距离），其余按两组等比例分配。
 * - 类型 / 提交人 / 状态 / 操作：组内等宽（weight 均为 1）；
 * - 会话 / 提交时间：组内等宽；
 * - 两组按 48% / 52% 切分剩余宽度，总和严格等于可用宽度。 */
const AUDIT_MIN_TOTAL = 980
const AUDIT_SELECTION_WIDTH = 46
const AUDIT_ID_WIDTH = 90
const AUDIT_GROUP_A_SHARE = 0.48

const GROUP_A_COLUMNS: ColumnSpec<'type' | 'username' | 'status' | 'action'>[] = [
  { key: 'type', weight: 1, min: 100 },
  { key: 'username', weight: 1, min: 100 },
  { key: 'status', weight: 1, min: 90 },
  { key: 'action', weight: 1, min: 76 },
]

const GROUP_B_COLUMNS: ColumnSpec<'title' | 'time'>[] = [
  { key: 'title', weight: 1, min: 200 },
  { key: 'time', weight: 1, min: 170 },
]

const tableWrapRef = ref<HTMLElement | null>(null)
const tableWidth = ref(0)
const colWidths = computed(() => {
  const total = Math.max(tableWidth.value || 1200, AUDIT_MIN_TOTAL)
  const rest = total - AUDIT_SELECTION_WIDTH - AUDIT_ID_WIDTH
  const groupATotal = Math.round(rest * AUDIT_GROUP_A_SHARE)
  const groupBTotal = rest - groupATotal
  const [type, username, status, action] = distributeWidth(groupATotal, GROUP_A_COLUMNS)
  const [title, time] = distributeWidth(groupBTotal, GROUP_B_COLUMNS)
  return {
    selection: AUDIT_SELECTION_WIDTH,
    id: AUDIT_ID_WIDTH,
    type, username, status, action, title, time,
  }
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

const filters = reactive({
  status: '',
  type_code: '',
  keyword: '',
})

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hour12: false,
})

function formatTime(ts: string | null) {
  if (!ts) return '—'
  try { return timeFormatter.format(new Date(ts)) } catch { return ts }
}

function statusTagType(status: string) {
  if (status === 'approved') return 'success'
  if (status === 'rejected') return 'danger'
  return 'warning'
}

function docTypeLabel(code: string) {
  return {
    case: '现场问题', faq: 'FAQ', code_logic: '代码逻辑', knowledge: '基础知识',
  }[code] || code
}

async function fetchItems() {
  loading.value = true
  try {
    const res = await listReviewItems({
      page: page.value,
      page_size: pageSize.value,
      status: filters.status || undefined,
      type_code: filters.type_code || undefined,
      keyword: filters.keyword || undefined,
    })
    items.value = res.items || []
    total.value = res.total || 0
    typeOptions.value = res.type_options || []
  } catch (e: any) {
    items.value = []
    total.value = 0
    console.error('[Audit] fetchItems failed:', e?.response?.data?.detail || e?.message || e)
  } finally {
    loading.value = false
  }
}

function reload() {
  page.value = 1
  fetchItems()
}

/**
 * 翻页 / 切换每页条数：保留当前筛选条件与关键字，只改页码与条数后重新请求。
 * size 变化导致页码被夹紧时 el-pagination 会额外抛一次 current-change，这里做去重。
 */
let pagingGuard = false

function onPageChange(next: number) {
  if (pagingGuard) {
    pagingGuard = false
    return
  }
  const target = Math.max(1, Math.floor(next || 1))
  if (target === page.value) return
  page.value = target
  fetchItems()
}

function onPageSizeChange(next: number) {
  const size = PAGE_SIZES.includes(next) ? next : 10
  if (size === pageSize.value) return
  pagingGuard = true
  pageSize.value = size
  page.value = 1
  fetchItems()
}

/** 空态文案随当前筛选变化，避免「已驳回」视图仍提示「暂无待审核内容」 */
const emptyHint = computed(() => {
  if (filters.status === 'rejected') return '暂无已驳回内容'
  if (filters.status === 'approved') return '暂无已通过内容'
  if (filters.status === 'pending') return '暂无待审核内容'
  return '暂无审核记录'
})

function onSelectionChange(rows: ReviewItem[]) {
  selection.value = rows
}

// ── 行操作 ──────────────────────────────────────────
function handleRowAction(cmd: string, row: ReviewItem) {
  if (cmd === 'view') openView(row)
  else if (cmd === 'edit') openEdit(row)
  else if (cmd === 'approve') openApprove(row)
  else if (cmd === 'reject') openReject(row)
}

// ── 查看（右侧页面内详情区，与「对话内容」同一交互）─────
const viewVisible = ref(false)
const viewLoading = ref(false)
const current = ref<ReviewItem | null>(null)

/** 详情区副标题：类型 · 提交人 · 状态，一眼可见当前查看的是哪一条 */
const viewSubtitle = computed(() => {
  const row = current.value
  if (!row) return ''
  return [row.type_label || '—', row.username || '—', row.status_label || '—'].join(' · ')
})

async function openView(row: ReviewItem) {
  viewVisible.value = true
  viewLoading.value = true
  current.value = row
  try {
    current.value = await getReviewItem(row.id)
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '加载详情失败')
  } finally {
    viewLoading.value = false
  }
}

/** 详情区关闭后清空，避免下次打开先闪上一份内容 */
function onViewClosed() {
  current.value = null
  viewLoading.value = false
}

// ── 编辑 ───────────────────────────────────────────
const editVisible = ref(false)
const editForm = ref<any>(null)

function openEdit(row: ReviewItem) {
  editForm.value = {
    id: row.id,
    type_code: row.type_code || 'not_helpful',
    question: row.question || '',
    content: row.content || '',
  }
  editVisible.value = true
}

async function submitEdit() {
  if (!editForm.value) return
  saving.value = true
  try {
    const { id, ...rest } = editForm.value
    await updateReviewItem(id, rest)
    ElMessage.success('已保存')
    editVisible.value = false
    await fetchItems()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '保存失败')
  } finally {
    saving.value = false
  }
}

// ── 通过（知识库路径 + 格式校验） ────────────────────
const approveVisible = ref(false)
const approveForm = reactive({
  ids: [] as string[],
  doc_type: 'case',
  parent_id: null as number | null,
  path_label: '',
})
const checkResult = ref<ApprovalCheck | null>(null)
const pathTree = ref<KnowledgePathNode[]>([])
const pathMap = new Map<number, string>()

function flattenPaths(nodes: KnowledgePathNode[], prefix: string[] = []) {
  for (const node of nodes) {
    const trail = [...prefix, node.title]
    pathMap.set(node.id, trail.join(' / '))
    if (node.children?.length) flattenPaths(node.children, trail)
  }
}

async function loadPaths() {
  try {
    const res = await listKnowledgePaths()
    pathTree.value = res.tree || []
    pathMap.clear()
    flattenPaths(pathTree.value)
  } catch (e: any) {
    pathTree.value = []
    console.warn('[Audit] load knowledge paths failed:', e?.message || e)
  }
}

function onPathSelect(node: KnowledgePathNode) {
  approveForm.parent_id = node.id
  approveForm.path_label = pathMap.get(node.id) || node.title
  runCheck()
}

async function runCheck() {
  const id = approveForm.ids[0]
  if (!id || approveForm.ids.length > 1) {
    checkResult.value = null
    return
  }
  try {
    checkResult.value = await checkApproval(id, {
      parent_id: approveForm.parent_id,
      doc_type: approveForm.doc_type,
    })
  } catch (e: any) {
    checkResult.value = null
    console.warn('[Audit] check failed:', e?.message || e)
  }
}

async function openApprove(row: ReviewItem) {
  approveForm.ids = [row.id]
  approveForm.doc_type = row.doc_type || 'case'
  approveForm.parent_id = null
  approveForm.path_label = ''
  checkResult.value = null
  approveVisible.value = true
  await loadPaths()
  runCheck()
}

function openBatchApprove() {
  approveForm.ids = selection.value.map(r => r.id)
  approveForm.doc_type = 'case'
  approveForm.parent_id = null
  approveForm.path_label = ''
  checkResult.value = null
  approveVisible.value = true
  loadPaths()
}

async function submitApprove() {
  if (pathTree.value.length > 0 && approveForm.parent_id == null) {
    // 有文件夹时要求明确选择入库位置
    const anyFolder = pathTree.value.length > 0
    if (anyFolder) {
      ElMessage.warning('请选择知识库路径')
      return
    }
  }
  saving.value = true
  try {
    if (approveForm.ids.length > 1) {
      const res = await batchReviewItems('approve', {
        ids: approveForm.ids,
        parent_id: approveForm.parent_id,
        doc_type: approveForm.doc_type,
        path_label: approveForm.path_label || null,
      })
      if (res.ok) {
        ElMessage.success(`已通过 ${res.succeeded.length} 条`)
      } else {
        ElMessage.warning(`通过 ${res.succeeded.length} 条，${res.failed.length} 条未通过校验`)
      }
    } else {
      const res = await approveReviewItem(approveForm.ids[0], {
        parent_id: approveForm.parent_id,
        doc_type: approveForm.doc_type,
        path_label: approveForm.path_label || null,
      })
      if (res.ok) ElMessage.success('已通过，内容已写入知识库')
    }
    approveVisible.value = false
    await fetchItems()
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    if (detail && typeof detail === 'object') {
      checkResult.value = detail
      ElMessage.error(detail.message || '内容格式不符合要求，不能通过')
    } else {
      ElMessage.error(detail || '操作失败')
    }
  } finally {
    saving.value = false
  }
}

// ── 驳回 ───────────────────────────────────────────
const rejectVisible = ref(false)
const rejectForm = reactive({ ids: [] as string[], reason: '' })

function openReject(row: ReviewItem) {
  rejectForm.ids = [row.id]
  rejectForm.reason = ''
  rejectVisible.value = true
}

function openBatchReject() {
  rejectForm.ids = selection.value.map(r => r.id)
  rejectForm.reason = ''
  rejectVisible.value = true
}

async function submitReject() {
  saving.value = true
  try {
    if (rejectForm.ids.length > 1) {
      await batchReviewItems('reject', { ids: rejectForm.ids, reason: rejectForm.reason || null })
      ElMessage.success('已驳回')
    } else {
      await rejectReviewItem(rejectForm.ids[0], rejectForm.reason || undefined)
      ElMessage.success('已驳回')
    }
    rejectVisible.value = false
    // 驳回是软状态变更（记录保留在列表，状态转「已驳回」）。
    // 若当前正处于「待审核」筛选下，切到「已驳回」视图以便立即看到结果；
    // 默认「全部状态」下记录本就不会消失，只刷新当前页。
    if (filters.status === 'pending') {
      filters.status = 'rejected'
      page.value = 1
    }
    await fetchItems()
    ElMessage.info('已驳回，记录保留在列表中（状态：已驳回）')
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '操作失败')
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  watchTableWidth()
  void fetchItems()
})
onBeforeUnmount(() => {
  tableResizeObserver?.disconnect()
  tableResizeObserver = null
})
</script>

<style scoped>
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.audit-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
  flex-wrap: wrap;
}

/* 分页：与「日志与任务」页面同一套右下角布局 */
.conv-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}

.conv-pager .pager-total {
  margin-right: 12px;
  font-size: 13px;
  color: var(--chat-source-muted);
  line-height: 32px;
}

.audit-table-wrap {
  background: var(--chat-popup-bg);
  border: 1px solid var(--chat-popup-border);
  border-radius: 10px;
  overflow: hidden;
  min-height: 200px;
}

.empty-hint {
  text-align: center;
  padding: 40px 0;
  color: var(--chat-copy-text);
  font-size: 14px;
}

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

.detail-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  font-size: 13px;
  color: var(--chat-popup-text);
  margin-bottom: 14px;
}

.detail-block {
  margin-bottom: 14px;
}

.detail-label {
  font-size: 12px;
  color: var(--chat-source-muted);
  margin-bottom: 6px;
}

.detail-text {
  font-size: 13px;
  line-height: 1.7;
  color: var(--chat-popup-text);
  white-space: pre-wrap;
}

.detail-pre {
  max-height: 40vh;
  overflow: auto;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-source-border);
  border-radius: 8px;
  padding: 12px;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  margin: 0;
}

/* 「当时的回答」按 Markdown 渲染 —— 样式与对话界面回答一致，避免同一段内容
   在审核页和会话页呈现两套排版 */
.md-body {
  max-height: 46vh;
  overflow: auto;
  background: var(--chat-source-bg);
  border: 1px solid var(--chat-source-border);
  border-radius: 8px;
  padding: 14px 16px;
  font-size: 13px;
  line-height: 1.75;
  color: var(--chat-msg-text);
  word-break: break-word;
}

.md-body :deep(h1),
.md-body :deep(h2) {
  font-size: 17px;
  font-weight: 600;
  margin: 16px 0 8px;
  line-height: 1.4;
}

.md-body :deep(h1:first-child),
.md-body :deep(h2:first-child) {
  margin-top: 0;
}

.md-body :deep(h3) {
  font-size: 15px;
  font-weight: 600;
  margin: 14px 0 6px;
}

.md-body :deep(h4),
.md-body :deep(h5),
.md-body :deep(h6) {
  font-size: 14px;
  font-weight: 600;
  margin: 12px 0 6px;
}

.md-body :deep(p) {
  margin: 6px 0;
}

.md-body :deep(ul),
.md-body :deep(ol) {
  margin: 6px 0;
  padding-left: 22px;
}

.md-body :deep(li) {
  margin: 3px 0;
}

.md-body :deep(strong) {
  font-weight: 600;
}

.md-body :deep(em) {
  font-style: italic;
}

.md-body :deep(a) {
  color: var(--chat-source-link);
  text-decoration: none;
}

.md-body :deep(a:hover) {
  text-decoration: underline;
}

.md-body :deep(hr) {
  border: none;
  border-top: 1px solid var(--chat-msg-table-border);
  margin: 14px 0;
}

.md-body :deep(code) {
  background: var(--chat-msg-code-bg);
  padding: 2px 6px;
  border-radius: 4px;
  font-family: Consolas, Monaco, 'Courier New', monospace;
  font-size: 12px;
}

.md-body :deep(.code-block-wrapper) {
  margin: 10px 0;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid var(--chat-msg-pre-border);
  background: var(--chat-msg-pre-bg);
}

.md-body :deep(.code-block-header) {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 12px;
  background: rgba(255, 255, 255, 0.06);
  border-bottom: 1px solid var(--chat-msg-pre-border);
}

.md-body :deep(.code-block-lang) {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.4px;
  text-transform: uppercase;
  color: var(--chat-msg-pre-text);
  opacity: 0.7;
}

.md-body :deep(.code-block-copy) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--chat-msg-pre-text);
  opacity: 0.6;
  padding: 4px;
  border-radius: 4px;
  transition: opacity 0.15s, background 0.15s;
}

.md-body :deep(.code-block-copy:hover) {
  opacity: 1;
  background: rgba(255, 255, 255, 0.1);
}

.md-body :deep(.code-block-copy.copied) {
  color: #10b981;
  opacity: 1;
}

.md-body :deep(.code-block-wrapper pre) {
  margin: 0;
  padding: 14px 16px;
  overflow-x: auto;
  background: transparent;
  color: var(--chat-msg-pre-text);
}

.md-body :deep(.code-block-wrapper pre code) {
  background: transparent;
  padding: 0;
  border-radius: 0;
  font-size: 12.5px;
  line-height: 1.6;
  color: inherit;
}

.md-body :deep(.table-wrapper) {
  margin: 10px 0;
  overflow-x: auto;
  border: 1px solid var(--chat-msg-table-border);
  border-radius: 6px;
}

.md-body :deep(table) {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}

.md-body :deep(thead) {
  background: var(--chat-msg-table-head-bg);
}

.md-body :deep(th) {
  padding: 8px 12px;
  text-align: left;
  font-weight: 600;
  color: var(--chat-msg-text);
  white-space: nowrap;
  border-bottom: 1px solid var(--chat-msg-table-border);
}

.md-body :deep(td) {
  padding: 7px 12px;
  border-bottom: 1px solid var(--chat-msg-table-border);
}

.md-body :deep(tr:last-child td) {
  border-bottom: none;
}

.md-body :deep(blockquote) {
  margin: 10px 0;
  padding: 4px 0 4px 12px;
  border-left: 3px solid var(--chat-msg-blockquote-border);
  color: var(--chat-msg-blockquote-text);
}

.md-body :deep(img.kb-image) {
  max-width: 100%;
  border-radius: 6px;
  margin: 8px 0;
}

.approve-hint {
  font-size: 12px;
  color: var(--chat-source-muted);
  margin-bottom: 12px;
  line-height: 1.7;
}

.path-picker {
  width: 100%;
  max-height: 220px;
  overflow: auto;
  padding: 8px;
  border: 1px solid var(--chat-popup-border);
  border-radius: 8px;
  background: var(--chat-source-bg);
}

.path-empty {
  font-size: 12px;
  color: var(--chat-source-muted);
  padding: 8px;
}

.path-label {
  font-size: 13px;
  color: var(--chat-popup-text);
}

.check-score {
  font-size: 13px;
  color: var(--chat-popup-text);
  margin-bottom: 6px;
}

.check-issues {
  max-height: 160px;
  overflow: auto;
}

.check-issue {
  font-size: 12px;
  line-height: 1.7;
}

.check-issue.error {
  color: var(--adm-draft-danger);
}

.check-issue.warn {
  color: var(--adm-draft-warn);
}

.check-block {
  margin-top: 8px;
  font-size: 12px;
  color: var(--adm-draft-danger);
  line-height: 1.7;
}
</style>

<style>
:root {
  --adm-draft-danger: #dc2626;
  --adm-draft-warn: #d97706;
}

[data-theme='dark'] {
  --adm-draft-danger: #f87171;
  --adm-draft-warn: #fbbf24;
}
</style>
