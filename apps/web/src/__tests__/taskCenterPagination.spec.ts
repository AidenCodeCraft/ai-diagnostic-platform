import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useTaskCenter } from '@/composables/useTaskCenter'
import type { TaskStatus, WorkspaceTask } from '@/api/workspace'

const api = vi.hoisted(() => ({ listTasks: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

const flush = async () => {
  for (let i = 0; i < 12; i += 1) await Promise.resolve()
}

function task(id: number, status: TaskStatus = 'completed', extra: Record<string, any> = {}): WorkspaceTask {
  return {
    id, title: `诊断任务 ${id}`, status, is_read: true,
    updated_at: '2026-12-24T08:00:00Z', ...extra,
  } as WorkspaceTask
}

function range(from: number, to: number, status: TaskStatus = 'completed'): WorkspaceTask[] {
  const list: WorkspaceTask[] = []
  for (let id = from; id <= to; id += 1) list.push(task(id, status))
  return list
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: any) => void
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

/** 新测试统一 intervalMs: 0（不启动定时器），仅手动触发 start/refresh/loadMore，避免轮询干扰请求次数断言。 */
function makeCenter(extra: Record<string, any> = {}) {
  return useTaskCenter({
    userId: () => 'alice', intervalMs: 0,
    ...extra,
  })
}

describe('useTaskCenter 真实分页：追加去重 / has_more / 失败保留 / 切筛选与切用户', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    api.listTasks.mockReset()
    localStorage.clear()
  })

  afterEach(() => {
    vi.useRealTimers()
    localStorage.clear()
  })

  it('显式传 page/page_size；加载更多追加第二页并按 id 去重，has_more=false 后不再请求', async () => {
    const center = makeCenter()
    api.listTasks.mockResolvedValueOnce({
      data: { items: range(1, 50), total: 60, page: 1, page_size: 50, has_more: true },
    })
    center.start()
    await flush()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 1, page_size: 50 })
    expect(center.items.value.map(item => item.id)).toEqual(range(1, 50).map(item => item.id))
    expect(center.total.value).toBe(60)
    expect(center.hasMore.value).toBe(true)
    expect(center.loadingMore.value).toBe(false)

    // 第二页混入与第一页重复的 49/50（例如并发新增导致页边界漂移），应按 id 去重只保留一次。
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(49), task(50), ...range(51, 60)], total: 60, page: 2, page_size: 50, has_more: false },
    })
    await center.loadMore()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 2, page_size: 50 })
    expect(center.items.value.map(item => item.id)).toEqual(range(1, 60).map(item => item.id))
    expect(center.total.value).toBe(60)
    expect(center.hasMore.value).toBe(false)
    expect(center.loadingMore.value).toBe(false)
    expect(center.loadMoreError.value).toBe('')

    // has_more=false 后“加载更多”不再发请求
    const callsBefore = api.listTasks.mock.calls.length
    await center.loadMore()
    expect(api.listTasks.mock.calls.length).toBe(callsBefore)
    center.stop()
  })

  it('首屏 has_more=false 时不显示加载更多；旧形状响应（无 has_more）仍按 total/offset 兼容推断', async () => {
    const center = makeCenter()
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 10), total: 10, has_more: false } })
    center.start()
    await flush()
    expect(center.hasMore.value).toBe(false)
    await center.loadMore()
    expect(api.listTasks).toHaveBeenCalledTimes(1)

    // 切到另一个用户验证旧形状：无 page/page_size/has_more，仅 items + total
    const legacy = useTaskCenter({
      userId: () => 'legacy', intervalMs: 0,
    })
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 60 } })
    legacy.start()
    await flush()
    expect(legacy.hasMore.value).toBe(true)
    api.listTasks.mockResolvedValueOnce({ data: { items: range(51, 60), total: 60 } })
    await legacy.loadMore()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 2, page_size: 50 })
    expect(legacy.items.value).toHaveLength(60)
    expect(legacy.hasMore.value).toBe(false)
    center.stop()
    legacy.stop()
  })

  it('加载更多失败保留已加载条目与 hasMore，可重试；刷新失败同样保留已有条目并可重试', async () => {
    const center = makeCenter()
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 60, has_more: true } })
    center.start()
    await flush()

    api.listTasks.mockRejectedValueOnce(new Error('network down'))
    await center.loadMore()
    expect(center.items.value).toHaveLength(50)
    expect(center.total.value).toBe(60)
    expect(center.hasMore.value).toBe(true)
    expect(center.loadingMore.value).toBe(false)
    expect(center.loadMoreError.value).toContain('加载更多失败：network down')
    expect(center.error.value).toBe('')
    // 已有条目仍可被判未读/展示
    expect(center.activeCount.value).toBe(0)

    api.listTasks.mockResolvedValueOnce({ data: { items: range(51, 60), total: 60, has_more: false } })
    await center.loadMore()
    expect(center.items.value).toHaveLength(60)
    expect(center.loadMoreError.value).toBe('')
    expect(center.hasMore.value).toBe(false)

    // 刷新失败：保留已加载的全部 60 条，错误单独展示
    api.listTasks.mockRejectedValueOnce(new Error('refresh failed'))
    await center.refresh()
    expect(center.items.value.map(item => item.id)).toEqual(range(1, 60).map(item => item.id))
    expect(center.total.value).toBe(60)
    expect(center.error.value).toContain('任务加载失败：refresh failed')
    expect(center.loading.value).toBe(false)

    api.listTasks.mockResolvedValueOnce({ data: { items: [task(1, 'completed', { title: '服务端标题' })], total: 1, has_more: false } })
    await center.refresh()
    expect(center.error.value).toBe('')
    expect(center.items.value.map(item => item.id)).toEqual([1])
    expect(center.items.value[0].title).toBe('服务端标题')
    expect(center.total.value).toBe(1)
    expect(center.hasMore.value).toBe(false)
    center.stop()
  })

  it('切换筛选清空并从第一页重取；旧筛选/旧代次的迟到响应不覆盖新筛选结果', async () => {
    const center = makeCenter()
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 60, has_more: true } })
    center.start()
    await flush()

    // 未完成的全量第二页请求
    const stalePage2 = deferred<any>()
    api.listTasks.mockReturnValueOnce(stalePage2.promise)
    const pendingMore = center.loadMore()
    expect(center.loadingMore.value).toBe(true)

    // 切到“已完成”：立即清空、发 status=completed 的 page1
    const completedPage1 = deferred<any>()
    api.listTasks.mockReturnValueOnce(completedPage1.promise)
    center.setStatusFilter('completed')
    await flush()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 1, page_size: 50, status: 'completed' })
    expect(center.statusFilter.value).toBe('completed')
    expect(center.items.value).toEqual([])
    expect(center.total.value).toBe(0)
    expect(center.hasMore.value).toBe(false)
    expect(center.loadingMore.value).toBe(false)
    expect(center.loading.value).toBe(true)

    // 旧全量第二页迟到：被丢弃，不污染“已完成”列表
    stalePage2.resolve({ data: { items: range(51, 60), total: 60, has_more: false } })
    await pendingMore
    await flush()
    expect(center.items.value).toEqual([])
    expect(center.total.value).toBe(0)
    expect(center.loading.value).toBe(true)

    // completed 还没返回又切到“失败”
    const failedPage1 = deferred<any>()
    api.listTasks.mockReturnValueOnce(failedPage1.promise)
    center.setStatusFilter('failed')
    await flush()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 1, page_size: 50, status: 'failed' })

    completedPage1.resolve({ data: { items: [task(71, 'completed')], total: 1, has_more: false } })
    await flush()
    expect(center.items.value).toEqual([])

    failedPage1.resolve({ data: { items: range(100, 149, 'failed'), total: 60, has_more: true } })
    await flush()
    expect(center.items.value.map(item => item.id)).toEqual(range(100, 149).map(item => item.id))
    expect(center.items.value.every(item => item.status === 'failed')).toBe(true)
    expect(center.total.value).toBe(60)
    expect(center.hasMore.value).toBe(true)
    expect(center.loading.value).toBe(false)

    // 加载更多沿用当前筛选 status=failed
    api.listTasks.mockResolvedValueOnce({ data: { items: range(150, 159, 'failed'), total: 60, has_more: false } })
    await center.loadMore()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 2, page_size: 50, status: 'failed' })
    expect(center.items.value).toHaveLength(60)
    expect(center.hasMore.value).toBe(false)
    expect(center.loadMoreError.value).toBe('')

    // 同值切换是 no-op
    const calls = api.listTasks.mock.calls.length
    center.setStatusFilter('failed')
    await flush()
    expect(api.listTasks.mock.calls.length).toBe(calls)
    expect(center.items.value).toHaveLength(60)

    // 清空筛选回到全部：不带 status 字段，从第一页重新开始
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 120, has_more: true } })
    center.setStatusFilter('')
    await flush()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 1, page_size: 50 })
    expect(center.items.value).toHaveLength(50)
    expect(center.total.value).toBe(120)
    expect(center.hasMore.value).toBe(true)
    center.stop()
  })

  it('分页加载中途切换用户：旧用户的迟到第二页被丢弃，不污染新用户列表与未读', async () => {
    const user = ref('alice')
    const center = makeCenter({ userId: () => user.value })
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50, 'running'), total: 60, has_more: true } })
    center.start()
    await flush()

    const alicePage2 = deferred<any>()
    api.listTasks.mockReturnValueOnce(alicePage2.promise)
    const pendingMore = center.loadMore()
    expect(center.loadingMore.value).toBe(true)

    api.listTasks.mockResolvedValueOnce({ data: { items: range(201, 250, 'running'), total: 60, has_more: true } })
    user.value = 'bob'
    await flush()
    expect(center.items.value.map(item => item.id)).toEqual(range(201, 250).map(item => item.id))
    expect(center.total.value).toBe(60)
    expect(center.hasMore.value).toBe(true)
    expect(center.loadingMore.value).toBe(false)
    expect(center.statusFilter.value).toBe('')

    alicePage2.resolve({
      data: { items: [...range(51, 59), task(60, 'completed', { is_read: false, title: 'Alice 完成任务' })], total: 60, has_more: false },
    })
    await pendingMore
    await flush()
    expect(center.items.value.map(item => item.id)).toEqual(range(201, 250).map(item => item.id))
    expect(center.total.value).toBe(60)
    expect(center.unreadCount.value).toBe(0)
    // alice 的迟到第二页（含未读完成任务）不得进入 bob 的列表或未读计数。
    expect(center.items.value.some(item => item.id === 60 || item.title === 'Alice 完成任务')).toBe(false)
    expect(localStorage.length).toBe(0)

    // bob 自己再加载第二页不受 alice 旧请求影响
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(251, 'running')], total: 60, has_more: false } })
    await center.loadMore()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 2, page_size: 50 })
    expect(center.items.value.map(item => item.id)).toEqual(range(201, 251).map(item => item.id))
    expect(center.hasMore.value).toBe(false)
    center.stop()
  })

  it('已加载多页后轮询刷新只取第一页：保留尾部条目并用覆盖边界判断 hasMore，不因首页 has_more 误判', async () => {
    const center = makeCenter()
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 120, has_more: true } })
    center.start()
    await flush()
    api.listTasks.mockResolvedValueOnce({ data: { items: range(51, 100), total: 120, has_more: true } })
    await center.loadMore()
    expect(center.items.value).toHaveLength(100)
    expect(center.hasMore.value).toBe(true)

    // 刷新（如重新打开/轮询）：首页返回 1..50、total 120、has_more=true，尾部 51..100 必须保留
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(1, 'completed', { title: '更新后的 1' }), ...range(2, 50)], total: 120, has_more: true } })
    await center.refresh()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 1, page_size: 50 })
    expect(center.items.value).toHaveLength(100)
    expect(center.items.value[0].title).toBe('更新后的 1')
    expect(center.items.value[99].id).toBe(100)
    expect(center.total.value).toBe(120)
    expect(center.hasMore.value).toBe(true)

    // 继续加载应取 page3 而不是重复 page2
    api.listTasks.mockResolvedValueOnce({ data: { items: range(101, 120), total: 120, has_more: false } })
    await center.loadMore()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 3, page_size: 50 })
    expect(center.items.value).toHaveLength(120)
    expect(center.hasMore.value).toBe(false)

    // 已全部加载后刷新：首页 has_more=true 也不能重新把“加载更多”显示出来
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 120, has_more: true } })
    await center.refresh()
    expect(center.items.value).toHaveLength(120)
    expect(center.hasMore.value).toBe(false)
    center.stop()
  })

  it('上一页为部分填充（total 缩到 60）后刷新 total 增长到 70：重取 page2 去重补齐 61..70，不跳到 page3 漏条', async () => {
    const center = makeCenter()
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 60, has_more: true } })
    center.start()
    await flush()
    // total=60 时 page2 只返回 10 条（51..60），覆盖边界到 60
    api.listTasks.mockResolvedValueOnce({ data: { items: range(51, 60), total: 60, has_more: false } })
    await center.loadMore()
    expect(center.items.value).toHaveLength(60)
    expect(center.hasMore.value).toBe(false)

    // 服务端新增了 10 条：刷新后 total=70，首页仍只有 1..50
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 70, has_more: true } })
    await center.refresh()
    expect(center.items.value).toHaveLength(60)
    expect(center.total.value).toBe(70)
    expect(center.hasMore.value).toBe(true)

    // 剩余条目 61..70 仍在 page2；重取 page2（51..70）与已有 51..60 去重后补齐
    api.listTasks.mockResolvedValueOnce({ data: { items: range(51, 70), total: 70, has_more: false } })
    await center.loadMore()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 2, page_size: 50 })
    expect(center.items.value.map(item => item.id)).toEqual(range(1, 70).map(item => item.id))
    expect(center.total.value).toBe(70)
    expect(center.hasMore.value).toBe(false)
    expect(center.loadingMore.value).toBe(false)

    center.stop()
  })

  it('分页响应以后端 unread_count 为全局未读；缺失时回退本次已加载条目的 is_read，不写本地存储', async () => {
    const center = makeCenter()
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50, 'running'), total: 60, has_more: true } })
    center.start()
    await flush()
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(51, 'completed', { is_read: false, title: '翻页发现的完成任务' })], total: 60, has_more: true, unread_count: 5, active_count: 0 },
    })
    await center.loadMore()
    expect(center.unreadCount.value).toBe(5)
    expect(center.isUnread(center.items.value.find(item => item.id === 51)!)).toBe(true)
    expect(localStorage.length).toBe(0)
    // 后端缺 unread_count 的新实例只能按已加载条目回退，不会从本地存储复活旧未读。
    const fallback = makeCenter({ userId: () => 'fresh' })
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(51, 'completed', { is_read: false })], total: 1, has_more: false } })
    fallback.start()
    await flush()
    expect(fallback.unreadCount.value).toBe(1)
    expect(localStorage.length).toBe(0)
    fallback.stop()
    center.stop()
  })
})
