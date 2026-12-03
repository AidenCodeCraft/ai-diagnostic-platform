import client from './client'

/** 预处理链阶段状态计数 */
export interface IngestStageStat {
  [status: string]: number
}

/** 状态构成条的一项 */
export interface IngestStatusSlice {
  status: string
  label: string
  count: number
  share: number | null
}

/** 阶段明细（含失败率与耗时） */
export interface IngestStageDetail {
  stage: string
  label: string
  total: number
  succeeded: number
  failed: number
  running: number
  pending: number
  skipped: number
  failure_rate: number | null
  avg_duration_seconds: number | null
  p95_duration_seconds: number | null
}

/** 失败任务（带日志文件名、阶段中文名、尝试次数） */
export interface IngestFailedTask {
  task_id: string
  log_id?: number | null
  log_filename?: string | null
  stage: string
  stage_label?: string
  error: string
  attempts?: number
  max_attempts?: number
  updated_at?: string | null
}

export interface IngestStats {
  total: number
  by_status: Record<string, number>
  by_stage: Record<string, IngestStageStat>
  status_breakdown?: IngestStatusSlice[]
  stage_details?: IngestStageDetail[]
  failed: IngestFailedTask[]
  failed_total?: number
  failed_limit?: number
  failed_truncated?: boolean
  failed_max_attempts?: number
  running_oldest_seconds: number | null
  /** 全部成功任务的平均耗时（秒），失败/运行中不计入 */
  avg_duration_seconds?: number | null
  healthy: boolean
  trend?: Array<{ bucket: string; total: number; failed: number }>
  trend_granularity?: string
}

/** 检索结论分布的一项 */
export interface RetrievalConclusionRow {
  conclusion: string
  label: string
  count: number
  share: number | null
  ineffective?: boolean
}

export interface RetrievalStats {
  window_hours: number
  count: number
  sampled?: boolean
  sample_limit?: number
  zero_hit_count?: number
  zero_hit_rate: number | null
  ineffective_rate?: number | null
  latency_ms: {
    p50: number | null
    p95: number | null
    p99?: number | null
    max: number | null
  }
  timings_ms?: Record<string, number | null>
  conclusions: Record<string, number>
  conclusion_breakdown?: RetrievalConclusionRow[]
  zero_hit_samples?: Array<{
    id: number
    question: string
    conclusion: string
    created_at: string | null
  }>
  trend?: Array<{
    bucket: string
    count: number
    zero_hits: number
    zero_hit_rate: number | null
    p95: number | null
  }>
  trend_granularity?: string
}

export interface VectorHealth {
  embedding_provider?: string
  embedding_dimension?: number
  is_semantic?: boolean
  collection?: string
  milvus_available?: boolean
  schema_error?: string | null
  entities?: number | null
  error?: string
}

/** 识别路径明细（含费用与占比） */
export interface ImagePathDetail {
  path: string
  label: string
  count: number
  tokens: number
  avg_tokens: number | null
  cost_yuan: number
  cost_share: number | null
}

export interface ImageCostStats {
  window_hours: number
  images: number
  by_status: Record<string, number>
  by_path: Record<string, number>
  success_rate?: number | null
  failed_images?: number
  cached_reuses?: number
  cache_reuse_rate?: number | null
  ocr_pages: number
  vision_input_tokens: number
  vision_output_tokens: number
  estimated_cost_yuan: number
  avg_cost_yuan?: number | null
  avg_tokens_per_image?: number | null
  path_details?: ImagePathDetail[]
  accounts?: Array<{
    user_id: number | null
    username: string
    images: number
    tokens: number
    cost_yuan: number
  }>
  daily_trend?: Array<{ bucket: string; images: number; cost_yuan: number }>
  trend_granularity?: string
  unit_prices: Record<string, number>
}

/** 某个消耗位置（scene）的 token 分布 */
export interface TokenSceneStat {
  scene: string
  label: string
  prompt_tokens?: number
  completion_tokens?: number
  tokens: number
  calls: number
  cost_yuan?: number
  share?: number | null
}

/** 账号维度的 token 消耗 */
export interface TokenAccountStat {
  user_id: number | null
  username: string
  tokens: number
  prompt_tokens?: number
  completion_tokens?: number
  calls: number
  cost_yuan?: number
  scenes: TokenSceneStat[]
}

export interface TokenUsageStats {
  window_hours: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  cached_tokens?: number
  cache_hit_rate?: number | null
  calls: number
  estimated_calls: number
  estimated_share?: number | null
  estimated_cost_yuan?: number
  avg_cost_yuan?: number | null
  avg_tokens_per_call?: number | null
  account_total?: number
  account_limit?: number
  account_truncated?: boolean
  scene_total?: number
  scene_limit?: number
  scene_truncated?: boolean
  accounts: TokenAccountStat[]
  scenes: TokenSceneStat[]
  /** 供应商分布（后端字段名沿用 models，实际记账的是 provider 名） */
  providers?: Array<{
    provider: string
    provider_label: string
    tokens: number
    calls: number
    /** 费用（按自动匹配的单价估算） */
    cost_yuan?: number
    share: number | null
    /** 该供应商实际用到的单价与来源（catalog / fallback / default） */
    pricing?: {
      model_key?: string | null
      input_per_million?: number
      output_per_million?: number
      cached_input_per_million?: number | null
      source?: string
    }
  }>
  models?: Array<{ model: string; tokens: number; calls: number }>
  sessions?: Array<{
    session_id: number | null
    user_id?: number | null
    username?: string
    tokens: number
    calls: number
    cost_yuan: number
    /** 该会话最近一次消耗的时间（ISO 串） */
    last_used_at?: string | null
  }>
  session_limit?: number
  trend?: Array<{ bucket: string; tokens: number; calls: number; cost_yuan: number }>
  trend_granularity?: string
  unit_prices?: { input_per_million: number; output_per_million: number }
  /** 单价模式：auto 按供应商+模型自动匹配目录，manual 一律用手工单价 */
  price_mode?: string
  /** 内置价格目录快照 */
  price_catalog?: TokenPriceCatalogEntry[]
  /** 各供应商实际使用的单价来源 */
  price_sources?: Record<string, string>
  generated_at: string
}

/** 内置价格目录的一条（元 / 百万 token） */
export interface TokenPriceCatalogEntry {
  model_key: string
  provider?: string | null
  label?: string | null
  aliases?: string[]
  input_per_million: number
  cached_input_per_million?: number | null
  output_per_million: number
  off_peak_input_per_million?: number | null
  off_peak_output_per_million?: number | null
}

/** token 单价目录与规则说明（GET /admin/config/token-pricing） */
export interface TokenPricingInfo {
  mode: string
  peak_windows: string[]
  peak_rule: string
  catalog: TokenPriceCatalogEntry[]
  sources: Record<string, string>
  notes: Record<string, string>
}

export interface PipelineHealth {
  ingest: IngestStats
  retrieval: RetrievalStats
  vector: VectorHealth
  image_cost: ImageCostStats
  token_usage?: TokenUsageStats
  generated_at: string
}

/** 下钻分页的通用形态 */
export interface PagedResult<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

/** 提问样本（结论分支 / 零命中下钻） */
export interface PipelineQuestionSample {
  id: number
  session_id?: number | null
  log_id?: number | null
  question: string
  conclusion: string
  conclusion_label: string
  zero_hit: boolean
  candidate_count: number
  latency_ms: number | null
  created_at: string | null
}

export const pipelineApi = {
  /** 运行快照：预处理链 + 检索质量 + 向量库 + 截图识别成本 + token 消耗 */
  health(windowHours = 24) {
    return client.get<PipelineHealth>('/logs/pipeline/health', {
      params: { window_hours: windowHours },
    })
  },

  /** 账号维度 token 消耗与消耗位置分布（0 = 全部时间） */
  tokenUsage(windowHours = 24) {
    return client.get<TokenUsageStats>('/admin/token-usage/summary', {
      params: { window_hours: windowHours },
    })
  },

  /** 单条日志的预处理进度 */
  ingestStatus(logId: number) {
    return client.get(`/logs/${logId}/ingest-status`)
  },

  /** 失败任务分页（运行监控「查看全部」下钻） */
  failedTasks(windowHours = 24, page = 1, pageSize = 20) {
    return client.get<PagedResult<IngestFailedTask>>('/logs/pipeline/failed-tasks', {
      params: { window_hours: windowHours, page, page_size: pageSize },
    })
  },

  /** 提问样本下钻：filterKind = all / zero_hit / 结论分支名 */
  questions(windowHours = 24, filterKind = 'all', page = 1, pageSize = 20) {
    return client.get<PagedResult<PipelineQuestionSample>>('/logs/pipeline/questions', {
      params: {
        window_hours: windowHours,
        filter_kind: filterKind,
        page,
        page_size: pageSize,
      },
    })
  },

  /** 重跑某条日志的预处理链（失败任务下钻的直接动作） */
  retryIngest(logId: number) {
    return client.post(`/logs/${logId}/retry-ingest`)
  },

  /** token 单价目录与规则说明（来源、更新频率、降级方式） */
  tokenPricing() {
    return client.get<TokenPricingInfo>('/admin/config/token-pricing')
  },
}
