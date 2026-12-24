import client from '@/api/client'

export interface FailureOption {
  code: string
  label: string
}

export interface RegressionFailureCase {
  id: number
  run_id: string
  sample_id: number | null
  stage: string
  question: string | null
  expected: string | null
  actual: string | null
  trace_id: number | null
  model: string | null
  provider: string | null
  pipeline_version: string | null
  kb_version: string | null
  prompt_version: string | null
  hit_knowledge: unknown
  cause_code: string | null
  cause_label?: string | null
  cause_note: string | null
  status: string
  status_label?: string | null
  assigned_to: number | null
  rerun_run_id: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface RegressionFailureDetail extends RegressionFailureCase {
  sample?: Record<string, any> | null
  trace?: Record<string, any> | null
  session?: { id: number; model?: string | null; title?: string | null } | null
  run?: Record<string, any> | null
  expected_answer?: string | null
  expected_conclusion?: string | null
  actual_answer?: string | null
  actual_conclusion?: string | null
}

export interface FailureCaseList {
  items: RegressionFailureCase[]
  total: number
  page: number
  page_size: number
}

export async function listRegressionFailures(params: {
  run_id?: string
  status?: string
  cause_code?: string
  stage?: string
  page?: number
  page_size?: number
} = {}): Promise<FailureCaseList> {
  const { data } = await client.get('/admin/regression-failures', { params })
  return data
}

export async function getRegressionFailureOptions(): Promise<{
  cause_codes: FailureOption[]
  statuses: FailureOption[]
}> {
  const { data } = await client.get('/admin/regression-failures/options')
  return data
}

export async function getRegressionFailure(id: number): Promise<RegressionFailureDetail> {
  const { data } = await client.get(`/admin/regression-failures/${id}`)
  return data
}

export async function updateRegressionFailure(
  id: number,
  payload: { cause_code?: string | null; note?: string | null; assigned_to?: number | null; status?: string },
): Promise<RegressionFailureDetail> {
  const { data } = await client.patch(`/admin/regression-failures/${id}`, payload)
  return data
}

export interface RerunResponse {
  implemented: boolean
  executed: boolean
  status: string
  message: string
  rerun_run_id: string
  regression_run_id?: number
  requested_case_ids?: number[]
  requested_sample_ids?: number[]
}

export async function requestFailureRerun(ids: number[]): Promise<RerunResponse> {
  const { data } = await client.post('/admin/regression-failures/rerun', { ids })
  return data
}
