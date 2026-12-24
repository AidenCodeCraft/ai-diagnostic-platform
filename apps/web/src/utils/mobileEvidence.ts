/**
 * 移动现场入口 → 桌面对话的证据桥接。
 *
 * 移动页只把已经上传成功的截图 ID、日志 ID 与 OCR 文本写入
 * sessionStorage；这里做结构校验和提问草稿拼装，不上传、不伪造结果。
 */
export interface MobilePendingEvidenceItem {
  id: string
  kind: 'image' | 'log'
  name: string
  size?: number
  imageId?: number | null
  logId?: number | null
  analysisId?: number | null
  text?: string
  /** 该文本是否来自人工校对（跨设备交接/移动端校对）；仅用于提示，不改变引用 */
  proofread?: boolean
  recognizePath?: string | null
  recognizedAt?: string | null
}

export interface MobilePendingEvidence {
  version: 1
  source: 'mobile-field'
  createdAt?: string | null
  imageIds: number[]
  logIds: number[]
  items: MobilePendingEvidenceItem[]
  /** 跨设备交接领取后带出的会话标题/摘要（同一浏览器接力没有这两个字段） */
  title?: string
  summary?: string
  handoffId?: string
}

const STORAGE_KEY = 'mobilePendingEvidence'
const MAX_OCR_CHARS_PER_ITEM = 900
const MAX_DRAFT_CHARS = 6000

function positiveInt(value: unknown): number | null {
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? Math.trunc(n) : null
}

/** 宽松解析移动页写入的 JSON；无效结构返回 null，不抛异常。 */
export function parseMobilePendingEvidence(raw: string | null | undefined): MobilePendingEvidence | null {
  if (!raw) return null
  let parsed: any
  try { parsed = JSON.parse(raw) } catch { return null }
  if (!parsed || parsed.version !== 1 || parsed.source !== 'mobile-field' || !Array.isArray(parsed.items)) return null
  const items: MobilePendingEvidenceItem[] = []
  for (const source of parsed.items) {
    if (!source || (source.kind !== 'image' && source.kind !== 'log')) continue
    const imageId = positiveInt(source.imageId)
    const logId = positiveInt(source.logId)
    // 只有真实拿到后端 ID 的材料才能随提问发送；未完成项不伪造。
    if (source.kind === 'image' && imageId == null) continue
    if (source.kind === 'log' && logId == null) continue
    items.push({
      id: String(source.id || `${source.kind}-${imageId ?? logId}`),
      kind: source.kind,
      name: String(source.name || (source.kind === 'image' ? '现场截图' : '现场日志')).slice(0, 160),
      size: Number.isFinite(Number(source.size)) ? Number(source.size) : undefined,
      imageId: imageId,
      logId: logId,
      analysisId: positiveInt(source.analysisId),
      text: typeof source.text === 'string' ? source.text : '',
      proofread: source.proofread === true,
      recognizePath: source.recognizePath ? String(source.recognizePath) : null,
      recognizedAt: source.recognizedAt ? String(source.recognizedAt) : null,
    })
  }
  if (!items.length) return null
  const imageIds = Array.from(new Set(items.filter(i => i.kind === 'image' && i.imageId != null).map(i => i.imageId!)))
  const logIds = Array.from(new Set(items.filter(i => i.kind === 'log' && i.logId != null).map(i => i.logId!)))
  const result: MobilePendingEvidence = {
    version: 1,
    source: 'mobile-field',
    createdAt: parsed.createdAt ? String(parsed.createdAt) : null,
    imageIds,
    logIds,
    items,
  }
  if (typeof parsed.title === 'string' && parsed.title.trim()) result.title = parsed.title.trim().slice(0, 200)
  if (typeof parsed.summary === 'string' && parsed.summary.trim()) result.summary = parsed.summary.trim().slice(0, 2000)
  if (typeof parsed.handoffId === 'string' && parsed.handoffId.trim()) result.handoffId = parsed.handoffId.trim().slice(0, 64)
  return result
}

export function buildMobileEvidenceDraft(evidence: MobilePendingEvidence): string {
  const lines: string[] = [
    '以下材料来自移动现场入口（已上传），请结合它们分析设备故障：',
  ]
  let index = 0
  for (const item of evidence.items) {
    index += 1
    const label = item.kind === 'image' ? '现场截图' : '现场日志'
    lines.push(`${index}. [${label} #${item.kind === 'image' ? item.imageId : item.logId}] ${item.name}`)
    const text = String(item.text || '').trim()
    if (text) {
      const clipped = text.length > MAX_OCR_CHARS_PER_ITEM
        ? `${text.slice(0, MAX_OCR_CHARS_PER_ITEM)}…（已截断）`
        : text
      const label = item.kind === 'image'
        ? (item.proofread ? '识别文本（已人工校对）：' : '识别文本：')
        : '日志摘要：'
      lines.push(`${label}${clipped}`)
    }
  }
  const draft = lines.join('\n').trim()
  return draft.length > MAX_DRAFT_CHARS ? `${draft.slice(0, MAX_DRAFT_CHARS)}\n…（现场材料文本较长，已截断）` : draft
}

export function readStoredMobileEvidence(): MobilePendingEvidence | null {
  try { return parseMobilePendingEvidence(sessionStorage.getItem(STORAGE_KEY)) } catch { return null }
}

export function clearStoredMobileEvidence(): void {
  try { sessionStorage.removeItem(STORAGE_KEY) } catch { /* storage unavailable */ }
}
