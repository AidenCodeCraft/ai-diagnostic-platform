import client from './client'

export interface KnowledgeImage {
  id: number
  doc_id?: number | null
  url: string
  caption?: string | null
  anchor?: string | null
  mime_type?: string
  width?: number | null
  height?: number | null
}

export interface KnowledgeIssue {
  code: string
  level: 'error' | 'warn'
  message: string
  section_key?: string
}

export interface FormatSection {
  section_key: string
  title: string
  level: number
  start_line: number
  end_line: number
  content: string
}

export interface KnowledgeTemplateSection {
  key: string
  title: string
  level: 'required' | 'recommended' | 'optional'
  aliases?: string[]
}

export interface KnowledgeTemplateInfo {
  doc_type: string
  name: string
  free_form: boolean
  skeleton: string
  guide: string
  example: string
  is_customized?: boolean
  sections: KnowledgeTemplateSection[]
}

export interface KnowledgeTemplateUpdate {
  name?: string
  guide?: string
  skeleton?: string
  example?: string
  sections?: Array<{ title: string; key?: string; level?: string }>
}

export interface FormatPreview {
  title: string
  doc_type: string | null
  normalized_content: string
  sections: FormatSection[]
  profile_draft: Record<string, any>
  features: Record<string, string>
  suggested_keywords: string[]
  notes: string[]
  issues: KnowledgeIssue[]
  quality_score: number
  status_hint: 'active' | 'draft'
  template: any
}

/**
 * 知识文档索引状态（M2）：
 * - pending   待索引（内容已入库，尚未完成向量索引）
 * - indexed   已生效（可被检索）
 * - failed    索引失败（index_error 为脱敏原因，可重试）
 * - null      历史/种子文档没有状态记录（不算失败，也不承诺可检索）
 */
export type KnowledgeIndexState = 'pending' | 'indexed' | 'failed'

export interface KnowledgeIndexStatus {
  index_state?: KnowledgeIndexState | string | null
  index_error?: string | null
  index_attempts?: number
  index_updated_at?: string | null
}

export interface KnowledgeDoc extends KnowledgeIndexStatus {
  id: number
  title: string
  content: string
  category: string | null
  doc_type: string
  status: string
  images?: KnowledgeImage[]
  quality_score?: number | null
  issues?: KnowledgeIssue[]
  suggested_keywords?: string[]
  created_at: string
}

/** 索引待办 / 失败条目（GET /knowledge/index-issues） */
export interface KnowledgeIndexIssue extends KnowledgeIndexStatus {
  doc_id: number
  title: string
  doc_type: string
  status?: string | null
}

export interface KnowledgeIndexIssuesResponse {
  items: KnowledgeIndexIssue[]
  total: number
  page: number
  page_size: number
  /** 全局计数，不受 state 过滤影响 */
  counts: { pending: number; failed: number; indexed: number }
}

/** 重试索引结果（POST /knowledge/{doc_id}/index/retry，同步返回最终状态） */
export interface KnowledgeIndexRetryResponse extends KnowledgeIndexStatus {
  ok: boolean
  doc_id: number
  index_state?: KnowledgeIndexState | string | null
  index_error?: string | null
  index_attempts?: number
  index_updated_at?: string | null
}

/** 取单篇知识文档（含索引状态字段 index_state / index_error / index_attempts / index_updated_at）。 */
export async function getKnowledgeIndex(docId: number): Promise<KnowledgeDoc> {
  const { data } = await client.get(`/knowledge/${docId}`)
  return data
}

/** 管理员索引待办/失败列表；state 省略时返回 pending + failed。 */
export async function listKnowledgeIndexIssues(params: {
  state?: 'failed' | 'pending'
  page?: number
  page_size?: number
} = {}): Promise<KnowledgeIndexIssuesResponse> {
  const { data } = await client.get('/knowledge/index-issues', { params })
  return data
}

/** 同步重试索引：HTTP 200 时仍需按返回的 ok / index_state 判断是否成功（失败时 ok=false, index_state='failed'）。 */
export async function retryKnowledgeIndex(docId: number): Promise<KnowledgeIndexRetryResponse> {
  const { data } = await client.post(`/knowledge/${docId}/index/retry`)
  return data
}

export const knowledgeApi = {
  create(data: { title: string; content: string; category?: string; doc_type?: string; source?: string; parent_id?: number }) {
    return client.post<KnowledgeDoc>('/knowledge', data)
  },
  list(params?: { page?: number; page_size?: number; category?: string; doc_type?: string; parent_id?: number; sort?: 'updated_asc' | 'updated_desc' }) {
    return client.get('/knowledge', { params })
  },
  get(id: number) {
    return client.get<KnowledgeDoc>(`/knowledge/${id}`)
  },
  update(id: number, data: Record<string, any>) {
    return client.put<KnowledgeDoc>(`/knowledge/${id}`, data)
  },
  delete(id: number) {
    return client.delete(`/knowledge/${id}`)
  },
  /** 搜索：title_only=true 时仅按文件名匹配（知识库搜索） */
  search(q: string, params?: { page?: number; page_size?: number; title_only?: boolean }) {
    return client.get('/knowledge/search', { params: { q, ...params } })
  },
  categories() {
    return client.get<string[]>('/knowledge/categories')
  },
  tree() {
    return client.get<{ tree: any[] }>('/knowledge/tree')
  },
  upload(formData: FormData) {
    return client.post('/knowledge/upload', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  /** 上传单张图片（编辑器插入用），返回 { id, url, ... } */
  uploadImage(formData: FormData) {
    return client.post<KnowledgeImage>('/knowledge/images', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  /** 逐图反馈：标记「不相关」以优化后续关联 */
  feedbackImage(imageId: number, feedback: 'irrelevant') {
    return client.post(`/knowledge/images/${imageId}/feedback`, { feedback })
  },
  /** 不落库：规范化 + 校验，返回「提交后格式」预览 */
  formatPreview(data: { content: string; doc_type?: string; title?: string }) {
    return client.post<FormatPreview>('/knowledge/format/preview', data)
  },
  /** 知识模板契约（含骨架 / 格式说明 / 示例） */
  templates() {
    return client.get<{ templates: KnowledgeTemplateInfo[] }>('/knowledge/templates')
  },
  /** 自定义格式说明（说明 / 结构项 / 骨架 / 示例） */
  updateTemplate(docType: string, data: KnowledgeTemplateUpdate) {
    return client.put<KnowledgeTemplateInfo>(`/knowledge/templates/${docType}`, data)
  },
  /** 恢复内置格式说明 */
  resetTemplate(docType: string) {
    return client.delete<KnowledgeTemplateInfo>(`/knowledge/templates/${docType}`)
  },
  /** AI 润色：按模板规范化内容（LLM 不可用时后端自动回退规则整理） */
  polish(data: { content: string; doc_type?: string; title?: string }, signal?: AbortSignal) {
    return client.post<FormatPreview & { polished_content: string; source: 'llm' | 'rule' }>(
      '/knowledge/polish', data, { timeout: 120000, signal },
    )
  },
  /** 仅润色选中文本片段（按格式说明优化表达，不套用模板分节） */
  polishSelection(data: { content: string; doc_type?: string; title?: string; section?: string }) {
    return client.post<{ polished_content: string; original: string; source: 'llm' | 'rule'; notes: string[] }>(
      '/knowledge/polish', { ...data, selection: true }, { timeout: 120000 },
    )
  },
}
