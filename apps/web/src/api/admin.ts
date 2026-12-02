import client from './client'
import type { UserInfo } from '@/stores/user'

export type { UserInfo }

export interface ModelOption {
  label: string
  value: string
  isDefault: boolean
}

/** 供应商可选模型（后台管理 → LLM 配置下拉建议） */
export interface ProviderModelItem {
  value: string
  label: string
  recommended?: boolean
}

/** 供应商条目 */
export interface LLMProviderInfo {
  value: string
  label: string
  base_url: string
  models: ProviderModelItem[]
}

/** 系统参数（后台管理 → 系统配置 → 系统参数） */
export interface SystemConfig {
  max_upload_mb: number
  timeout_seconds: number
  log_retention_days: number
  /** 允许多对话并行提问 */
  parallel_chat_enabled: boolean
  /** 单用户最大并行提问对话数 */
  max_parallel_chats: number
  /** 最大同时在线人数（全系统并发提问上限，0 = 不限制） */
  max_online_users: number
  /** 是否允许后台管理「日志」页物理删除对话（默认 false，仅置为已弃用） */
  allow_session_hard_delete: boolean
  /** token 输入估算单价（元 / 百万 token），仅用于运行监控费用估算 */
  token_price_input_per_million: number
  /** token 输出估算单价（元 / 百万 token） */
  token_price_output_per_million: number
}

/** 用户列表响应（匹配后端 UserListResponse） */
export interface UserListResponse {
  items: UserInfo[]
  total: number
  page: number
  page_size: number
}

/** 创建用户参数 */
export interface CreateUserParams {
  username: string
  password: string
  role: string
  organization?: string
  is_active: boolean
}

/** 更新用户参数 */
export interface UpdateUserParams {
  role?: string
  is_active?: boolean
  organization?: string | null
  password?: string
}

/** 管理员统计信息 */
export interface AdminStats {
  total_users: number
  total_projects: number
  total_logs: number
  total_analyses: number
  total_knowledge: number
  total_sessions?: number
  total_messages?: number
  analysis_completed: number
  analysis_failed: number
  analysis_success_rate?: number
  analysis_trend: Array<{ date: string; count: number }>
  total_log_size_bytes: number
  total_log_size_mb?: number
  active_users_30d?: number
  knowledge_by_category?: Array<{ category: string; count: number }>
}

/** 管理员统计信息（从后端 /admin/stats 返回） */
export interface AdminStatsResponse extends AdminStats {}

/** 组织 */
export interface OrganizationInfo {
  id: number
  name: string
  owner_id?: number | null
  created_at?: string | null
}

/** 组织成员 */
export interface OrganizationMemberInfo {
  id: number
  organization_id: number
  user_id: number
  role: string
  joined_at?: string | null
}

/** 项目 */
export interface ProjectInfo {
  id: number
  name: string
  chip?: string | null
  firmware?: string | null
  device_type?: string | null
  description?: string | null
  owner_id?: number | null
  created_at?: string | null
  updated_at?: string | null
}

/** 后台管理操作审计记录 */
export interface AdminAuditLog {
  id: number
  operator_id?: number | null
  operator_name?: string | null
  action: string
  target_type?: string | null
  target_id?: string | null
  detail?: string | null
  result: string
  ip?: string | null
  created_at?: string | null
}

export const adminApi = {
  // ── 模型配置 ──────────────────────────────────────────────
  /** 获取可用模型列表（用于对话界面选择器） */
  getAvailableModels() {
    return client.get<{ models: ModelOption[] }>('/admin/config/llm/models')
  },

  /** 获取供应商及其可用模型清单（LLM 配置下拉数据源） */
  getLLMProviders() {
    return client.get<{ providers: LLMProviderInfo[] }>('/admin/config/llm/providers')
  },

  /** 获取完整的 LLM 配置 */
  getLLMConfig() {
    return client.get('/admin/config/llm')
  },

  /** 保存 LLM 配置 */
  saveLLMConfig(config: any) {
    return client.put('/admin/config/llm', config)
  },

  // ── 系统统计 ──────────────────────────────────────────────
  /** 获取系统统计信息 */
  getStats() {
    return client.get<AdminStatsResponse>('/admin/stats')
  },

  // ── 操作审计 ──────────────────────────────────────────────
  /** 查询后台管理操作记录 */
  listAuditLogs(params?: {
    page?: number
    page_size?: number
    action?: string
    operator?: string
    result?: string
  }) {
    return client.get<{
      items: AdminAuditLog[]
      total: number
      page: number
      page_size: number
    }>('/admin/audit-logs', { params })
  },

  // ── 系统参数 ──────────────────────────────────────────────
  /** 获取系统参数配置 */
  getSystemConfig() {
    return client.get<SystemConfig>('/admin/config/system')
  },

  /** 保存系统参数配置 */
  saveSystemConfig(config: SystemConfig) {
    return client.put('/admin/config/system', config)
  },

  // ── 组织管理 ──────────────────────────────────────────────
  listOrganizations() {
    return client.get<OrganizationInfo[]>('/organizations')
  },

  createOrganization(data: { name: string; owner_id: number }) {
    return client.post<OrganizationInfo>('/organizations', data)
  },

  listOrganizationMembers(orgId: number) {
    return client.get<OrganizationMemberInfo[]>(`/organizations/${orgId}/members`)
  },

  addOrganizationMember(orgId: number, data: { user_id: number; role?: string }) {
    return client.post<OrganizationMemberInfo>(`/organizations/${orgId}/members`, data)
  },

  // ── 项目管理 ──────────────────────────────────────────────
  listProjects(params?: { page?: number; page_size?: number }) {
    return client.get<{ items: ProjectInfo[]; total: number; page: number; page_size: number }>(
      '/projects', { params },
    )
  },

  createProject(data: {
    name: string
    chip?: string
    firmware?: string
    device_type?: string
    description?: string
  }) {
    return client.post<ProjectInfo>('/projects', data)
  },

  updateProject(projectId: number, data: {
    name?: string
    chip?: string
    firmware?: string
    device_type?: string
    description?: string
  }) {
    return client.put<ProjectInfo>(`/projects/${projectId}`, data)
  },

  deleteProject(projectId: number) {
    return client.delete(`/projects/${projectId}`)
  },

  // ── 用户管理 ──────────────────────────────────────────────
  /** 获取用户列表（支持分页、搜索、筛选） */
  listUsers(params?: {
    page?: number
    page_size?: number
    search?: string
    role?: string
    is_active?: boolean
  }) {
    return client.get<UserListResponse>('/users', { params })
  },

  /** 创建新用户 */
  createUser(data: CreateUserParams) {
    return client.post<UserInfo>('/users', data)
  },

  /** 更新用户信息 */
  updateUser(userId: number, data: UpdateUserParams) {
    return client.put<UserInfo>(`/users/${userId}`, data)
  },

  /** 删除用户 */
  deleteUser(userId: number) {
    return client.delete(`/users/${userId}`)
  },
}
