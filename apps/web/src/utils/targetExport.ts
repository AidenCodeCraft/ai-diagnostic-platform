import {
  resolveAnswerEvidence,
  questionForAnswer,
  isMockModel,
  MOCK_DISCLAIMER,
  safeFilenamePart,
} from './feedbackReceipt'
import { diagnosisHeaderFields, diagnosisHeaderMarkdownLines } from './diagnosisHeader'

export type ExportScope = 'session' | 'last' | 'selected'
export type ExportFormat = 'markdown' | 'pdf'
export type AttachmentExportMode = 'summary' | 'full'
export type DeliveryExportMode = 'reference' | 'package'

export interface ExportOptions {
  scope: ExportScope
  format: ExportFormat
  attachmentMode: AttachmentExportMode
  /** reference：只保留既有引用摘要；package：在报告末尾附可核对的交付包证据 */
  deliveryMode: DeliveryExportMode
  hideInternal: boolean
  includeDeviceFault: boolean
  selectedIds: string[]
}

export interface ExportPreview {
  filename: string
  characters: number
  lines: number
  estimatedPages: number
  includedCount: number
  title: string
  excerptStart: string
  excerptEnd: string
  included: string[]
  notIncluded: string[]
}

export function defaultExportOptions(scope: ExportScope = 'session', format: ExportFormat = 'markdown'): ExportOptions {
  return {
    scope, format, attachmentMode: 'summary', deliveryMode: 'reference',
    hideInternal: true, includeDeviceFault: false, selectedIds: [],
  }
}

export function messageExportId(msg: any): string {
  return String(msg?._dbId ?? msg?.id ?? '')
}

export function exportableMessages(messages: any[]): any[] {
  return (Array.isArray(messages) ? messages : []).filter((m: any) =>
    m && (m.role === 'user' || (m.role === 'assistant' && String(m.content || '').trim())))
}

/** 仅导出用户勾选（或最近一条回答/整段会话），始终返回时间升序副本。 */
export function selectExportMessages(messages: any[], options: Pick<ExportOptions, 'scope' | 'selectedIds'>): any[] {
  const all = [...exportableMessages(messages)].sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0))
  if (options.scope === 'session') return all
  if (options.scope === 'last') {
    const lastIdx = all.map((m, i) => ({ m, i })).reverse().find(x => x.m.role === 'assistant' && String(x.m.content || '').trim())?.i
    if (lastIdx === undefined) return []
    const picked = [all[lastIdx]]
    const user = [...all.slice(0, lastIdx)].reverse().find(m => m.role === 'user')
    if (user) picked.unshift(user)
    return picked
  }
  const wanted = new Set(options.selectedIds.map(String))
  return all.filter(m => wanted.has(messageExportId(m)) && (m.role === 'user' || String(m.content || '').trim()))
}

/** 隐藏工具日志/内部推理/内部路径：按行剔除，绝不触碰 thinking 字段（导出器从不读取它）。 */
export function sanitizeAnswerForExport(text: string, hideInternal: boolean): string {
  const raw = String(text || '')
  if (!hideInternal) return raw
  return raw.split('\n').filter(line => {
    const s = line.trim()
    if (!s) return true
    if (/^(\[进度\]|\[工具|工具调用[:：]|tool[_ ]?call\b|internal[_ ]?log\b|thinking[:：])/i.test(s)) return false
    if (/^(?:\/app\/|backend\/|apps\/web\/|[A-Za-z]:\\)/.test(s)) return false
    if (/\[(?:内部路径|工具日志)\]/.test(s)) return false
    return true
  }).map(line => line
    // 行内路径（例如“详见 /app/data/x.log”）同样遮蔽，避免只过滤行首时泄漏
    .replace(/(?:\/app\/[^\s，。；;）)\]]+|[A-Za-z]:\\[^\s，。；;）)\]]+|(?:backend|apps\/web)\/[^\s，。；;）)\]]+)/g, '[内部路径已隐藏]')
    .replace(/\[(?:内部路径|工具日志)\]/g, '[内部信息已隐藏]'))
    .join('\n').replace(/\n{3,}/g, '\n\n').trim()
}

function formatMessageTime(value: any): string {
  if (value === null || value === undefined || value === '') return ''
  const date = typeof value === 'number' || /^\d+$/.test(String(value))
    ? new Date(Number(value))
    : new Date(String(value))
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN')
}

function fileNamesOf(msg: any): string[] {
  return Array.isArray(msg?.files) ? msg.files.map((f: any) => String(f?.name || '')).filter(Boolean) : []
}

function fileMetaLines(msg: any): string[] {
  if (!Array.isArray(msg?.files) || !msg.files.length) return []
  return msg.files.map((f: any) => `  - ${String(f?.name || '附件')}（${String(f?.type || '未知类型')}${f?.size ? `，${Math.round(Number(f.size) / 1024)} KB` : ''}）`)
}

export interface DeliveryReferenceEvidence {
  index: number
  title: string
  detail?: string
  excerpt?: string
}

export interface DeliveryAnswerEvidence {
  answerNo: number
  versionIndex: number
  versionTotal: number
  model: string
  references: DeliveryReferenceEvidence[]
}

export interface DeliveryScreenshotEvidence {
  label: string
  description: string
  text?: string
}

export interface DeliveryLogExcerpt {
  label: string
  text: string
}

export interface DeliveryEvidenceSummary {
  answers: DeliveryAnswerEvidence[]
  screenshots: DeliveryScreenshotEvidence[]
  logExcerpts: DeliveryLogExcerpt[]
  logFiles: string[]
}

function cleanEvidenceText(value: unknown, maxLength = 400): string {
  if (value === null || value === undefined) return ''
  const cleaned = sanitizeAnswerForExport(String(value), true)
    .replace(/\r\n?/g, '\n')
    .split('\n')
    .map(line => line.replace(/[ \t]+/g, ' ').trim())
    .filter(Boolean)
    .join(' ')
  return cleaned.length > maxLength ? `${cleaned.slice(0, maxLength)}…` : cleaned
}

function cleanEvidenceBlock(value: unknown, maxLength = 1200): string {
  if (value === null || value === undefined) return ''
  const cleaned = sanitizeAnswerForExport(String(value), true).replace(/\r\n?/g, '\n').trim()
  return cleaned.length > maxLength ? `${cleaned.slice(0, maxLength)}…` : cleaned
}

function firstEvidenceValue(...values: unknown[]): unknown {
  return values.find(v => v !== null && v !== undefined && String(v).trim() !== '')
}

function referenceEvidence(source: any, index: number): DeliveryReferenceEvidence {
  if (source === null || source === undefined) return { index, title: '未命名引用' }
  if (typeof source !== 'object') {
    return { index, title: cleanEvidenceText(source, 160) || '未命名引用' }
  }
  const rawTitle = firstEvidenceValue(
    source.title, source.name, source.document_title, source.doc_name,
    source.source, source.source_name, source.file_name,
  )
  const rawId = firstEvidenceValue(source.doc_id, source.document_id, source.kb_id, source.knowledge_id, source.id, source.num)
  const title = cleanEvidenceText(rawTitle, 160) || (rawId !== undefined ? `引用 ${index}` : '未命名引用')
  const details: string[] = []
  const kind = cleanEvidenceText(source.kind ?? source.type ?? source.source_type, 40)
  if (rawId !== undefined) {
    const id = cleanEvidenceText(rawId, 80)
    if (id && id !== title) details.push(`ID：${id}`)
  }
  const section = cleanEvidenceText(firstEvidenceValue(source.section, source.section_title, source.section_key), 120)
  if (section) details.push(`位置：${section}`)
  if (kind) details.push(`类型：${kind}`)
  const excerpt = cleanEvidenceText(firstEvidenceValue(source.excerpt, source.snippet, source.description, source.note), 260)
  return {
    index, title,
    ...(details.length ? { detail: details.join('；') } : {}),
    ...(excerpt ? { excerpt } : {}),
  }
}

/**
 * 仅从传入的选中消息中整理证据；不读取 thinking，也不读取工具日志字段。
 * 所有值都经过与回答正文相同的内部信息清理；缺失的截图校对/日志摘录不会被补写。
 */
export function collectDeliveryEvidence(messages: any[], fallbackModel?: string | null): DeliveryEvidenceSummary {
  const picked = Array.isArray(messages) ? messages : []
  const answers: DeliveryAnswerEvidence[] = []
  const screenshots: DeliveryScreenshotEvidence[] = []
  const logExcerpts: DeliveryLogExcerpt[] = []
  const logFiles: string[] = []
  const seenScreenshot = new Set<string>()
  const seenScreenshotText = new Set<string>()
  const seenScreenshotId = new Set<string>()
  const seenLog = new Set<string>()
  const seenLogFile = new Set<string>()

  const addScreenshot = (label: string, description: string, text?: string) => {
    const safeLabel = cleanEvidenceText(label, 100) || '截图引用'
    const safeDescription = cleanEvidenceText(description, 180)
    const safeText = text ? cleanEvidenceBlock(text, 1000) : ''
    if (safeText && seenScreenshotText.has(safeText)) return
    const key = `${safeLabel}\u0000${safeDescription}\u0000${safeText}`
    if (seenScreenshot.has(key)) return
    seenScreenshot.add(key)
    if (safeText) seenScreenshotText.add(safeText)
    screenshots.push({ label: safeLabel, description: safeDescription, ...(safeText ? { text: safeText } : {}) })
  }

  const addLogExcerpt = (label: string, text: unknown) => {
    const safeLabel = cleanEvidenceText(label, 100) || '关键日志摘录'
    const safeText = cleanEvidenceBlock(text, 1200)
    if (!safeText) return
    const key = `${safeLabel}\u0000${safeText}`
    if (seenLog.has(key)) return
    seenLog.add(key)
    logExcerpts.push({ label: safeLabel, text: safeText })
  }

  const addLogFile = (value: unknown) => {
    const name = cleanEvidenceText(value, 140)
    if (!name || seenLogFile.has(name)) return
    seenLogFile.add(name)
    logFiles.push(name)
  }

  let answerNo = 0
  picked.forEach((m: any) => {
    // 1) 选中回答的当前激活版本引用证据
    if (m?.role === 'assistant' && String(m.content || '').trim()) {
      answerNo += 1
      const answer = resolveAnswerEvidence(m, fallbackModel)
      answers.push({
        answerNo,
        versionIndex: answer.versionIndex,
        versionTotal: answer.versionTotal,
        model: cleanEvidenceText(answer.model, 80) || '未知模型',
        references: answer.sources.map((s: any, i: number) => referenceEvidence(s, i + 1)),
      })

      // 引用中明确标记为日志的条目，仅取已有摘录或名称，不读取工具调用日志
      answer.sources.forEach((s: any) => {
        if (!s || typeof s !== 'object') return
        const kind = String(s.kind ?? s.type ?? s.source_type ?? '')
        if (!/(?:^|_)(?:log|logs|logfile)|日志/i.test(kind)) return
        const label = firstEvidenceValue(s.title, s.name, s.document_title, s.doc_name, s.file_name, s.filename) ?? '关键日志'
        const text = firstEvidenceValue(s.excerpt, s.snippet, s.content, s.text)
        if (text !== undefined) addLogExcerpt(cleanEvidenceText(label, 100), text)
        else addLogFile(label)
      })
    }

    // 2) 已校对截图与截图引用编号/说明
    const content = String(m?.content || '')
    const marker = /\[截图校对文本[：:]([\s\S]*?)\]/g
    let markerMatch: RegExpExecArray | null
    while ((markerMatch = marker.exec(content)) !== null) {
      const inner = markerMatch[1] || ''
      const part = /图\s*(\d+)\s*[：:]\s*([\s\S]*?)(?=；\s*图\s*\d+\s*[：:]|$)/g
      let partMatch: RegExpExecArray | null
      while ((partMatch = part.exec(inner)) !== null) {
        const text = partMatch[2]?.trim()
        if (text) addScreenshot(`图${partMatch[1]}`, '已校对文本（随提问发送）', text)
      }
    }

    const screenshotArrays = [
      Array.isArray(m?.screenshots) ? m.screenshots : [],
      Array.isArray(m?.images) ? m.images : [],
      ...(m?.evidence && typeof m.evidence === 'object'
        ? [Array.isArray(m.evidence.screenshots) ? m.evidence.screenshots : [], Array.isArray(m.evidence.images) ? m.evidence.images : []]
        : []),
    ]
    screenshotArrays.flat().forEach((img: any) => {
      if (!img || typeof img !== 'object') return
      const rawId = firstEvidenceValue(img.imageId, img.image_id, img.id)
      const rawName = firstEvidenceValue(img.name, img.fileName, img.file_name, img.filename, img.image_name, img.title)
      const id = rawId !== undefined ? cleanEvidenceText(rawId, 60) : ''
      const label = cleanEvidenceText(rawName, 100) || (id ? `截图 ID ${id}` : '截图引用')
      if (id) {
        if (seenScreenshotId.has(id)) return
        seenScreenshotId.add(id)
      }
      const notes: string[] = []
      const region = cleanEvidenceText(firstEvidenceValue(img.region, img.area), 100)
      if (region) notes.push(`区域：${region}`)
      const caption = cleanEvidenceText(firstEvidenceValue(img.caption, img.description, img.note, img.remark), 140)
      if (caption) notes.push(`说明：${caption}`)
      const saved = img.proofreadSaved === true || img.proofread_saved === true
      const proofread = saved
        ? firstEvidenceValue(img.correctedText, img.corrected_text, img.proofreadText, img.proofread_text)
        : undefined
      if (proofread !== undefined && proofread !== null) {
        addScreenshot(label, notes.length ? notes.join('；') : '已校对截图（已保存校对文本）', String(proofread))
      } else {
        addScreenshot(label, notes.length ? notes.join('；') : '仅引用截图编号/名称，未提供已校对文本')
      }
    })
    if (Array.isArray(m?.imageIds)) {
      m.imageIds.forEach((rawId: any) => {
        if (rawId === null || rawId === undefined) return
        const id = cleanEvidenceText(rawId, 60)
        if (!id || seenScreenshotId.has(id)) return
        seenScreenshotId.add(id)
        addScreenshot(`截图 ID ${id}`, '仅引用编号，未提供已校对文本')
      })
    }

    // 3) 关键日志摘录与日志附件清单（仅已有字段/附件元数据）
    const logFields = ['logExcerpts', 'log_excerpts', 'logs', 'logEvidence', 'log_evidence', 'keyLogs', 'key_logs']
    logFields.forEach(field => {
      const value = m?.[field]
      if (value === null || value === undefined) return
      const entries = Array.isArray(value) ? value : [value]
      entries.forEach((entry: any) => {
        if (typeof entry === 'string') {
          addLogExcerpt('关键日志摘录', entry)
          return
        }
        if (!entry || typeof entry !== 'object') return
        const label = cleanEvidenceText(firstEvidenceValue(entry.label, entry.title, entry.name, entry.filename, entry.file_name, entry.log_id, entry.id), 100) || '关键日志摘录'
        const text = firstEvidenceValue(entry.excerpt, entry.content, entry.text, entry.snippet, entry.excerpt_text, entry.message)
          ?? (Array.isArray(entry.lines) ? entry.lines.join('\n') : undefined)
        if (typeof text === 'string' && text.trim()) addLogExcerpt(label, text)
        else addLogFile(label)
      })
    })
    if (Array.isArray(m?.files)) {
      m.files.forEach((f: any) => {
        if (f && typeof f === 'object') addLogFile(firstEvidenceValue(f.name, f.filename, f.file_name, f.label))
      })
    }
  })

  return { answers, screenshots, logExcerpts, logFiles }
}

/** 交付包附录：只整理已有引用、已校对截图/引用编号和已有日志摘录或附件名称。 */
export function buildDeliveryAppendix(messages: any[], fallbackModel?: string | null): string[] {
  const evidence = collectDeliveryEvidence(messages, fallbackModel)
  const out: string[] = [
    '---', '',
    '## 交付包证据清单', '',
    '> 以下仅依据本次导出范围内的消息及其当前激活版本整理；未提供的内容明确标注，不补写或推测。', '',
    '### 选中版本引用证据', '',
  ]
  if (!evidence.answers.length) {
    out.push('- 未包含：本次范围内没有可导出的回答。', '')
  } else {
    evidence.answers.forEach(ans => {
      out.push(`#### 回答 ${ans.answerNo}（v${ans.versionIndex + 1}/${ans.versionTotal}，${ans.model}）`, '')
      if (!ans.references.length) {
        out.push('- 未提供引用来源。', '')
        return
      }
      ans.references.forEach(ref => {
        out.push(`- 引用 ${ref.index}：${ref.title}${ref.detail ? `（${ref.detail}）` : ''}`)
        if (ref.excerpt) out.push(`  - 说明：${ref.excerpt}`)
      })
      out.push('')
    })
  }

  out.push('### 已校对截图与截图引用', '')
  if (!evidence.screenshots.length) {
    out.push('- 未包含：本次范围内未提供已校对截图或截图引用编号/说明。', '')
  } else {
    evidence.screenshots.forEach(s => {
      out.push(`- ${s.label}：${s.description}`)
      if (s.text) out.push(`  - 校对文本：${s.text}`)
    })
    out.push('')
  }

  out.push('### 关键日志摘录与清单', '')
  if (!evidence.logExcerpts.length && !evidence.logFiles.length) {
    out.push('- 未包含：本次范围内未提供关键日志摘录或日志附件清单。', '')
  } else {
    if (evidence.logExcerpts.length) {
      out.push('#### 关键日志摘录', '')
      evidence.logExcerpts.forEach(item => {
        out.push(`- ${item.label}：`)
        item.text.split('\n').forEach(line => out.push(`  > ${line}`))
      })
      out.push('')
    } else {
      out.push('- 关键日志原文摘录：未提供。', '')
    }
    if (evidence.logFiles.length) {
      out.push('#### 日志附件清单（仅名称，不含原始文件）', '')
      evidence.logFiles.forEach(name => out.push(`- ${name}`))
      out.push('')
    }
  }
  out.push('> 原始日志文件与附件原始内容不在导出范围内。', '')
  return out
}

function clipExportExcerpt(text: string, fromEnd: boolean, maxLength = 260): string {
  if (!text) return ''
  if (text.length <= maxLength) return text
  return fromEnd ? `…${text.slice(-maxLength)}` : `${text.slice(0, maxLength)}…`
}

function exportChecklist(
  messages: any[], options: ExportOptions, evidence: DeliveryEvidenceSummary,
  meta: { deviceFault?: boolean; faultCode?: boolean; headerExplicit?: boolean; headerLabels?: string[] } = {},
): { included: string[]; notIncluded: string[] } {
  const included: string[] = ['回答正文（仅当前激活版本）', '模型、时间与版本信息']
  const notIncluded: string[] = ['思维过程（thinking）']
  const referenceCount = evidence.answers.reduce((sum, ans) => sum + ans.references.length, 0)
  if (referenceCount) included.push(`引用来源（${referenceCount} 条）`)
  else notIncluded.push('引用来源（未提供）')
  if (options.hideInternal) notIncluded.push('工具调用日志与内部路径')
  else included.push('工具日志与内部路径原文（已关闭“隐藏内部路径和工具日志”）')
  if (options.deliveryMode === 'package') {
    included.push('交付包证据附录：选中版本引用证据清单')
    if (evidence.screenshots.length) included.push(`已校对截图 / 截图引用（${evidence.screenshots.length} 项）`)
    else notIncluded.push('已校对截图 / 截图引用（未提供）')
    if (evidence.logExcerpts.length) included.push(`关键日志摘录（${evidence.logExcerpts.length} 条）`)
    if (evidence.logFiles.length) included.push(`日志附件清单（${evidence.logFiles.length} 个，仅名称）`)
    if (!evidence.logExcerpts.length && !evidence.logFiles.length) notIncluded.push('关键日志摘录 / 清单（未包含）')
    else if (!evidence.logExcerpts.length) notIncluded.push('关键日志原文摘录（未提供）')
    notIncluded.push('原始日志文件与附件原始内容')
  } else {
    notIncluded.push('交付包证据附录（引用说明、截图与关键日志；未启用“交付包”模式）')
  }
  const hasAttachments = messages.some((m: any) => Array.isArray(m?.files) && m.files.length > 0)
  if (hasAttachments) {
    if (options.attachmentMode === 'summary') {
      included.push('附件引用摘要（名称与数量）')
      notIncluded.push('附件类型与大小（未选择“附带附件清单”）')
    } else {
      included.push('附件清单（名称/类型/大小）')
    }
  } else {
    notIncluded.push('附件（本次范围内未提供）')
  }
  if (options.includeDeviceFault) {
    if (meta.headerExplicit) {
      // 会话抬头模式：只列出用户真实填写的字段；未填写时明确不生成、不推断。
      if (meta.headerLabels && meta.headerLabels.length) included.push(`诊断抬头：${meta.headerLabels.join('、')}`)
      else notIncluded.push('诊断抬头（当前会话未填写，不生成）')
    } else {
      included.push(meta.faultCode ? '设备型号、故障标题与故障码' : '设备型号与故障标题')
    }
  } else {
    notIncluded.push(meta.headerExplicit ? '诊断抬头（未勾选“添加设备型号和故障标题”）' : '设备型号与故障标题（未勾选）')
  }
  included.push(options.format === 'pdf' ? '浏览器内生成的 PDF' : 'Markdown 文件')
  return { included, notIncluded }
}

export function deriveSessionMeta(messages: any[], fallback?: { title?: string | null; model?: string | null }): { deviceModel: string; faultTitle: string; model: string } {
  const text = exportableMessages(messages).map(m => String(m.role === 'user' ? m.content : '')).join('\n')
  const deviceMatch = text.match(/(?:设备型号|车型|机型)\s*[:：]\s*([^\s，,。；;]{1,24})/)
    || text.match(/\b([A-Z]{1,5}[-_][A-Za-z0-9]{2,15})\b/)
  const faultMatch = text.match(/^([^\n。！？]{2,20}(?:故障|异常|无法|不上电|黑屏|报错|死机|无法启动|无输出|不工作)[^\n。！？]{0,16})/m)
  const models = messages.filter((m: any) => m?.role === 'assistant').map((m: any) => resolveAnswerEvidence(m, fallback?.model).model).filter(Boolean)
  return {
    deviceModel: deviceMatch?.[1] || '未注明',
    faultTitle: faultMatch?.[1]?.trim() || String(fallback?.title || '未注明'),
    model: models[models.length - 1] || fallback?.model || '未知模型',
  }
}

export function previewExport(
  messages: any[],
  options: ExportOptions,
  meta: {
    sessionId?: number | string; title?: string | null; now?: Date; model?: string | null
    faultCode?: string | null; deviceModel?: string | null; faultTitle?: string | null
    /** true：使用用户填写的会话抬头，未填字段不生成、不用启发式推断补写 */
    headerExplicit?: boolean
  } = {},
): ExportPreview {
  const picked = selectExportMessages(messages, options)
  const now = meta.now || new Date()
  const title = meta.title || '对话记录'
  const stamp = now.toISOString().slice(0, 10).replace(/-/g, '')
  const ext = options.format === 'pdf' ? 'pdf' : 'md'
  const suffix = options.scope === 'last' ? '-最近回答' : options.scope === 'selected' ? `-已选${picked.filter(m => m.role === 'assistant').length}条` : ''
  const filename = `${safeFilenamePart(title, '对话记录')}${suffix}-${stamp}.${ext}`
  const built = buildTargetMarkdown(messages, options, { ...meta, now })
  const characters = built.length
  const lines = built ? built.split('\n').length : 0
  // 按约 700 字/页估算，仅作预览，不承诺精确分页
  const estimatedPages = Math.max(1, Math.ceil(characters / 700))
  const evidence = collectDeliveryEvidence(picked, meta.model)
  const headerLabels = meta.headerExplicit
    ? diagnosisHeaderFields({ deviceModel: meta.deviceModel ?? '', faultCode: meta.faultCode ?? '', faultTitle: meta.faultTitle ?? '' }).map(f => f.label)
    : []
  const checklist = exportChecklist(picked, options, evidence, {
    faultCode: !!meta.faultCode, headerExplicit: !!meta.headerExplicit, headerLabels,
  })
  return {
    filename, characters, lines, estimatedPages, title,
    includedCount: picked.filter(m => m.role === 'assistant').length,
    excerptStart: clipExportExcerpt(built, false),
    excerptEnd: clipExportExcerpt(built, true),
    included: checklist.included,
    notIncluded: checklist.notIncluded,
  }
}

export interface ExportBuildMeta {
  sessionId?: number | string
  title?: string | null
  model?: string | null
  deviceModel?: string | null
  faultCode?: string | null
  faultTitle?: string | null
  /** true：deviceModel/faultTitle/faultCode 来自用户填写的会话抬头；未填字段不输出、不推断 */
  headerExplicit?: boolean
  generatedAt?: Date
  now?: Date
}

/** 纯函数：根据导出选项生成完整 Markdown（刻意不读取 thinking 或任何工具字段）。 */
export function buildTargetMarkdown(messages: any[], options: ExportOptions, meta: ExportBuildMeta = {}): string {
  const picked = selectExportMessages(messages, options)
  if (!picked.length) return ''
  const now = meta.now || meta.generatedAt || new Date()
  const derived = deriveSessionMeta(messages, { title: meta.title, model: meta.model })
  const title = meta.title || '对话记录'
  const out: string[] = [`# ${title}`, '']
  out.push(`- 导出时间：${now.toLocaleString('zh-CN')}`)
  if (meta.sessionId) out.push(`- 会话 ID：${meta.sessionId}`)
  if (options.includeDeviceFault) {
    if (meta.headerExplicit) {
      const headerLines = diagnosisHeaderMarkdownLines({
        deviceModel: meta.deviceModel ?? '', faultCode: meta.faultCode ?? '', faultTitle: meta.faultTitle ?? '',
      })
      if (headerLines.length) out.push(...headerLines)
      else out.push('- 诊断抬头：未填写')
    } else {
      out.push(`- 设备型号：${meta.deviceModel || derived.deviceModel}`)
      out.push(`- 故障标题：${meta.faultTitle || derived.faultTitle}`)
      if (meta.faultCode) out.push(`- 故障码：${meta.faultCode}`)
    }
  }
  out.push(`- 范围：${options.scope === 'session' ? '整段会话' : options.scope === 'last' ? '最近一条回答' : '勾选消息'}`)
  out.push(`- 包含回答数：${picked.filter(m => m.role === 'assistant').length}`)
  out.push('')
  let answerNo = 0
  picked.forEach((m: any) => {
    if (m.role === 'user') {
      out.push('## 问题', '', String(m.content || '').trim(), '')
      const files = fileNamesOf(m)
      if (files.length) {
        if (options.attachmentMode === 'summary') {
          out.push(`> 附件引用摘要：${files.length} 个文件（${files.join('、')}）`, '')
        } else {
          out.push('### 附件清单', '', ...fileMetaLines(m), '')
        }
      }
      return
    }
    if (m.role !== 'assistant' || !String(m.content || '').trim()) return
    answerNo += 1
    const answer = resolveAnswerEvidence(m, meta.model)
    const content = sanitizeAnswerForExport(answer.content, options.hideInternal)
    out.push(`## 回答 ${answerNo}`, '')
    out.push(`- 模型：${answer.model || '未知模型'}${isMockModel(answer.model) ? '（演示模型）' : ''}`)
    if (m.createdAt) out.push(`- 时间：${formatMessageTime(m.createdAt)}`)
    out.push(`- 版本：v${answer.versionIndex + 1}/${answer.versionTotal}`, '')
    if (isMockModel(answer.model)) out.push(`> ${MOCK_DISCLAIMER}`, '')
    out.push(content, '')
    if (answer.sources.length) {
      out.push('### 引用来源', '')
      answer.sources.forEach((s: any, i: number) => {
        out.push(`${i + 1}. ${typeof s === 'string' ? s : String(s?.title || s?.name || s?.doc_id || s?.id || '未命名来源')}`)
      })
      out.push('')
    }
  })
  if (options.deliveryMode === 'package') out.push(...buildDeliveryAppendix(picked, meta.model))
  out.push('---', '', '*导出自 AI Diagnostic Platform；默认不包含内部推理、工具日志或内部路径。*')
  return out.join('\n')
}

/** 纯函数：用于 PDF/打印的浅色安全 HTML。所有动态内容转义。 */
export function buildExportPrintableHtml(markdown: string, title: string): string {
  const esc = (s: string) => s.replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] as string))
  const body = markdown.split('\n').map(line => {
    if (/^# /.test(line)) return `<h1>${esc(line.slice(2))}</h1>`
    if (/^## /.test(line)) return `<h2>${esc(line.slice(3))}</h2>`
    if (/^### /.test(line)) return `<h3>${esc(line.slice(4))}</h3>`
    if (/^> /.test(line)) return `<blockquote>${esc(line.slice(2))}</blockquote>`
    if (/^---+$/.test(line)) return '<hr/>'
    return line.trim() ? `<p>${esc(line)}</p>` : ''
  }).join('\n')
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/><title>${esc(title)}</title><style>body{font-family:"Microsoft YaHei",system-ui,sans-serif;max-width:820px;margin:32px auto;padding:0 24px;line-height:1.7;color:#111}h1{font-size:26px}h2{margin-top:28px;border-bottom:1px solid #ddd;padding-bottom:6px}blockquote{border-left:3px solid #94a3b8;margin:12px 0;padding:4px 14px;color:#475569}@media print{body{margin:0;max-width:none}}</style></head><body>${body}</body></html>`
}

export { isMockModel }
