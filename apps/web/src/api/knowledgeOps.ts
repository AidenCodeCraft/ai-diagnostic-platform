import client from './client'

export type KnowledgeOpsSort =
  | 'updated_desc'
  | 'updated_asc'
  | 'cited_desc'
  | 'cited_asc'
  | 'negative_desc'
  | 'negative_asc'

export type KnowledgeOpsHealth = 'risk' | 'unused' | 'stale' | 'healthy'

export type KnowledgeOpsBatchAction =
  | 'pin'
  | 'unpin'
  | 'archive'
  | 'activate'
  | 'set_category'
  | 'verify'

export interface KnowledgeOpsItem {
  id: number
  title: string
  category?: string | null
  doc_type: string
  status: string
  is_pinned: boolean
  parent_id?: number | null
  created_at?: string | null
  updated_at?: string | null
  last_verified_at?: string | null
  cited_count: number
  unique_session_count?: number | null
  citations_7d?: number | null
  negative_count: number
  last_cited_at?: string | null
  age_days?: number | null
  health_status: KnowledgeOpsHealth
  health_label: string
  /** 原列表接口附带的展示字段；ops 接口不一定返回，编辑/预览时按需回源。 */
  content?: string
  quality_score?: number | null
}

export interface KnowledgeOpsSummary {
  total: number
  active: number
  archived: number
  cited: number
  uncited: number
  with_negative: number
  unverified: number
  verified: number
  stale_unused?: number
  stale_unverified: number
  cited_7d?: number | null
}

export interface ZeroHitQuestion {
  question: string
  frequency: number
  last_asked_at?: string | null
  /** 后端返回检索 trace 的数字主键；兼容测试/旧数据的字符串。 */
  recent_trace_id?: number | string | null
}

export interface KnowledgeOpsListParams {
  page?: number
  page_size?: number
  q?: string
  category?: string
  status?: string
  sort?: KnowledgeOpsSort
  parent_id?: number
}

export interface KnowledgeOpsListResponse {
  items: KnowledgeOpsItem[]
  total: number
  page: number
  page_size: number
  summary?: KnowledgeOpsSummary
  zero_hit_questions?: ZeroHitQuestion[]
}

export interface KnowledgeOpsBatchBody {
  ids: number[]
  action: KnowledgeOpsBatchAction
  category?: string
}

export interface KnowledgeOpsBatchResponse {
  ok: boolean
  updated: number
  skipped: number
  /** 批量接口只回传变更后的精简状态，不是完整运营列表项。 */
  items?: Array<{
    id: number
    status?: string
    is_pinned?: boolean
    category?: string | null
  }>
}

/** 知识库运营列表：GET /admin/knowledge/ops（client baseURL 已含 /api/v1） */
export async function listKnowledgeOps(params?: KnowledgeOpsListParams): Promise<KnowledgeOpsListResponse> {
  const { data } = await client.get<KnowledgeOpsListResponse>('/admin/knowledge/ops', { params })
  return data
}

/** 运营批量动作：POST /admin/knowledge/batch（置顶、验证、归档等，不是物理删除） */
export async function batchKnowledgeOps(body: KnowledgeOpsBatchBody): Promise<KnowledgeOpsBatchResponse> {
  const { data } = await client.post<KnowledgeOpsBatchResponse>('/admin/knowledge/batch', body)
  return data
}

export const knowledgeOpsApi = {
  list: listKnowledgeOps,
  batch: batchKnowledgeOps,
}
