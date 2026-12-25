import { computed, getCurrentScope, onScopeDispose, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { workspaceApi, type TaskStatus, type WorkspaceTask, type TaskListParams } from '@/api/workspace'
import { mergePageById, normalizePageTotal, resolveHasMore } from '@/utils/pagedList'
import {
  isActiveTask, isTaskUnread, normalizeTask, normalizeTaskStatus,
} from '@/utils/taskState'

export type TaskCenterUserKey = string | number | null | undefined

export interface TaskCenterCounts {
  activeCount: number
  unreadCount: number
}

export const TASK_POLL_INTERVAL_MS = 5000
export const TASK_PAGE_SIZE = 50

export interface UseTaskCenterOptions {
  /** 当前登录用户标识；null/undefined 时不发请求。 */
  userId: () => TaskCenterUserKey
  /** 轮询间隔（毫秒），默认 5000。 */
  intervalMs?: number
}

function hasUserKey(key: TaskCenterUserKey): boolean {
  return key !== null && key !== undefined && String(key).trim() !== ''
}

function parseServerCount(raw: unknown): number | null {
  if (raw === null || raw === undefined || raw === '') return null
  const n = Number(raw)
  return Number.isFinite(n) && n >= 0 ? Math.floor(n) : null
}

function normalizeItems(raw: unknown): WorkspaceTask[] {
  if (!Array.isArray(raw)) return []
  return raw.map(normalizeTask).filter((task): task is WorkspaceTask => task !== null)
}

/**
 * 诊断任务中心数据源：只读取后端真实 Analysis 任务（GET /workspace/tasks）。
 * - 未读/活跃角标以后端返回的 unread_count / active_count 为准，不在本地推断或持久化未读。
 * - 响应缺失计数字段时（旧形状），仅以本次列表的 is_read / 状态回退展示，不写回任何假数据。
 * - 任何写操作后的状态都只能来自后端响应 + 重新拉取，失败时不乐观改列表。
 */
export function useTaskCenter(options: UseTaskCenterOptions) {
  const intervalMs = options.intervalMs ?? TASK_POLL_INTERVAL_MS

  const userKey = computed<TaskCenterUserKey>(() => options.userId())
  const items = ref<WorkspaceTask[]>([])
  const total = ref(0)
  /** null 表示后端本次响应未提供该计数；0 是有效真值，不能与缺失混淆。 */
  const serverUnreadTotal = ref<number | null>(null)
  const serverActiveTotal = ref<number | null>(null)
  const loading = ref(false)
  const loadingMore = ref(false)
  const error = ref('')
  const loadMoreError = ref('')
  const hasMore = ref(false)
  /** 已向后端请求覆盖到的 offset 边界（按原始返回条数计，不受去重影响） */
  const nextOffset = ref(0)
  /** 最后一次成功覆盖到的页码（请求使用 page/page_size，后端据此返回 has_more） */
  const currentPage = ref(0)
  /** 任务列表的状态筛选（服务端筛选）；未读/活跃计数始终是全局的 */
  const statusFilter = ref<TaskStatus | ''>('')
  const paused = ref(false)
  const notifyPermission = ref<NotificationPermission | 'unsupported'>(
    typeof Notification === 'undefined' ? 'unsupported' : Notification.permission,
  )
  const notifySupport = typeof Notification !== 'undefined'

  let timer: ReturnType<typeof setInterval> | null = null
  let requestSeq = 0
  let active = false
  /** 仅用于判断“本次轮询是否刚完成”，以发送浏览器通知；不作为任务真值。 */
  const knownStatuses = new Map<number, TaskStatus>()
  const notifiedIds = new Set<number>()

  const activeCount = computed(() => {
    if (serverActiveTotal.value !== null) return serverActiveTotal.value
    return items.value.filter(task => isActiveTask(task.status)).length
  })
  const unreadCount = computed(() => {
    if (serverUnreadTotal.value !== null) return serverUnreadTotal.value
    return items.value.filter(task => isTaskUnread(task)).length
  })

  function isUnread(task: WorkspaceTask): boolean {
    return isTaskUnread(task)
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

  function updateServerCounts(data: any) {
    const unread = parseServerCount(data?.unread_count)
    if (unread !== null) serverUnreadTotal.value = unread
    const active = parseServerCount(data?.active_count)
    if (active !== null) serverActiveTotal.value = active
  }

  /** 仅用于完成通知；未读真假始终由后端 is_read 决定。 */
  function observeForNotification(next: WorkspaceTask[]) {
    for (const task of next) {
      const prev = knownStatuses.get(task.id)
      if (task.status === 'completed' && prev && prev !== 'completed' && isUnread(task) && !notifiedIds.has(task.id)) {
        notifiedIds.add(task.id)
        if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
          try { new Notification('诊断任务已完成', { body: task.title || '点击任务中心查看结果' }) } catch { /* 通知失败不影响任务状态 */ }
        }
      }
      if (prev === 'completed' && task.status !== 'completed') notifiedIds.delete(task.id)
      knownStatuses.set(task.id, normalizeTaskStatus(task.status))
    }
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
      const fresh = normalizeItems(data?.items)
      const freshMerged = mergePageById<WorkspaceTask>([], fresh)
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
      updateServerCounts(data)
      observeForNotification(fresh)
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
      const pageItems = normalizeItems(data?.items)
      const pageMerged = mergePageById<WorkspaceTask>([], pageItems)
      const merged = mergePageById<WorkspaceTask>(items.value, pageItems)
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
      updateServerCounts(data)
      observeForNotification(pageItems)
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

  /**
   * 应用后端写操作返回的真实任务对象（仅由调用方在后端成功后调用）。
   * 不创建任务、不推导状态；计数按前后差异调整，调用方随后 refresh 以后端全局计数为准。
   */
  function applyUpdated(updated: WorkspaceTask) {
    const normalized = normalizeTask(updated)
    if (!normalized) { void load(false); return }
    const previous = items.value.find(task => task.id === normalized.id)
    const merged: WorkspaceTask = { ...(previous || {}), ...normalized } as WorkspaceTask
    items.value = items.value.map(task => task.id === normalized.id ? { ...task, ...normalized } : task)

    if (previous) {
      if (serverUnreadTotal.value !== null) {
        const before = isTaskUnread(previous)
        const after = isTaskUnread(merged)
        if (before !== after) serverUnreadTotal.value = Math.max(0, serverUnreadTotal.value + (after ? 1 : -1))
      }
      if (serverActiveTotal.value !== null) {
        const before = isActiveTask(previous.status)
        const after = isActiveTask(merged.status)
        if (before !== after) serverActiveTotal.value = Math.max(0, serverActiveTotal.value + (after ? 1 : -1))
      }
    }
    knownStatuses.set(merged.id, normalizeTaskStatus(merged.status))
  }

  watch(userKey, () => {
    requestSeq += 1
    knownStatuses.clear()
    notifiedIds.clear()
    items.value = []
    total.value = 0
    serverUnreadTotal.value = null
    serverActiveTotal.value = null
    loading.value = false
    loadingMore.value = false
    loadMoreError.value = ''
    hasMore.value = false
    nextOffset.value = 0
    currentPage.value = 0
    statusFilter.value = ''
    error.value = ''
    if (active && hasUserKey(userKey.value)) void load(false)
  })

  if (getCurrentScope()) onScopeDispose(stop)

  return {
    items, total, unreadCount, activeCount, loading, error, paused,
    loadingMore, loadMoreError, hasMore, statusFilter, loadMore, setStatusFilter,
    notifyPermission, notifySupport,
    start, stop, refresh, onOpen, togglePause, enableNotify, applyUpdated,
    isUnread, hasUserKey,
  }
}
