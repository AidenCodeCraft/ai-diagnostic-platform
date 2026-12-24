<template>
  <div class="admin-page knowledge-candidates-page">
    <div class="page-head">
      <div>
        <h2 class="page-title">知识候选审核</h2>
        <p class="page-hint">
          审核用户从收藏、诊断任务或优秀回答提交的知识候选。批准后才会写入知识库并尝试建立索引；驳回不会创建知识文档。请先展开全文核对内容后再审核。
        </p>
      </div>
      <button
        type="button"
        class="btn"
        data-testid="refresh-candidates"
        :disabled="loading || reviewingId !== null"
        @click="load()"
      >
        刷新
      </button>
    </div>

    <div class="candidate-toolbar" role="group" aria-label="按审核状态筛选">
      <button
        v-for="tab in statusTabs"
        :key="tab.value"
        type="button"
        class="filter-tab"
        :class="{ active: statusFilter === tab.value }"
        :aria-pressed="statusFilter === tab.value"
        :data-testid="`filter-${tab.value}`"
        :disabled="reviewingId !== null"
        @click="setStatus(tab.value)"
      >
        {{ tab.label }}
      </button>
      <span class="toolbar-total" data-testid="candidates-total">
        共 <b>{{ total }}</b> 条 · {{ filterLabel }}
      </span>
    </div>

    <div
      v-if="reviewNotice"
      class="review-notice"
      :class="`tone-${reviewNotice.tone}`"
      :data-tone="reviewNotice.tone"
      data-testid="review-notice"
      :role="reviewNotice.tone === 'error' ? 'alert' : 'status'"
      aria-live="polite"
    >
      <p>{{ reviewNotice.text }}</p>
      <button
        v-if="reviewNotice.tone === 'error'"
        type="button"
        class="btn-link"
        data-testid="notice-refresh"
        :disabled="loading || reviewingId !== null"
        @click="load()"
      >
        刷新列表确认最新状态
      </button>
    </div>

    <div v-if="loading" class="state-box" data-testid="candidates-loading" role="status">
      正在加载知识候选…
    </div>

    <div v-else-if="loadError" class="state-box error-box" data-testid="candidates-error" role="alert">
      <p>{{ loadError }}</p>
      <button type="button" class="btn" data-testid="candidates-retry" @click="load()">重新加载</button>
    </div>

    <template v-else>
      <div v-if="items.length === 0" class="state-box empty-box" data-testid="candidates-empty">
        {{ emptyText }}
      </div>

      <div v-else class="candidate-list">
        <article
          v-for="item in items"
          :key="item.id"
          class="candidate-card"
          :data-candidate-id="item.id"
          data-testid="candidate-row"
        >
          <header class="candidate-head">
            <div class="candidate-title-wrap">
              <span class="candidate-id">#{{ item.id }}</span>
              <h3 class="candidate-title">{{ item.title || '（未提供标题）' }}</h3>
            </div>
            <div class="badge-row">
              <span class="status-badge" :class="statusClass(item)" data-testid="candidate-status">
                {{ statusText(item) }}
              </span>
              <span
                v-if="item.status === 'approved'"
                class="index-badge"
                :class="`index-${item.index_state || 'unknown'}`"
                data-testid="candidate-index-state"
              >
                {{ indexStateLabel(item) }}
              </span>
            </div>
          </header>

          <dl class="candidate-meta">
            <div>
              <dt>来源</dt>
              <dd data-testid="candidate-source">{{ sourceText(item) }}</dd>
            </div>
            <div>
              <dt>提交人</dt>
              <dd data-testid="candidate-submitter">{{ submitterText(item) }}</dd>
            </div>
            <div>
              <dt>提交时间</dt>
              <dd data-testid="candidate-created-at">{{ formatTime(item.created_at) }}</dd>
            </div>
          </dl>

          <div v-if="item.question" class="candidate-question">
            <span class="field-label">原问题</span>
            <p>{{ item.question }}</p>
          </div>

          <div class="candidate-summary">
            <span class="field-label">摘要</span>
            <p data-testid="candidate-summary">{{ summaryText(item) }}</p>
            <button
              v-if="(item.content || '').length > summaryLimit"
              type="button"
              class="btn-link"
              :data-testid="`toggle-full-${item.id}`"
              :aria-expanded="expandedIds.has(item.id)"
              @click="toggleExpanded(item.id)"
            >
              {{ expandedIds.has(item.id) ? '收起全文' : '展开全文' }}
            </button>
          </div>

          <p v-if="item.note" class="candidate-submit-note">
            <span class="field-label">提交备注</span>{{ item.note }}
          </p>

          <div v-if="item.status !== 'pending'" class="review-result" data-testid="candidate-review-result">
            <span>审核人：{{ reviewerText(item) }}</span>
            <span>审核时间：{{ formatTime(item.reviewed_at) }}</span>
            <span>审核备注：{{ item.review_note || '（无备注）' }}</span>
            <template v-if="item.status === 'approved'">
              <span v-if="item.has_knowledge_doc && item.knowledge_doc_id != null" data-testid="candidate-doc-id">
                知识文档 #{{ item.knowledge_doc_id }}
              </span>
              <span v-else class="warn-text" data-testid="candidate-doc-missing">尚未返回入库文档编号</span>
              <span
                v-if="item.index_state === 'failed'"
                class="index-error-text"
                data-testid="candidate-index-error"
              >
                索引失败：{{ item.index_error || '后端未提供失败原因' }}
              </span>
              <span v-else-if="item.index_state === 'indexed'" class="ok-text">已建立索引</span>
              <span v-else class="warn-text" data-testid="candidate-index-unconfirmed">
                索引状态：{{ indexStateLabel(item) }}
              </span>
            </template>
          </div>

          <div v-if="item.status === 'pending'" class="review-box">
            <label class="note-label" :for="`note-${item.id}`">
              审核备注（可选，最多 1000 字）
            </label>
            <textarea
              :id="`note-${item.id}`"
              v-model="reviewNotes[item.id]"
              class="note-input"
              :data-testid="`note-${item.id}`"
              rows="2"
              maxlength="1000"
              :disabled="reviewingId !== null"
              placeholder="填写批准或驳回的依据，会记录在审核结果中"
            />
            <div class="review-actions">
              <span class="note-count">{{ (reviewNotes[item.id] || '').length }}/1000</span>
              <button
                type="button"
                class="btn approve-btn"
                :data-testid="`approve-${item.id}`"
                :disabled="reviewingId !== null"
                @click="requestReview(item, 'approve')"
              >
                {{ reviewingId === item.id ? '提交中…' : '批准入库' }}
              </button>
              <button
                type="button"
                class="btn reject-btn"
                :data-testid="`reject-${item.id}`"
                :disabled="reviewingId !== null"
                @click="requestReview(item, 'reject')"
              >
                {{ reviewingId === item.id ? '提交中…' : '驳回' }}
              </button>
            </div>
          </div>
        </article>
      </div>

      <div v-if="items.length > 0" class="pager" data-testid="candidates-pager">
        <span class="pager-info" data-testid="pager-info">
          共 {{ total }} 条 · 第 {{ page }} / {{ totalPages }} 页
        </span>
        <label class="page-size-label">
          每页
          <select
            v-model.number="pageSize"
            class="page-size-select"
            data-testid="page-size"
            :disabled="loading || reviewingId !== null"
            @change="onPageSizeChange"
          >
            <option :value="10">10 条</option>
            <option :value="20">20 条</option>
            <option :value="50">50 条</option>
          </select>
        </label>
        <div class="pager-buttons">
          <button
            type="button"
            class="btn"
            data-testid="pager-prev"
            :disabled="loading || reviewingId !== null || page <= 1"
            @click="goPage(page - 1)"
          >
            上一页
          </button>
          <button
            type="button"
            class="btn"
            data-testid="pager-next"
            :disabled="loading || reviewingId !== null || !hasMore"
            @click="goPage(page + 1)"
          >
            下一页
          </button>
        </div>
      </div>
    </template>

    <div v-if="pendingReview" class="confirm-overlay" data-testid="review-dialog" @click.self="cancelReview">
      <div class="confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="review-dialog-title">
        <h3 id="review-dialog-title" class="dialog-title">
          {{ pendingReview.decision === 'approve' ? '确认批准入库' : '确认驳回候选' }}
        </h3>
        <p class="dialog-candidate">#{{ pendingReview.item.id }} · {{ pendingReview.item.title || '（未提供标题）' }}</p>
        <p class="dialog-effect">{{ confirmEffect }}</p>
        <p v-if="pendingReview.note" class="dialog-note">审核备注：{{ pendingReview.note }}</p>
        <p v-else class="dialog-note muted">未填写审核备注</p>
        <div class="dialog-actions">
          <button
            type="button"
            class="btn"
            data-testid="cancel-review"
            :disabled="reviewingId !== null"
            @click="cancelReview"
          >
            取消
          </button>
          <button
            type="button"
            class="btn"
            :class="pendingReview.decision === 'approve' ? 'approve-btn' : 'reject-btn'"
            data-testid="confirm-review"
            :disabled="reviewingId !== null"
            @click="confirmReview"
          >
            {{ reviewingId !== null ? '提交中…' : pendingReview.decision === 'approve' ? '确认批准' : '确认驳回' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import {
  knowledgeCandidatesApi,
  type KnowledgeCandidateDecision,
  type KnowledgeCandidateItem,
  type KnowledgeCandidateListParams,
  type KnowledgeCandidateReviewPayload,
  type KnowledgeCandidateReviewResponse,
} from '@/api/knowledgeCandidates'

type StatusFilter = 'pending' | 'all' | 'approved' | 'rejected'
type NoticeTone = 'success' | 'warning' | 'error'

interface ReviewNotice {
  tone: NoticeTone
  text: string
}

interface PendingReview {
  item: KnowledgeCandidateItem
  decision: KnowledgeCandidateDecision
  /** 打开确认框时冻结的审核备注，避免提交瞬间内容被改动。 */
  note: string
}

const summaryLimit = 160

const statusTabs: Array<{ value: StatusFilter; label: string }> = [
  { value: 'pending', label: '待审核' },
  { value: 'all', label: '全部' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已驳回' },
]

const statusLabels: Record<string, string> = {
  pending: '待审核',
  approved: '已通过',
  rejected: '已驳回',
}

const sourceLabels: Record<string, string> = {
  favorite: '用户收藏',
  task: '诊断任务',
  answer: '优秀回答',
}

const statusFilter = ref<StatusFilter>('pending')
const page = ref(1)
const pageSize = ref(20)
const items = ref<KnowledgeCandidateItem[]>([])
const total = ref(0)
const hasMore = ref(false)
const loading = ref(true)
const loadError = ref('')
const reviewNotes = reactive<Record<number, string>>({})
const expandedIds = reactive(new Set<number>())
const pendingReview = ref<PendingReview | null>(null)
const reviewingId = ref<number | null>(null)
const reviewNotice = ref<ReviewNotice | null>(null)

let loadSeq = 0
let alive = true

const totalPages = computed(() => Math.max(1, Math.ceil(Math.max(0, total.value) / Math.max(1, pageSize.value))))

const filterLabel = computed(() => {
  switch (statusFilter.value) {
    case 'pending':
      return '待审核候选'
    case 'approved':
      return '已通过候选'
    case 'rejected':
      return '已驳回候选'
    default:
      return '全部状态候选'
  }
})

const emptyText = computed(() => {
  switch (statusFilter.value) {
    case 'pending':
      return '当前暂无待审核的知识候选。'
    case 'approved':
      return '当前暂无已通过的知识候选。'
    case 'rejected':
      return '当前暂无已驳回的知识候选。'
    default:
      return '当前暂无知识候选。'
  }
})

const confirmEffect = computed(() => {
  if (!pendingReview.value) return ''
  return pendingReview.value.decision === 'approve'
    ? '批准后将把该候选写入知识库并尝试建立索引，建立成功后可能进入检索结果。'
    : '驳回后不会创建知识文档，也不会进入检索；候选将以「已驳回」保留，并记录审核人、时间与备注。'
})

function errorMessage(error: unknown): string {
  const err = error as {
    response?: { data?: { detail?: unknown } }
    message?: string
  } | null
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail)) {
    const joined = detail.map(item => (typeof item === 'string' ? item : '')).filter(Boolean).join('；')
    if (joined) return joined
  }
  if (typeof err?.message === 'string' && err.message.trim()) return err.message
  return '未知错误'
}

function formatTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function summarize(content: string | null | undefined): string {
  const text = String(content || '').trim()
  if (text.length <= summaryLimit) return text || '（无正文）'
  return `${text.slice(0, summaryLimit)}…`
}

function summaryText(item: KnowledgeCandidateItem): string {
  return expandedIds.has(item.id) ? (item.content || '（无正文）') : summarize(item.content)
}

function toggleExpanded(id: number): void {
  if (expandedIds.has(id)) expandedIds.delete(id)
  else expandedIds.add(id)
}

function statusLabel(item: KnowledgeCandidateItem): string {
  return item.status_label || statusLabels[item.status] || item.status || '未知状态'
}

function statusText(item: KnowledgeCandidateItem): string {
  return statusLabel(item)
}

function statusClass(item: KnowledgeCandidateItem): string {
  if (item.status === 'pending') return 'status-pending'
  if (item.status === 'rejected') return 'status-rejected'
  if (item.status === 'approved') return item.index_state === 'failed' ? 'status-warn' : 'status-approved'
  return 'status-unknown'
}

function indexStateLabel(item: KnowledgeCandidateItem): string {
  switch (item.index_state) {
    case 'indexed':
      return '已建立索引'
    case 'failed':
      return '索引失败'
    case 'pending':
      return '索引处理中'
    case null:
    case '':
    case undefined:
      return '索引状态未知'
    default:
      return `索引状态：${item.index_state}`
  }
}

function sourceText(item: KnowledgeCandidateItem): string {
  const label = sourceLabels[item.source_type] || item.source_type || '未知来源'
  return item.source_id != null ? `${label} #${item.source_id}` : label
}

function submitterText(item: KnowledgeCandidateItem): string {
  if (item.username) return item.username
  if (item.user_id != null) return `用户 #${item.user_id}`
  return '未知提交人'
}

function reviewerText(item: KnowledgeCandidateItem): string {
  if (item.reviewer_name) return item.reviewer_name
  if (item.reviewer_id != null) return `用户 #${item.reviewer_id}`
  return '—'
}

async function load(): Promise<void> {
  const seq = ++loadSeq
  loading.value = true
  loadError.value = ''
  try {
    const params: KnowledgeCandidateListParams = { page: page.value, page_size: pageSize.value }
    const filter = statusFilter.value
    if (filter !== 'all') params.status = filter
    const res = await knowledgeCandidatesApi.list(params)
    if (!alive || seq !== loadSeq) return
    if (!res || !Array.isArray(res.items)) {
      throw new Error('知识候选列表响应格式异常')
    }
    const rawTotal = Number(res.total)
    const nextTotal = Number.isFinite(rawTotal) && rawTotal >= 0 ? rawTotal : res.items.length
    if (typeof res.page === 'number' && res.page >= 1) page.value = res.page
    if (typeof res.page_size === 'number' && res.page_size >= 1) pageSize.value = res.page_size
    items.value = res.items
    total.value = nextTotal
    hasMore.value = res.has_more === true
    for (const item of res.items) {
      if (reviewNotes[item.id] === undefined) reviewNotes[item.id] = ''
    }
    // 审核导致当前页为空但总数仍大于 0（例如最后一条待审核被处理后）：退到有效页重新拉取。
    if (res.items.length === 0 && nextTotal > 0 && page.value > 1) {
      page.value = Math.min(page.value - 1, Math.max(1, Math.ceil(nextTotal / Math.max(1, pageSize.value))))
      await load()
    }
  } catch (error) {
    if (!alive || seq !== loadSeq) return
    items.value = []
    total.value = 0
    hasMore.value = false
    loadError.value = `加载知识候选失败：${errorMessage(error)}`
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function setStatus(next: StatusFilter): void {
  if (reviewingId.value !== null || statusFilter.value === next) return
  statusFilter.value = next
  page.value = 1
  reviewNotice.value = null
  void load()
}

function onPageSizeChange(): void {
  if (reviewingId.value !== null) return
  page.value = 1
  void load()
}

function goPage(next: number): void {
  if (reviewingId.value !== null || loading.value) return
  if (next < 1 || next > totalPages.value) return
  if (next > page.value && !hasMore.value) return
  page.value = next
  void load()
}

function requestReview(item: KnowledgeCandidateItem, decision: KnowledgeCandidateDecision): void {
  if (reviewingId.value !== null || item.status !== 'pending') return
  const note = String(reviewNotes[item.id] || '').trim()
  if (note.length > 1000) {
    reviewNotice.value = { tone: 'error', text: '审核备注最多 1000 字，请精简后再提交。' }
    return
  }
  pendingReview.value = { item, decision, note }
}

function cancelReview(): void {
  if (reviewingId.value !== null) return
  pendingReview.value = null
}

function noticeForReview(updated: KnowledgeCandidateItem, decision: KnowledgeCandidateDecision): ReviewNotice {
  const title = updated.title || '未命名'
  if (decision === 'reject') {
    if (updated.status !== 'rejected') {
      return {
        tone: 'warning',
        text: `后端未确认驳回结果（当前状态：${statusLabel(updated)}），请刷新列表核实。`,
      }
    }
    return { tone: 'success', text: `已驳回候选 #${updated.id}「${title}」，未创建知识文档。` }
  }
  if (updated.status !== 'approved') {
    return {
      tone: 'warning',
      text: `后端未确认批准结果（当前状态：${statusLabel(updated)}），请刷新列表核实。`,
    }
  }
  if (!updated.has_knowledge_doc || updated.knowledge_doc_id == null) {
    return {
      tone: 'warning',
      text: `后端已接受批准请求，但响应未包含已入库的知识文档信息，无法确认是否已入库；请刷新列表核实。`,
    }
  }
  const doc = `知识文档 #${updated.knowledge_doc_id}`
  if (updated.index_state === 'failed') {
    return {
      tone: 'warning',
      text: `已批准入库（${doc}），但索引建立失败：${updated.index_error || '后端未提供失败原因'}。当前索引未建立成功，请勿视为已可检索，请在知识库处理索引重试并刷新确认。`,
    }
  }
  if (updated.index_state === 'indexed') {
    return { tone: 'success', text: `已批准入库并建立索引：${doc}。` }
  }
  if (updated.index_state === 'pending') {
    return {
      tone: 'warning',
      text: `已批准入库：${doc}，索引处理中（pending），尚未确认可检索，请稍后刷新核实。`,
    }
  }
  return {
    tone: 'warning',
    text: `已批准入库：${doc}；索引状态未知（${updated.index_state || '后端未返回'}），请刷新核实是否已可检索。`,
  }
}

async function confirmReview(): Promise<void> {
  const pending = pendingReview.value
  if (!pending || reviewingId.value !== null) return
  const { item, decision, note } = pending
  reviewingId.value = item.id
  try {
    const payload: KnowledgeCandidateReviewPayload = note ? { decision, note } : { decision }
    let res: KnowledgeCandidateReviewResponse
    try {
      res = await knowledgeCandidatesApi.review(item.id, payload)
    } catch (error) {
      pendingReview.value = null
      reviewNotice.value = { tone: 'error', text: `审核操作失败：${errorMessage(error)}` }
      return
    }
    if (!res || res.ok !== true || !res.item || typeof res.item.status !== 'string') {
      pendingReview.value = null
      reviewNotice.value = {
        tone: 'error',
        text: '审核结果未确认：审核接口返回异常，请刷新列表确认审核结果。',
      }
      return
    }
    pendingReview.value = null
    reviewNotice.value = noticeForReview(res.item, decision)
    // 以后端最新列表为准刷新（待审核列表会移除已处理项，全部列表会展示审核结果）。
    await load()
  } finally {
    reviewingId.value = null
  }
}

onMounted(() => {
  void load()
})

onBeforeUnmount(() => {
  alive = false
  loadSeq += 1
})
</script>

<style scoped>
.knowledge-candidates-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.page-title {
  margin: 0 0 4px;
  font-size: 20px;
  color: var(--chat-layout-text, #303133);
}

.page-hint {
  margin: 0;
  max-width: 860px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--chat-sidebar-section, #909399);
}

.candidate-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-radius: 10px;
  background: var(--chat-popup-bg, #fff);
}

.filter-tab {
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  background: transparent;
  color: var(--chat-layout-text, #303133);
  border-radius: 999px;
  padding: 6px 14px;
  font-size: 13px;
  line-height: 1.4;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s, color 0.15s;
}

.filter-tab:hover:not(:disabled) {
  border-color: #409eff;
}

.filter-tab.active {
  background: #409eff;
  border-color: #409eff;
  color: #fff;
}

.filter-tab:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.toolbar-total {
  margin-left: auto;
  font-size: 13px;
  color: var(--chat-sidebar-section, #909399);
}

.toolbar-total b {
  color: var(--chat-layout-text, #303133);
}

.review-notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-left-width: 4px;
  border-radius: 8px;
  background: var(--chat-popup-bg, #fff);
  color: var(--chat-layout-text, #303133);
  font-size: 13px;
  line-height: 1.65;
}

.review-notice p {
  margin: 0;
  flex: 1 1 320px;
  overflow-wrap: anywhere;
}

.review-notice.tone-success {
  border-left-color: #16a34a;
}

.review-notice.tone-warning {
  border-left-color: #d97706;
}

.review-notice.tone-error {
  border-left-color: #dc2626;
}

.state-box {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 10px;
  padding: 34px 16px;
  border: 1px dashed var(--chat-popup-border, #dcdfe6);
  border-radius: 10px;
  color: var(--chat-sidebar-section, #909399);
  font-size: 13px;
  text-align: center;
  line-height: 1.6;
  background: var(--chat-popup-bg, #fff);
}

.state-box p {
  margin: 0;
  color: var(--chat-layout-text, #303133);
  overflow-wrap: anywhere;
}

.error-box {
  border-color: #f56c6c;
}

.candidate-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.candidate-card {
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-radius: 12px;
  padding: 14px 16px;
  background: var(--chat-popup-bg, #fff);
  color: var(--chat-layout-text, #303133);
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.candidate-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}

.candidate-title-wrap {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  flex: 1 1 280px;
}

.candidate-id {
  font-size: 12px;
  color: var(--chat-sidebar-section, #909399);
  flex: none;
}

.candidate-title {
  margin: 0;
  font-size: 15px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.badge-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.status-badge,
.index-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 12px;
  line-height: 1.6;
  color: #fff;
  white-space: nowrap;
}

.status-pending { background: #b45309; }
.status-approved { background: #15803d; }
.status-rejected { background: #64748b; }
.status-warn { background: #c2410c; }
.status-unknown { background: #64748b; }
.index-indexed { background: #15803d; }
.index-failed { background: #b91c1c; }
.index-pending { background: #1d4ed8; }
.index-unknown { background: #64748b; }

.candidate-meta {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 8px 16px;
  margin: 0;
}

.candidate-meta > div {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}

.candidate-meta dt {
  flex: none;
  font-size: 12px;
  color: var(--chat-sidebar-section, #909399);
}

.candidate-meta dd {
  margin: 0;
  font-size: 13px;
  overflow-wrap: anywhere;
}

.field-label {
  display: inline-block;
  flex: none;
  font-size: 12px;
  color: var(--chat-sidebar-section, #909399);
}

.candidate-question,
.candidate-summary {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.candidate-question p {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.candidate-summary {
  flex-wrap: wrap;
  padding: 9px 10px;
  border-radius: 8px;
  background: var(--adm-page-bg, #f5f7fa);
}

.candidate-summary p {
  margin: 0;
  flex: 1 1 300px;
  font-size: 13px;
  line-height: 1.7;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.candidate-submit-note {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.candidate-submit-note .field-label {
  margin-right: 8px;
}

.btn-link {
  border: none;
  background: transparent;
  color: #409eff;
  font-size: 13px;
  line-height: 1.5;
  padding: 2px 0;
  cursor: pointer;
  flex: none;
}

.btn-link:hover:not(:disabled) {
  text-decoration: underline;
}

.btn-link:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.review-result {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  padding: 9px 10px;
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.6;
}

.review-result span {
  overflow-wrap: anywhere;
}

.ok-text { color: #15803d; }
.warn-text { color: #b45309; }
.index-error-text { color: #b91c1c; }

.review-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 8px;
  border-top: 1px dashed var(--chat-popup-border, #e4e7ed);
}

.note-label {
  font-size: 12px;
  color: var(--chat-sidebar-section, #909399);
}

.note-input {
  width: 100%;
  box-sizing: border-box;
  resize: vertical;
  min-height: 58px;
  padding: 8px 10px;
  border: 1px solid var(--chat-popup-border, #dcdfe6);
  border-radius: 8px;
  background: var(--chat-popup-bg, #fff);
  color: var(--chat-layout-text, #303133);
  font: inherit;
  font-size: 13px;
  line-height: 1.6;
}

.note-input:focus {
  outline: none;
  border-color: #409eff;
  box-shadow: 0 0 0 2px rgba(64, 158, 255, 0.16);
}

.note-input:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.review-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}

.note-count {
  margin-right: auto;
  font-size: 12px;
  color: var(--chat-sidebar-section, #909399);
}

.btn {
  border: 1px solid var(--chat-popup-border, #dcdfe6);
  border-radius: 6px;
  padding: 6px 13px;
  font-size: 13px;
  line-height: 1.5;
  cursor: pointer;
  color: var(--chat-layout-text, #303133);
  background: var(--chat-popup-bg, #fff);
  transition: opacity 0.15s, border-color 0.15s, background 0.15s;
  white-space: nowrap;
}

.btn:hover:not(:disabled) {
  border-color: #409eff;
  color: #409eff;
}

.btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.approve-btn {
  background: #2563eb;
  border-color: #2563eb;
  color: #fff;
}

.approve-btn:hover:not(:disabled) {
  background: #1d4ed8;
  border-color: #1d4ed8;
  color: #fff;
}

.reject-btn {
  background: #dc2626;
  border-color: #dc2626;
  color: #fff;
}

.reject-btn:hover:not(:disabled) {
  background: #b91c1c;
  border-color: #b91c1c;
  color: #fff;
}

.pager {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-radius: 10px;
  background: var(--chat-popup-bg, #fff);
  font-size: 13px;
}

.pager-info {
  color: var(--chat-layout-text, #303133);
}

.page-size-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--chat-sidebar-section, #909399);
}

.page-size-select {
  padding: 4px 6px;
  border: 1px solid var(--chat-popup-border, #dcdfe6);
  border-radius: 6px;
  background: var(--chat-popup-bg, #fff);
  color: var(--chat-layout-text, #303133);
  font-size: 13px;
}

.pager-buttons {
  display: flex;
  gap: 8px;
  margin-left: auto;
}

.confirm-overlay {
  position: fixed;
  inset: 0;
  z-index: 3000;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  background: rgba(15, 23, 42, 0.5);
}

.confirm-dialog {
  width: 100%;
  max-width: 520px;
  border-radius: 12px;
  padding: 18px 20px;
  box-sizing: border-box;
  background: var(--chat-popup-bg, #fff);
  color: var(--chat-layout-text, #303133);
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.24);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.dialog-title {
  margin: 0;
  font-size: 16px;
  line-height: 1.5;
}

.dialog-candidate {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.dialog-effect {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: var(--chat-sidebar-section, #909399);
}

.dialog-note {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--adm-page-bg, #f5f7fa);
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.dialog-note.muted {
  color: var(--chat-sidebar-section, #909399);
}

.dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 4px;
}

.filter-tab:focus-visible,
.btn:focus-visible,
.btn-link:focus-visible,
.page-size-select:focus-visible {
  outline: 2px solid #409eff;
  outline-offset: 2px;
}

@media (max-width: 640px) {
  .toolbar-total {
    margin-left: 0;
    width: 100%;
  }

  .pager-buttons {
    margin-left: 0;
  }
}
</style>
