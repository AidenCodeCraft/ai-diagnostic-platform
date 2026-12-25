import client from './client'

/** 统一知识收件箱的审核状态。 */
export type KnowledgeInboxStatus = 'pending' | 'approved' | 'rejected'

/** 收件箱条目的来源类型：人工提交的知识候选 / 用户负向反馈。 */
export type KnowledgeInboxItemType = 'candidate' | 'feedback'

/**
 * 统一知识收件箱条目（GET /admin/knowledge-inbox，后端只读聚合）。
 * 写操作仍走原有的候选审核、反馈审核与索引重试接口。
 */
export interface KnowledgeInboxItem {
  key: string
  item_type: KnowledgeInboxItemType | string
  id: number
  /** 候选：favorite/task/answer；反馈：answer/platform */
  source_type: string | null
  title: string
  content: string | null
  question: string | null
  submitter_name: string | null
  /** 候选的提交备注；反馈固定为 null */
  note: string | null
  status: KnowledgeInboxStatus | string
  status_label: string
  /** 仅指向真实存在的知识文档；悬空旧引用会被后端降为 null */
  knowledge_doc_id: number | null
  /** pending / indexed / failed；旧数据无索引状态时为 null */
  index_state: string | null
  index_error: string | null
  created_at: string | null
  reviewed_at: string | null
  /** 候选为 review_note；反馈为 reject_reason */
  review_note: string | null
  doc_type: string | null
  category: string | null
}

/** 全局统计：不受 status / item_type / page / page_size 影响。 */
export interface KnowledgeInboxCounts {
  pending: number
  approved: number
  rejected: number
  failed_index: number
}

export interface KnowledgeInboxListParams {
  status?: KnowledgeInboxStatus
  item_type?: KnowledgeInboxItemType
  page?: number
  page_size?: number
}

export interface KnowledgeInboxListResponse {
  items: KnowledgeInboxItem[]
  total: number
  page: number
  page_size: number
  has_more: boolean
  counts: KnowledgeInboxCounts
}

/**
 * 统一知识收件箱列表。后端仅支持 status / item_type / page / page_size，
 * 不支持关键字或 source 参数；关键字筛选只能在已加载的当前页内进行。
 */
export async function listKnowledgeInbox(
  params: KnowledgeInboxListParams = {},
): Promise<KnowledgeInboxListResponse> {
  const { data } = await client.get<KnowledgeInboxListResponse>('/admin/knowledge-inbox', { params })
  return data
}
