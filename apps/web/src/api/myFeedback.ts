import client from '@/api/client'

/**
 * “我的反馈”用户侧只读 API。
 *
 * 契约（见 backend/app/api/chat/feedback.py `GET /feedbacks/mine` 与
 * FeedbackService.list_my_feedback / _mine_item）：
 *   GET /feedbacks/mine?page=1&page_size=20[&status=pending|approved|rejected|withdrawn]
 *   需要登录，后端只按认证身份过滤（仅本人）；返回安全投影，不含内部审核备注、
 *   审核人、知识库路径、黄金样本等管理字段。
 *   → { items: MyFeedbackItem[], total, page, page_size, has_more }
 */

export type MyFeedbackStatus = 'pending' | 'approved' | 'rejected' | 'withdrawn'

/** 单条“我的反馈”（仅使用后端安全投影中面向用户的字段）。 */
export interface MyFeedbackItem {
  id: number
  receipt_no: string
  kind: string
  type_code: string | null
  type_label: string | null
  content: string | null
  question: string | null
  answer_excerpt: string | null
  session_id: number | null
  message_id: number | null
  answer_version: number | null
  model: string | null
  source: string
  is_active: boolean
  status: string
  status_label: string
  process_status: string
  process_label: string
  resolution_type: string | null
  resolution_label: string | null
  resolution_note: string | null
  resolved_at: string | null
  created_at: string | null
  updated_at: string | null
  withdrawn_at: string | null
}

export interface MyFeedbackPage {
  items: MyFeedbackItem[]
  total: number
  page: number
  page_size: number
  has_more: boolean
}

export interface MyFeedbackQuery {
  page?: number
  page_size?: number
  status?: MyFeedbackStatus
}

export const MY_FEEDBACK_PAGE_SIZE = 20

function asText(value: unknown): string {
  return typeof value === 'string' ? value : ''
}
function asTextOrNull(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null
}
function asNumberOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

/** 只取白名单字段重建对象，不把未知/内部字段透传给界面。 */
export function normalizeMyFeedbackItem(raw: unknown): MyFeedbackItem | null {
  if (!raw || typeof raw !== 'object') return null
  const src = raw as Record<string, unknown>
  const id = asNumberOrNull(src.id)
  if (id == null) return null
  return {
    id,
    receipt_no: asText(src.receipt_no),
    kind: asText(src.kind),
    type_code: asTextOrNull(src.type_code),
    type_label: asTextOrNull(src.type_label),
    content: asTextOrNull(src.content),
    question: asTextOrNull(src.question),
    answer_excerpt: asTextOrNull(src.answer_excerpt),
    session_id: asNumberOrNull(src.session_id),
    message_id: asNumberOrNull(src.message_id),
    answer_version: asNumberOrNull(src.answer_version),
    model: asTextOrNull(src.model),
    source: asText(src.source),
    is_active: src.is_active !== false,
    status: asText(src.status),
    status_label: asText(src.status_label),
    process_status: asText(src.process_status),
    process_label: asText(src.process_label),
    resolution_type: asTextOrNull(src.resolution_type),
    resolution_label: asTextOrNull(src.resolution_label),
    resolution_note: asTextOrNull(src.resolution_note),
    resolved_at: asTextOrNull(src.resolved_at),
    created_at: asTextOrNull(src.created_at),
    updated_at: asTextOrNull(src.updated_at),
    withdrawn_at: asTextOrNull(src.withdrawn_at),
  }
}

/** 把服务端分页响应规整为稳定的结构（字段缺失不抛错；分页标志缺失时按 total 推算）。 */
export function normalizeMyFeedbackPage(raw: unknown, requestedPage = 1, requestedPageSize = MY_FEEDBACK_PAGE_SIZE): MyFeedbackPage {
  const src = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const rawItems = Array.isArray(src.items) ? src.items : []
  const items: MyFeedbackItem[] = []
  for (const entry of rawItems) {
    const item = normalizeMyFeedbackItem(entry)
    if (item && !items.some(existing => existing.id === item.id)) items.push(item)
  }
  const totalRaw = asNumberOrNull(src.total)
  const total = totalRaw != null ? Math.max(items.length, totalRaw) : items.length
  const page = asNumberOrNull(src.page) ?? requestedPage
  const pageSize = asNumberOrNull(src.page_size) ?? requestedPageSize
  const hasMore = typeof src.has_more === 'boolean'
    ? src.has_more
    : (pageSize > 0 && page * pageSize < total)
  return { items, total, page, page_size: pageSize, has_more: hasMore }
}

/** 拉取当前登录用户的反馈（分页，仅本人；不传 user_id，归属由后端认证上下文决定）。 */
export async function fetchMyFeedback(query: MyFeedbackQuery = {}): Promise<MyFeedbackPage> {
  const page = Math.max(1, Math.floor(query.page ?? 1))
  const pageSize = Math.min(100, Math.max(1, Math.floor(query.page_size ?? MY_FEEDBACK_PAGE_SIZE)))
  const params: Record<string, number | string> = { page, page_size: pageSize }
  if (query.status) params.status = query.status
  const { data } = await client.get('/feedbacks/mine', { params })
  return normalizeMyFeedbackPage(data, page, pageSize)
}
