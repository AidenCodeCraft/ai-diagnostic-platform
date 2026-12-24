import client from './client'

/** 运营闭环漏斗环节 key */
export type OperationsFunnelKey =
  | 'sessions'
  | 'answers'
  | 'feedback'
  | 'negative'
  | 'pending'
  | 'golden'
  | 'regression'
  | (string & {})

export interface OperationsFunnelItem {
  key: OperationsFunnelKey
  label?: string
  /** 环节计数；后端正常返回 number，字段缺失时为 null（展示 —，不伪造 0） */
  count: number | null
}

/** 0-1 比率；null 表示该口径暂无可用分母 */
export interface OperationsRates {
  helpful_rate: number | null
  resolution_rate: number | null
  golden_pass_rate: number | null
  feedback_coverage: number | null
}

export interface OperationsFeedback {
  helpful: number
  not_helpful: number
  total: number
  helpful_rate: number | null
  pending_review: number
  open: number
  closed: number
  golden_converted: number
  withdrawn: number
}

export interface OperationsKnowledge {
  total: number
  active: number
  cited_docs: number
  uncited_docs: number
  zero_hit_questions: number
  /** 0-1 */
  zero_hit_rate: number | null
  needs_recheck: number
  verified: number
  unverified: number
  stale_unverified: number
}

export interface OperationsGolden {
  total: number
  approved: number
  draft: number
  in_review: number
  needs_recheck: number
  /** 0-1；null 表示暂无样本 */
  pass_rate: number | null
  last_run_at: string | null
  last_run_status: string | null
}

export interface OperationsModelRow {
  model: string
  sessions: number
  answers: number
  helpful: number
  not_helpful: number
  /** 0-1 评价口径（有帮助 ÷ 有效回答反馈），不是回答成功率 */
  helpful_rate: number | null
  tokens: number
  /** 估算费用；币种未约定时为空，展示端不带货币符号，仅显示「估算 + 数值」 */
  estimated_cost: number | null
  /** 可选：是否为 Mock 演示模型流量（不计入正式统计） */
  is_mock?: boolean
}

export interface OperationsDailyRow {
  date: string
  sessions: number
  answers: number
  helpful: number
  not_helpful: number
}

export type OperationsAlertSeverity = 'high' | 'medium' | 'low' | (string & {})

export interface OperationsAlert {
  key: string
  severity: OperationsAlertSeverity
  title: string
  hint: string
  count?: number | null
  route?: string
}

/** 可选扩展：Mock 演示模型流量提示（后端若返回则展示） */
export interface OperationsMockInfo {
  active?: boolean
  provider?: string | null
  model?: string | null
  sessions?: number
  cost?: number | null
  token?: number | null
  alert?: string | null
}

export interface OperationsOverview {
  generated_at: string | null
  window_days: number
  funnel: OperationsFunnelItem[]
  rates: OperationsRates
  feedback: OperationsFeedback
  knowledge: OperationsKnowledge
  golden: OperationsGolden
  models: OperationsModelRow[]
  daily: OperationsDailyRow[]
  alerts: OperationsAlert[]
  /** 可选扩展：仅当后端返回 mock 字段时存在 */
  mock?: OperationsMockInfo | null
}

/**
 * 运营闭环概览：`GET /admin/operations/overview?days=`
 * client 的 baseURL 已包含 `/api/v1`，这里直接用 `/admin/operations/overview`。
 */
export const operationsApi = {
  overview(days: number): Promise<OperationsOverview> {
    return client
      .get('/admin/operations/overview', { params: { days } })
      .then(res => res.data)
  },
}

/** 兼容具名函数风格的调用 / mock */
export function getOperationsOverview(days: number): Promise<OperationsOverview> {
  return operationsApi.overview(days)
}

export default operationsApi
