import client from './client'

/** 工作区增强能力（个人收藏 / 诊断任务 / 结论 / 快捷动作 / 引用证据）。全部复用带鉴权的 axios 实例。 */
export interface WorkspaceFavorite {
  id: number
  title: string
  question?: string | null
  content: string
  excerpt?: string | null
  tags?: string[]
  device_model?: string | null
  fault_code?: string | null
  note?: string | null
  created_at?: string | null
  updated_at?: string | null
  session_id?: number | null
  message_id?: number | null
  /** 收藏来源快照（旧后端不返回时为 undefined） */
  source_model?: string | null
  source_version?: number | string | null
  source_created_at?: string | null
  /** 后端可选提供的版本对比信息；前端不自行推断“有更新” */
  latest_version?: number | string | null
  latest_model?: string | null
  has_newer_version?: boolean | null
  /** 原收藏快照是否仍可取用；旧后端不返回时不做否定判断 */
  original_available?: boolean | null
}

/** 收藏引用接口返回的实际采用内容（version/version_index 由后端给出，前端不推测） */
export interface FavoriteCitation {
  id?: number
  favorite_id?: number
  title?: string | null
  question?: string | null
  content: string
  version?: number | string | null
  version_index?: number | null
  model?: string | null
  source_model?: string | null
  source_version?: number | string | null
  source_created_at?: string | null
  created_at?: string | null
  /** 后端如提供实际采用模式，用于避免把回退的原快照说成最新版 */
  actual_version?: string | null
  version_mode?: string | null
  requested_version?: string | null
  fallback?: boolean | null
}

export interface FavoriteInput {
  session_id?: number | null
  message_id?: number | string | null
  title?: string
  question?: string
  content: string
  excerpt?: string
  tags?: string[]
  device_model?: string
  fault_code?: string
  note?: string
}

export interface FavoriteListParams {
  q?: string
  device_model?: string
  fault_code?: string
  limit?: number
  offset?: number
  /** 后端新增的分页参数（与 limit/offset 二者兼容，传 page 时优先生效） */
  page?: number
  page_size?: number
  /** 引用收藏时显式选择原快照或后端支持的最新版 */
  version_mode?: 'snapshot' | 'latest'
}

/** 分页列表响应；has_more/page/page_size 为新后端字段，旧后端缺失时仅用 total 兼容判断。 */
export interface PagedListResponse<T> {
  items: T[]
  total: number
  has_more?: boolean | null
  page?: number | null
  page_size?: number | null
}

export interface FavoriteListResponse extends PagedListResponse<WorkspaceFavorite> {}

export interface TaskListParams {
  status?: TaskStatus | ''
  unread?: boolean
  limit?: number
  offset?: number
  page?: number
  page_size?: number
}

export interface TaskListResponse extends PagedListResponse<WorkspaceTask> {
  /** 当前用户全量未读真实任务数（不随筛选/分页变化） */
  unread_count?: number | null
  /** 当前用户全量活跃真实任务数（pending/running，不随筛选/分页变化） */
  active_count?: number | null
}

export type TaskStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'

/** 任务中心视图：只读投影自后端真实 Analysis（id 即 Analysis.id）。 */
export interface WorkspaceTask {
  id: number
  analysis_id?: number | null
  log_id?: number | null
  title: string
  kind?: string | null
  status: TaskStatus
  progress?: number | null
  stage?: string | null
  error_message?: string | null
  result_summary?: string | null
  is_read?: boolean
  session_id?: number | null
  message_id?: number | null
  created_at?: string | null
  updated_at?: string | null
  completed_at?: string | null
}

/** PATCH /workspace/tasks/{id} 唯一允许的更新体：其余字段由后端 422 拒绝。 */
export interface TaskReadUpdate {
  is_read: boolean
}

export interface Conclusion {
  message_id: number | string
  summary: string
  likely_cause?: string | null
  confidence?: number | string | null
  confidence_label?: string | null
  /** 回答完整度（新字段）；旧 confidence* 仅作兼容回退 */
  completeness_level?: string | null
  completeness_label?: string | null
  completeness_basis?: string | null
  extraction_mode?: string | null
  extraction_notice?: string | null
  evidence_needed?: string[] | string | null
  next_steps?: string[]
  generated_at?: string | null
}

export type QuickActionType = 'checklist' | 'customer_reply' | 'knowledge_draft'

export interface QuickActionResult {
  action: QuickActionType
  title: string
  content: string
  requires_confirmation: boolean
  requires_admin: boolean
}

export interface EvidenceItem {
  kind: 'knowledge' | 'image' | 'log'
  title: string
  filename?: string | null
  excerpt?: string | null
  section?: string | null
  section_content?: string | null
  doc_id?: number | string | null
  num?: number | string | null
  available?: boolean
  relation?: string | null
  tips?: string | null
  images?: Array<{
    id: number | string
    url: string
    image_id?: number | string | null
    filename?: string | null
    name?: string | null
    region?: string | null
    description?: string | null
    note?: string | null
  }>
  /** 可选的稳定引用标识；旧后端只返回 doc_id/filename 时按内容生成稳定键 */
  ref_id?: string | number | null
  citation_id?: string | number | null
  evidence_id?: string | number | null
  image_id?: string | number | null
  region?: string | null
  description?: string | null
}

export interface EvidenceResult {
  message_id: number | string
  items: EvidenceItem[]
}

const ws = '/workspace'

function compactParams(params: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== ''))
}

export const workspaceApi = {
  listFavorites(params: FavoriteListParams = {}) {
    return client.get<FavoriteListResponse>(`${ws}/favorites`, {
      params: compactParams(params as Record<string, unknown>),
    })
  },
  createFavorite(data: FavoriteInput) {
    return client.post<WorkspaceFavorite>(`${ws}/favorites`, data)
  },
  updateFavorite(id: number, data: Partial<FavoriteInput>) {
    return client.patch<WorkspaceFavorite>(`${ws}/favorites/${id}`, data)
  },
  deleteFavorite(id: number) {
    return client.delete(`${ws}/favorites/${id}`)
  },
  /** version=snapshot 为原收藏快照（默认）；latest 由后端判断是否有更新，不可用时后端返回 404 */
  getFavoriteCitation(id: number, version: 'snapshot' | 'latest' = 'snapshot') {
    return client.get<FavoriteCitation>(`${ws}/favorites/${id}/citation`, { params: { version } })
  },
  listTasks(params: TaskListParams = {}) {
    return client.get<TaskListResponse>(`${ws}/tasks`, {
      params: compactParams(params as Record<string, unknown>),
    })
  },
  getTask(id: number) {
    return client.get<WorkspaceTask>(`${ws}/tasks/${id}`)
  },
  /** 只更新已读回执，且只发送 is_read 一个字段；调用方额外字段不会透传。 */
  updateTask(id: number, data: TaskReadUpdate) {
    return client.patch<WorkspaceTask>(`${ws}/tasks/${id}`, { is_read: data.is_read })
  },
  retryTask(id: number) {
    return client.post<WorkspaceTask>(`${ws}/tasks/${id}/retry`)
  },
  cancelTask(id: number) {
    return client.post<WorkspaceTask>(`${ws}/tasks/${id}/cancel`)
  },
  getConclusion(sessionId: number, messageId: number | string) {
    return client.get<Conclusion>(`${ws}/sessions/${sessionId}/messages/${messageId}/conclusion`)
  },
  regenerateConclusion(sessionId: number, messageId: number | string) {
    return client.post<Conclusion>(`${ws}/sessions/${sessionId}/messages/${messageId}/conclusion`)
  },
  runAction(sessionId: number, messageId: number | string, action: QuickActionType, question?: string) {
    return client.post<QuickActionResult>(`${ws}/sessions/${sessionId}/messages/${messageId}/actions`, {
      action,
      ...(question ? { question } : {}),
    })
  },
  getEvidence(sessionId: number, messageId: number | string) {
    return client.get<EvidenceResult>(`${ws}/sessions/${sessionId}/messages/${messageId}/evidence`)
  },
}
