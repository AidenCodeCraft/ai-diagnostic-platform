import client from './client'

/**
 * 用户反馈闭环运营接口封装（聚类看板 / 处置工作流 / 转黄金样本）。
 *
 * 与 `feedback.ts` 分开维护：审核通过、驳回、编辑等既有链路继续走 feedback.ts，
 * 这里只承载 PM-O5 新增的运营闭环接口，避免两条改造线互相覆盖。
 */

export type ProcessStatus = 'open' | 'triaged' | 'planned' | 'verifying' | 'ignored' | 'closed'

/**
 * 问题处理（处置流程）状态中文映射 —— 与知识入库 status 完全独立，后端状态机不变。
 * 后端 triaged / planned 两个中间态统一呈现为「处理中」；ignored 仍是独立的「暂不处理」。
 */
export const PROCESS_STATUS_LABELS: Record<string, string> = {
  open: '待分配',
  triaged: '处理中',
  planned: '处理中',
  verifying: '验证中',
  ignored: '暂不处理',
  closed: '已关闭',
}

/**
 * 下拉选项：open / verifying / ignored / closed 直接复用展示名；
 * triaged 与 planned 同为「处理中」，在选项目标里补充阶段括注，避免两个选项完全同名而无法区分。
 */
export const PROCESS_STATUS_OPTIONS: Array<{ value: ProcessStatus; label: string }> = [
  { value: 'open', label: PROCESS_STATUS_LABELS.open },
  { value: 'triaged', label: `${PROCESS_STATUS_LABELS.triaged}（已分类）` },
  { value: 'planned', label: `${PROCESS_STATUS_LABELS.planned}（已计划）` },
  { value: 'verifying', label: PROCESS_STATUS_LABELS.verifying },
  { value: 'ignored', label: PROCESS_STATUS_LABELS.ignored },
  { value: 'closed', label: PROCESS_STATUS_LABELS.closed },
]

/** 状态色调：保留紫（待分配）/ 黄（处理中、验证中）/ 绿（已关闭）映射，暂不处理为中性灰。 */
export type ProcessStatusTone = 'purple' | 'yellow' | 'green' | 'gray'

export const PROCESS_STATUS_TONES: Record<string, ProcessStatusTone> = {
  open: 'purple',
  triaged: 'yellow',
  planned: 'yellow',
  verifying: 'yellow',
  ignored: 'gray',
  closed: 'green',
}

/** 处置类型选项（前端可选项，提交值为原始字符串，便于后端留痕与统计）。 */
export const RESOLUTION_TYPE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'knowledge_updated', label: '知识已更新' },
  { value: 'model_updated', label: '模型已更新' },
  { value: 'golden_sample_added', label: '已转黄金样本' },
  { value: 'golden_sample_created', label: '已生成黄金样本' },
  { value: 'prompt_fixed', label: '提示词已修复' },
  { value: 'product_fix', label: '产品缺陷修复' },
  { value: 'regression_passed', label: '样本回归通过（确定性重放）' },
  { value: 'not_a_bug', label: '非缺陷' },
  { value: 'duplicated', label: '重复反馈' },
  { value: 'other', label: '其他' },
]

/** 聚类接口的可选影响面字段（后端逐步返回；缺失时前端显示 —，不伪造 0）。 */
export interface ClusterImpactFields {
  impact_messages?: number | null
  impact_message_count?: number | null
  /** 后端早期聚类实现使用的字段名；保留兼容，优先级低于 impact_messages。 */
  affected_messages?: number | null
  message_count?: number | null
  delta_7d?: number | null
  delta_7d_pct?: number | null
}

export interface FeedbackCluster extends ClusterImpactFields {
  type_code: string
  type_label: string
  count: number
  pending: number
  approved: number
  rejected: number
  open: number
  closed: number
}

export interface FeedbackModelBucket extends ClusterImpactFields {
  model: string | null
  count: number
  pending: number
}

export interface FeedbackProcessBucket {
  status: string
  count: number
}

export interface FeedbackAgingBucket {
  key: string
  label: string
  count: number
}

export interface FeedbackClusters {
  window_days: number
  since: string
  total: number
  negative_total: number
  clusters: FeedbackCluster[]
  by_model: FeedbackModelBucket[]
  by_process_status: FeedbackProcessBucket[]
  aging: FeedbackAgingBucket[]
  golden_linked: number
}

/** 反馈闭环新字段（审核列表 / 详情返回项上可选携带）。 */
export interface FeedbackLoopFields {
  source: string | null
  /** 反馈真实来源（answer / platform）；列表历史 source 字段固定为 feedback。 */
  feedback_source?: string | null
  is_active: boolean | null
  answer_version: number | null
  model: string | null
  process_status: ProcessStatus | string | null
  assigned_to: number | null
  resolution_type: string | null
  resolution_note: string | null
  /** 仅样本级测试装置的真实范围；不代表原回答的生产模型/配置已验证。 */
  regression_evidence?: RegressionEvidence | null
  golden_sample_id: number | null
  resolved_at: string | null
  receipt_no: string | null
  age_days: number | null
  golden_sample_status: string | null
}

export interface RegressionEvidence {
  run_id: string
  sample_id: number
  sample_version: number
  scope: string
  tested_config: Record<string, unknown>
  original_answer_config_verified: boolean
}

export interface WorkflowPayload {
  process_status?: ProcessStatus | string
  assigned_to?: number | null
  resolution_type?: string | null
  resolution_note?: string | null
}

export interface GoldenSamplePayload {
  expected_answer?: string
  category?: string
  device_model?: string
}

export interface GoldenSampleBrief {
  id: number
  question: string
  status: string
  sample_version: number
  source_type: string
  source_feedback_id: number | null
}

/**
 * PATCH 处置工作流。后端契约建议返回更新后的反馈项，但实际可能包在
 * `item` / `feedback` 中，或只返回 `{ ok: true }`；调用方按兼容形状读取。
 */
export interface WorkflowResponse {
  ok?: boolean
  item?: Record<string, unknown>
  feedback?: Record<string, unknown>
  detail?: string
  message?: string
  [key: string]: unknown
}

export interface GoldenSampleConvertResponse {
  ok: boolean
  created: boolean
  sample: GoldenSampleBrief
  feedback?: Record<string, unknown>
  detail?: string
  message?: string
}

/**
 * 可指派的反馈负责人（仅启用中的管理员 / 工程师 / 开发者，不含普通用户与禁用账号）。
 * P2-M5: GET /admin/feedbacks/assignees?query=&limit=
 */
export interface FeedbackAssignee {
  id: number
  username: string | null
  /** 后端当前回退为 username（User 模型无独立显示名列）。 */
  display_name: string
  role: string
  role_label: string
  /** 该负责人名下未关闭（未关闭/不忽略且未撤回）的无帮助反馈数。 */
  open_feedback_count: number
}

export interface FeedbackAssigneeListResponse {
  items: FeedbackAssignee[]
  total: number
}

/** 反馈聚类与处置时效（仅来源为 answer 的回答反馈）。 */
export async function getFeedbackClusters(params: {
  days?: number
  source?: string
} = {}): Promise<FeedbackClusters> {
  const { data } = await client.get('/admin/feedbacks/clusters', {
    params: { days: params.days ?? 30, source: params.source ?? 'answer' },
  })
  return data
}

/** 更新单条反馈的处置流程（process_status / assigned_to / resolution_type / resolution_note）。 */
export async function updateFeedbackWorkflow(
  itemId: string,
  payload: WorkflowPayload,
): Promise<WorkflowResponse> {
  const { data } = await client.patch(`/admin/feedbacks/${itemId}/workflow`, payload)
  return data
}

/** 将「无帮助」反馈一键转为黄金样本草稿（问题由后端取当前反馈的 question）。 */
export async function createGoldenSampleFromFeedback(
  itemId: string,
  payload: GoldenSamplePayload,
): Promise<GoldenSampleConvertResponse> {
  const { data } = await client.post(`/admin/feedbacks/${itemId}/golden-sample`, payload)
  return data
}

/** 搜索可指派的反馈负责人：query 匹配 username / 显示名 / email（后端 contains）。 */
export async function listFeedbackAssignees(
  query?: string,
  limit = 50,
): Promise<FeedbackAssigneeListResponse> {
  const params: Record<string, string | number> = { limit }
  const keyword = query?.trim()
  if (keyword) params.query = keyword
  const { data } = await client.get('/admin/feedbacks/assignees', { params })
  return data
}
