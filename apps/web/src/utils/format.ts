/** 通用格式化与状态映射（供管理页与测试复用）。 */

export function formatBytes(size: number | null | undefined): string {
  if (size == null) return '—'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

/**
 * 后端返回的时间串归一化：不带时区后缀的按 UTC 解释（后端统一写 UTC），
 * 已带 `Z` / `+08:00` 的原样使用。
 */
function toDate(ts: string): Date {
  const normalized = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(ts) ? ts : `${ts}Z`
  return new Date(normalized)
}

/** 浏览器所在时区的 UTC 偏移，形如 `UTC+08:00`（东八区）。 */
export function timezoneLabel(date: Date = new Date()): string {
  const offsetMinutes = -date.getTimezoneOffset()
  const sign = offsetMinutes >= 0 ? '+' : '-'
  const abs = Math.abs(offsetMinutes)
  const hh = String(Math.floor(abs / 60)).padStart(2, '0')
  const mm = String(abs % 60).padStart(2, '0')
  return `UTC${sign}${hh}:${mm}`
}

/**
 * 时间戳 → `YYYY-MM-DD HH:mm:ss UTC+08:00`。
 *
 * 按浏览器所在时区显示，并显式带上该时区偏移，避免同一时间在不同时区
 * 的读者眼里产生歧义。后端写入的是 UTC，无时区后缀时按 UTC 解释。
 */
export function formatUtcDateTime(ts: string | null | undefined): string {
  if (!ts) return '—'
  const date = toDate(ts)
  if (Number.isNaN(date.getTime())) return ts

  const pad = (n: number) => String(n).padStart(2, '0')
  const ymd = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  const hms = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  return `${ymd} ${hms} ${timezoneLabel(date)}`
}

export function formatDateTime(ts: string | null | undefined): string {
  if (!ts) return ''
  const date = toDate(ts)
  return Number.isNaN(date.getTime()) ? ts : formatUtcDateTime(ts)
}

export function formatKnowledgeDateTime(ts: string | null | undefined): string {
  if (!ts) return ''

  const date = toDate(ts)
  if (Number.isNaN(date.getTime())) return ts

  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(date)
}

/** 千分位数字（token 计数用）；空值显示破折号，避免出现 NaN。 */
export function formatNumber(value: number | null | undefined): string {
  if (value == null) return '—'
  if (!Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US')
}

export function analysisStatusLabel(status: string): string {  const map: Record<string, string> = {
    pending: '排队中',
    running: '分析中',
    completed: '已完成',
    failed: '失败',
  }
  return map[status] || status
}

export function analysisStatusType(status: string): 'info' | 'warning' | 'success' | 'danger' {
  const map: Record<string, 'info' | 'warning' | 'success' | 'danger'> = {
    pending: 'info',
    running: 'warning',
    completed: 'success',
    failed: 'danger',
  }
  return map[status] || 'info'
}
