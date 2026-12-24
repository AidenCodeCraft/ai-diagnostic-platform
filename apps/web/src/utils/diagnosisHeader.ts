/**
 * 轻量“诊断抬头”：设备型号 / 故障码 / 场景或标题。
 *
 * 纯本地、按用户 + 会话隔离：仅写入当前浏览器的 localStorage，不同步云端、
 * 不写入会话记录、不随导出之外的其他请求上传。
 * 未登录（拿不到登录用户对象）时不读写 localStorage，只在当前页面内存里保留，
 * 因此不会把上一账号或匿名用户填写的抬头带给下一个账号。
 */
export interface DiagnosisHeader {
  deviceModel: string
  faultCode: string
  faultTitle: string
}

export const DIAGNOSIS_HEADER_LIMITS = { deviceModel: 40, faultCode: 40, faultTitle: 80 } as const

const STORAGE_PREFIX = 'diagnosisHeader:v1'

export type HeaderStorageLike = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

export function emptyDiagnosisHeader(): DiagnosisHeader {
  return { deviceModel: '', faultCode: '', faultTitle: '' }
}

function cleanField(value: unknown, max: number): string {
  if (value === null || value === undefined) return ''
  // 单行文本：去掉控制字符，合并空白，并截断到字段上限（仅本地轻量提示，不做格式校验收紧）。
  return String(value)
    .replace(/[\u0000-\u001f\u007f]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, max)
}

/** 归一化任意输入：去空白、去换行/控制字符、限长；空值保持为空字符串（不编造内容）。 */
export function normalizeDiagnosisHeader(raw: Partial<DiagnosisHeader> | Record<string, unknown> | null | undefined): DiagnosisHeader {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Partial<DiagnosisHeader>
  return {
    deviceModel: cleanField(r.deviceModel, DIAGNOSIS_HEADER_LIMITS.deviceModel),
    faultCode: cleanField(r.faultCode, DIAGNOSIS_HEADER_LIMITS.faultCode),
    faultTitle: cleanField(r.faultTitle, DIAGNOSIS_HEADER_LIMITS.faultTitle),
  }
}

export function isEmptyDiagnosisHeader(header: Partial<DiagnosisHeader> | null | undefined): boolean {
  const h = normalizeDiagnosisHeader(header)
  return !h.deviceModel && !h.faultCode && !h.faultTitle
}

/**
 * 用户身份键：只取登录用户对象（id 优先，配合用户名避免同 id 异名串用）。
 * 未登录 / 用户对象缺失 / 无用户名 → null（不落盘、不读取）。
 */
export function diagnosisHeaderUserKey(user: { id?: number | string | null; username?: string | null } | null | undefined): string | null {
  if (!user || typeof user !== 'object') return null
  const username = cleanField((user as any).username, 80)
  if (!username) return null
  const rawId = (user as any).id
  const idPart = rawId === null || rawId === undefined || rawId === '' ? 'noid' : cleanField(rawId, 40)
  return `u:${idPart}:${encodeURIComponent(username)}`
}

/**
 * localStorage 键：前缀 + 用户键 + 会话 id。
 * 会话 id 非正数 / 缺失 / 空用户键时返回 ''（调用方不得落盘）。
 */
export function diagnosisHeaderStorageKey(userKey: string | null | undefined, sessionId: number | string | null | undefined): string {
  if (!userKey || typeof userKey !== 'string') return ''
  if (sessionId === null || sessionId === undefined || sessionId === '') return ''
  const sid = String(sessionId).trim()
  if (!sid || sid === '0' || !/^[A-Za-z0-9_-]{1,64}$/.test(sid)) return ''
  return `${STORAGE_PREFIX}:${userKey}:s:${sid}`
}

/** 读取某用户某会话的抬头；未登录 / 无此键 / 存储损坏 / 内容非法时返回空抬头（不抛错）。 */
export function loadDiagnosisHeader(
  storage: HeaderStorageLike | null | undefined,
  userKey: string | null | undefined,
  sessionId: number | string | null | undefined,
): DiagnosisHeader {
  if (!storage || !userKey) return emptyDiagnosisHeader()
  const key = diagnosisHeaderStorageKey(userKey, sessionId)
  if (!key) return emptyDiagnosisHeader()
  try {
    const raw = storage.getItem(key)
    if (!raw) return emptyDiagnosisHeader()
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return emptyDiagnosisHeader()
    return normalizeDiagnosisHeader(parsed)
  } catch {
    return emptyDiagnosisHeader()
  }
}

/**
 * 保存抬头；归一化后为空则删除该键（清空不留旧值）。
 * 返回是否实际写入（未登录 / 会话 id 无效 / 存储不可用时为 false，由调用方保留内存态）。
 */
export function saveDiagnosisHeader(
  storage: HeaderStorageLike | null | undefined,
  userKey: string | null | undefined,
  sessionId: number | string | null | undefined,
  header: Partial<DiagnosisHeader> | null | undefined,
): boolean {
  if (!storage || !userKey) return false
  const key = diagnosisHeaderStorageKey(userKey, sessionId)
  if (!key) return false
  try {
    const normalized = normalizeDiagnosisHeader(header)
    if (isEmptyDiagnosisHeader(normalized)) storage.removeItem(key)
    else storage.setItem(key, JSON.stringify(normalized))
    return true
  } catch {
    // 隐私模式 / 配额超限：忽略存储错误，内存态仍生效
    return false
  }
}

/** 删除某用户某会话的抬头键（退出登录清理等场景）。 */
export function clearDiagnosisHeader(
  storage: HeaderStorageLike | null | undefined,
  userKey: string | null | undefined,
  sessionId: number | string | null | undefined,
): void {
  if (!storage || !userKey) return
  const key = diagnosisHeaderStorageKey(userKey, sessionId)
  if (!key) return
  try { storage.removeItem(key) } catch { /* ignore */ }
}

/** 供 UI 摘要 / 预览使用：按固定顺序列出已填写字段，未填写的不出现。 */
export function diagnosisHeaderFields(header: Partial<DiagnosisHeader> | null | undefined): Array<{ key: keyof DiagnosisHeader; label: string; value: string }> {
  const h = normalizeDiagnosisHeader(header)
  const fields: Array<{ key: keyof DiagnosisHeader; label: string; value: string }> = []
  if (h.deviceModel) fields.push({ key: 'deviceModel', label: '设备型号', value: h.deviceModel })
  if (h.faultCode) fields.push({ key: 'faultCode', label: '故障码', value: h.faultCode })
  if (h.faultTitle) fields.push({ key: 'faultTitle', label: '场景或标题', value: h.faultTitle })
  return fields
}

/**
 * 导出页眉中的抬头行：只输出用户真正填写的字段（未填不输出、不推断、不补“未注明”）。
 * 返回空数组表示该会话没有诊断抬头。
 */
export function diagnosisHeaderMarkdownLines(header: Partial<DiagnosisHeader> | null | undefined): string[] {
  return diagnosisHeaderFields(header).map(f => `- ${f.label}：${f.value}`)
}
