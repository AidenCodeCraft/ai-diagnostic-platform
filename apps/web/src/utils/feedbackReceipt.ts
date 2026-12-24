/**
 * 回答证据（实际模型 / 版本 / 引用来源）与反馈回执的纯函数工具。
 *
 * 约束：
 *  - 导出只包含正式回答内容，绝不包含思维链（thinking）。
 *  - 模型必须是该回答/版本实际使用的模型，不能用会话创建时的模型替代。
 *  - Mock 回答的导出文件必须在文件开头带演示模式水印。
 */
import type { FeedbackReceipt } from '@/api/feedback'

export const MOCK_DISCLAIMER =
  '演示模式：Mock 回答仅用于体验，不作为真实诊断结论，也不计入正式质量/费用统计'

export function isMockModel(model?: string | null): boolean {
  return !!model && /mock/i.test(String(model))
}

export function isMockOption(option?: { value?: string | null; label?: string | null; is_mock?: boolean } | null): boolean {
  if (!option) return false
  return option.is_mock === true || isMockModel(option.value) || isMockModel(option.label)
}

// ── 版本证据 ──────────────────────────────────────────────────

export interface AnswerEvidence {
  content: string
  sources: any[]
  /** 实际模型（未知时为「未知模型」） */
  model: string
  versionIndex: number
  versionTotal: number
  createdAt: number | string | null
}

export function versionIndex(msg: any): number {
  const total = Array.isArray(msg?.versions) ? msg.versions.length : 0
  const raw = Number(msg?.activeVersion ?? msg?.active_version ?? 0)
  if (!Number.isFinite(raw)) return 0
  const idx = Math.max(0, Math.trunc(raw))
  return total ? Math.min(idx, total - 1) : 0
}

export function versionTotal(msg: any): number {
  const total = Array.isArray(msg?.versions) ? msg.versions.length : 0
  return total || 1
}

/** 取消息当前版本的展示证据（旧消息无 versions 时用顶层 content/sources/model） */
export function resolveAnswerEvidence(msg: any, fallbackModel?: string | null): AnswerEvidence {
  const versions: any[] = Array.isArray(msg?.versions) ? msg.versions : []
  const total = versions.length || 1
  const idx = versionIndex(msg)
  const version = versions.length ? versions[idx] : null
  const content = version ? String(version.content ?? '') : String(msg?.content ?? '')
  const sources = Array.isArray(version?.sources)
    ? version.sources
    : (Array.isArray(msg?.sources) ? msg.sources : [])
  const rawModel = String(version?.model || msg?.model || msg?._legacyModelFallback || fallbackModel || '').trim()
  const createdAt = msg?.created_at ?? msg?.createdAt ?? null
  return {
    content,
    sources,
    model: rawModel || '未知模型',
    versionIndex: idx,
    versionTotal: total,
    createdAt: createdAt || null,
  }
}

/** 配对回答的提问文本（当前版本对应；无版本数组时取当前 content） */
export function questionForAnswer(userMsg: any, answer?: any): string {
  if (!userMsg) return ''
  const versions: any[] = Array.isArray(userMsg.versions) ? userMsg.versions : []
  if (versions.length && answer) {
    const ai = versionIndex(answer)
    if (versions[ai] && versions[ai].content != null) {
      // 仅当提问与回答版本对齐时使用对应版本，否则用提问当前版本
      if (versionIndex(userMsg) === ai || versionTotal(answer) <= versions.length) {
        return String(versions[ai].content ?? '')
      }
    }
  }
  return String(userMsg.content ?? '')
}

// ── 来源渲染 ──────────────────────────────────────────────────

function sourceUrl(s: any): string {
  for (const key of ['url', 'link', 'href', 'doc_url', 'source_url']) {
    const v = s?.[key]
    if (typeof v === 'string' && v.trim()) return v.trim()
  }
  return ''
}

/** 渲染引用来源列表：兼容现有 ChatSource（id/num/title/source/excerpt/section/行号）与扩展字段 */
export function sourceLinesMarkdown(sources: any[] | undefined | null): string[] {
  const list = Array.isArray(sources) ? sources : []
  if (!list.length) return ['（无引用来源）']
  const lines: string[] = []
  list.forEach((s, i) => {
    if (!s) {
      lines.push(`${i + 1}. （空来源）`)
      return
    }
    if (typeof s === 'string') {
      lines.push(`${i + 1}. ${s}`)
      return
    }
    const title = s.title || s.name || s.document_title || s.doc_name || `来源 ${i + 1}`
    const parts: string[] = [`${i + 1}. **${title}**`]
    const doc = s.source || s.document || s.file_name || s.source_name || ''
    if (doc && doc !== title) parts.push(`文档：${doc}`)
    const section = s.section || s.section_title || s.section_key || ''
    if (section) parts.push(`章节：${section}`)
    const docId = s.doc_id ?? s.document_id ?? s.kb_id ?? s.knowledge_id ?? s.id ?? s.num
    if (docId !== undefined && docId !== null && docId !== '') parts.push(`doc_id：${docId}`)
    const startLine = s.start_line ?? s.line_start
    const endLine = s.end_line ?? s.line_end
    if (startLine !== undefined && startLine !== null) {
      parts.push(`行：${startLine}${endLine !== undefined && endLine !== null && endLine !== startLine ? `-${endLine}` : ''}`)
    }
    let line = parts.join(' · ')
    const url = sourceUrl(s)
    if (url) line += ` · 链接：${/^https?:\/\//i.test(url) ? `<${url}>` : url}`
    const path = s.path ?? s.file_path ?? s.filepath ?? s.local_path
    if (path && String(path) !== url) line += ` · 路径：\`${String(path)}\``
    lines.push(line)
    const excerpt = s.excerpt ?? s.snippet
    if (excerpt && String(excerpt).trim()) {
      const text = String(excerpt).replace(/\s+/g, ' ').trim()
      lines.push(`   > ${text.slice(0, 240)}${text.length > 240 ? '…' : ''}`)
    }
  })
  return lines
}

// ── Markdown 导出 ─────────────────────────────────────────────

function formatTime(value?: Date | string | number | null): string {
  if (value === undefined || value === null || value === '') return ''
  const d = value instanceof Date ? value : new Date(value)
  if (Number.isNaN(d.getTime())) return String(value)
  return d.toLocaleString('zh-CN')
}

export interface AnswerExportInput {
  sessionId?: number | string | null
  sessionTitle?: string | null
  question?: string | null
  answer: AnswerEvidence
  generatedAt?: Date | string | number
}

export function buildAnswerMarkdown(input: AnswerExportInput): string {
  const { answer } = input
  const lines: string[] = []
  // 水印必须是文件第一行，保证打开导出文件第一眼可见
  if (isMockModel(answer.model)) lines.push(`> ⚠️ ${MOCK_DISCLAIMER}`, '')
  lines.push('# 回答导出', '')
  const sid = input.sessionId
  lines.push(`- **会话**：${input.sessionTitle || '未命名会话'}${sid !== undefined && sid !== null && sid !== '' ? `（ID：${sid}）` : ''}`)
  lines.push(`- **模型**：${answer.model || '未知模型'}`)
  lines.push(`- **版本**：v${answer.versionIndex + 1}/${answer.versionTotal}`)
  lines.push(`- **生成时间**：${formatTime(input.generatedAt ?? new Date())}`)
  if (answer.createdAt) lines.push(`- **回答时间**：${formatTime(answer.createdAt)}`)
  lines.push(`- **引用来源数**：${answer.sources.length}`)
  lines.push('', '---', '', '## 问题', '', input.question || '（未找到对应提问）', '', '## 回答', '', answer.content || '（空回答）', '')
  lines.push('## 引用来源', '', ...sourceLinesMarkdown(answer.sources))
  lines.push('', '---', '', '*导出自 AI Diagnostic Platform*')
  return lines.join('\n')
}

export interface SessionAnswerExport {
  question?: string | null
  answer: AnswerEvidence
}

export interface SessionExportInput {
  title?: string | null
  sessionId?: number | string | null
  answers: SessionAnswerExport[]
  generatedAt?: Date | string | number
}

export function buildSessionMarkdown(input: SessionExportInput): string {
  const lines: string[] = []
  const hasMock = input.answers.some(a => isMockModel(a.answer.model))
  if (hasMock) lines.push(`> ⚠️ ${MOCK_DISCLAIMER}`, '')
  lines.push(`# ${input.title || '对话记录'}`, '')
  lines.push(`- **会话 ID**：${input.sessionId ?? '未知'}`)
  lines.push(`- **导出时间**：${formatTime(input.generatedAt ?? new Date())}`)
  lines.push(`- **回答数量**：${input.answers.length}`)
  lines.push(`- **包含演示模式回答**：${hasMock ? '是' : '否'}`)
  lines.push('', '---', '')
  input.answers.forEach((item, i) => {
    const a = item.answer
    lines.push(`## 回答 ${i + 1}`, '')
    lines.push(`- **模型**：${a.model || '未知模型'}`)
    lines.push(`- **版本**：v${a.versionIndex + 1}/${a.versionTotal}`)
    if (a.createdAt) lines.push(`- **回答时间**：${formatTime(a.createdAt)}`)
    lines.push('', '### 问题', '', item.question || '（未找到对应提问）', '', '### 回答', '', a.content || '（空回答）', '')
    lines.push('### 引用来源', '', ...sourceLinesMarkdown(a.sources), '')
    lines.push('---', '')
  })
  lines.push('*导出自 AI Diagnostic Platform*')
  return lines.join('\n')
}

export function safeFilenamePart(value: unknown, fallback = 'x'): string {
  const s = String(value ?? '').replace(/[<>:"/\\|?*\s]+/g, '_').replace(/_+/g, '_').replace(/^_+|_+$/g, '')
  return s || fallback
}

export function answerDownloadFilename(sessionId: unknown, messageId: unknown, versionIdx: number): string {
  return `回答-${safeFilenamePart(sessionId, 'session')}-${safeFilenamePart(messageId, 'message')}-v${Math.max(0, versionIdx) + 1}.md`
}

export function sessionDownloadFilename(title: string | null | undefined, generatedAt: Date = new Date()): string {
  const cleanTitle = String(title || '对话记录').replace(/[<>:"/\\|?*]/g, '').slice(0, 50).trim() || '对话记录'
  const stamp = generatedAt.toISOString().slice(0, 19).replace(/:/g, '-')
  return `${cleanTitle}_${stamp}.md`
}

/** 以 Markdown 文件下载；失败抛出，由调用方提示用户 */
export function downloadMarkdownFile(content: string, filename: string): void {
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.style.display = 'none'
  document.body.appendChild(link)
  try {
    link.click()
  } finally {
    document.body.removeChild(link)
  }
  // 延迟释放，避免部分浏览器在下载尚未启动时 URL 已失效
  setTimeout(() => {
    try { URL.revokeObjectURL(url) } catch { /* ignore */ }
  }, 1000)
}

// ── 反馈回执 ──────────────────────────────────────────────────

export function receiptIdentifier(receipt: any): string {
  const id = receipt?.receipt_no || receipt?.id
  return id === undefined || id === null ? '' : String(id)
}

export function isReceiptActive(receipt: any): boolean {
  if (!receipt) return false
  return receipt.status !== 'withdrawn' && !receipt.withdrawn_at && receipt.is_active !== false
}

/** 回执状态文案：待分诊 / 待审核 / 已采纳 / 已修复或已关闭 / 无需修改 / 已撤回 */
export function receiptStatusLabel(receipt: any): string {
  if (!receipt) return ''
  const status = String(receipt.status || '').toLowerCase()
  const process = String(receipt.process_status || '').toLowerCase()
  if (status === 'withdrawn' || receipt.withdrawn_at) return '已撤回'
  if (status === 'rejected' || process === 'ignored') return '无需修改'
  if (process === 'closed') return '已修复或已关闭'
  if (status === 'approved') return '已采纳'
  if (status === 'pending' || !status || process === 'triaged' || process === 'in_progress' || process === 'open') {
    return receipt.kind === 'helpful' ? '待分诊' : '待审核'
  }
  return receipt.kind === 'helpful' ? '待分诊' : '待审核'
}

export function receiptStatusClass(receipt: any): string {
  const label = receiptStatusLabel(receipt)
  if (label === '已采纳' || label === '已修复或已关闭') return 'approved'
  if (label === '已撤回' || label === '无需修改') return 'withdrawn'
  return 'pending'
}

export function receiptGolden(receipt: any): boolean {
  return receipt?.golden_sample_id !== undefined && receipt?.golden_sample_id !== null
}

/** 提交接口返回 → 标准回执对象（不本地猜测 receipt_no/status：以后端返回为准） */
export function normalizeSubmitReceipt(result: any, fallback?: Partial<FeedbackReceipt>): FeedbackReceipt {
  const src: any = result?.receipt && typeof result.receipt === 'object' ? { ...result, ...result.receipt } : (result || {})
  const receipt: FeedbackReceipt = {
    ...(fallback || {}),
    ...src,
    id: src.id ?? result?.id ?? fallback?.id,
    receipt_no: src.receipt_no ?? result?.receipt_no ?? fallback?.receipt_no,
    kind: src.kind ?? result?.kind ?? fallback?.kind,
    status: src.status ?? result?.status ?? fallback?.status ?? 'pending',
    type_code: src.type_code ?? result?.type_code ?? fallback?.type_code ?? null,
    content: src.content ?? result?.content ?? fallback?.content ?? null,
  }
  return receipt
}

export function cloneReceipt(receipt: FeedbackReceipt): FeedbackReceipt {
  return { ...receipt }
}

/** 回执归属的版本下标：旧反馈无 answer_version 时 fallback 到最新版本（无版本数组则当前） */
export function receiptVersionIndex(msg: any, receipt: any): number {
  const total = Array.isArray(msg?.versions) ? msg.versions.length : 0
  if (receipt?.answer_version === undefined || receipt?.answer_version === null) {
    return total ? total - 1 : 0
  }
  const raw = Number(receipt.answer_version)
  if (!Number.isFinite(raw)) return total ? total - 1 : 0
  const idx = Math.trunc(raw)
  if (!total) return 0
  return Math.min(Math.max(idx, 0), total - 1)
}
