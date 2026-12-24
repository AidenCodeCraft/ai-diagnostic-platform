<template>
  <el-drawer :model-value="modelValue" title="我的反馈" size="560px" append-to-body
    @update:model-value="emit('update:modelValue', $event)">
    <div class="mf-root" data-testid="my-feedback-drawer">
      <div class="mf-tip">仅显示你本人提交的反馈和处理进度；内容只读，处理回复由平台审核人员填写。</div>

      <div v-if="loading && !items.length" class="mf-state" role="status" data-testid="my-feedback-loading">
        正在加载我的反馈…
      </div>

      <div v-else-if="error && !items.length" class="mf-error" role="alert" data-testid="my-feedback-error">
        <span>{{ error }}</span>
        <button type="button" class="mf-link" data-testid="my-feedback-retry" @click="retryFirstPage">重试</button>
      </div>

      <div v-else-if="!items.length" class="mf-empty" data-testid="my-feedback-empty">
        还没有提交过反馈。在回答下方点“无帮助”提交后，可以在这里查看处理进度和结果回复。
      </div>

      <template v-else>
        <div class="mf-summary" data-testid="my-feedback-summary">
          共 {{ total }} 条，当前已显示 {{ items.length }} 条
        </div>
        <article v-for="item in items" :key="item.id" class="mf-card" data-testid="my-feedback-item">
          <div class="mf-card-head">
            <span class="mf-type" data-testid="my-feedback-type">{{ typeText(item) }}</span>
            <span class="mf-status" :class="statusClass(item.status)" data-testid="my-feedback-status">{{ statusText(item) }}</span>
          </div>
          <div class="mf-meta" data-testid="my-feedback-created">提交时间：{{ formatTime(item.created_at) }}</div>
          <div v-if="processText(item)" class="mf-meta" data-testid="my-feedback-process">处理进度：{{ processText(item) }}</div>
          <div class="mf-content" data-testid="my-feedback-content">{{ summaryText(item) }}</div>
          <div v-if="item.question && item.question !== summaryText(item)" class="mf-meta" data-testid="my-feedback-question">
            关联问题：{{ item.question }}
          </div>
          <div v-if="item.resolution_label || item.resolution_type" class="mf-meta" data-testid="my-feedback-resolution">
            处理结果：{{ item.resolution_label || item.resolution_type }}
          </div>
          <div v-if="item.resolution_note" class="mf-reply" data-testid="my-feedback-reply">
            <span class="mf-reply-label">处理回复：</span>{{ item.resolution_note }}
          </div>
          <div v-else-if="hasResult(item)" class="mf-meta" data-testid="my-feedback-reply-empty">处理回复：暂无文字回复</div>
          <div v-if="item.resolved_at" class="mf-meta" data-testid="my-feedback-resolved-at">处理时间：{{ formatTime(item.resolved_at) }}</div>

          <details class="mf-detail">
            <summary>查看详情</summary>
            <div v-if="item.receipt_no" class="mf-meta" data-testid="my-feedback-receipt">回执号：{{ item.receipt_no }}</div>
            <div v-if="item.content" class="mf-quote" data-testid="my-feedback-detail-content">
              <span class="mf-quote-label">补充说明：</span>{{ item.content }}
            </div>
            <div v-if="item.question" class="mf-quote" data-testid="my-feedback-question-detail">
              <span class="mf-quote-label">关联问题：</span>{{ item.question }}
            </div>
            <div v-if="item.answer_excerpt" class="mf-quote" data-testid="my-feedback-answer">
              <span class="mf-quote-label">关联回答摘录：</span>{{ item.answer_excerpt }}
            </div>
            <div v-if="item.updated_at" class="mf-meta">最近更新：{{ formatTime(item.updated_at) }}</div>
            <div v-if="item.withdrawn_at" class="mf-meta">撤回时间：{{ formatTime(item.withdrawn_at) }}</div>
          </details>
        </article>

        <div class="mf-more">
          <button v-if="hasMore" type="button" class="mf-btn primary" data-testid="my-feedback-load-more"
            :disabled="loadingMore" @click="loadMore">
            {{ loadingMore ? '加载中…' : '加载更多' }}
          </button>
          <span v-else class="mf-muted" data-testid="my-feedback-end">已显示全部 {{ total }} 条</span>
        </div>
        <div v-if="error" class="mf-error" role="alert" data-testid="my-feedback-more-error">
          <span>{{ error }}</span>
          <button type="button" class="mf-link" data-testid="my-feedback-more-retry" @click="loadMore">重试加载更多</button>
        </div>
      </template>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import {
  fetchMyFeedback,
  MY_FEEDBACK_PAGE_SIZE,
  type MyFeedbackItem,
  type MyFeedbackPage,
} from '@/api/myFeedback'

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ (e: 'update:modelValue', value: boolean): void }>()

const STATUS_LABELS: Record<string, string> = {
  pending: '待审核',
  approved: '已通过',
  rejected: '已驳回',
  withdrawn: '已撤回',
}

const items = ref<MyFeedbackItem[]>([])
const total = ref(0)
const currentPage = ref(0)
const hasMore = ref(false)
const loading = ref(false)
const loadingMore = ref(false)
const error = ref('')
/** 请求序号：抽屉关闭/重新打开后旧响应一律丢弃，避免把旧账号或旧请求结果写进当前列表。 */
let seq = 0

function statusText(item: MyFeedbackItem): string {
  return item.status_label || STATUS_LABELS[item.status] || item.status || '未知状态'
}
function statusClass(status: string): string {
  return `mf-status--${status || 'unknown'}`
}
function typeText(item: MyFeedbackItem): string {
  if (item.type_label) return item.type_label
  if (item.type_code) return item.type_code
  if (item.kind === 'helpful') return '回答有帮助'
  return '回答反馈'
}
function processText(item: MyFeedbackItem): string {
  return item.process_label || item.process_status || ''
}
function summaryText(item: MyFeedbackItem): string {
  const text = (item.content || '').trim() || (item.question || '').trim() || (item.answer_excerpt || '').trim()
  return text || '（未填写文字说明）'
}
function hasResult(item: MyFeedbackItem): boolean {
  return item.status === 'approved' || item.status === 'rejected' || !!item.resolved_at || !!item.resolution_type
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n)
}
/** 提交/处理时间：本地时区 YYYY-MM-DD HH:mm；无法解析时原样展示服务端文本，不显示 Invalid Date。 */
function formatTime(value: string | null | undefined): string {
  const raw = (value || '').trim()
  if (!raw) return '—'
  const d = new Date(raw)
  if (Number.isNaN(d.getTime())) return raw
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`
}

function errorMessage(e: any): string {
  const detail = e?.response?.data?.detail
  if (typeof detail === 'string' && detail) return `加载我的反馈失败：${detail}`
  return `加载我的反馈失败：${e?.message || '网络或服务异常'}`
}

async function loadPage(page: number, append: boolean) {
  const mySeq = ++seq
  error.value = ''
  if (append) loadingMore.value = true
  else loading.value = true
  try {
    const res: MyFeedbackPage = await fetchMyFeedback({ page, page_size: MY_FEEDBACK_PAGE_SIZE })
    if (mySeq !== seq) return
    if (append) {
      const existing = new Set(items.value.map(i => i.id))
      items.value = [...items.value, ...res.items.filter(i => !existing.has(i.id))]
    } else {
      items.value = res.items
    }
    total.value = res.total
    currentPage.value = res.page || page
    hasMore.value = res.has_more
  } catch (e: any) {
    if (mySeq !== seq) return
    error.value = errorMessage(e)
  } finally {
    if (mySeq === seq) {
      loading.value = false
      loadingMore.value = false
    }
  }
}

function retryFirstPage() {
  return loadPage(1, false)
}
function loadMore() {
  if (loadingMore.value || !hasMore.value) return
  return loadPage((currentPage.value || 1) + 1, true)
}

watch(() => props.modelValue, (open) => {
  if (open) {
    items.value = []
    total.value = 0
    currentPage.value = 0
    hasMore.value = false
    loadingMore.value = false
    void loadPage(1, false)
  } else {
    // 关闭后作废在途请求；下次打开会重新拉取第一页
    seq++
    loading.value = false
    loadingMore.value = false
  }
}, { immediate: true })
</script>

<style scoped>
.mf-root { display: flex; flex-direction: column; gap: 12px; }
.mf-tip { font-size: 12px; line-height: 1.6; color: #64748b; }
.mf-state, .mf-empty { padding: 28px 12px; text-align: center; font-size: 13px; color: #64748b; }
.mf-error {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 10px 12px; border: 1px solid #fecaca; border-radius: 8px;
  background: #fef2f2; color: #b91c1c; font-size: 13px;
}
.mf-link {
  flex: none; padding: 0; border: none; background: none; color: #2563eb;
  font-size: 13px; cursor: pointer; text-decoration: underline;
}
.mf-link:hover { color: #1d4ed8; }
.mf-summary { font-size: 12px; color: #64748b; }
.mf-card {
  display: flex; flex-direction: column; gap: 6px;
  padding: 12px 14px; border: 1px solid #e2e8f0; border-radius: 10px;
  background: #ffffff;
}
.mf-card-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.mf-type { font-size: 14px; font-weight: 600; color: #0f172a; word-break: break-word; }
.mf-status {
  flex: none; padding: 2px 8px; border-radius: 999px;
  font-size: 12px; line-height: 1.6; background: #f1f5f9; color: #475569;
}
.mf-status--pending { background: #fef9c3; color: #854d0e; }
.mf-status--approved { background: #dcfce7; color: #166534; }
.mf-status--rejected { background: #fee2e2; color: #991b1b; }
.mf-status--withdrawn { background: #f1f5f9; color: #64748b; }
.mf-meta { font-size: 12px; line-height: 1.6; color: #64748b; word-break: break-word; }
.mf-content {
  font-size: 13px; line-height: 1.7; color: #1e293b;
  white-space: pre-wrap; word-break: break-word;
}
.mf-reply {
  padding: 8px 10px; border-radius: 8px; background: #f0f9ff; border: 1px solid #bae6fd;
  font-size: 13px; line-height: 1.7; color: #0c4a6e; white-space: pre-wrap; word-break: break-word;
}
.mf-reply-label { font-weight: 600; }
.mf-detail { margin-top: 2px; font-size: 12px; color: #64748b; }
.mf-detail summary { cursor: pointer; color: #2563eb; }
.mf-detail .mf-meta, .mf-detail .mf-quote { margin-top: 6px; }
.mf-quote {
  font-size: 12px; line-height: 1.7; color: #475569;
  padding-left: 8px; border-left: 2px solid #e2e8f0;
  white-space: pre-wrap; word-break: break-word;
}
.mf-quote-label { font-weight: 600; color: #64748b; }
.mf-more { display: flex; justify-content: center; padding: 4px 0 8px; }
.mf-btn {
  padding: 6px 16px; border-radius: 8px; border: 1px solid #cbd5e1;
  background: #ffffff; color: #0f172a; font-size: 13px; cursor: pointer;
}
.mf-btn.primary { border-color: #2563eb; background: #2563eb; color: #ffffff; }
.mf-btn:disabled { opacity: 0.6; cursor: not-allowed; }
.mf-muted { font-size: 12px; color: #94a3b8; }
</style>
