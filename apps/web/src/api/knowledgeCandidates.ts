import client from './client'

/** 知识候选状态：待审核 / 已通过（已批准入库）/ 已驳回。 */
export type KnowledgeCandidateStatus = 'pending' | 'approved' | 'rejected'

/** 审核决策：approve=批准并入库，reject=驳回（不建知识文档）。 */
export type KnowledgeCandidateDecision = 'approve' | 'reject'

export type KnowledgeCandidateSourceType = 'favorite' | 'task' | 'answer'

export interface KnowledgeCandidateItem {
  id: number
  user_id: number | null
  username: string | null
  source_type: KnowledgeCandidateSourceType | string
  source_id: number | null
  title: string
  content: string
  question: string | null
  note: string | null
  status: KnowledgeCandidateStatus | string
  status_label: string
  knowledge_doc_id: number | null
  has_knowledge_doc: boolean
  reviewer_id: number | null
  reviewer_name: string | null
  reviewed_at: string | null
  review_note: string | null
  /** 关联知识文档的索引状态；仅后端存在索引状态行时有值：indexed / pending / failed。 */
  index_state: string | null
  index_error: string | null
  created_at: string | null
  updated_at: string | null
}

export interface KnowledgeCandidateListParams {
  /** 省略或 'all' 时返回全部状态；后端仅接受 pending / approved / rejected。 */
  status?: KnowledgeCandidateStatus
  page?: number
  page_size?: number
}

export interface KnowledgeCandidateListResponse {
  items: KnowledgeCandidateItem[]
  total: number
  page: number
  page_size: number
  has_more: boolean
}

export interface KnowledgeCandidateReviewPayload {
  decision: KnowledgeCandidateDecision
  /** 审核备注，可选，最长 1000 字。 */
  note?: string
}

export interface KnowledgeCandidateReviewResponse {
  ok: boolean
  item: KnowledgeCandidateItem
}

/** 知识候选审核列表：GET /admin/knowledge-candidates（client baseURL 已含 /api/v1） */
export async function listKnowledgeCandidates(
  params?: KnowledgeCandidateListParams,
): Promise<KnowledgeCandidateListResponse> {
  const { data } = await client.get<KnowledgeCandidateListResponse>('/admin/knowledge-candidates', { params })
  return data
}

/** 审核知识候选：POST /admin/knowledge-candidates/{id}/review（body：decision + 可选 note） */
export async function reviewKnowledgeCandidate(
  candidateId: number,
  payload: KnowledgeCandidateReviewPayload,
): Promise<KnowledgeCandidateReviewResponse> {
  const { data } = await client.post<KnowledgeCandidateReviewResponse>(
    `/admin/knowledge-candidates/${candidateId}/review`,
    payload,
  )
  return data
}

export const knowledgeCandidatesApi = {
  list: listKnowledgeCandidates,
  review: reviewKnowledgeCandidate,
}
