import { diffText, type DiffPart } from './textDiff'

export const UNKNOWN_VERSION_TIME = '未知时间'
export const UNKNOWN_VERSION_MODEL = '未知模型'

/**
 * 消息版本可能来自旧数据：只信任该版本记录自身的内容与元数据，
 * 缺失 model/time 时明确标为未知，不借用消息上的 createdAt 冒充版本时间。
 */
export interface ComparableVersion {
  /** 在 msg.versions 数组中的真实 0 基下标 */
  index: number
  label: string
  content: string
  model: string
  time: string
  /** 该版本记录自身缺少可用时间（不拿消息时间或相邻版本时间替代） */
  timeUnknown: boolean
  sources: string[]
  /** 同一轮用户问题在对应版本下的内容（旧数据可能没有）。 */
  _question?: string
}

export interface VersionComparison {
  left: ComparableVersion
  right: ComparableVersion
  /** 实际参与对比的下标（越界入参被夹到合法范围） */
  leftIndex: number
  rightIndex: number
  /** 左右两侧选择了同一个版本下标 */
  sameVersion: boolean
  question: { left: string; right: string; changed: boolean }
  answer: { left: DiffPart[]; right: DiffPart[] }
  /** 按「左侧 → 右侧」方向：右侧新增字符数、左侧删除字符数 */
  added: number
  removed: number
  summary: string
}

function totalVersions(msg: any): number {
  return Array.isArray(msg?.versions) ? msg.versions.length : 0
}

/** 把版本下标夹到 [0, total-1]；非法/空列表回落到 0（仅在无版本可用时作为占位）。 */
export function clampVersionIndex(index: number, total: number): number {
  if (!Number.isFinite(total) || total <= 0) return 0
  const n = Number(index)
  if (!Number.isFinite(n)) return 0
  return Math.min(Math.max(0, Math.trunc(n)), Math.trunc(total) - 1)
}

/**
 * 仅当消息显式携带有效的 activeVersion / active_version（0 基下标且落在 versions 范围内）时返回该下标；
 * 缺失或越界返回 null（当前版本未知，不猜测为第一版或最后一版）。
 */
export function explicitActiveVersionIndex(msg: any, total = totalVersions(msg)): number | null {
  const raw = msg?.activeVersion ?? msg?.active_version
  if (raw === undefined || raw === null || raw === '' || typeof raw === 'boolean') return null
  const n = Number(raw)
  if (!Number.isInteger(n) || n < 0 || n >= total) return null
  return n
}

function versionTime(version: any): { time: string; unknown: boolean } {
  if (!version || typeof version !== 'object') return { time: UNKNOWN_VERSION_TIME, unknown: true }
  const raw = version.createdAt ?? version.created_at ?? version.updatedAt ?? version.updated_at
  if (raw === undefined || raw === null) return { time: UNKNOWN_VERSION_TIME, unknown: true }
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw)) return { time: UNKNOWN_VERSION_TIME, unknown: true }
    const date = new Date(raw)
    return Number.isNaN(date.getTime())
      ? { time: UNKNOWN_VERSION_TIME, unknown: true }
      : { time: date.toLocaleString('zh-CN'), unknown: false }
  }
  const text = String(raw).trim()
  if (!text) return { time: UNKNOWN_VERSION_TIME, unknown: true }
  return { time: text, unknown: false }
}

function sourceTitles(sources: any): string[] {
  if (!Array.isArray(sources)) return []
  return sources
    .map((s: any) => (typeof s === 'string' ? s : String(s?.title || s?.name || s?.doc_id || s?.id || '')))
    .filter(Boolean)
}

function userVersionAt(userMsg: any, index: number): any {
  if (!userMsg || typeof userMsg !== 'object') return null
  const list = Array.isArray(userMsg.versions) ? userMsg.versions : []
  const item = list[index]
  return item && typeof item === 'object' && item.content !== undefined && item.content !== null ? item : null
}

export function toComparableVersion(msg: any, index: number, userMsg?: any): ComparableVersion {
  const versions = Array.isArray(msg?.versions) ? msg.versions : []
  const safeIndex = clampVersionIndex(index, versions.length)
  const version = versions.length ? versions[safeIndex] : null
  const active = explicitActiveVersionIndex(msg, versions.length)
  const isActive = active !== null && safeIndex === active
  const { time, unknown } = versionTime(version)
  // 仅当版本记录缺字段且该下标被明确标记为当前版本时，才回退到写透式的消息字段。
  const rawContent = version && version.content !== undefined && version.content !== null
    ? version.content
    : (isActive ? msg?.content : '')
  const rawSources = version && version.sources !== undefined && version.sources !== null
    ? version.sources
    : (isActive ? msg?.sources : [])
  const userVersion = userVersionAt(userMsg, safeIndex)
  return {
    index: safeIndex,
    label: `v${safeIndex + 1}`,
    content: String(rawContent ?? ''),
    model: String(version?.model ?? '').trim() || UNKNOWN_VERSION_MODEL,
    time,
    timeUnknown: unknown,
    sources: sourceTitles(rawSources),
    ...(userVersion ? { _question: String(userVersion.content ?? '') } : {}),
  } as ComparableVersion
}

/** 初始选择：默认勾选最后两个版本下标（仅作为初始选择，不代表版本之间的先后/新旧关系）。 */
export function defaultVersionPair(total: number): [number, number] {
  if (total < 2) return [0, 0]
  return [total - 2, total - 1]
}

/**
 * 按用户实际选择的左右下标对比同一条回答的两个版本：
 * 左侧 = 所选 leftIndex，右侧 = 所选 rightIndex，不再自动重排或篡改同索引选择；
 * 版本标注使用 versions 数组的真实 0 基下标（v{index+1}），差异方向固定为「左侧 → 右侧」。
 */
export function compareMessageVersions(msg: any, leftIndex: number, rightIndex: number, userMsg?: any): VersionComparison {
  const total = totalVersions(msg)
  if (total < 2) throw new Error('该回答只有一个版本，无需对比')
  const leftPos = clampVersionIndex(leftIndex, total)
  const rightPos = clampVersionIndex(rightIndex, total)
  const left = toComparableVersion(msg, leftPos, userMsg)
  const right = toComparableVersion(msg, rightPos, userMsg)
  const fallbackQuestion = typeof userMsg === 'string' ? userMsg : String(userMsg?.content ?? '')
  const qLeft = String(left._question ?? fallbackQuestion)
  const qRight = String(right._question ?? fallbackQuestion)
  const diff = diffText(left.content, right.content)
  const answer = { left: diff.expected, right: diff.actual }
  const count = (parts: DiffPart[]) => parts.filter(p => p.changed).reduce((n, p) => n + p.text.replace(/\s/g, '').length, 0)
  const added = count(diff.actual)
  const removed = count(diff.expected)
  const sameVersion = leftPos === rightPos
  const summary = sameVersion
    ? `左右两侧均选择 ${left.label}：同一版本，无差异`
    : `${left.label} → ${right.label}：按左侧 → 右侧方向，右侧新增约 ${added} 字，左侧删除约 ${removed} 字`
  return {
    left,
    right,
    leftIndex: leftPos,
    rightIndex: rightPos,
    sameVersion,
    question: { left: qLeft, right: qRight, changed: qLeft !== qRight },
    answer,
    added,
    removed,
    summary,
  }
}

export function buildVersionDiffMarkdown(msg: any, cmp: VersionComparison): string {
  const id = msg?._dbId ?? msg?.id ?? 'message'
  const sideMeta = (role: string, v: ComparableVersion) =>
    `- **${role} ${v.label}**：模型 ${v.model} · ${v.timeUnknown ? `${v.time}（版本记录未包含时间）` : v.time}`
  const lines = [
    '# 回答版本对比',
    '',
    `- **消息 ID**：${id}`,
    `- **对比范围**：左侧 ${cmp.left.label} → 右侧 ${cmp.right.label}${cmp.sameVersion ? '（同一版本）' : ''}`,
    `- **差异摘要**：${cmp.summary}`,
    sideMeta('左侧', cmp.left),
    sideMeta('右侧', cmp.right),
    '',
    '## 问题差异',
    '',
    `### 左侧 ${cmp.left.label}`,
    '',
    cmp.question.left || '（未找到对应问题）',
    '',
    `### 右侧 ${cmp.right.label}`,
    '',
    cmp.question.right || '（未找到对应问题）',
    '',
    '## 回答差异（- 删除 / + 新增）',
    '',
    '说明：差异方向为「左侧 → 右侧」；`-` 仅左侧有（从左侧到右侧被删除），`+` 仅右侧有（相对左侧新增）。',
    '',
  ]
  for (const part of cmp.answer.left) {
    for (const line of part.text.split('\n')) {
      if (line) lines.push(part.changed ? `- ${line}` : `  ${line}`)
    }
  }
  for (const part of cmp.answer.right) {
    for (const line of part.text.split('\n')) {
      if (line) lines.push(part.changed ? `+ ${line}` : `  ${line}`)
    }
  }
  lines.push('', '## 引用来源', '')
  lines.push(`- ${cmp.left.label}：${cmp.left.sources.join('、') || '无'}`)
  lines.push(`- ${cmp.right.label}：${cmp.right.sources.join('、') || '无'}`)
  lines.push('', '*导出自 AI Diagnostic Platform · 仅包含回答正文，不包含内部推理*')
  return lines.join('\n')
}
