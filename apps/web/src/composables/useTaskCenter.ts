import { computed, getCurrentScope, onScopeDispose, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { workspaceApi, type TaskStatus, type WorkspaceTask, type TaskListParams } from '@/api/workspace'
import { mergePageById, normalizePageTotal, resolveHasMore } from '@/utils/pagedList'

export type TaskCenterUserKey = string | number | null | undefined

export interface TaskUnreadRecord {
  id: number
  title: string
  status: 'completed' | 'failed'
  updatedAt: string
  recordedAt: number
}

export interface TaskCenterCounts {
  activeCount: number
  unreadCount: number
}

export const TASK_UNREAD_STORAGE_PREFIX = 'dsh_task_center_unread_v1'
export const TASK_UNREAD_LIMIT = 200
export const TASK_POLL_INTERVAL_MS = 5000
export const TASK_PAGE_SIZE = 50

export interface UseTaskCenterOptions {
  /** 当前登录用户标识；null/undefined 时不发请求、不落任何共享键。 */
  userId: () => TaskCenterUserKey
  /** 抽屉是否打开。只有关闭期间发生的完成/失败才额外记为本地未读。 */
  isOpen?: () => boolean
  intervalMs?: number
  storage?: Storage | null
  now?: () => number
}

function hasUserKey(key: TaskCenterUserKey): boolean {
  return key !== null && key !== undefined && String(key).trim() !== ''
}

export function taskUnreadStorageKey(userId: TaskCenterUserKey): string | null {
  return hasUserKey(userId)
    ? `${TASK_UNREAD_STORAGE_PREFIX}:${encodeURIComponent(String(userId))}`
    : null
}

function isTerminalUnreadStatus(status: TaskStatus | string | undefined): status is 'completed' | 'failed' {
  return status === 'completed' || status === 'failed'
}

function isActiveStatus(status: TaskStatus | string | undefined): boolean {
  return status === 'queued' || status === 'running'
}

function readStoredRecords(storage: Storage | null, key: string | null): TaskUnreadRecord[] {
  if (!storage || !key) return []
  try {
    const raw = storage.getItem(key)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    const entries: unknown = Array.isArray(parsed) ? parsed : parsed?.entries
    if (!Array.isArray(entries)) return []
    const seen = new Set<number>()
    const result: TaskUnreadRecord[] = []
    for (const entry of entries) {
      if (!entry || typeof entry !== 'object') continue
      const e = entry as Record<string, unknown>
      const id = Number(e.id)
      if (!Number.isFinite(id) || seen.has(id)) continue
      if (e.status !== 'completed' && e.status !== 'failed') continue
      seen.add(id)
      result.push({
        id,
        title: String(e.title ?? '诊断任务').slice(0, 500),
        status: e.status,
        updatedAt: String(e.updatedAt ?? ''),
        recordedAt: Number.isFinite(Number(e.recordedAt)) ? Number(e.recordedAt) : 0,
      })
      if (result.length >= TASK_UNREAD_LIMIT) break
    }
    return result
  } catch {
    return []
  }
}

function sameRecords(a: TaskUnreadRecord[], b: TaskUnreadRecord[]): boolean {
  return a.length === b.length && a.every((item, index) =>
    item.id === b[index].id && item.status === b[index].status && item.title === b[index].title
    && item.updatedAt === b[index].updatedAt && item.recordedAt === b[index].recordedAt)
}

export function useTaskCenter(options: UseTaskCenterOptions) {
  const intervalMs = options.intervalMs ?? TASK_POLL_INTERVAL_MS
  let storage: Storage | null = null
  if (options.storage !== undefined) {
    storage = options.storage
  } else {
    try { storage = typeof window !== 'undefined' ? window.localStorage : null } catch { storage = null }
  }

  const userKey = computed<TaskCenterUserKey>(() => options.userId())
  const storageKey = computed<string | null>(() => taskUnreadStorageKey(userKey.value))
  const items = ref<WorkspaceTask[]>([])
  const total = ref(0)
  const serverUnreadTotal = ref(0)
  const unreadRecords = ref<TaskUnreadRecord[]>(readStoredRecords(storage, storageKey.value))
  const loading = ref(false)
  const loadingMore = ref(false)
  const error = ref('')
  const loadMoreError = ref('')
  const hasMore = ref(false)
  /** 已向后端请求覆盖到的 offset 边界（按原始返回条数计，不受去重影响） */
  const nextOffset = ref(0)
  /** 最后一次成功覆盖到的页码（请求使用 page/page_size，后端据此返回 has_more） */
  const currentPage = ref(0)
  /** 任务列表的状态筛选（服务端筛选）；未读计数始终是全局的 */
  const statusFilter = ref<TaskStatus | ''>('')
  const paused = ref(false)
  const notifyPermission = ref<NotificationPermission | 'unsupported'>(
    typeof Notification === 'undefined' ? 'unsupported' : Notification.permission,
  )
  const notifySupport = typeof Notification !== 'undefined'

  let timer: ReturnType<typeof setInterval> | null = null
  let requestSeq = 0
  let active = false
  const knownStatuses = new Map<number, TaskStatus>()
  const notifiedIds = new Set<number>()

  const unreadIdSet = computed(() => new Set(unreadRecords.value.map(record => record.id)))
  const activeCount = computed(() => items.value.filter(task => isActiveStatus(task.status)).length)
  const unreadCount = computed(() => {
    const ids = new Set<number>(unreadIdSet.value)
    for (const task of items.value) {
      if (task.is_read === false) ids.add(task.id)
    }
    // 后端可能统计到 limit 之外的历史未读；保留该计数作为下界，且与本地合并去重。
    return Math.max(ids.size, serverUnreadTotal.value)
  })

  function isUnread(task: WorkspaceTask): boolean {
    return unreadIdSet.value.has(task.id) || task.is_read === false
  }

  function persistRecords(next: TaskUnreadRecord[]) {
    if (!storage || !storageKey.value) return
    try {
      storage.setItem(storageKey.value, JSON.stringify({ version: 1, entries: next.slice(0, TASK_UNREAD_LIMIT) }))
    } catch { /* 隐私模式或配额不足时仍保留内存态，不阻断轮询 */ }
  }

  function commitRecords(next: TaskUnreadRecord[]) {
    const trimmed = next.slice(0, TASK_UNREAD_LIMIT)
    if (sameRecords(trimmed, unreadRecords.value)) return
    unreadRecords.value = trimmed
    persistRecords(trimmed)
  }

  function makeRecord(task: WorkspaceTask, now: number): TaskUnreadRecord {
    return {
      id: task.id,
      title: String(task.title || '诊断任务').slice(0, 500),
      status: task.status === 'failed' ? 'failed' : 'completed',
      updatedAt: String(task.updated_at || task.completed_at || ''),
      recordedAt: now,
    }
  }

  function upsertRecord(list: TaskUnreadRecord[], task: WorkspaceTask, now: number): TaskUnreadRecord[] {
    if (!isTerminalUnreadStatus(task.status)) return list
    const record = makeRecord(task, now)
    return [record, ...list.filter(item => item.id !== task.id)].slice(0, TASK_UNREAD_LIMIT)
  }

  function removeRecord(id: number) {
    if (!unreadRecords.value.some(item => item.id === id)) return
    commitRecords(unreadRecords.value.filter(item => item.id !== id))
  }

  function clearTimer() {
    if (timer !== null) {
      clearInterval(timer)
      timer = null
    }
  }

  function startTimer() {
    clearTimer()
    if (!active || paused.value || intervalMs <= 0) return
    timer = setInterval(() => { void load(false) }, intervalMs)
  }

  function taskQueryParams(status: TaskStatus | '', page: number): TaskListParams {
    // 后端仅在显式传 page/page_size 时返回 has_more/page/page_size；旧形状响应仍按 total 兼容判断。
    const params: TaskListParams = { page, page_size: TASK_PAGE_SIZE }
    if (status) params.status = status
    return params
  }

  function hasKnownTotal(data: any): boolean {
    return data?.total !== undefined && data?.total !== null && data?.total !== ''
      && Number.isFinite(Number(data.total))
  }

  function updateServerUnread(raw: unknown) {
    const reportedUnread = Number(raw)
    serverUnreadTotal.value = Number.isFinite(reportedUnread) && reportedUnread > 0 ? Math.floor(reportedUnread) : 0
  }

  /** 依据本轮实际看到的后端任务推进状态流转、本地未读与完成通知。 */
  function applyTransitions(next: WorkspaceTask[], closed: boolean): TaskUnreadRecord[] {
    let nextUnread = unreadRecords.value
    const now = options.now?.() ?? Date.now()
    for (const task of next) {
      const prev = knownStatuses.get(task.id)
      const terminal = isTerminalUnreadStatus(task.status)
      const justFinishedWhileClosed = terminal && closed && !!prev && isActiveStatus(prev) && prev !== task.status
      if (terminal) {
        // 关闭期间由活动态转入完成/失败必须落本地未读，即使后端已标记已读或省略 unread_count。
        if (justFinishedWhileClosed || task.is_read === false) {
          nextUnread = upsertRecord(nextUnread, task, now)
        }
      } else {
        // 重试/重新排队或取消后，不再保留旧的终态未读。
        nextUnread = nextUnread.filter(item => item.id !== task.id)
      }
      if (task.status === 'completed' && prev && prev !== 'completed' && task.is_read === false && !notifiedIds.has(task.id)) {
        notifiedIds.add(task.id)
        if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
          try { new Notification('诊断任务已完成', { body: task.title || '点击任务中心查看结果' }) } catch { /* 通知失败不影响任务状态 */ }
        }
      }
      if (prev === 'completed' && task.status !== 'completed') notifiedIds.delete(task.id)
      knownStatuses.set(task.id, task.status)
    }
    return nextUnread
  }

  async function load(showErrorToast = false): Promise<void> {
    if (!active) return
    const requestKey = userKey.value
    if (!hasUserKey(requestKey)) return
    const token = ++requestSeq
    loading.value = true
    loadingMore.value = false
    error.value = ''
    loadMoreError.value = ''
    const filter = statusFilter.value
    try {
      const res = await workspaceApi.listTasks(taskQueryParams(filter, 1))
      if (!active || token !== requestSeq || requestKey !== userKey.value || filter !== statusFilter.value) return
      const data = res.data
      const freshMerged = mergePageById<WorkspaceTask>([], data?.items)
      const fresh = freshMerged.items
      const closed = !(options.isOpen?.() ?? false)
      commitRecords(applyTransitions(fresh, closed))
      const knownTotal = hasKnownTotal(data)
      const totalValue = normalizePageTotal(data?.total, Math.max(total.value, fresh.length))
      total.value = totalValue
      if (freshMerged.received <= 0) {
        items.value = []
        nextOffset.value = 0
        hasMore.value = false
        currentPage.value = 1
      } else {
        // 轮询/刷新/重新打开只取第一页：已加载的后续页继续保留，同 id 以本次返回的新数据为准。
        const freshIds = new Set(fresh.map(task => String(task.id)))
        const tail = items.value.filter(task => !freshIds.has(String(task.id)))
        let merged = [...fresh, ...tail]
        if (knownTotal) merged = merged.slice(0, totalValue)
        const prevCoverage = nextOffset.value
        const wasMultiPage = prevCoverage > freshMerged.received
        let coverage = Math.max(prevCoverage, freshMerged.received)
        if (knownTotal) coverage = Math.min(coverage, Math.max(totalValue, freshMerged.received))
        items.value = merged
        nextOffset.value = coverage
        currentPage.value = knownTotal
          ? Math.max(1, Math.ceil(coverage / TASK_PAGE_SIZE))
          : Math.max(currentPage.value, 1)
        hasMore.value = resolveHasMore({
          // 已加载多页时，第一页响应的 has_more 只表示第一页之后还有数据，不能代表已覆盖边界之后是否还有。
          hasMore: wasMultiPage && knownTotal ? undefined : data?.has_more,
          nextOffset: coverage, total: totalValue, received: freshMerged.received, loaded: merged.length,
        })
      }
      updateServerUnread(data?.unread_count)
    } catch (e: any) {
      if (!active || token !== requestSeq || requestKey !== userKey.value || filter !== statusFilter.value) return
      error.value = '任务加载失败：' + describeError(e)
      if (showErrorToast) ElMessage.error(error.value)
    } finally {
      if (token === requestSeq) loading.value = false
    }
  }

  async function loadMore(): Promise<void> {
    if (!active || loading.value || loadingMore.value || !hasMore.value) return
    const requestKey = userKey.value
    if (!hasUserKey(requestKey)) return
    // 使用当前请求代次：并发的刷新/切换用户/切换筛选会使其失效，旧页响应被丢弃。
    const token = requestSeq
    const offset = nextOffset.value
    // 按已覆盖的 offset 边界反推下一页，而不是简单 currentPage+1：
    // 若上一页是“部分填充”（例如 total 缩到 60：page2 只返回 10 条），刷新后 total 增长到 70，
    // 剩余条目仍在 page2；重取 page2 与已有条目按 id 去重才能补齐，直接取 page3 会漏条。
    const nextPage = Math.floor(offset / TASK_PAGE_SIZE) + 1
    const filter = statusFilter.value
    loadingMore.value = true
    loadMoreError.value = ''
    try {
      const res = await workspaceApi.listTasks(taskQueryParams(filter, nextPage))
      if (!active || token !== requestSeq || requestKey !== userKey.value || filter !== statusFilter.value) return
      const data = res.data
      const pageMerged = mergePageById<WorkspaceTask>([], data?.items)
      const merged = mergePageById<WorkspaceTask>(items.value, pageMerged.items)
      items.value = merged.items
      currentPage.value = nextPage
      const totalValue = normalizePageTotal(data?.total, Math.max(total.value, merged.items.length))
      total.value = totalValue
      const pageStart = (nextPage - 1) * TASK_PAGE_SIZE
      // 以本页原始返回的覆盖边界为准（重取重叠页时不会把重复计成新覆盖量）。
      const pageEnd = pageStart + pageMerged.received
      nextOffset.value = Math.max(offset, pageEnd)
      // 若本页既没有推进覆盖边界、也没有新增任何条目（例如旧后端忽略分页参数、反复返回同一页），
      // 继续请求只会原地打转：停止“加载更多”，避免无限循环；真实后端分页时这里必然有进展。
      const progressed = pageEnd > offset || merged.added > 0
      hasMore.value = progressed
        ? resolveHasMore({
          hasMore: data?.has_more, nextOffset: nextOffset.value, total: totalValue,
          received: pageMerged.received, loaded: merged.items.length,
        })
        : false
      const closed = !(options.isOpen?.() ?? false)
      commitRecords(applyTransitions(pageMerged.items, closed))
      updateServerUnread(data?.unread_count)
    } catch (e: any) {
      if (!active || token !== requestSeq || requestKey !== userKey.value || filter !== statusFilter.value) return
      loadMoreError.value = '加载更多失败：' + describeError(e)
    } finally {
      if (token === requestSeq) loadingMore.value = false
    }
  }

  /** 切换任务状态筛选：清空当前列表并重新从第一页请求；旧代次的刷新/加载更多响应全部丢弃。 */
  function setStatusFilter(status: TaskStatus | ''): void {
    const next = status || ''
    if (next === statusFilter.value) return
    statusFilter.value = next
    requestSeq += 1
    items.value = []
    total.value = 0
    currentPage.value = 0
    nextOffset.value = 0
    hasMore.value = false
    loading.value = false
    loadingMore.value = false
    error.value = ''
    loadMoreError.value = ''
    if (active && hasUserKey(userKey.value)) void load(false)
  }

  function describeError(e: any): string {
    const d = e?.response?.data?.detail
    return typeof d === 'string' ? d : (e?.message || '未知错误')
  }

  function start() {
    active = true
    startTimer()
    if (hasUserKey(userKey.value)) void load(false)
  }

  function stop() {
    active = false
    clearTimer()
    requestSeq += 1
    loading.value = false
    loadingMore.value = false
  }

  function refresh(showErrorToast = false) {
    return load(showErrorToast)
  }

  function onOpen() {
    notifyPermission.value = typeof Notification === 'undefined' ? 'unsupported' : Notification.permission
    return load(false)
  }

  function togglePause() {
    paused.value = !paused.value
    if (paused.value) {
      clearTimer()
      return
    }
    if (active) {
      void load(false)
      startTimer()
    }
  }

  async function enableNotify() {
    if (typeof Notification === 'undefined') return
    try {
      const permission = await Notification.requestPermission()
      notifyPermission.value = permission
      if (permission === 'granted') ElMessage.success('已启用完成提醒')
      else ElMessage.info('未获得通知权限，仍会显示站内未读标记')
    } catch {
      notifyPermission.value = Notification.permission
      ElMessage.warning('无法请求浏览器通知权限，将使用未读标记')
    }
  }

  function applyUpdated(updated: WorkspaceTask) {
    if (!updated || updated.id === undefined) { void load(false); return }
    const previous = items.value.find(task => task.id === updated.id)
    const previousWasUnread = previous?.is_read === false
    const merged: WorkspaceTask = { ...(previous || {}), ...updated } as WorkspaceTask
    items.value = items.value.map(task => task.id === updated.id ? { ...task, ...updated } : task)

    if (previousWasUnread && merged.is_read === true) {
      serverUnreadTotal.value = Math.max(0, serverUnreadTotal.value - 1)
    } else if (!previousWasUnread && merged.is_read === false) {
      serverUnreadTotal.value += 1
    }

    if (isActiveStatus(merged.status) || merged.status === 'cancelled') {
      removeRecord(merged.id)
    }
    if (merged.is_read === true) {
      removeRecord(merged.id)
    } else if (merged.is_read === false && isTerminalUnreadStatus(merged.status)) {
      const now = options.now?.() ?? Date.now()
      commitRecords(upsertRecord(unreadRecords.value, merged, now))
    }
    if (merged.status) knownStatuses.set(merged.id, merged.status)
  }

  watch(userKey, () => {
    requestSeq += 1
    knownStatuses.clear()
    notifiedIds.clear()
    items.value = []
    total.value = 0
    serverUnreadTotal.value = 0
    loading.value = false
    loadingMore.value = false
    loadMoreError.value = ''
    hasMore.value = false
    nextOffset.value = 0
    currentPage.value = 0
    statusFilter.value = ''
    error.value = ''
    unreadRecords.value = readStoredRecords(storage, storageKey.value)
    if (active && hasUserKey(userKey.value)) void load(false)
  })

  if (getCurrentScope()) onScopeDispose(stop)

  return {
    items, total, unreadCount, activeCount, loading, error, paused,
    loadingMore, loadMoreError, hasMore, statusFilter, loadMore, setStatusFilter,
    notifyPermission, notifySupport, unreadRecords, storageKey,
    start, stop, refresh, onOpen, togglePause, enableNotify, applyUpdated,
    isUnread, removeRecord, hasUserKey,
  }
}
