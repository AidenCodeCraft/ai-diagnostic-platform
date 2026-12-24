/**
 * 跨设备交接纯函数：手机端组装创建请求（引用已上传材料 + 校对后的最终文本）、
 * 桌面端把领取快照还原为移动证据桥接结构、解析交接码/链接、倒计时格式化。
 *
 * 约束（与 backend/app/services/chat/mobile_handoff_service.py 对齐）：
 * title<=200、summary<=20000、ocr_text<=100000、image_ids<=50、log_ids<=20、analysis_ids<=20、
 * metadata 序列化后 <= 16KB。超限时返回明确错误，不静默丢弃已完成材料。
 */
import type { MobileHandoffCreateRequest, MobileHandoffSnapshot, MobileHandoffView } from '@/api/mobileHandoff'
import {
  isMobileItemProofread,
  mobileItemFinalText,
  type MobileQueueItem,
} from '@/api/mobileQueue'
import type { MobilePendingEvidence, MobilePendingEvidenceItem } from '@/utils/mobileEvidence'

export const HANDOFF_LIMITS = {
  title: 200,
  summary: 20000,
  ocrText: 100000,
  imageIds: 50,
  logIds: 20,
  analysisIds: 20,
  metadataBytes: 16 * 1024,
} as const

/** metadata 留出序列化余量，避免刚好 16384 字节时被不同 JSON 编码方式挤超。 */
const METADATA_BUDGET_BYTES = 15_000

export interface MobileHandoffMetadataItem {
  kind: 'image' | 'log'
  name: string
  size: number
  imageId: number | null
  logId: number | null
  analysisId: number | null
  /** 已人工校对时是校对文本，否则是 OCR 文本；可能因 metadata 预算被截断或省略，完整文本见 ocr_text。 */
  text?: string
  proofread?: boolean
  recognizePath?: string | null
  recognizedAt?: string | null
}

export interface MobileHandoffMetadata {
  version: 1
  source: 'mobile-field'
  items: MobileHandoffMetadataItem[]
}

export interface MobileHandoffBuildResult {
  input: MobileHandoffCreateRequest | null
  error: string
}

export function utf8ByteLength(text: string): number {
  if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(text).length
  // 回退：每个 UTF-8 字节编码为一个 %XX 或一个 ASCII 字符
  try { return encodeURIComponent(text).replace(/%[0-9A-F]{2}|./g, 'x').length } catch { return text.length }
}

function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

export function formatHandoffLocalTime(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}`
}

/** 本地时间展示服务端 ISO 时间（仅展示；是否过期以 expires_at 为准）。 */
export function formatHandoffClock(iso: string | null | undefined): string {
  if (!iso) return '未知'
  const at = Date.parse(String(iso))
  if (!Number.isFinite(at)) return String(iso)
  return formatHandoffLocalTime(new Date(at))
}

/** 剩余秒数格式化为 mm:ss（>=1 小时为 hh:mm:ss）；过期为 00:00。 */
export function formatHandoffRemaining(seconds: number): string {
  const total = Math.max(0, Math.floor(Number(seconds) || 0))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  return h > 0 ? `${pad2(h)}:${pad2(m)}:${pad2(s)}` : `${pad2(m)}:${pad2(s)}`
}

/** 判断条目是否具备跨设备交接资格：已识别/上传成功且拿到真实后端材料 ID。 */
export function isEligibleForHandoff(item: MobileQueueItem): boolean {
  if (item.status !== 'recognized') return false
  if (item.kind === 'image') return Number(item.remoteId) > 0
  const id = item.logId ?? item.remoteId
  return id != null && Number(id) > 0
}

export interface HandoffEligibleSummary {
  images: number
  logs: number
  proofread: number
}

export function summarizeHandoffCandidates(items: MobileQueueItem[]): HandoffEligibleSummary {
  const eligible = items.filter(isEligibleForHandoff)
  return {
    images: eligible.filter((i) => i.kind === 'image').length,
    logs: eligible.filter((i) => i.kind === 'log').length,
    proofread: eligible.filter((i) => i.kind === 'image' && isMobileItemProofread(i)).length,
  }
}

function uniquePositive(values: number[]): number[] {
  const seen = new Set<number>()
  const out: number[] = []
  for (const value of values) {
    const n = Number(value)
    if (!Number.isFinite(n) || n <= 0) continue
    const id = Math.trunc(n)
    if (seen.has(id)) continue
    seen.add(id)
    out.push(id)
  }
  return out
}

function buildMetaItem(item: MobileQueueItem, textBudget: number, includeText: boolean): MobileHandoffMetadataItem {
  const isImage = item.kind === 'image'
  const imageId = isImage && item.remoteId != null ? Number(item.remoteId) : null
  const logId = !isImage && (item.logId ?? item.remoteId) != null ? Number(item.logId ?? item.remoteId) : null
  const finalText = isImage ? mobileItemFinalText(item).trim() : ''
  const meta: MobileHandoffMetadataItem = {
    kind: item.kind === 'image' ? 'image' : 'log',
    name: String(item.name || '').slice(0, 160),
    size: Number.isFinite(Number(item.size)) ? Number(item.size) : 0,
    imageId: Number.isFinite(imageId as number) ? imageId : null,
    logId: Number.isFinite(logId as number) ? logId : null,
    analysisId: item.analysisId != null && Number(item.analysisId) > 0 ? Number(item.analysisId) : null,
    proofread: isImage ? isMobileItemProofread(item) : false,
    recognizePath: item.recognizePath || null,
    recognizedAt: item.recognizedAt ? new Date(item.recognizedAt).toISOString() : null,
  }
  if (includeText && finalText) {
    meta.text = finalText.length > textBudget ? `${finalText.slice(0, textBudget)}…（已截断，完整文本见 ocr_text）` : finalText
  }
  return meta
}

/**
 * 手机端：把队列中已完成且已上传的条目组装成 HandoffCreateRequest。
 * OCR 文本一律用 mobileItemFinalText（已人工校对用校对文本，否则原始 OCR）；原始 OCR 保留在队列里仅用于追溯。
 */
export function buildMobileHandoffRequest(
  items: MobileQueueItem[],
  now: Date = new Date(),
): MobileHandoffBuildResult {
  const eligible = items.filter(isEligibleForHandoff)
  const images = eligible.filter((item) => item.kind === 'image')
  const logs = eligible.filter((item) => item.kind === 'log')
  if (!eligible.length) {
    return { input: null, error: '还没有已完成且已上传的材料，请等待上传/识别完成后再生成交接码。' }
  }
  const image_ids = uniquePositive(images.map((item) => Number(item.remoteId)))
  const log_ids = uniquePositive(logs.map((item) => Number(item.logId ?? item.remoteId)))
  const analysis_ids = uniquePositive(eligible.map((item) => Number(item.analysisId ?? 0)))
  if (image_ids.length > HANDOFF_LIMITS.imageIds) {
    return { input: null, error: `已完成截图 ${image_ids.length} 张，超过单次交接上限（${HANDOFF_LIMITS.imageIds} 张）；请清空部分已完成项后重试。` }
  }
  if (log_ids.length > HANDOFF_LIMITS.logIds) {
    return { input: null, error: `已完成日志 ${log_ids.length} 份，超过单次交接上限（${HANDOFF_LIMITS.logIds} 份）；请清空部分已完成项后重试。` }
  }
  if (analysis_ids.length > HANDOFF_LIMITS.analysisIds) {
    return { input: null, error: `已完成分析 ${analysis_ids.length} 项，超过单次交接上限（${HANDOFF_LIMITS.analysisIds} 项）；请清空部分已完成项后重试。` }
  }
  if (!image_ids.length && !log_ids.length) {
    return { input: null, error: '已完成项缺少有效的上传编号，请重试上传完成后再生成交接码。' }
  }
  if (!image_ids.length && !analysis_ids.length && log_ids.length) {
    // 日志交接不强制 analysisId；后端会按 log_ids 校验归属并允许原样引用。
  }

  // OCR 文本：每张截图一个可追溯区块，使用校对后的最终文本；空文本截图不出现在 ocr_text 中。
  const blocks: string[] = []
  let proofreadCount = 0
  for (const item of images) {
    const text = mobileItemFinalText(item).trim()
    const proofread = isMobileItemProofread(item)
    if (proofread) proofreadCount += 1
    if (!text) continue
    const imageId = Number(item.remoteId)
    const suffix = proofread ? '（已人工校对）' : ''
    blocks.push(`【现场截图 #${imageId} · ${String(item.name || '未命名截图')}】${suffix}\n${text}`)
  }
  const ocr_text = blocks.join('\n\n')
  if (ocr_text.length > HANDOFF_LIMITS.ocrText) {
    return { input: null, error: `截图识别文本合计超过单次交接上限（${HANDOFF_LIMITS.ocrText} 字），请清空部分已完成项后分批交接。` }
  }

  const parts: string[] = [
    `移动现场交接：已完成 ${eligible.length} 项（截图 ${images.length} 张、日志 ${logs.length} 份）。`,
  ]
  if (images.length) {
    parts.push(proofreadCount > 0
      ? `截图识别文本中 ${proofreadCount} 张已由人工校对，提问与交接以校对文本为准（原始 OCR 仅保留在手机本地用于追溯）。`
      : '截图识别文本为自动识别（OCR）原文，尚未人工校对；若需精确引用请在手机上先校对。')
  }
  const summary = parts.join('')
  if (summary.length > HANDOFF_LIMITS.summary) {
    return { input: null, error: '交接摘要超长，请清空部分已完成项后重试。' }
  }

  // metadata：优先携带每项校对/OCR 文本（1500 字上限），超预算依次收紧，仍超则省略文本/整段 metadata。
  const metaItemsFull = eligible.map((item) => buildMetaItem(item, 1500, true))
  let metadata: MobileHandoffMetadata | null = { version: 1, source: 'mobile-field', items: metaItemsFull }
  if (utf8ByteLength(JSON.stringify(metadata)) > METADATA_BUDGET_BYTES) {
    metadata = { version: 1, source: 'mobile-field', items: eligible.map((item) => buildMetaItem(item, 400, true)) }
  }
  if (utf8ByteLength(JSON.stringify(metadata)) > METADATA_BUDGET_BYTES) {
    metadata = { version: 1, source: 'mobile-field', items: eligible.map((item) => buildMetaItem(item, 80, true)) }
  }
  if (utf8ByteLength(JSON.stringify(metadata)) > METADATA_BUDGET_BYTES) {
    metadata = { version: 1, source: 'mobile-field', items: eligible.map((item) => buildMetaItem(item, 0, false)) }
  }
  if (utf8ByteLength(JSON.stringify(metadata)) > METADATA_BUDGET_BYTES) {
    metadata = null // 桌面端退化为按 image_ids/log_ids 还原（名称为“现场截图 #id/现场日志 #id”，OCR 文本取 ocr_text）
  }

  const title = `现场交接 · ${formatHandoffLocalTime(now)}`.slice(0, HANDOFF_LIMITS.title)
  const input: MobileHandoffCreateRequest = {
    title,
    input_type: 'chat',
    scene: '移动现场入口',
    summary,
    ocr_text: ocr_text || null,
    image_ids,
    log_ids,
    analysis_ids,
  }
  if (metadata) input.metadata = metadata as unknown as Record<string, any>
  return { input, error: '' }
}

interface RawMetaItem {
  kind?: unknown
  name?: unknown
  size?: unknown
  imageId?: unknown
  logId?: unknown
  analysisId?: unknown
  text?: unknown
  proofread?: unknown
  recognizePath?: unknown
  recognizedAt?: unknown
}

function readMetaItems(snapshot: MobileHandoffSnapshot): RawMetaItem[] {
  const meta: any = snapshot.metadata
  if (!meta || typeof meta !== 'object') return []
  if (!Array.isArray(meta.items)) return []
  return meta.items as RawMetaItem[]
}

function posInt(value: unknown): number | null {
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? Math.trunc(n) : null
}

/**
 * 桌面端：领取快照 → 既有移动证据桥接结构（只引用已上传的 image/log id + 校对后的 OCR 文本）。
 * 无任何可引用材料时返回 null（调用方提示无法生成草稿，不伪造）。
 */
export function handoffSnapshotToPendingEvidence(snapshot: MobileHandoffSnapshot): MobilePendingEvidence | null {
  const metaItems = readMetaItems(snapshot)
  const snapshotImageIds = Array.isArray(snapshot.image_ids) ? snapshot.image_ids : []
  const snapshotLogIds = Array.isArray(snapshot.log_ids) ? snapshot.log_ids : []
  const snapshotAnalysisIds = Array.isArray(snapshot.analysis_ids) ? snapshot.analysis_ids : []
  const imageIds = Array.from(new Set(snapshotImageIds.map((x) => posInt(x)).filter((x): x is number => x != null)))
  const logIds = Array.from(new Set(snapshotLogIds.map((x) => posInt(x)).filter((x): x is number => x != null)))
  const out: MobilePendingEvidenceItem[] = []

  for (const imageId of imageIds) {
    const meta = metaItems.find((m) => m && m.kind === 'image' && posInt(m.imageId) === imageId)
    out.push({
      id: `handoff-image-${imageId}`,
      kind: 'image',
      name: String(meta?.name || `现场截图 #${imageId}`).slice(0, 160),
      size: Number.isFinite(Number(meta?.size)) ? Number(meta?.size) : undefined,
      imageId,
      logId: null,
      analysisId: null,
      text: typeof meta?.text === 'string' ? meta.text : '',
      proofread: meta?.proofread === true,
      recognizePath: meta?.recognizePath ? String(meta.recognizePath) : null,
      recognizedAt: meta?.recognizedAt ? String(meta.recognizedAt) : null,
    })
  }
  logIds.forEach((logId, index) => {
    const meta = metaItems.find((m) => m && m.kind === 'log' && posInt(m.logId) === logId)
    const analysisId = posInt(meta?.analysisId) ?? posInt(snapshotAnalysisIds[index])
    out.push({
      id: `handoff-log-${logId}`,
      kind: 'log',
      name: String(meta?.name || `现场日志 #${logId}`).slice(0, 160),
      size: Number.isFinite(Number(meta?.size)) ? Number(meta?.size) : undefined,
      imageId: null,
      logId,
      analysisId,
      text: '',
      proofread: false,
      recognizePath: null,
      recognizedAt: null,
    })
  })
  if (!out.length) return null

  // metadata 被截断/省略时，把完整 ocr_text 交给第一张缺少文本的截图，避免桌面端丢失 OCR 证据。
  const ocrText = typeof snapshot.ocr_text === 'string' ? snapshot.ocr_text.trim() : ''
  if (ocrText) {
    const images = out.filter((item) => item.kind === 'image')
    const missing = images.find((item) => !String(item.text || '').trim())
    if (missing) missing.text = ocrText
  }

  return {
    version: 1,
    source: 'mobile-field',
    createdAt: snapshot.created_at || new Date().toISOString(),
    imageIds,
    logIds,
    items: out,
    title: snapshot.title || undefined,
    summary: snapshot.summary || undefined,
    handoffId: snapshot.id,
  }
}

/** 生成桌面端领取链接：含交接 id 与一次性码，打开后 ChatLayout 会自动填入并领取。 */
export function buildHandoffClaimLink(handoffId: string, code: string, origin?: string): string {
  let base = origin || ''
  if (!base && typeof window !== 'undefined') base = window.location.origin
  if (!base) base = 'http://localhost'
  const params = new URLSearchParams({ handoff: String(handoffId), code: String(code) })
  return `${base.replace(/\/+$/, '')}/chat?${params.toString()}`
}

export interface ParsedHandoffClaim {
  handoffId?: string
  code?: string
  error?: string
}

/**
 * 解析用户输入的领取码或领取链接（/chat?handoff=<id>&code=<code>）。
 * 纯手工输入只拿到码时 handoffId 缺省，由调用方结合选中的待接收记录或唯一待接收记录确定。
 */
export function parseHandoffClaimInput(raw: string): ParsedHandoffClaim {
  const text = String(raw || '').trim()
  if (!text) return { error: '请输入交接码，或粘贴手机上复制的领取链接。' }
  if (text.length > 2048) return { error: '输入内容过长，请只粘贴交接码或领取链接。' }
  let candidate: URL | null = null
  if (/[?&](handoff|code)=/.test(text)) {
    try {
      candidate = new URL(text, 'http://handoff.local')
    } catch { candidate = null }
  }
  if (candidate) {
    const handoffId = String(candidate.searchParams.get('handoff') || '').trim()
    const code = String(candidate.searchParams.get('code') || '').trim()
    if (!code) return { error: '链接缺少领取码，请重新复制完整的领取链接。' }
    if (code.length > 32) return { error: '领取码格式不正确，请重新复制。' }
    if (handoffId.length > 64) return { error: '交接链接格式不正确，请重新复制。' }
    return handoffId ? { handoffId, code } : { code }
  }
  // 只接受不含空白的短码（数字或字母数字，后端默认 6 位数字）
  if (/\s/.test(text)) return { error: '交接码不应包含空格；如为链接请完整粘贴。' }
  if (text.length > 32) return { error: '交接码格式不正确，请核对后重新输入。' }
  return { code: text }
}

export type PendingHandoffView = Pick<MobileHandoffView, 'id' | 'title' | 'input_type' | 'device_model' | 'scene' | 'status' | 'created_at' | 'expires_at' | 'expires_in_seconds'>

/** 桌面端“领取并接收”成功后向 ChatLayout 传递的数据：快照（无一次性码）+ 证据桥接结构。 */
export interface MobileHandoffReceivedPayload {
  snapshot: MobileHandoffSnapshot
  evidence: MobilePendingEvidence
}
