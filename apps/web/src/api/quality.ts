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
  /** 创建人用户名（由后端按 submitted_by 关联 users.username 填充） */
  creator: string | null
  submitted_at: string | null
  approved_by: number | null
  approved_at: string | null
  trace_id: number | null
  replay_snapshot_ref: string | null
  /** 三版本溯源：区分「代码退化」与「知识库被改」的唯一依据 */
  pipeline_version: string | null
  kb_version: string | null
  prompt_version: string | null
  note: string | null
  created_at: string | null
  updated_at: string | null
  /** 来源反馈（可选：后端返回时展示；未返回时由审核页转样本时带来的 query 上下文兼容） */
  source_type?: string | null
  source_feedback_id?: number | null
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

/** 按样本 ID 取单条详情（用于从反馈页跳转后定位样本，不依赖当前列表分页） */
export async function getGoldenSample(id: number): Promise<GoldenSample> {
  const { data } = await client.get(`/quality/golden-samples/${id}`)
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

// ---------------------------------------------------------------------------
// 体检数字 / 证据快照 / 回归门禁
// ---------------------------------------------------------------------------

/** 黄金集体检：训练与回归到底「还差什么」一屏可见 */
export interface GoldenStats {
  total: number
  approved: number
  by_status: Record<string, number>
  by_conclusion: Record<string, number>
  by_category: Record<string, number>
  coverage: {
    expected_answer: number
    slots: number
    device_model: number
    trace_id: number
    replay_snapshot_ref: number
    pipeline_version: number
    kb_version: number
    prompt_version: number
  }
  targets: { with_answer: number; time_mismatch: number }
  missing_conclusions: string[]
}

export async function getGoldenStats(): Promise<GoldenStats> {
  const { data } = await client.get('/quality/golden-samples/stats')
  return data
}

/**
 * 导出下载：走后端鉴权接口并接收 Blob。
 * 不能使用 window.open/open 纯 URL，因为 JWT 只在 axios 拦截器中附加。
 */
export interface GoldenExportOptions {
  /** 与当前列表相同的筛选；不传保持旧导出默认。 */
  status?: string
  category?: string
  device_model?: string
  source_type?: string
  keyword?: string
  mine?: boolean
  pending_for_me?: boolean
  /** 明确导出集合时使用；后端不接受超长 URL 的 ids。 */
  sample_ids?: number[] | string
  sample_size?: number
  seed?: number
  include_trace?: boolean
  include_review_chain?: boolean
}

export async function exportGoldenSamples(
  format: 'jsonl' | 'json' | 'csv' | 'md',
  includeAnswer = true,
  options: GoldenExportOptions = {},
): Promise<Blob> {
  const params: Record<string, unknown> = { format, include_answer: includeAnswer }
  // 只有调用方给出范围参数才扩展；保持旧调用的请求形状与既有单测兼容。
  for (const [key, value] of Object.entries(options)) {
    if (value === undefined || value === null || value === '') continue
    params[key] = Array.isArray(value) ? value.join(',') : value
  }
  const { data } = await client.get('/quality/golden-samples/export', {
    params,
    responseType: 'blob',
  })
  return data as Blob
}

export interface ReplaySnapshot {
  schema: string
  captured_at: string
  sample_id: number | null
  trace_id: number | null
  question: string | null
  slots: Record<string, unknown> | null
  kb_expected: unknown
  kb_evidence: Array<{
    doc_id: number
    doc_title: string
    doc_category: string | null
    doc_updated_at: string | null
    section: string | null
    section_key: string | null
    section_title: string | null
    text: string
  }>
  retrieval: Record<string, unknown> | null
  log_evidence: {
    status: string
    log_id?: number
    filename?: string
    total_lines?: number
    slices?: Array<{ line_start: number; line_end: number; text: string }>
    error?: string
  } | null
}

export async function getSampleSnapshot(id: number): Promise<{ reference: string; snapshot: ReplaySnapshot }> {
  const { data } = await client.get(`/quality/golden-samples/${id}/snapshot`)
  return data
}

export async function captureSampleSnapshot(id: number): Promise<{ reference: string }> {
  const { data } = await client.post(`/quality/golden-samples/${id}/snapshot`)
  return data
}

/** 回归记录 —— 「上周 recall@5 是多少」可查，而不是只留在 CI 日志里 */
export interface RegressionRun {
  id: number
  run_id: string
  commit_sha: string | null
  triggered_by: string
  golden_version: string | null
  pipeline_version: string | null
  kb_version: string | null
  total_samples: number
  passed: number
  failed: number
  metrics: Record<string, number | null>
  status: string
  failure_detail: Array<Record<string, unknown>> | null
  report_ref: string | null
  started_at: string | null
  finished_at: string | null
}

export async function listRegressionRuns(params: { status?: string; limit?: number; page?: number } = {}) {
  const { data } = await client.get('/quality/regression-runs', { params })
  return data as { items: RegressionRun[]; total: number; page: number; page_size: number }
}

export async function getRegressionGate(): Promise<{
  latest: RegressionRun[]
  last_status: string | null
  consecutive_failures: number
  total: number
  gates: Record<string, number>
}> {
  const { data } = await client.get('/quality/regression-runs/gate')
  return data
}
