import client from './client'

/** 后台管理「日志」页：对话列表项 */
export interface AdminConversationItem {
  id: number
  user_id: number | null
  username: string
  title: string
  model: string
  is_deleted: boolean
  status: 'active' | 'deleted'
  status_label: string
  has_attachment: boolean
  message_count: number
  /** 该会话中「回答生成失败」的消息数（与左侧菜单角标同口径） */
  failed_message_count?: number
  last_active_at: string | null
  created_at: string | null
}

export interface AdminConversationAttachment {
  log_id: number
  filename: string
  size: number | null
  status: string
  created_at: string | null
}

export interface AdminConversationMessage {
  id: number
  role: string
  content: string
  sources: any[]
  thinking: any
  status: string
  error_message: string | null
  image_ids: number[]
  attachment_names: string[]
  attachment: AdminConversationAttachment | null
  created_at: string | null
}

export interface AdminConversationImage {
  id: number
  filename: string
  mime: string | null
  size_bytes: number | null
  status: string
  url: string
}

export interface AdminConversationDetail {
  session: AdminConversationItem
  messages: AdminConversationMessage[]
  images: AdminConversationImage[]
  hard_delete_allowed: boolean
}

export interface AdminConversationListParams {
  page?: number
  page_size?: number
  keyword?: string
  status?: 'active' | 'deleted'
  user_id?: number
}

export const adminConversationApi = {
  list(params?: AdminConversationListParams) {
    return client.get<{
      items: AdminConversationItem[]
      total: number
      page: number
      page_size: number
      /** 本次查询的数据快照时间（UTC ISO 串），与「运行监控」generated_at 同源同格式 */
      snapshot_at?: string | null
    }>('/admin/conversations', { params })
  },
  detail(sessionId: number) {
    return client.get<AdminConversationDetail>(`/admin/conversations/${sessionId}`)
  },
  remove(sessionId: number) {
    return client.delete(`/admin/conversations/${sessionId}`)
  },
  /** 取附件/图片二进制（经 axios 带 token），返回可直接下载的 blob URL */
  async fetchFileBlob(path: string): Promise<Blob> {
    const { data } = await client.get(path.replace(/^\/api\/v1/, ''), {
      responseType: 'blob',
      timeout: 120000,
    })
    return data as Blob
  },
}
