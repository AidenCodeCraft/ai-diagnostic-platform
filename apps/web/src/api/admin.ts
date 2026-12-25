import client from './client'
import type { UserInfo } from '@/stores/user'
import { filterPublicModels, filterPublicProviders } from '@/utils/publicModel'

export type { UserInfo }

export interface ModelOption {
  label: string
  value: string
  isDefault: boolean
  /** 以下为后端新元数据；旧响应兼容缺省 */
  is_mock?: boolean
  supports_vision?: boolean
  production_ready?: boolean
  context_window?: number | null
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

/** 权限模块元数据（后台侧栏三大分组） */
export interface PermissionModuleInfo {
  key: string
  label: string
  description: string
}

/** 权限动作元数据（增 / 删 / 改 / 查） */
export interface PermissionActionInfo {
  key: string
  label: string
  description: string
}

/** 权限摘要（用于「权限」列的展示与抽屉头部） */
export interface PermissionSummary {
  granted: number
  total: number
  added: number
  removed: number
  label: string
  customized: boolean
}

/** 单个用户的权限矩阵（GET /users/{id}/permissions） */
export interface UserPermissionMatrix {
  user_id: number
  username: string
  role: string
  modules: PermissionModuleInfo[]
  actions: PermissionActionInfo[]
  /** 该角色默认拥有的权限（全量 3×4 布尔网格，便于前端对比来源） */
  role_defaults: Record<string, Record<string, boolean>>
  /** 用户单独配置的增量（只含与角色默认不同的格子） */
  extra: Record<string, Record<string, boolean>>
  /** 合并后的最终生效权限 */
  effective: Record<string, Record<string, boolean>>
  summary: PermissionSummary
  /** 是否可编辑（开发者角色恒为 false） */
  editable: boolean
}

/** 管理员统计信息 */
export interface AdminStats {
  total_users: number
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
  async getAvailableModels() {
    const res = await client.get<{ models: ModelOption[] }>('/admin/config/llm/models')
    if (res?.data && Array.isArray(res.data.models)) {
      return { ...res, data: { ...res.data, models: filterPublicModels(res.data.models) } }
    }
    return res
  },

  /** 获取供应商及其可用模型清单（LLM 配置下拉数据源） */
  async getLLMProviders() {
    const res = await client.get<{ providers: LLMProviderInfo[] }>('/admin/config/llm/providers')
    if (res?.data && Array.isArray(res.data.providers)) {
      return { ...res, data: { ...res.data, providers: filterPublicProviders(res.data.providers) } }
    }
    return res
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
      /** 本次查询的快照时间（UTC ISO 串），前端统一按本地时区渲染 */
      snapshot_at?: string | null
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

  // ── 用户权限（角色默认 + 单用户额外配置） ──────────────────
  /** 读取某用户的权限矩阵（含角色默认、额外配置、最终生效与摘要） */
  getUserPermissions(userId: number) {
    return client.get<UserPermissionMatrix>(`/users/${userId}/permissions`)
  },

  /** 保存某用户的额外权限（只提交与角色默认不同的格子，后端会再折算一次） */
  saveUserPermissions(
    userId: number,
    permissions: Record<string, Record<string, boolean>>,
  ) {
    return client.put<UserPermissionMatrix>(`/users/${userId}/permissions`, { permissions })
  },
}
