import client from './client'

/** 预处理链单个阶段统计 */
export interface IngestStageStat {
  [status: string]: number
}

export interface IngestStats {
  total: number
  by_status: Record<string, number>
  by_stage: Record<string, IngestStageStat>
  failed: Array<{ task_id: string; stage: string; error: string }>
  running_oldest_seconds: number | null
  healthy: boolean
}

export interface RetrievalStats {
  window_hours: number
  count: number
  zero_hit_rate: number | null
  latency_ms: { p50: number | null; p95: number | null; max: number | null }
  conclusions: Record<string, number>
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

export interface ImageCostStats {
  window_hours: number
  images: number
  by_status: Record<string, number>
  by_path: Record<string, number>
  ocr_pages: number
  vision_input_tokens: number
  vision_output_tokens: number
  estimated_cost_yuan: number
  unit_prices: Record<string, number>
}

/** 某个消耗位置（scene）的 token 分布 */
export interface TokenSceneStat {
  scene: string
  label: string
  tokens: number
  calls: number
}

/** 账号维度的 token 消耗 */
export interface TokenAccountStat {
  user_id: number | null
  username: string
  tokens: number
  calls: number
  scenes: TokenSceneStat[]
}

export interface TokenUsageStats {
  window_hours: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  calls: number
  estimated_calls: number
  accounts: TokenAccountStat[]
  scenes: TokenSceneStat[]
  models: Array<{ model: string; tokens: number; calls: number }>
  generated_at: string
}

export interface PipelineHealth {
  ingest: IngestStats
  retrieval: RetrievalStats
  vector: VectorHealth
  image_cost: ImageCostStats
  token_usage?: TokenUsageStats
  generated_at: string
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
}
