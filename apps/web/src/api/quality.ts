import client from './client'

/** 黄金集样本（回归测试基准） */
export interface GoldenSample {
  id: number
  question: string
  /** 标准答案正文 —— 只有人能写；期望结论为 answered / partially_answered 时必须有 */
  expected_answer: string | null
  slots: Record<string, unknown> | null
  kb_expected: Array<{ doc_id?: number; section?: string; pk?: string }> | null
  log_expected: Record<string, unknown> | null
  expected_conclusion:
    | 'answered' | 'refused' | 'ask_slot' | 'time_mismatch' | 'no_kb_entry'
    | 'partially_answered'
    | string
  category: string | null
  device_model: string | null
  status: 'draft' | 'in_review' | 'approved' | 'rejected' | 'superseded' | 'needs_recheck' | string
  sample_version: number
  review_chain: string[]
  review_step: number
  next_reviewer: string | null
  submitted_by: number | null
  submitted_at: string | null
  approved_by: number | null
  approved_at: string | null
  trace_id: number | null
  replay_snapshot_ref: string | null
  note: string | null
  created_at: string | null
  updated_at: string | null
}

export interface SampleReviewItem {
  id: number
  sample_version: number
  actor_id: number | null
  actor_name: string | null
  role: string | null
  action: string
  reason: string | null
  created_at: string | null
}

export interface Paged<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  /** 列表快照时间（UTC ISO），与「运行监控」的快照时间同源同格式 */
  snapshot_at?: string | null
}

export interface RetrievalTrace {
  id: number
  session_id: number | null
  message_id: number | null
  log_id: number | null
  question: string
  kb_candidates: {
    candidates?: Array<Record<string, unknown>>
    clarification?: Array<Record<string, unknown>>
  } | null
  log_patterns: Record<string, unknown> | null
  log_blocks: Record<string, unknown> | null
  timings: Record<string, unknown> | null
  conclusion: string | null
  pipeline_version: string | null
  created_at: string | null
}

export async function listGoldenSamples(params: {
  status?: string
  category?: string
  device_model?: string
  /** 按问题文本模糊匹配 */
  keyword?: string
  mine?: boolean
  page?: number
  page_size?: number
}): Promise<Paged<GoldenSample>> {
  const { data } = await client.get('/quality/golden-samples', { params })
  return data
}

export async function listPendingSamples(params?: {
  page?: number
  page_size?: number
  /** 按问题文本模糊匹配 */
  keyword?: string
}): Promise<Paged<GoldenSample>> {
  const { data } = await client.get('/quality/golden-samples/pending', { params })
  return data
}

export async function createGoldenSample(payload: {
  question: string
  expected_answer?: string | null
  slots?: Record<string, unknown> | null
  kb_expected?: Array<{ doc_id?: number; section?: string; pk?: string }> | null
  log_expected?: Record<string, unknown> | null
  expected_conclusion?: string
  category?: string | null
  device_model?: string | null
  note?: string | null
  submit?: boolean
}): Promise<GoldenSample> {
  const { data } = await client.post('/quality/golden-samples', payload)
  return data
}

export async function updateGoldenSample(
  id: number,
  payload: {
    question?: string
    expected_answer?: string | null
    slots?: Record<string, unknown> | null
    kb_expected?: Array<{ doc_id?: number; section?: string; pk?: string }> | null
    log_expected?: Record<string, unknown> | null
    expected_conclusion?: string
    category?: string | null
    device_model?: string | null
    note?: string | null
  },
): Promise<GoldenSample> {
  const { data } = await client.put(`/quality/golden-samples/${id}`, payload)
  return data
}

export async function deleteGoldenSample(id: number): Promise<void> {
  await client.delete(`/quality/golden-samples/${id}`)
}

export async function reviewGoldenSample(
  id: number, approve: boolean, reason?: string,
): Promise<GoldenSample> {
  const { data } = await client.post(`/quality/golden-samples/${id}/review`, { approve, reason })
  return data
}

export async function confirmGoldenSample(id: number, reason?: string): Promise<GoldenSample> {
  const { data } = await client.post(`/quality/golden-samples/${id}/confirm`, { reason })
  return data
}

export async function supersedeGoldenSample(id: number, reason: string): Promise<GoldenSample> {
  const { data } = await client.post(`/quality/golden-samples/${id}/supersede`, { reason })
  return data
}

export async function listSampleReviews(id: number): Promise<{ items: SampleReviewItem[] }> {
  const { data } = await client.get(`/quality/golden-samples/${id}/reviews`)
  return data
}

export async function getRetrievalTrace(id: number): Promise<RetrievalTrace> {
  const { data } = await client.get(`/quality/traces/${id}`)
  return data
}

/* -------------------------------------------------------------------------
 * 出题辅助：槽位词表 / 校验 / 预填 / 批量导入
 * 口径全部来自后端 golden_sample_authoring，前端不再各写一套。
 * --------------------------------------------------------------------- */

export interface SlotVocabulary {
  keys: string[]
  labels: Record<string, string>
  cities: string[]
  phenomenons: string[]
  legacy_keys: Record<string, string>
  /** 受控业务域词表（与知识文档 category 共用一套口径） */
  categories: string[]
  /** 每个业务域收什么题 —— 只给词名出题人分不清「协议」和「苏标」 */
  category_descriptions: Record<string, string>
}

export interface PrefillCandidate {
  doc_id: number | null
  title: string | null
  section: string | null
  category: string | null
  doc_type: string | null
  score: number | null
  snippet: string
  has_profile: boolean
  log_keywords?: string[]
  log_patterns?: string[]
  negative_patterns?: string[]
}

export interface PrefillResult {
  slots: Record<string, unknown>
  missing: string[]
  complete: boolean
  labels: Record<string, string>
  candidates: PrefillCandidate[]
  derived: {
    category: string | null
    /** 类别是怎么来的：no_candidates / existing_sample / doc_title / 空串（没推断出） */
    category_source?: string
    device_model: string | null
    expected_conclusion: string
  }
  warnings: string[]
}

export interface ValidateIssue {
  level: 'blocking' | 'warning'
  field: string
  code: string
  message: string
  doc_id?: number
  available?: Array<{ section_key: string; title: string }>
  duplicate_sample_id?: number
  /** 现象词表外的说法：给出的近似词表项，点一下就替换 */
  suggested?: string[]
}

export interface ValidateResult {
  ok: boolean
  issues: ValidateIssue[]
  blocking_count: number
  warning_count: number
}

export async function getSlotVocabulary(): Promise<SlotVocabulary> {
  const { data } = await client.get('/quality/golden-samples/vocabulary')
  return data
}

/** 出题辅助：一句自然语言 → 预填草稿（槽位、候选章节、推断类别） */
export async function prefillGoldenSample(payload: {
  question: string
  expected_answer?: string | null
  has_attachment?: boolean
  limit?: number
}): Promise<PrefillResult> {
  const { data } = await client.post('/quality/golden-samples/prefill', payload)
  return data
}

/** 提交前校验：不落库，只回 blocking / warning 清单 */
export async function validateGoldenSample(payload: {
  question?: string
  expected_answer?: string | null
  slots?: Record<string, unknown> | null
  kb_expected?: Array<{ doc_id?: number; section?: string; pk?: string }> | null
  expected_conclusion?: string
  sample_id?: number | null
}): Promise<ValidateResult> {
  const { data } = await client.post('/quality/golden-samples/validate', payload)
  return data
}

export interface ImportRowResult {
  row: number
  question: string
  ok: boolean
  errors: string[]
  warnings: string[]
}

export interface ImportResult {
  format: string
  total: number
  valid: number
  invalid: number
  committed: boolean
  created: number
  sample_ids: number[]
  rows: ImportRowResult[]
  errors: Array<{ row: number; question?: string; message: string; field?: string | null; code?: string }>
}

/**
 * 批量导入（Markdown 表 / CSV / JSONL）。
 * `commit=false` 只预演：先看逐行清单，确认后才真正落库。
 */
export async function importGoldenSamples(
  file: File, options: { commit?: boolean; submit?: boolean } = {},
): Promise<ImportResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('commit', String(options.commit ?? false))
  form.append('submit', String(options.submit ?? true))
  const { data } = await client.post('/quality/golden-samples/import', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

export interface ImportTemplate {
  columns: string[]
  aliases: Record<string, string>
  markdown: string
  notes: string[]
}

export async function getImportTemplate(): Promise<ImportTemplate> {
  const { data } = await client.get('/quality/golden-samples/template')
  return data
}

/** 状态 → 中文标签与颜色 */
export function sampleStatusLabel(status: string): { text: string; type: string } {
  switch (status) {
    case 'draft': return { text: '草稿', type: 'info' }
    case 'in_review': return { text: '审核中', type: 'warning' }
    case 'approved': return { text: '已生效', type: 'success' }
    case 'rejected': return { text: '已驳回', type: 'danger' }
    case 'superseded': return { text: '已失效', type: 'info' }
    case 'needs_recheck': return { text: '待复核', type: 'warning' }
    default: return { text: status, type: 'info' }
  }
}

export function roleLabel(role: string | null): string {
  switch (role) {
    case 'admin': return '管理员'
    case 'developer': return '开发'
    case 'engineer': return '测试'
    case 'user': return '用户'
    default: return role || '—'
  }
}
