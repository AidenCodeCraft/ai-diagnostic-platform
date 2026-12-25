<template>
  <div class="inbox-page">
    <div class="page-head">
      <div class="page-head-text">
        <h2 class="page-title">知识收件箱</h2>
        <p class="page-desc">
          统一处置知识候选与用户负向反馈：候选与反馈经人工审核通过后才会进入知识库，是否入库、索引状态与失败原因均以后端返回为准。
        </p>
      </div>
      <button
        type="button"
        class="btn"
        data-testid="inbox-refresh"
        :disabled="loading || anyBusy"
        @click="manualRefresh"
      >
        {{ loading ? '加载中…' : '刷新' }}
      </button>
    </div>

    <section class="stats-grid" aria-label="收件箱全量统计（不随筛选变化）">
      <div
        v-for="card in statCards"
        :key="card.key"
        class="stat-card"
        :class="{ 'stat-alert': card.alert }"
        :data-testid="`inbox-stat-${card.key}`"
      >
        <span class="stat-label">{{ card.label }}</span>
        <strong class="stat-value" :data-testid="`inbox-count-${card.key}`">{{ card.value }}</strong>
        <span class="stat-hint">{{ card.hint }}</span>
      </div>
    </section>

    <section class="filter-bar" aria-label="筛选条件">
      <div class="status-tabs" role="group" aria-label="审核状态">
        <button
          v-for="tab in STATUS_TABS"
          :key="tab.value"
          type="button"
          class="filter-tab"
          :class="{ active: filters.status === tab.value }"
          :aria-pressed="filters.status === tab.value"
          :data-testid="`inbox-tab-${tab.value}`"
          :disabled="anyBusy || loading"
          @click="setStatus(tab.value)"
        >{{ tab.label }}</button>
      </div>

      <label class="filter-field">
        <span class="filter-label">来源</span>
        <select
          v-model="filters.item_type"
          class="select"
          data-testid="inbox-type-filter"
          :disabled="anyBusy || loading"
          @change="onTypeChange"
        >
          <option value="all">全部来源</option>
          <option value="candidate">知识候选</option>
          <option value="feedback">用户反馈</option>
        </select>
      </label>

      <label class="filter-field keyword-field">
        <span class="filter-label">关键字</span>
        <span class="keyword-wrap">
          <input
            v-model="filters.keyword"
            type="search"
            class="input"
            placeholder="在当前页筛选标题、内容、提交人等"
            aria-label="关键字（仅筛选当前页）"
            data-testid="inbox-keyword"
            :disabled="anyBusy"
          />
          <button
            v-if="filters.keyword"
            type="button"
            class="btn-link clear-keyword"
            :disabled="anyBusy"
            @click="clearKeyword"
          >清空</button>
        </span>
      </label>
    </section>
    <p class="filter-hint">
      状态与来源筛选由后端执行，并随分页生效；关键字只在当前页已加载的条目中筛选，不改变后端总数与全局统计。
      <template v-if="normalizedKeyword">当前页匹配 {{ displayItems.length }} / {{ items.length }} 条。</template>
    </p>

    <div
      v-if="notice"
      class="notice"
      :class="`notice-${notice.tone}`"
      :role="notice.tone === 'error' || notice.tone === 'warning' ? 'alert' : 'status'"
      aria-live="polite"
      data-testid="inbox-notice"
    >
      <span class="notice-text">{{ notice.text }}</span>
      <button type="button" class="notice-close" aria-label="关闭提示" @click="notice = null">×</button>
    </div>

    <div v-if="loadError" class="state-box error-box" role="alert" data-testid="inbox-error">
      <p>{{ loadError }}</p>
      <button type="button" class="btn" data-testid="inbox-retry-load" :disabled="loading || anyBusy" @click="manualRefresh">
        重新加载
      </button>
    </div>

    <template v-else>
      <div v-if="loading && items.length === 0" class="state-box" data-testid="inbox-loading" aria-live="polite">
        正在加载知识收件箱…
      </div>

      <div
        v-else-if="displayItems.length === 0"
        class="state-box"
        :data-testid="items.length > 0 ? 'inbox-keyword-empty' : 'inbox-empty'"
      >
        <p>{{ emptyText }}</p>
        <button
          v-if="items.length > 0 && normalizedKeyword"
          type="button"
          class="btn"
          :disabled="anyBusy"
          @click="clearKeyword"
        >清空关键字</button>
      </div>

      <template v-else>
        <p class="list-summary" data-testid="inbox-summary">
          共 {{ total }} 条<span v-if="total > 0"> · 第 {{ page }} / {{ totalPages }} 页</span>
          <span v-if="loading" class="summary-loading"> · 刷新中…</span>
        </p>

        <div
          class="table-scroll"
          :class="{ 'is-loading': loading }"
          :aria-busy="loading || anyBusy"
          role="region"
          aria-label="知识收件箱列表（窄屏可横向滚动）"
          tabindex="0"
        >
          <table class="inbox-table">
            <caption class="sr-only">知识收件箱：待审核与已处置的知识候选、用户反馈</caption>
            <thead>
              <tr>
                <th scope="col" class="col-source">来源</th>
                <th scope="col" class="col-knowledge">学到的知识 / 问题</th>
                <th scope="col" class="col-submitter">提交人 / 时间</th>
                <th scope="col" class="col-status">状态</th>
                <th scope="col" class="col-doc">知识库文档 / 索引状态</th>
                <th scope="col" class="col-action">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="item in displayItems"
                :key="item.key"
                :data-testid="`inbox-row-${item.key}`"
                :data-key="item.key"
              >
                <td class="cell-source">
                  <span class="type-badge" :class="item.item_type === 'feedback' ? 'type-feedback' : 'type-candidate'">
                    {{ typeLabel(item) }}
                  </span>
                  <span class="source-detail">#{{ item.id }} · {{ sourceLabel(item) }}</span>
                </td>

                <td class="cell-knowledge">
                  <div class="knowledge-title">{{ item.title || '（未提供标题）' }}</div>
                  <div v-if="showQuestion(item)" class="knowledge-question">
                    <span class="field-label">{{ item.item_type === 'feedback' ? '完整问题' : '原问题' }}</span>
                    <span class="knowledge-sub-text">{{ displayQuestion(item) }}</span>
                  </div>
                  <div v-if="rawContent(item)" class="knowledge-body">
                    <span class="field-label">内容</span>
                    <p class="knowledge-text">{{ displayContent(item) }}</p>
                  </div>
                  <div v-else-if="item.item_type === 'feedback'" class="muted-line">（用户未填写补充反馈内容）</div>
                  <div v-else class="muted-line">（无正文）</div>
                  <div v-if="isLongText(item)" class="expand-row">
                    <button
                      type="button"
                      class="btn-link"
                      :data-testid="`toggle-full-${item.key}`"
                      :aria-expanded="expandedKeys.has(item.key)"
                      @click="toggleExpanded(item.key)"
                    >{{ expandedKeys.has(item.key) ? '收起' : '展开全文' }}</button>
                  </div>
                  <div v-if="item.note" class="knowledge-note">
                    <span class="field-label">提交备注</span>
                    <span class="knowledge-sub-text">{{ item.note }}</span>
                  </div>
                </td>

                <td class="cell-submitter">
                  <div class="submitter-name">{{ submitterText(item) }}</div>
                  <div class="sub-line">{{ formatTime(item.created_at) }}</div>
                </td>

                <td class="cell-status">
                  <span class="status-badge" :class="statusClass(item)" :data-testid="`inbox-status-${item.key}`">
                    {{ statusText(item) }}
                  </span>
                  <template v-if="item.status !== 'pending'">
                    <div v-if="item.reviewed_at" class="sub-line">审核于 {{ formatTime(item.reviewed_at) }}</div>
                    <div
                      v-if="item.review_note"
                      class="sub-line review-note"
                      :data-testid="`inbox-review-note-${item.key}`"
                    >{{ reviewNoteLabel(item) }}：{{ item.review_note }}</div>
                  </template>
                </td>

                <td class="cell-doc">
                  <template v-if="knowledgeDocId(item) != null">
                    <div class="doc-head">
                      <span class="doc-id" :data-testid="`inbox-doc-${item.key}`">知识文档 #{{ knowledgeDocId(item) }}</span>
                      <span class="index-badge" :class="indexClass(item)" :data-testid="`inbox-index-${item.key}`">
                        {{ indexStateLabel(item) }}
                      </span>
                    </div>
                    <div v-if="docMetaText(item)" class="sub-line">{{ docMetaText(item) }}</div>
                    <div
                      v-if="hasFailedIndex(item)"
                      class="index-error"
                      role="alert"
                      :data-testid="`inbox-index-error-${item.key}`"
                    >
                      失败原因：{{ item.index_error || '后端未返回失败原因' }}
                    </div>
                    <button
                      v-if="canRetryIndex(item)"
                      type="button"
                      class="btn btn-retry btn-sm"
                      :data-testid="`retry-index-${item.key}`"
                      :disabled="anyBusy || loading"
                      @click="retryIndex(item)"
                    >{{ isRetrying(item) ? '重试中…' : '重试索引' }}</button>
                  </template>
                  <div v-else-if="item.status === 'approved'" class="muted-line warn-line">
                    未关联有效知识文档（后端未返回知识文档编号），暂无法重试索引。
                  </div>
                  <span v-else class="muted-line">—</span>
                </td>

                <td class="cell-action">
                  <template v-if="item.status === 'pending'">
                    <div class="action-buttons">
                      <button
                        type="button"
                        class="btn btn-sm approve-btn"
                        :data-testid="`approve-${item.key}`"
                        :disabled="anyBusy || loading"
                        @click="openDecision(item, 'approve')"
                      >{{ isSubmitting(item) ? '提交中…' : approveLabel(item) }}</button>
                      <button
                        type="button"
                        class="btn btn-sm reject-btn"
                        :data-testid="`reject-${item.key}`"
                        :disabled="anyBusy || loading"
                        @click="openDecision(item, 'reject')"
                      >驳回</button>
                    </div>
                  </template>
                  <span v-else class="muted-line">—</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="pager" data-testid="inbox-pager">
          <span class="pager-info">第 {{ page }} / {{ totalPages }} 页 · 共 {{ total }} 条</span>
          <label class="page-size-label">
            每页
            <select
              class="select"
              :value="pageSize"
              data-testid="inbox-page-size"
              :disabled="anyBusy || loading"
              @change="onPageSizeChange"
            >
              <option v-for="size in PAGE_SIZES" :key="size" :value="size">{{ size }} 条</option>
            </select>
          </label>
          <div class="pager-buttons">
            <button
              type="button"
              class="btn btn-sm"
              data-testid="inbox-prev"
              :disabled="anyBusy || loading || page <= 1"
              @click="goPage(page - 1)"
            >上一页</button>
            <button
              type="button"
              class="btn btn-sm"
              data-testid="inbox-next"
              :disabled="anyBusy || loading || !hasMore"
              @click="goPage(page + 1)"
            >下一页</button>
          </div>
        </div>
      </template>
    </template>

    <div
      v-if="decision && dialogItem"
      class="confirm-overlay"
      data-testid="inbox-dialog"
      @click.self="closeDecision"
    >
      <div class="confirm-dialog" role="dialog" aria-modal="true" :aria-label="dialogTitle">
        <h3 class="dialog-title">{{ dialogTitle }}</h3>
        <div class="dialog-target">
          <span class="type-badge" :class="dialogItem.item_type === 'feedback' ? 'type-feedback' : 'type-candidate'">
            {{ typeLabel(dialogItem) }}
          </span>
          <span class="dialog-target-title">{{ dialogItem.title || `#${dialogItem.id}` }}</span>
        </div>

        <p class="dialog-effect">{{ dialogEffect }}</p>

        <template v-if="isFeedbackApprove">
          <div class="form-row">
            <label class="form-label" for="inbox-approve-doc-type">目标文件类型</label>
            <select
              id="inbox-approve-doc-type"
              v-model="approveDocType"
              class="select form-control"
              data-testid="inbox-doc-type"
              :disabled="submitting || pathsLoading"
              @change="runCheck"
            >
              <option v-for="option in FEEDBACK_DOC_TYPES" :key="option.value" :value="option.value">
                {{ option.label }}
              </option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label" for="inbox-approve-path">知识库路径</label>
            <div v-if="pathsLoading" class="check-line muted" data-testid="inbox-paths-loading">正在加载知识库路径…</div>
            <div v-else-if="pathsError" class="check-error" role="alert" data-testid="inbox-paths-error">
              {{ pathsError }}
              <button type="button" class="btn-link" :disabled="submitting" @click="loadPaths">重新加载路径</button>
            </div>
            <template v-else>
              <select
                v-if="flatPaths.length > 0"
                id="inbox-approve-path"
                v-model="approveParentId"
                class="select form-control"
                data-testid="inbox-path-select"
                :disabled="submitting"
                @change="onPathChange"
              >
                <option value="" disabled>请选择入库文件夹</option>
                <option v-for="path in flatPaths" :key="path.id" :value="String(path.id)">{{ path.label }}</option>
              </select>
              <div v-else class="path-empty" data-testid="inbox-path-root">
                知识库暂无文件夹，将入库到根目录（parent_id 为空）。
              </div>
              <div class="sub-line">入库位置：{{ selectedPathLabel }}</div>
            </template>
          </div>
        </template>

        <template v-if="noteEnabled">
          <div class="form-row">
            <label class="form-label" for="inbox-note-input">{{ noteLabel }}</label>
            <textarea
              id="inbox-note-input"
              v-model="noteInput"
              class="note-input"
              :maxlength="noteMaxLength"
              :placeholder="notePlaceholder"
              :disabled="submitting"
              data-testid="inbox-note-input"
            ></textarea>
            <span class="note-count">{{ noteInput.length }} / {{ noteMaxLength }}</span>
          </div>
        </template>

        <div v-if="isFeedbackApprove" class="check-box" data-testid="inbox-check-box">
          <div v-if="checkLoading" class="check-line muted">正在校验内容格式…</div>
          <div v-else-if="checkError" class="check-error" role="alert" data-testid="inbox-check-error">
            格式预检失败：{{ checkError }}
          </div>
          <template v-else-if="checkResult">
            <div class="check-line">
              格式预检：
              <strong :class="checkResult.ok ? 'ok-text' : 'error-text'">{{ checkResult.ok ? '通过' : '未通过' }}</strong>
              <span v-if="checkResult.quality_score != null"> · 质量分 {{ Math.round(checkResult.quality_score) }}</span>
            </div>
            <ul v-if="checkResult.issues.length" class="issue-list" data-testid="inbox-check-issues">
              <li
                v-for="(issue, idx) in checkResult.issues"
                :key="idx"
                :class="issue.level === 'error' ? 'issue-error' : 'issue-warn'"
              >{{ issue.level === 'error' ? '错误' : '提醒' }}：{{ issue.message }}</li>
            </ul>
            <div v-if="!checkResult.ok" class="check-error" data-testid="inbox-check-block">
              内容不符合「{{ docTypeLabel(checkResult.doc_type || approveDocType) }}」的格式要求，暂不能通过；请先到「用户反馈」中编辑补全后再提交。
            </div>
            <div v-else class="check-ok">
              格式预检通过。提交时后端仍会再次校验并可能拒绝，以最终审核结果为准。
            </div>
          </template>
          <div v-else-if="flatPaths.length > 0 && !approveParentId" class="check-line muted">
            请选择知识库路径后自动进行格式预检。
          </div>
        </div>

        <div v-if="dialogError" class="dialog-error" role="alert" data-testid="inbox-dialog-error">
          {{ dialogError }}
        </div>

        <div class="dialog-actions">
          <button
            type="button"
            class="btn"
            data-testid="inbox-dialog-cancel"
            :disabled="submitting"
            @click="closeDecision"
          >取消</button>
          <button
            type="button"
            class="btn btn-sm"
            :class="decision.decision === 'reject' ? 'reject-btn' : 'approve-btn'"
            data-testid="inbox-confirm"
            :disabled="!canConfirm"
            @click="confirmDecision"
          >{{ submitting ? '提交中…' : dialogConfirmLabel }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import {
  listKnowledgeInbox,
  type KnowledgeInboxCounts,
  type KnowledgeInboxItem,
  type KnowledgeInboxItemType,
  type KnowledgeInboxListParams,
  type KnowledgeInboxListResponse,
  type KnowledgeInboxStatus,
} from '@/api/knowledgeInbox'
import {
  approveReviewItem,
  checkApproval,
  listKnowledgePaths,
  rejectReviewItem,
  type ApprovalCheck,
  type FormatIssue,
  type KnowledgePathNode,
} from '@/api/feedback'
import { reviewKnowledgeCandidate } from '@/api/knowledgeCandidates'
import { retryKnowledgeIndex } from '@/api/knowledge'

type StatusFilter = 'all' | KnowledgeInboxStatus
type TypeFilter = 'all' | KnowledgeInboxItemType
type NoticeTone = 'success' | 'warning' | 'error' | 'info'
type BusyKind = 'review' | 'retry'

interface PendingDecision {
  item: KnowledgeInboxItem
  decision: 'approve' | 'reject'
}

interface FlatPath {
  id: number
  label: string
}

interface StatCard {
  key: string
  label: string
  value: number | string
  hint: string
  alert: boolean
}

const SUMMARY_LIMIT = 160
const PAGE_SIZES = [10, 20, 50]
const FEEDBACK_EMPTY_TITLE = '（无提问内容）'

const STATUS_TABS: Array<{ value: StatusFilter; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'pending', label: '待审核' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已驳回' },
]

const STATUS_LABEL_BY_KEY: Record<string, string> = {
  pending: '待审核',
  approved: '已通过',
  rejected: '已驳回',
}

const CANDIDATE_SOURCE_LABELS: Record<string, string> = {
  favorite: '用户收藏',
  task: '诊断任务',
  answer: '优秀回答',
}

const FEEDBACK_SOURCE_LABELS: Record<string, string> = {
  answer: '回答反馈',
  platform: '平台反馈',
}

const DOC_TYPE_LABELS: Record<string, string> = {
  case: '现场问题（case）',
  faq: 'FAQ（faq）',
  code_logic: '代码逻辑（code_logic）',
  knowledge: '基础知识（knowledge）',
  manual: '人工整理（manual）',
}

const FEEDBACK_DOC_TYPES: Array<{ value: string; label: string }> = [
  { value: 'case', label: '现场问题（case）' },
  { value: 'faq', label: 'FAQ（faq）' },
  { value: 'code_logic', label: '代码逻辑（code_logic）' },
  { value: 'knowledge', label: '基础知识（knowledge）' },
]

const filters = reactive<{ status: StatusFilter; item_type: TypeFilter; keyword: string }>({
  status: 'all',
  item_type: 'all',
  keyword: '',
})

const items = ref<KnowledgeInboxItem[]>([])
const counts = ref<KnowledgeInboxCounts | null>(null)
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const hasMore = ref(false)
const loading = ref(false)
const loadError = ref('')
const notice = ref<{ tone: NoticeTone; text: string } | null>(null)
const expandedKeys = reactive(new Set<string>())
const busyKey = ref<string | null>(null)
const busyKind = ref<BusyKind | null>(null)

// ── 审核对话框状态 ─────────────────────────────────────
const decision = ref<PendingDecision | null>(null)
const noteInput = ref('')
const dialogError = ref('')
const pathTree = ref<KnowledgePathNode[]>([])
const pathsLoading = ref(false)
const pathsError = ref('')
const approveDocType = ref('case')
const approveParentId = ref('')
const checkResult = ref<ApprovalCheck | null>(null)
const checkError = ref('')
const checkLoading = ref(false)

let alive = true
let loadSeq = 0
let pathsSeq = 0
let checkSeq = 0

const anyBusy = computed(() => busyKey.value !== null)
const submitting = computed(() => busyKind.value === 'review')
const normalizedKeyword = computed(() => filters.keyword.trim().toLowerCase())

const totalPages = computed(() => Math.max(1, Math.ceil(Math.max(0, total.value) / Math.max(1, pageSize.value))))

const statCards = computed<StatCard[]>(() => {
  const c = counts.value
  return [
    { key: 'pending', label: '待审核', value: c ? c.pending : '—', hint: '等待人工处置', alert: false },
    { key: 'approved', label: '已通过', value: c ? c.approved : '—', hint: '已审核通过', alert: false },
    { key: 'rejected', label: '已驳回', value: c ? c.rejected : '—', hint: '未进入知识库', alert: false },
    {
      key: 'failed_index',
      label: '索引失败',
      value: c ? c.failed_index : '—',
      hint: '已入库但索引失败，可重试',
      alert: Boolean(c && c.failed_index > 0),
    },
  ]
})

const displayItems = computed(() => {
  const kw = normalizedKeyword.value
  if (!kw) return items.value
  return items.value.filter(item => searchableText(item).includes(kw))
})

const flatPaths = computed<FlatPath[]>(() => flattenPaths(pathTree.value))

const selectedPathLabel = computed(() => {
  const found = flatPaths.value.find(path => String(path.id) === approveParentId.value)
  return found ? found.label : '（根目录）'
})

const dialogItem = computed(() => decision.value?.item ?? null)
const isFeedbackApprove = computed(
  () => Boolean(decision.value && decision.value.item.item_type === 'feedback' && decision.value.decision === 'approve'),
)

const dialogTitle = computed(() => {
  const d = decision.value
  if (!d) return ''
  if (d.item.item_type === 'feedback') {
    return d.decision === 'approve' ? '通过用户反馈并入知识库' : '驳回用户反馈'
  }
  return d.decision === 'approve' ? '批准知识候选入库' : '驳回知识候选'
})

const dialogConfirmLabel = computed(() => {
  const d = decision.value
  if (!d) return '确认'
  if (d.item.item_type === 'feedback') return d.decision === 'approve' ? '确认通过' : '确认驳回'
  return d.decision === 'approve' ? '确认批准入库' : '确认驳回'
})

const dialogEffect = computed(() => {
  const d = decision.value
  if (!d) return ''
  if (d.item.item_type === 'feedback') {
    if (d.decision === 'approve') {
      return '通过后进入知识库：后端会按目标文件类型与知识路径校验内容格式；如负向反馈闭环另有回归硬证据要求，也由后端一并校验。校验未通过时不会入库，错误会显示在此处。审批结果与索引状态以刷新后的列表为准。'
    }
    return '驳回后该反馈不会进入知识库，记录与驳回原因仍保留在收件箱和用户反馈记录中。'
  }
  if (d.decision === 'approve') {
    return '批准后由后端写入知识库并尝试建立索引；是否成功入库、索引是否完成均以后端返回与刷新后的列表为准。'
  }
  return '驳回后该候选不会进入知识库，记录保留在收件箱中。'
})

const noteEnabled = computed(() => {
  const d = decision.value
  if (!d) return false
  if (d.item.item_type === 'candidate') return true
  return d.decision === 'reject'
})

const noteLabel = computed(() => {
  const d = decision.value
  if (!d) return ''
  if (d.item.item_type === 'feedback') return '驳回原因（可选）'
  return d.decision === 'approve' ? '审核备注（可选）' : '驳回备注（可选）'
})

const noteMaxLength = computed(() => (decision.value?.item.item_type === 'feedback' ? 500 : 1000))

const notePlaceholder = computed(() => {
  const d = decision.value
  if (!d) return ''
  if (d.item.item_type === 'feedback') return '可填写驳回原因，便于后续追溯（最多 500 字）'
  return d.decision === 'approve' ? '可填写审核备注（最多 1000 字）' : '可填写驳回备注（最多 1000 字）'
})

const canConfirm = computed(() => {
  const d = decision.value
  if (!d || anyBusy.value) return false
  if (isFeedbackApprove.value) {
    if (pathsLoading.value || pathsError.value || checkLoading.value || checkError.value) return false
    if (flatPaths.value.length > 0 && !approveParentId.value) return false
    if (!checkResult.value || checkResult.value.ok !== true) return false
  }
  return true
})

const emptyText = computed(() => {
  if (items.value.length > 0 && normalizedKeyword.value) {
    return `当前页没有匹配关键字「${filters.keyword.trim()}」的条目，可清空关键字或翻页查看。`
  }
  const parts: string[] = []
  if (filters.status !== 'all') parts.push(`状态为「${STATUS_LABEL_BY_KEY[filters.status] || filters.status}」`)
  if (filters.item_type !== 'all') {
    parts.push(`来源为「${filters.item_type === 'candidate' ? '知识候选' : '用户反馈'}」`)
  }
  return parts.length > 0 ? `没有符合筛选条件（${parts.join('、')}）的条目。` : '收件箱暂无记录。'
})

// ── 错误信息提取 ───────────────────────────────────────
function detailOf(error: unknown): unknown {
  const err = error as { response?: { data?: { detail?: unknown } }; detail?: unknown } | null
  if (err?.response?.data && typeof err.response.data === 'object' && 'detail' in err.response.data) {
    return err.response.data.detail
  }
  return err?.detail
}

function issueFromUnknown(raw: unknown): FormatIssue | null {
  if (!raw || typeof raw !== 'object') return null
  const obj = raw as Record<string, unknown>
  if (typeof obj.message !== 'string' || !obj.message.trim()) return null
  return {
    code: typeof obj.code === 'string' ? obj.code : '',
    level: obj.level === 'warn' ? 'warn' : 'error',
    message: obj.message,
    section_key: typeof obj.section_key === 'string' ? obj.section_key : null,
  }
}

function issuesFromRaw(raw: unknown): FormatIssue[] {
  if (!Array.isArray(raw)) return []
  return raw.map(issueFromUnknown).filter((issue): issue is FormatIssue => issue !== null)
}

/** 后端格式错误的 detail：优先取 issues（含 error+warn），没有时再取 errors。 */
function issuesFromDetail(detail: unknown): FormatIssue[] {
  if (!detail || typeof detail !== 'object' || Array.isArray(detail)) return []
  const obj = detail as Record<string, unknown>
  const all = issuesFromRaw(obj.issues)
  return all.length > 0 ? all : issuesFromRaw(obj.errors)
}

function messageFromDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail.trim()
  if (Array.isArray(detail)) {
    const parts = detail.map(part => messageFromDetail(part)).filter(Boolean)
    return parts.join('；')
  }
  if (detail && typeof detail === 'object') {
    const obj = detail as Record<string, unknown>
    if (typeof obj.message === 'string' && obj.message.trim()) return obj.message.trim()
    if (typeof obj.msg === 'string' && obj.msg.trim()) return obj.msg.trim()
    const issues = issuesFromDetail(detail)
    if (issues.length > 0) return issues.map(issue => issue.message).join('；')
  }
  return ''
}

function errorMessage(error: unknown, fallback = '未知错误'): string {
  const fromDetail = messageFromDetail(detailOf(error))
  if (fromDetail) return fromDetail
  const err = error as { message?: string } | null
  if (err && typeof err.message === 'string' && err.message.trim()) return err.message.trim()
  return fallback
}

function approvalFromDetail(detail: unknown): ApprovalCheck | null {
  if (!detail || typeof detail !== 'object' || Array.isArray(detail)) return null
  const obj = detail as Record<string, unknown>
  if (typeof obj.ok !== 'boolean') return null
  return {
    ok: obj.ok,
    doc_type: typeof obj.doc_type === 'string' ? obj.doc_type : approveDocType.value,
    parent_id: typeof obj.parent_id === 'number' ? obj.parent_id : null,
    quality_score: typeof obj.quality_score === 'number' ? obj.quality_score : null,
    issues: issuesFromRaw(obj.issues),
    errors: issuesFromRaw(obj.errors),
  }
}

// ── 展示辅助 ───────────────────────────────────────────
function normalizeCounts(raw: unknown): KnowledgeInboxCounts | null {
  if (!raw || typeof raw !== 'object') return null
  const src = raw as Record<string, unknown>
  const num = (value: unknown): number => {
    const parsed = Number(value)
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0
  }
  return {
    pending: num(src.pending),
    approved: num(src.approved),
    rejected: num(src.rejected),
    failed_index: num(src.failed_index),
  }
}

function searchableText(item: KnowledgeInboxItem): string {
  return [
    item.key,
    item.title,
    item.content,
    item.question,
    item.submitter_name,
    item.note,
    item.review_note,
    item.index_error,
    statusText(item),
    typeLabel(item),
    sourceLabel(item),
    docMetaText(item),
  ]
    .filter((part): part is string => typeof part === 'string' && part.length > 0)
    .join('\n')
    .toLowerCase()
}

const timeFormatter = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hour12: false,
})

function formatTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  try {
    return timeFormatter.format(date)
  } catch {
    return value
  }
}

function isCandidate(item: KnowledgeInboxItem): boolean {
  return item.item_type === 'candidate'
}

function typeLabel(item: KnowledgeInboxItem): string {
  if (isCandidate(item)) return '知识候选'
  if (item.item_type === 'feedback') return '用户反馈'
  return item.item_type || '其他来源'
}

function sourceLabel(item: KnowledgeInboxItem): string {
  const raw = String(item.source_type || '').trim()
  const map = isCandidate(item) ? CANDIDATE_SOURCE_LABELS : FEEDBACK_SOURCE_LABELS
  return map[raw] || raw || '未标注来源'
}

function submitterText(item: KnowledgeInboxItem): string {
  const name = String(item.submitter_name || '').trim()
  return name || '未知提交人'
}

function statusText(item: KnowledgeInboxItem): string {
  return item.status_label || STATUS_LABEL_BY_KEY[item.status] || item.status || '未知状态'
}

function statusClass(item: KnowledgeInboxItem): string {
  if (item.status === 'pending') return 'status-pending'
  if (item.status === 'approved') return hasFailedIndex(item) ? 'status-warn' : 'status-approved'
  if (item.status === 'rejected') return 'status-rejected'
  return 'status-unknown'
}

function reviewNoteLabel(item: KnowledgeInboxItem): string {
  return item.status === 'rejected' ? '驳回原因' : '审核备注'
}

function approveLabel(item: KnowledgeInboxItem): string {
  return isCandidate(item) ? '批准入库' : '通过'
}

function docTypeLabel(value: string | null | undefined): string {
  const raw = String(value || '').trim()
  if (!raw) return ''
  return DOC_TYPE_LABELS[raw] || raw
}

function rawContent(item: KnowledgeInboxItem): string {
  return String(item.content ?? '').replace(/\r\n/g, '\n').trim()
}

function rawQuestion(item: KnowledgeInboxItem): string {
  return String(item.question ?? '').replace(/\r\n/g, '\n').trim()
}

/**
 * 候选：展示原问题（与标题不同时）。
 * 反馈：后端 title 就是 question 前 120 字符，短问题已由标题完整展示；
 * 仅当问题更长（question !== title）时再展示可折叠的完整问题，避免整段重复。
 */
function showQuestion(item: KnowledgeInboxItem): boolean {
  const q = rawQuestion(item)
  if (!q) return false
  const title = String(item.title || '').trim()
  if (item.item_type === 'feedback') {
    if (!title || title === FEEDBACK_EMPTY_TITLE) return true
    return q !== title
  }
  return q !== title
}

function truncate(text: string): string {
  return text.length > SUMMARY_LIMIT ? `${text.slice(0, SUMMARY_LIMIT)}…` : text
}

function displayQuestion(item: KnowledgeInboxItem): string {
  const q = rawQuestion(item)
  return expandedKeys.has(item.key) ? q : truncate(q)
}

function displayContent(item: KnowledgeInboxItem): string {
  const text = rawContent(item)
  return expandedKeys.has(item.key) ? text : truncate(text)
}

function isLongText(item: KnowledgeInboxItem): boolean {
  if (rawContent(item).length > SUMMARY_LIMIT) return true
  return showQuestion(item) && rawQuestion(item).length > SUMMARY_LIMIT
}

function toggleExpanded(key: string): void {
  if (expandedKeys.has(key)) expandedKeys.delete(key)
  else expandedKeys.add(key)
}

function knowledgeDocId(item: KnowledgeInboxItem): number | null {
  const raw = item.knowledge_doc_id
  return typeof raw === 'number' && Number.isFinite(raw) ? raw : null
}

function hasFailedIndex(item: KnowledgeInboxItem): boolean {
  if (knowledgeDocId(item) == null) return false
  return item.index_state === 'failed' || item.index_state === 'error'
}

function canRetryIndex(item: KnowledgeInboxItem): boolean {
  return item.status === 'approved' && hasFailedIndex(item)
}

function indexStateLabel(item: KnowledgeInboxItem): string {
  switch (item.index_state) {
    case 'indexed':
      return '已建立索引'
    case 'pending':
      return '索引处理中（待索引）'
    case 'failed':
    case 'error':
      return '索引失败'
    case null:
    case undefined:
    case '':
      return '索引状态未记录'
    default:
      return `索引状态：${item.index_state}`
  }
}

function indexClass(item: KnowledgeInboxItem): string {
  switch (item.index_state) {
    case 'indexed':
      return 'index-indexed'
    case 'failed':
    case 'error':
      return 'index-failed'
    case 'pending':
      return 'index-pending'
    default:
      return 'index-unknown'
  }
}

function docMetaText(item: KnowledgeInboxItem): string {
  const parts: string[] = []
  const type = docTypeLabel(item.doc_type)
  if (type) parts.push(type)
  const category = String(item.category || '').trim()
  if (category) parts.push(category)
  return parts.join(' · ')
}

// ── 列表加载与筛选 ─────────────────────────────────────
async function load(): Promise<void> {
  const seq = ++loadSeq
  loading.value = true
  loadError.value = ''
  try {
    const params: KnowledgeInboxListParams = { page: page.value, page_size: pageSize.value }
    if (filters.status !== 'all') params.status = filters.status
    if (filters.item_type !== 'all') params.item_type = filters.item_type
    const res: KnowledgeInboxListResponse = await listKnowledgeInbox(params)
    if (!alive || seq !== loadSeq) return
    if (!res || !Array.isArray(res.items)) {
      throw new Error('知识收件箱响应格式异常')
    }
    const resPage = Number.isFinite(Number(res.page)) && Number(res.page) >= 1 ? Number(res.page) : page.value
    const resSize = Number.isFinite(Number(res.page_size)) && Number(res.page_size) >= 1 ? Number(res.page_size) : pageSize.value
    const resTotal = Number.isFinite(Number(res.total)) && Number(res.total) >= 0 ? Number(res.total) : res.items.length

    // 处理或筛选导致当前页为空但后端仍有数据：退到有效页重新拉取。
    if (res.items.length === 0 && resTotal > 0 && resPage > 1) {
      page.value = Math.min(resPage - 1, Math.max(1, Math.ceil(resTotal / resSize)))
      await load()
      return
    }

    items.value = res.items
    total.value = resTotal
    page.value = resPage
    pageSize.value = resSize
    hasMore.value = typeof res.has_more === 'boolean' ? res.has_more : resPage * resSize < resTotal
    counts.value = normalizeCounts(res.counts)

    const visibleKeys = new Set(res.items.map(item => item.key))
    for (const key of Array.from(expandedKeys)) {
      if (!visibleKeys.has(key)) expandedKeys.delete(key)
    }
  } catch (error) {
    if (!alive || seq !== loadSeq) return
    items.value = []
    total.value = 0
    hasMore.value = false
    counts.value = null
    loadError.value = `加载知识收件箱失败：${errorMessage(error, '请稍后重试')}`
  } finally {
    if (alive && seq === loadSeq) loading.value = false
  }
}

function manualRefresh(): void {
  if (loading.value || anyBusy.value) return
  notice.value = null
  void load()
}

function reloadFromFirstPage(): void {
  page.value = 1
  expandedKeys.clear()
  void load()
}

function setStatus(next: StatusFilter): void {
  if (anyBusy.value || loading.value || filters.status === next) return
  filters.status = next
  notice.value = null
  reloadFromFirstPage()
}

function onTypeChange(): void {
  if (anyBusy.value) return
  notice.value = null
  reloadFromFirstPage()
}

function clearKeyword(): void {
  filters.keyword = ''
}

function goPage(next: number): void {
  if (anyBusy.value || loading.value) return
  const target = Math.max(1, next)
  if (target === page.value) return
  if (target > page.value && !hasMore.value) return
  page.value = target
  expandedKeys.clear()
  notice.value = null
  void load()
}

function onPageSizeChange(event: Event): void {
  if (anyBusy.value || loading.value) return
  const value = Number((event.target as HTMLSelectElement).value)
  if (!PAGE_SIZES.includes(value) || value === pageSize.value) return
  pageSize.value = value
  notice.value = null
  reloadFromFirstPage()
}

// ── 操作锁与提示 ───────────────────────────────────────
function lockBusy(key: string, kind: BusyKind): void {
  busyKey.value = key
  busyKind.value = kind
}

function unlockBusy(): void {
  busyKey.value = null
  busyKind.value = null
}

function isRetrying(item: KnowledgeInboxItem): boolean {
  return busyKind.value === 'retry' && busyKey.value === item.key
}

function isSubmitting(item: KnowledgeInboxItem): boolean {
  return busyKind.value === 'review' && busyKey.value === item.key
}

function setNotice(tone: NoticeTone, text: string): void {
  notice.value = { tone, text }
}

// ── 审核对话框 ─────────────────────────────────────────
function flattenPaths(nodes: KnowledgePathNode[], prefix: string[] = [], out: FlatPath[] = []): FlatPath[] {
  for (const node of nodes) {
    const trail = [...prefix, node.title]
    out.push({ id: node.id, label: trail.join(' / ') })
    if (node.children && node.children.length > 0) flattenPaths(node.children, trail, out)
  }
  return out
}

function resetDialogTransient(): void {
  pathsSeq += 1
  checkSeq += 1
  noteInput.value = ''
  dialogError.value = ''
  pathTree.value = []
  pathsLoading.value = false
  pathsError.value = ''
  approveParentId.value = ''
  approveDocType.value = 'case'
  checkResult.value = null
  checkError.value = ''
  checkLoading.value = false
}

async function openDecision(item: KnowledgeInboxItem, action: 'approve' | 'reject'): Promise<void> {
  if (anyBusy.value || item.status !== 'pending') return
  resetDialogTransient()
  decision.value = { item, decision: action }
  if (item.item_type === 'feedback' && action === 'approve') {
    approveDocType.value = FEEDBACK_DOC_TYPES.some(option => option.value === item.doc_type)
      ? String(item.doc_type)
      : 'case'
    await loadPaths()
  }
}

function closeDecision(): void {
  if (submitting.value) return
  decision.value = null
  resetDialogTransient()
}

async function loadPaths(): Promise<void> {
  const seq = ++pathsSeq
  pathsLoading.value = true
  pathsError.value = ''
  pathTree.value = []
  approveParentId.value = ''
  checkSeq += 1
  checkResult.value = null
  checkError.value = ''
  checkLoading.value = false
  try {
    const res = await listKnowledgePaths()
    if (seq !== pathsSeq) return
    pathTree.value = res && Array.isArray(res.tree) ? res.tree : []
    pathsLoading.value = false
    // 没有文件夹时直接入根目录，立即按默认类型与根路径预检；有文件夹时等用户选定路径。
    if (pathTree.value.length === 0) await runCheck()
  } catch (error) {
    if (seq !== pathsSeq) return
    pathsError.value = `加载知识库路径失败：${errorMessage(error, '请稍后重试')}`
  } finally {
    if (seq === pathsSeq) pathsLoading.value = false
  }
}

function onPathChange(): void {
  void runCheck()
}

async function runCheck(): Promise<void> {
  const d = decision.value
  if (!d || d.item.item_type !== 'feedback' || d.decision !== 'approve') return
  if (pathsLoading.value) return
  if (pathsError.value) {
    checkResult.value = null
    return
  }
  if (pathTree.value.length > 0 && !approveParentId.value) {
    checkSeq += 1
    checkLoading.value = false
    checkResult.value = null
    checkError.value = ''
    return
  }
  const seq = ++checkSeq
  const key = d.item.key
  const parentId = approveParentId.value === '' ? null : Number(approveParentId.value)
  checkLoading.value = true
  checkResult.value = null
  checkError.value = ''
  try {
    const res = await checkApproval(`fb-${d.item.id}`, {
      parent_id: parentId,
      doc_type: approveDocType.value,
    })
    if (seq !== checkSeq || decision.value?.item.key !== key) return
    checkResult.value = res
  } catch (error) {
    if (seq !== checkSeq || decision.value?.item.key !== key) return
    checkResult.value = null
    checkError.value = errorMessage(error, '请稍后重试')
  } finally {
    if (seq === checkSeq) checkLoading.value = false
  }
}

function validateDialog(): string {
  const d = decision.value
  if (!d) return '审核对象已失效，请关闭后重试。'
  if (isFeedbackApprove.value) {
    if (pathsLoading.value) return '知识库路径仍在加载，请稍候。'
    if (pathsError.value) return '知识库路径加载失败，请重新加载后再提交。'
    if (flatPaths.value.length > 0 && !approveParentId.value) return '请选择知识库路径。'
    if (checkLoading.value) return '格式预检仍在进行，请稍候。'
    if (checkError.value) return '格式预检失败，暂不能提交；请稍后重试预检。'
    if (!checkResult.value || checkResult.value.ok !== true) return '请等待格式预检通过后再提交。'
  }
  if (noteEnabled.value && noteInput.value.trim().length > noteMaxLength.value) {
    return `${noteLabel.value.replace('（可选）', '')}不能超过 ${noteMaxLength.value} 个字。`
  }
  return ''
}

function noticeForCandidateApprove(item: KnowledgeInboxItem, result: KnowledgeInboxItem): void {
  const docId = knowledgeDocId(result)
  const title = item.title || `#${item.id}`
  if (docId == null) {
    setNotice('warning', `已批准知识候选「${title}」，但后端未返回知识文档编号，请刷新列表核实入库与索引结果。`)
    return
  }
  const state = result.index_state
  const base = `已批准知识候选「${title}」并写入知识库（知识文档 #${docId}）`
  if (state === 'failed' || state === 'error') {
    setNotice('warning', `${base}，但索引建立失败：${result.index_error || '后端未返回失败原因'}。请在列表中重试索引。`)
  } else if (state === 'pending') {
    setNotice('warning', `${base}，索引处理中（待索引），尚未确认可被检索。`)
  } else if (state === 'indexed') {
    setNotice('success', `${base}，后端已确认建立索引。`)
  } else {
    setNotice('warning', `${base}，但索引状态未确认，请稍后刷新列表核实是否可被检索。`)
  }
}

function noticeForFeedbackApprove(item: KnowledgeInboxItem, res: { doc_id?: number | null; index_state?: string | null; index_error?: string | null }): void {
  const title = item.title || `#${item.id}`
  const docId = typeof res.doc_id === 'number' && Number.isFinite(res.doc_id) ? res.doc_id : null
  const state = res.index_state
  if (docId == null) {
    setNotice('warning', `后端已确认通过用户反馈「${title}」，但未返回知识文档编号，请刷新列表核实入库与索引结果。`)
    return
  }
  const base = `已通过用户反馈「${title}」并写入知识库（知识文档 #${docId}）`
  if (state === 'failed' || state === 'error') {
    setNotice('warning', `${base}，但索引建立失败：${res.index_error || '后端未返回失败原因'}。请在列表中重试索引。`)
  } else if (state === 'pending') {
    setNotice('warning', `${base}，索引处理中（待索引），尚未确认可被检索。`)
  } else if (state === 'indexed') {
    setNotice('success', `${base}，后端已确认建立索引。`)
  } else {
    setNotice('warning', `${base}，但后端未返回索引状态，尚不能确认可被检索。`)
  }
}

async function submitCandidateDecision(d: PendingDecision): Promise<void> {
  const note = noteInput.value.trim()
  const payload = d.decision === 'approve'
    ? (note ? { decision: 'approve' as const, note } : { decision: 'approve' as const })
    : (note ? { decision: 'reject' as const, note } : { decision: 'reject' as const })
  const res = await reviewKnowledgeCandidate(d.item.id, payload)
  const item = res?.item
  const expectedStatus = d.decision === 'approve' ? 'approved' : 'rejected'
  if (!res || res.ok !== true || !item || item.status !== expectedStatus) {
    dialogError.value = '后端未确认本次审核结果，请关闭对话框后刷新列表核实处理状态。'
    return
  }
  decision.value = null
  resetDialogTransient()
  if (d.decision === 'approve') {
    noticeForCandidateApprove(d.item, {
      ...d.item,
      status: item.status,
      status_label: item.status_label,
      knowledge_doc_id: item.knowledge_doc_id,
      index_state: item.index_state,
      index_error: item.index_error,
    })
  } else {
    setNotice('success', `已驳回知识候选「${d.item.title || `#${d.item.id}`}」。`)
  }
  await load()
}

async function submitFeedbackDecision(d: PendingDecision): Promise<void> {
  const rawId = `fb-${d.item.id}`
  const title = d.item.title || `#${d.item.id}`
  if (d.decision === 'reject') {
    const reason = noteInput.value.trim()
    const res = await rejectReviewItem(rawId, reason || undefined)
    if (!res || res.ok !== true) {
      dialogError.value = '后端未确认驳回结果，请关闭对话框后刷新列表核实处理状态。'
      return
    }
    decision.value = null
    resetDialogTransient()
    setNotice('success', `已驳回用户反馈「${title}」。`)
    await load()
    return
  }

  const parentId = approveParentId.value === '' ? null : Number(approveParentId.value)
  const pathLabel = flatPaths.value.find(path => String(path.id) === approveParentId.value)?.label || null
  if (parentId != null && !Number.isFinite(parentId)) {
    dialogError.value = '知识库路径无效，请重新选择。'
    return
  }
  const res = await approveReviewItem(rawId, {
    parent_id: parentId,
    doc_type: approveDocType.value,
    path_label: pathLabel,
  })
  if (!res || res.ok !== true) {
    dialogError.value = '后端未确认通过结果，请关闭对话框后刷新列表核实处理状态；未通过校验的内容不会入库。'
    return
  }
  decision.value = null
  resetDialogTransient()
  noticeForFeedbackApprove(d.item, res)
  await load()
}

async function confirmDecision(): Promise<void> {
  const d = decision.value
  if (!d || anyBusy.value) return
  const invalid = validateDialog()
  if (invalid) {
    dialogError.value = invalid
    return
  }
  dialogError.value = ''
  lockBusy(d.item.key, 'review')
  try {
    if (d.item.item_type === 'feedback') await submitFeedbackDecision(d)
    else await submitCandidateDecision(d)
  } catch (error) {
    const detail = detailOf(error)
    if (d.item.item_type === 'feedback' && d.decision === 'approve') {
      const parsed = approvalFromDetail(detail)
      if (parsed) checkResult.value = parsed
    }
    dialogError.value = errorMessage(error, d.decision === 'approve' ? '审核通过失败，请稍后重试。' : '驳回失败，请稍后重试。')
  } finally {
    unlockBusy()
  }
}

// ── 索引重试 ───────────────────────────────────────────
async function retryIndex(item: KnowledgeInboxItem): Promise<void> {
  if (anyBusy.value || !canRetryIndex(item)) return
  const docId = knowledgeDocId(item)
  if (docId == null) return
  lockBusy(item.key, 'retry')
  notice.value = null
  try {
    const res = await retryKnowledgeIndex(docId)
    if (res && res.ok === true && res.index_state === 'indexed') {
      setNotice('success', `索引重试成功：知识文档 #${docId} 已建立索引。`)
    } else if (res && (res.index_state === 'failed' || res.index_state === 'error')) {
      setNotice('warning', `索引重试失败：${res.index_error || '后端未返回失败原因'}。可稍后再次重试，或到知识库查看该文档。`)
    } else if (res && res.ok === true) {
      setNotice('warning', `后端未确认索引完成（当前索引状态：${res.index_state || '未返回'}）${res.index_error ? `：${res.index_error}` : ''}。请稍后刷新列表核实。`)
    } else {
      setNotice('warning', `后端未确认索引重试成功${res?.index_error ? `：${res.index_error}` : ''}。请刷新列表核实索引状态。`)
    }
    await load()
  } catch (error) {
    setNotice('error', `重试索引失败：${errorMessage(error, '请稍后重试')}`)
  } finally {
    unlockBusy()
  }
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && decision.value) closeDecision()
}

onMounted(() => {
  alive = true
  window.addEventListener('keydown', onKeydown)
  void load()
})

onBeforeUnmount(() => {
  alive = false
  loadSeq += 1
  pathsSeq += 1
  checkSeq += 1
  window.removeEventListener('keydown', onKeydown)
})
</script>

<style scoped>
.inbox-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
  color: var(--chat-layout-text, #303133);
}

.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.page-head-text {
  flex: 1 1 320px;
  min-width: 0;
}

.page-title {
  margin: 0 0 6px;
  font-size: 20px;
  line-height: 1.4;
  color: var(--chat-layout-text, #303133);
}

.page-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: var(--chat-sidebar-section, #909399);
  overflow-wrap: anywhere;
}

.stats-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.stat-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-radius: 12px;
  background: var(--chat-popup-bg, #fff);
  min-width: 0;
}

.stat-card.stat-alert {
  border-color: #f59e0b;
}

.stat-label {
  font-size: 13px;
  color: var(--chat-sidebar-section, #909399);
}

.stat-value {
  font-size: 24px;
  line-height: 1.3;
  font-weight: 700;
  color: var(--chat-layout-text, #303133);
  font-variant-numeric: tabular-nums;
}

.stat-alert .stat-value {
  color: #b91c1c;
}

.stat-hint {
  font-size: 12px;
  line-height: 1.5;
  color: var(--chat-sidebar-section, #909399);
  overflow-wrap: anywhere;
}

.filter-bar {
  display: flex;
  align-items: center;
  gap: 10px 14px;
  flex-wrap: wrap;
  padding: 12px 14px;
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-radius: 12px;
  background: var(--chat-popup-bg, #fff);
}

.status-tabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px;
  border-radius: 8px;
  background: var(--adm-page-bg, #f5f7fa);
  flex-wrap: wrap;
}

.filter-tab {
  border: none;
  border-radius: 6px;
  padding: 5px 12px;
  font-size: 13px;
  line-height: 1.5;
  cursor: pointer;
  color: var(--chat-layout-text, #303133);
  background: transparent;
  white-space: nowrap;
}

.filter-tab.active {
  background: #2563eb;
  color: #fff;
  font-weight: 600;
}

.filter-tab:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.filter-field {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  min-width: 0;
}

.filter-label {
  flex: none;
  color: var(--chat-sidebar-section, #909399);
  font-size: 13px;
}

.keyword-field {
  flex: 1 1 280px;
  min-width: 220px;
}

.keyword-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 auto;
  min-width: 0;
}

.select,
.input {
  padding: 6px 8px;
  border: 1px solid var(--chat-popup-border, #dcdfe6);
  border-radius: 6px;
  background: var(--chat-popup-bg, #fff);
  color: var(--chat-layout-text, #303133);
  font-size: 13px;
  line-height: 1.5;
  min-width: 0;
  box-sizing: border-box;
}

.input {
  flex: 1 1 auto;
  width: 100%;
}

.select:focus-visible,
.input:focus-visible,
.note-input:focus-visible {
  outline: none;
  border-color: #409eff;
  box-shadow: 0 0 0 2px rgba(64, 158, 255, 0.16);
}

.select:disabled,
.input:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.filter-hint {
  margin: -6px 2px 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--chat-sidebar-section, #909399);
  overflow-wrap: anywhere;
}

.notice {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--chat-popup-border, #dcdfe6);
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.notice-text {
  flex: 1 1 auto;
  min-width: 0;
}

.notice-close {
  flex: none;
  border: none;
  background: transparent;
  color: inherit;
  font-size: 18px;
  line-height: 1.2;
  cursor: pointer;
  padding: 0 2px;
}

.notice-success {
  border-color: #86efac;
  background: #f0fdf4;
  color: #166534;
}

.notice-warning {
  border-color: #fcd34d;
  background: #fffbeb;
  color: #92400e;
}

.notice-error {
  border-color: #fca5a5;
  background: #fef2f2;
  color: #b91c1c;
}

.notice-info {
  border-color: #93c5fd;
  background: #eff6ff;
  color: #1e40af;
}

.state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 36px 16px;
  border: 1px dashed var(--chat-popup-border, #e4e7ed);
  border-radius: 12px;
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
  color: #b91c1c;
}

.error-box p {
  color: #b91c1c;
}

.list-summary {
  margin: 0 2px -4px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--chat-sidebar-section, #909399);
}

.summary-loading {
  color: #2563eb;
}

.table-scroll {
  overflow-x: auto;
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-radius: 12px;
  background: var(--chat-popup-bg, #fff);
}

.table-scroll.is-loading {
  opacity: 0.72;
}

.table-scroll:focus-visible {
  outline: 2px solid #409eff;
  outline-offset: 2px;
}

.inbox-table {
  width: 100%;
  min-width: 1080px;
  border-collapse: collapse;
  table-layout: fixed;
  font-size: 13px;
}

.inbox-table th,
.inbox-table td {
  padding: 11px 12px;
  text-align: left;
  vertical-align: top;
  border-bottom: 1px solid var(--chat-popup-border, #ebeef5);
  overflow-wrap: anywhere;
  box-sizing: border-box;
}

.inbox-table tbody tr:last-child td {
  border-bottom: none;
}

.inbox-table th {
  font-size: 12px;
  font-weight: 600;
  color: var(--chat-sidebar-section, #909399);
  background: var(--adm-page-bg, #f5f7fa);
  white-space: nowrap;
}

.col-source {
  width: 148px;
}

.col-knowledge {
  width: auto;
}

.col-submitter {
  width: 138px;
}

.col-status {
  width: 132px;
}

.col-doc {
  width: 236px;
}

.col-action {
  width: 158px;
}

.type-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 12px;
  line-height: 1.6;
  white-space: nowrap;
  border: 1px solid transparent;
}

.type-candidate {
  background: #eff6ff;
  color: #1d4ed8;
  border-color: #bfdbfe;
}

.type-feedback {
  background: #f5f3ff;
  color: #6d28d9;
  border-color: #ddd6fe;
}

.source-detail {
  display: block;
  margin-top: 5px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--chat-sidebar-section, #909399);
}

.knowledge-title {
  font-size: 14px;
  font-weight: 600;
  line-height: 1.55;
  color: var(--chat-layout-text, #303133);
  overflow-wrap: anywhere;
}

.knowledge-question,
.knowledge-body,
.knowledge-note {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-top: 6px;
  min-width: 0;
}

.knowledge-body {
  align-items: flex-start;
}

.knowledge-question .knowledge-sub-text {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--chat-layout-text, #303133);
}

.knowledge-text {
  margin: 0;
  flex: 1 1 auto;
  min-width: 0;
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.knowledge-note {
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--adm-page-bg, #f5f7fa);
  flex-wrap: wrap;
}

.knowledge-note .knowledge-sub-text {
  flex: 1 1 200px;
  min-width: 0;
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.field-label {
  flex: none;
  font-size: 12px;
  line-height: 1.8;
  color: var(--chat-sidebar-section, #909399);
}

.expand-row {
  margin-top: 2px;
}

.submitter-name {
  font-size: 13px;
  font-weight: 500;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.sub-line {
  margin-top: 4px;
  font-size: 12px;
  line-height: 1.55;
  color: var(--chat-sidebar-section, #909399);
  overflow-wrap: anywhere;
}

.review-note {
  color: var(--chat-layout-text, #606266);
  white-space: pre-wrap;
}

.muted-line {
  font-size: 12px;
  line-height: 1.6;
  color: var(--chat-sidebar-section, #909399);
  overflow-wrap: anywhere;
}

.warn-line {
  color: #92400e;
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

.status-pending {
  background: #b45309;
}

.status-approved {
  background: #15803d;
}

.status-rejected {
  background: #64748b;
}

.status-warn {
  background: #c2410c;
}

.status-unknown {
  background: #64748b;
}

.index-indexed {
  background: #15803d;
}

.index-failed {
  background: #b91c1c;
}

.index-pending {
  background: #1d4ed8;
}

.index-unknown {
  background: #64748b;
}

.doc-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.doc-id {
  font-size: 13px;
  font-weight: 500;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.index-error {
  margin-top: 5px;
  font-size: 12px;
  line-height: 1.6;
  color: #b91c1c;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.btn-retry {
  margin-top: 7px;
}

.action-buttons {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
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
  transition: opacity 0.15s, border-color 0.15s, background 0.15s, color 0.15s;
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

.btn-sm {
  padding: 4px 10px;
  font-size: 12px;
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

.clear-keyword {
  font-size: 12px;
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
  max-width: 560px;
  max-height: calc(100vh - 32px);
  overflow-y: auto;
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

.dialog-target {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
}

.dialog-target-title {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 13px;
  font-weight: 600;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.dialog-effect {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: var(--chat-sidebar-section, #909399);
  overflow-wrap: anywhere;
}

.form-row {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.form-label {
  font-size: 12px;
  color: var(--chat-sidebar-section, #909399);
}

.form-control {
  width: 100%;
}

.path-empty {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--adm-page-bg, #f5f7fa);
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.note-input {
  width: 100%;
  box-sizing: border-box;
  resize: vertical;
  min-height: 64px;
  padding: 8px 10px;
  border: 1px solid var(--chat-popup-border, #dcdfe6);
  border-radius: 8px;
  background: var(--chat-popup-bg, #fff);
  color: var(--chat-layout-text, #303133);
  font: inherit;
  font-size: 13px;
  line-height: 1.6;
}

.note-input:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.note-count {
  align-self: flex-end;
  font-size: 12px;
  color: var(--chat-sidebar-section, #909399);
}

.check-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--chat-popup-border, #e4e7ed);
  border-radius: 8px;
  background: var(--adm-page-bg, #f5f7fa);
  font-size: 13px;
  line-height: 1.65;
}

.check-line {
  line-height: 1.65;
}

.ok-text {
  color: #15803d;
}

.error-text {
  color: #b91c1c;
}

.check-ok {
  color: #166534;
}

.check-error {
  color: #b91c1c;
  overflow-wrap: anywhere;
}

.issue-list {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.issue-error {
  color: #b91c1c;
}

.issue-warn {
  color: #92400e;
}

.dialog-error {
  padding: 8px 10px;
  border: 1px solid #fca5a5;
  border-radius: 8px;
  background: #fef2f2;
  color: #b91c1c;
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 2px;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.filter-tab:focus-visible,
.btn:focus-visible,
.btn-link:focus-visible,
.notice-close:focus-visible,
.select:focus-visible {
  outline: 2px solid #409eff;
  outline-offset: 2px;
}

@media (max-width: 900px) {
  .stats-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .page-head .btn {
    width: 100%;
  }

  .filter-bar {
    padding: 10px;
  }

  .keyword-field {
    flex: 1 1 100%;
    min-width: 0;
  }

  .pager-buttons {
    margin-left: 0;
  }

  .confirm-dialog {
    padding: 14px;
  }
}
</style>
