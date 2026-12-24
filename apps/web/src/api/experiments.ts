import client from '@/api/client'

export type ExperimentStatus = 'pending' | 'running' | 'completed' | 'failed'

export interface GateCheck {
  key: string
  label: string
  actual: number | null
  threshold?: number | null
  op?: string
  status: 'pass' | 'fail' | 'insufficient_data' | 'pending'
  message?: string
}

export interface GateResult {
  status?: string
  passed: boolean | null
  evaluated_variant_id?: number | null
  model?: string | null
  provider?: string | null
  checks?: GateCheck[]
  failed_checks?: GateCheck[]
  passed_checks?: GateCheck[]
  insufficient_checks?: GateCheck[]
  fallback_to_default?: boolean
  fallback?: { to_default?: boolean; provider?: string | null; model?: string | null; source?: string } | null
  recommended_action?: string
  traffic_applied?: boolean
  reason?: string
}

export interface ExperimentVariant {
  id: number
  experiment_id: number
  label: string | null
  provider: string | null
  model: string
  prompt_version: string | null
  status: string
  completed_count: number
  passed_count: number
  failed_count: number
  error_count: number
  avg_latency_ms: number | null
  total_tokens: number | null
  estimated_cost: number | null
  metrics: Record<string, any> | null
  error_message: string | null
  started_at?: string | null
  finished_at?: string | null
  results?: Array<Record<string, any>>
}

export interface ModelExperiment {
  id: number
  name: string
  description: string | null
  scene: string
  scene_label?: string
  status: ExperimentStatus
  sample_ids: number[]
  total_samples: number
  traffic_ratio: number
  traffic_enabled: boolean
  /** 后端环境总开关 EXPERIMENT_TRAFFIC_ENABLED；缺省/未知一律按不可用处理。 */
  traffic_available?: boolean
  /** 若后端未返回该字段，由 traffic_state 推导，不单独视为可分流。 */
  traffic_effective?: boolean
  /** disabled | blocked | scheduled | active */
  traffic_state?: string | null
  traffic_blocked_reason?: string | null
  traffic_env_switch?: string
  traffic_integration?: string
  traffic_note?: string
  enabled_at: string | null
  stopped_at: string | null
  baseline_pass_rate: number | null
  min_pass_rate?: number
  max_failure_rate?: number
  max_p95_latency_ms?: number | null
  max_cost_per_sample?: number | null
  gate_passed: boolean | null
  gate_reason: string | null
  gate_result?: GateResult
  recommendation?: {
    variant_id: number
    model: string
    provider: string | null
    label: string | null
    prompt_version: string | null
    pass_rate: number | null
    avg_latency_ms: number | null
    reason: string
  } | null
  error_message: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  variants: ExperimentVariant[]
}

export interface ExperimentCreatePayload {
  name: string
  description?: string
  scene: string
  models: string[]
  sample_count: number
  traffic_ratio: number
  enabled_at?: string | null
  baseline_pass_rate?: number | null
  min_pass_rate?: number
  max_failure_rate?: number
  max_p95_latency_ms?: number | null
  max_cost_per_sample?: number | null
}

export async function listExperiments(status?: string): Promise<{ items: ModelExperiment[]; total: number }> {
  const { data } = await client.get('/admin/experiments', { params: status ? { status } : {} })
  return data
}

export async function createExperiment(payload: ExperimentCreatePayload): Promise<ModelExperiment> {
  const { data } = await client.post('/admin/experiments', payload)
  return data
}

export async function getExperiment(id: number): Promise<ModelExperiment> {
  const { data } = await client.get(`/admin/experiments/${id}`)
  return data
}

export async function runExperiment(id: number): Promise<ModelExperiment> {
  const { data } = await client.post(`/admin/experiments/${id}/run`, {})
  return data
}

export async function deleteExperiment(id: number): Promise<void> {
  await client.delete(`/admin/experiments/${id}`)
}

export async function setExperimentTraffic(id: number, enabled: boolean): Promise<ModelExperiment> {
  const { data } = await client.post(`/admin/experiments/${id}/traffic`, { enabled })
  return data
}

/* ---- 实验胜者采纳为默认模型路由 / 回滚 ---- */

export type AdoptionStatus = 'active' | 'superseded' | 'rolled_back'

export interface AdoptionPrevious {
  kind: 'baseline' | 'adoption'
  adoption_id?: number | null
  experiment_id?: number | null
  variant_id?: number | null
  provider?: string | null
  model?: string | null
  prompt_version?: string | null
  scene?: string | null
  /** 基线快照可能附带运行时来源说明（如 settings.LLM_PROVIDER）。 */
  source?: string | null
  [key: string]: unknown
}

export interface AdoptionOperator {
  id: number | null
  username: string | null
}

/** 版本化的默认模型路由采用记录（来自后端 model_routing_adoptions，不在前端本地生成）。 */
export interface RoutingAdoption {
  adoption_id: number
  version: number
  experiment_id: number
  experiment_name: string
  variant_id: number
  provider: string | null
  model: string
  prompt_version: string | null
  scene: string | null
  status: AdoptionStatus
  adopted_at: string
  adopted_by: AdoptionOperator | null
  note: string | null
  previous: AdoptionPrevious
  snapshot: Record<string, unknown>
  ended_at: string | null
  ended_by: AdoptionOperator | null
}

export interface AdoptableWinner {
  experiment_id: number
  name: string
  scene: string | null
  variant_id: number
  provider: string | null
  model: string
  prompt_version: string | null
  pass_rate: number | null
  avg_latency_ms: number | null
  is_active?: boolean
}

export interface RollbackView {
  available: boolean
  target: RoutingAdoption | null
  target_kind: 'adoption' | 'baseline' | null
}

export interface AdoptionTrafficInfo {
  available: boolean
  env_switch?: string
  reason?: string | null
}

export interface ExperimentAdoptionState {
  active: RoutingAdoption | null
  adoptable: AdoptableWinner[]
  rollback: RollbackView
  history: RoutingAdoption[]
  traffic: AdoptionTrafficInfo
}

export interface AdoptExperimentPayload {
  confirm: true
  variant_id?: number
  note?: string
}

export interface AdoptExperimentResult {
  adoption: RoutingAdoption
  active: RoutingAdoption | null
  unchanged: boolean
  message: string
}

export interface RestoredRouting {
  kind: 'adoption' | 'baseline'
  adoption_id?: number | null
  provider?: string | null
  model?: string | null
  scene?: string | null
}

export interface RollbackAdoptionResult {
  rolled_back: RoutingAdoption
  active: RoutingAdoption | null
  rollback: RollbackView
  restored: RestoredRouting
  message: string
}

/** 当前生效的默认采用版本、可采纳实验、回滚摘要与审计历史。 */
export async function getAdoptionState(): Promise<ExperimentAdoptionState> {
  const { data } = await client.get('/admin/experiments/adoptions/current')
  return data
}

/**
 * 显式采纳实验胜者为默认模型路由。confirm 必须是字面量 true；
 * 只影响默认聊天路由，不会自动开启线上实验流量。
 */
export async function adoptExperimentWinner(
  experimentId: number,
  payload: AdoptExperimentPayload,
): Promise<AdoptExperimentResult> {
  const { data } = await client.post(`/admin/experiments/${experimentId}/adopt`, payload)
  return data
}

/** 一键回滚当前 active 采用版本到上一个 active 默认（历史版本或基线）。 */
export async function rollbackAdoption(): Promise<RollbackAdoptionResult> {
  const { data } = await client.post('/admin/experiments/adoptions/rollback', {})
  return data
}
