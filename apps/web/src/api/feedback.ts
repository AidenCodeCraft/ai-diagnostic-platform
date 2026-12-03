import client from './client'

/** 反馈类型选项（后端注册表下发，可扩展，前端不硬编码枚举） */
export interface FeedbackType {
  code: string
  label: string
  order: number
  enabled: boolean
}

export type FeedbackKind = 'helpful' | 'not_helpful'

/** 审核队列来源：用户反馈 / 自进化候选 */
export type ReviewSource = 'feedback' | 'distill'

export interface ReviewItem {
  id: string
  raw_id: number
  source: ReviewSource
  source_label: string
  session_id: number | null
  message_id: number | null
  session_title: string
  username: string
  type_code: string | null
  type_label: string
  kind: FeedbackKind
  content: string | null
  question: string | null
  answer_excerpt: string | null
  status: 'pending' | 'approved' | 'rejected' | string
  status_label: string
  reject_reason: string | null
  knowledge_parent_id: number | null
  knowledge_path_label: string | null
  title: string
  doc_type: string | null
  quality_score: number | null
  issues: FormatIssue[]
  created_at: string | null
  profile_id?: number | null
  doc_id?: number | null
}

export interface FormatIssue {
  code: string
  level: 'error' | 'warn' | string
  message: string
  section_key?: string | null
}

export interface ReviewListResponse {
  items: ReviewItem[]
  total: number
  page: number
  page_size: number
  type_options: FeedbackType[]
}

export interface KnowledgePathNode {
  id: number
  title: string
  children: KnowledgePathNode[]
}

export interface ApprovalCheck {
  ok: boolean
  doc_type: string
  parent_id: number | null
  quality_score: number | null
  issues: FormatIssue[]
  errors: FormatIssue[]
  normalized_content?: string | null
}

export interface FeedbackTrendPoint {
  /** 桶 key：按小时 `YYYY-MM-DD HH:00` / 按天 `YYYY-MM-DD` / 按月 `YYYY-MM` */
  date: string
  /** 轴标签：按小时 `HH:00` / 按天 `MM-DD` / 按月 `YYYY-MM` */
  label?: string
  helpful: number
  not_helpful: number
}

export interface FeedbackStats {
  range_days: number
  /** 趋势粒度：hour（当天）/ day（近 3、7、30 天）/ month（全部） */
  granularity?: 'hour' | 'day' | 'month'
  since: string
  until: string
  summary: {
    total: number
    helpful: number
    not_helpful: number
    helpful_rate: number
    pending_review: number
    approved: number
    rejected: number
  }
  type_breakdown: Array<{ code: string; label: string; count: number }>
  top_type: { code: string; label: string; count: number } | null
  trend: FeedbackTrendPoint[]
  /** 最近反馈列表的总条数（独立于 days 区间统计） */
  recent_total: number
  recent_page: number
  recent_page_size: number
  recent: Array<{
    id: number
    kind: FeedbackKind
    type_code: string | null
    type_label: string
    status: string
    question: string | null
    content: string | null
    created_at: string | null
  }>
}

/** 对话侧：拉取反馈类型选项 */
export async function listFeedbackTypes(): Promise<{ items: FeedbackType[] }> {
  const { data } = await client.get('/feedbacks/types')
  return data
}

/** 对话侧：提交反馈（有帮助直接计入统计；无帮助进入内容审核队列） */
export async function submitFeedback(payload: {
  kind: FeedbackKind
  session_id?: number | null
  message_id?: number | null
  type_code?: string | null
  content?: string | null
}): Promise<{ ok: boolean; id: number; kind: FeedbackKind; status?: string }> {
  const { data } = await client.post('/feedbacks', payload)
  return data
}

/** 管理侧：审核队列（用户反馈 + 自进化候选合并，按来源列区分） */
export async function listReviewItems(params: {
  page?: number
  page_size?: number
  status?: string
  source?: string
  type_code?: string
  keyword?: string
}): Promise<ReviewListResponse> {
  const { data } = await client.get('/admin/feedbacks', { params })
  return data
}

export async function getReviewItem(id: string): Promise<ReviewItem> {
  const { data } = await client.get(`/admin/feedbacks/${id}`)
  return data
}

export async function updateReviewItem(
  id: string, payload: Record<string, unknown>,
): Promise<ReviewItem> {
  const { data } = await client.put(`/admin/feedbacks/${id}`, payload)
  return data
}

/** 知识库文件夹层级（路径选择器数据源） */
export async function listKnowledgePaths(): Promise<{ tree: KnowledgePathNode[] }> {
  const { data } = await client.get('/admin/feedbacks/knowledge-paths')
  return data
}

/** 通过前预检：不符合目标文件类型格式时返回 ok=false 与问题清单 */
export async function checkApproval(
  id: string, payload: { parent_id?: number | null; doc_type?: string | null },
): Promise<ApprovalCheck> {
  const { data } = await client.post(`/admin/feedbacks/${id}/check`, payload)
  return data
}

export async function approveReviewItem(
  id: string,
  payload: { parent_id?: number | null; doc_type?: string | null; path_label?: string | null },
): Promise<{ ok: boolean; doc_id?: number; quality_score?: number | null; issues?: FormatIssue[] }> {
  const { data } = await client.post(`/admin/feedbacks/${id}/approve`, payload)
  return data
}

export async function rejectReviewItem(
  id: string, reason?: string,
): Promise<{ ok: boolean }> {
  const { data } = await client.post(`/admin/feedbacks/${id}/reject`, { reason })
  return data
}

export async function batchReviewItems(
  action: 'approve' | 'reject',
  payload: {
    ids: string[]
    parent_id?: number | null
    doc_type?: string | null
    path_label?: string | null
    reason?: string | null
  },
): Promise<{
  ok: boolean
  succeeded: string[]
  failed: Array<{ id: string; message: string; issues?: FormatIssue[] }>
}> {
  const { data } = await client.post(`/admin/feedbacks/batch/${action}`, payload)
  return data
}

/** 质量统计：有帮助 / 无帮助两类数据 + 汇总 + 趋势 + 类型分布 + 分页的最近反馈 */
export async function getFeedbackStats(
  days = 30,
  recentPage = 1,
  recentPageSize = 10,
): Promise<FeedbackStats> {
  const { data } = await client.get('/admin/feedbacks/stats', {
    params: { days, recent_page: recentPage, recent_page_size: recentPageSize },
  })
  return data
}
