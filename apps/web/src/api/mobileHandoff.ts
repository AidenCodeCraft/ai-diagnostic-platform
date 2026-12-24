/**
 * 跨设备交接（手机现场入口 → 桌面端）API。
 *
 * 契约来自 backend/app/api/mobile_handoff.py（router prefix="/mobile-handoffs"，挂载在 /api/v1 下）：
 * - POST   /api/v1/mobile-handoffs                  创建交接，响应 { handoff, code }；code 明文只在这里返回一次
 * - GET    /api/v1/mobile-handoffs                  本人待接收列表 { items, total, server_time }（不含码/哈希/payload）
 * - POST   /api/v1/mobile-handoffs/{id}/claim       凭一次性码领取 { handoff: snapshot }（只成功一次）
 * - POST   /api/v1/mobile-handoffs/{id}/revoke      撤销本人尚未领取的交接 { handoff: view }
 *
 * 所有端点要求登录（Bearer，由 client 拦截器注入）；owner 只取当前登录用户，前端不传用户 id。
 * 交接只引用当前用户已有的 image/log/analysis ID，不复制原始文件。
 */
import client from '@/api/client'

export type MobileHandoffStatus = 'pending' | 'claimed' | 'revoked' | 'expired'

/** 待接收列表条目 / 创建、撤销响应的轻量交接对象（不含 payload）。 */
export interface MobileHandoffView {
  id: string
  title: string
  input_type: string
  device_model: string | null
  scene: string | null
  status: MobileHandoffStatus | string
  created_at: string
  expires_at: string
  expires_in_seconds: number
  claimed_at?: string | null
  revoked_at?: string | null
}

/** 领取成功后返回的完整快照，用于新建草稿/会话。 */
export interface MobileHandoffSnapshot {
  id: string
  title: string
  input_type: string
  device_model: string | null
  scene: string | null
  summary: string | null
  ocr_text: string | null
  image_ids: number[]
  log_ids: number[]
  analysis_ids: number[]
  metadata: Record<string, any> | null
  status: MobileHandoffStatus | string
  created_at: string
  expires_at: string
  claimed_at: string | null
  revoked_at?: string | null
}

/**
 * 创建交接请求体。字段限制与后端 HandoffCreateRequest 对齐：
 * title 1..200；input_type 1..32（默认 chat）；device_model <=100；scene <=200；
 * summary <=20000；ocr_text <=100000；image_ids <=50；log_ids <=20；analysis_ids <=20；
 * metadata 为 JSON 对象且序列化后 <=16KB。
 */
export interface MobileHandoffCreateRequest {
  title: string
  input_type?: string
  device_model?: string | null
  scene?: string | null
  summary?: string | null
  ocr_text?: string | null
  image_ids?: number[]
  log_ids?: number[]
  analysis_ids?: number[]
  metadata?: Record<string, any> | null
}

export interface MobileHandoffCreateResponse {
  handoff: MobileHandoffView
  /** 一次性明文领取码；服务端只在创建响应返回一次，前端不落持久化存储。 */
  code: string
}

export interface MobileHandoffListResponse {
  items: MobileHandoffView[]
  total: number
  server_time: string
}

export interface MobileHandoffClaimResponse {
  handoff: MobileHandoffSnapshot
}

export interface MobileHandoffRevokeResponse {
  handoff: MobileHandoffView
}

/** 后端业务错误体：{"detail": {"code": "...", "message": "...", ...}} */
export interface MobileHandoffErrorDetail {
  code?: string
  message?: string
  remaining_attempts?: number
  invalid?: unknown
}

export async function createMobileHandoff(body: MobileHandoffCreateRequest): Promise<MobileHandoffCreateResponse> {
  const { data } = await client.post<MobileHandoffCreateResponse>('/mobile-handoffs', body)
  return data
}

export async function listMyMobileHandoffs(limit = 50): Promise<MobileHandoffListResponse> {
  const { data } = await client.get<MobileHandoffListResponse>('/mobile-handoffs', { params: { limit } })
  return data
}

export async function claimMobileHandoff(handoffId: string, code: string): Promise<MobileHandoffClaimResponse> {
  const { data } = await client.post<MobileHandoffClaimResponse>(
    `/mobile-handoffs/${encodeURIComponent(handoffId)}/claim`,
    { code },
  )
  return data
}

export async function revokeMobileHandoff(handoffId: string): Promise<MobileHandoffRevokeResponse> {
  const { data } = await client.post<MobileHandoffRevokeResponse>(
    `/mobile-handoffs/${encodeURIComponent(handoffId)}/revoke`,
  )
  return data
}

const ERROR_TEXT: Record<string, string> = {
  HANDOFF_NOT_FOUND: '交接不存在，或不是当前账号的交接',
  HANDOFF_MATERIAL_NOT_OWNED: '交接引用的材料不属于当前账号，无法领取',
  HANDOFF_INVALID_MATERIAL_ID: '交接材料编号无效，请在手机上重新生成交接码',
  HANDOFF_INVALID_METADATA: '交接附加信息无效，请在手机上重新生成交接码',
  HANDOFF_CODE_INVALID: '交接码不正确',
  HANDOFF_TOO_MANY_ATTEMPTS: '交接码尝试次数过多，已暂时锁定，请在手机上重新生成',
  HANDOFF_ALREADY_CLAIMED: '该交接已被领取，每个交接码只能使用一次',
  HANDOFF_REVOKED: '该交接已被撤销，无法领取',
  HANDOFF_EXPIRED: '该交接已过期，请在手机上重新生成',
  HANDOFF_CONFLICT: '交接状态已变化，请刷新待接收列表后重试',
  HANDOFF_ID_GENERATION_FAILED: '交接创建失败，请重试',
}

/** 把交接接口错误转成用户可读中文；不吞掉后端业务错误码里的剩余次数提示。 */
export function describeMobileHandoffError(error: unknown): string {
  const e: any = error
  if (!e) return '操作失败，请稍后重试'
  if (e.__handoffMessage) return String(e.__handoffMessage)
  const status: number | undefined = e.response?.status
  if (!e.response) {
    if (e.code === 'ECONNABORTED') return '请求超时，请检查网络后重试'
    return '网络异常，无法连接服务器，请稍后重试'
  }
  const detail = e.response?.data?.detail
  if (detail && typeof detail === 'object') {
    const code = typeof detail.code === 'string' ? detail.code : ''
    const base = ERROR_TEXT[code] || (typeof detail.message === 'string' && detail.message) || '操作失败，请稍后重试'
    if (code === 'HANDOFF_CODE_INVALID' && typeof detail.remaining_attempts === 'number') {
      return detail.remaining_attempts > 0
        ? `${base}，还可尝试 ${detail.remaining_attempts} 次`
        : `${base}，已无剩余尝试次数，请在手机上重新生成`
    }
    return base
  }
  if (typeof detail === 'string' && detail) return detail
  if (status === 401) return '登录状态已失效，请重新登录'
  if (status === 403) return '没有权限执行该交接操作'
  if (status === 404) return '交接不存在，或已被领取/撤销/过期'
  return e.message || '操作失败，请稍后重试'
}

/** 视图是否已过期（以服务端 expires_at 为准，本地时钟只用于倒计时展示）。 */
export function isMobileHandoffExpired(view: Pick<MobileHandoffView, 'expires_at'>, now: number = Date.now()): boolean {
  const at = Date.parse(String(view.expires_at || ''))
  return !Number.isFinite(at) || at <= now
}
