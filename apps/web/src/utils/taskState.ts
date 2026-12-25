import type { TaskStatus, WorkspaceTask } from '@/api/workspace'

/**
 * 任务中心状态归一化：后端真实 Analysis 的 status 是唯一真值。
 * pending 为后端历史别名，统一映射到 queued；canceled 兼容拼写差异。
 * 不在此处把任何状态“推导”成另一种状态（如 running → completed）。
 */
const STATUS_ALIASES: Record<string, TaskStatus> = {
  pending: 'queued',
  queued: 'queued',
  running: 'running',
  completed: 'completed',
  failed: 'failed',
  cancelled: 'cancelled',
  canceled: 'cancelled',
}

export function normalizeTaskStatus(raw: unknown): TaskStatus {
  const key = String(raw ?? '').trim().toLowerCase()
  const mapped = STATUS_ALIASES[key]
  return mapped || (key as TaskStatus)
}

export function normalizeTask(raw: any): WorkspaceTask | null {
  if (!raw || typeof raw !== 'object') return null
  const id = Number(raw.id)
  if (!Number.isFinite(id) || id <= 0) return null
  return {
    ...raw,
    id,
    title: typeof raw.title === 'string' ? raw.title : '',
    status: normalizeTaskStatus(raw.status),
  }
}

/** 只有后端明确给出 0–100 的数值时才返回进度；null/undefined/非法值一律不定进度。 */
export function taskProgress(task: Pick<WorkspaceTask, 'progress'>): number | null {
  const value = task.progress
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > 100) return null
  return value
}

export function taskStatusLabel(status: unknown): string {
  switch (normalizeTaskStatus(status)) {
    case 'queued': return '排队中'
    case 'running': return '分析中'
    case 'completed': return '已完成'
    case 'failed': return '失败'
    case 'cancelled': return '已取消'
    default: return '状态未知'
  }
}

export function taskTitle(task: Pick<WorkspaceTask, 'id' | 'title' | 'result_summary'>): string {
  const title = typeof task.title === 'string' ? task.title.trim() : ''
  if (title) return title
  return `日志分析 #${task.id}`
}

export function taskStage(task: Pick<WorkspaceTask, 'status' | 'stage' | 'error_message'>): string {
  const stage = typeof task.stage === 'string' ? task.stage.trim() : ''
  if (stage) return stage
  if (normalizeTaskStatus(task.status) === 'running') return '分析中'
  return ''
}

/**
 * 只有后端允许重试的真实 Analysis 才展示重试：失败、已取消，以及已完成（后端保留对 completed
 * 重新分析的能力，属于真实重跑）。运行中/排队中/未知状态不展示。
 */
export function canRetryTask(status: unknown): boolean {
  const normalized = normalizeTaskStatus(status)
  return normalized === 'failed' || normalized === 'completed' || normalized === 'cancelled'
}

/** 仅排队中/分析中的真实任务允许取消。 */
export function canCancelTask(status: unknown): boolean {
  const normalized = normalizeTaskStatus(status)
  return normalized === 'queued' || normalized === 'running'
}

export function taskRetryLabel(status: unknown): string {
  const normalized = normalizeTaskStatus(status)
  if (normalized === 'cancelled') return '重试已取消任务'
  if (normalized === 'completed') return '重试已完成任务'
  return '重试失败任务'
}

export function isActiveTask(status: unknown): boolean {
  return canCancelTask(status)
}

export function isTerminalTask(status: unknown): boolean {
  const normalized = normalizeTaskStatus(status)
  return normalized === 'completed' || normalized === 'failed' || normalized === 'cancelled'
}

export function isTaskUnread(task: Pick<WorkspaceTask, 'is_read'>): boolean {
  return task.is_read === false
}
