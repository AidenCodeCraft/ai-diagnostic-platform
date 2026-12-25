import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { useTaskCenter } from '@/composables/useTaskCenter'
import type { WorkspaceTask } from '@/api/workspace'

const api = vi.hoisted(() => ({ listTasks: vi.fn() }))
const message = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: message }))

const flush = async () => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve()
}

function task(id: number, status: WorkspaceTask['status'], extra: Record<string, any> = {}): WorkspaceTask {
  return {
    id, title: `真实分析 ${id}`, status, is_read: true,
    updated_at: '2026-12-24T08:00:00Z', ...extra,
  }
}

describe('useTaskCenter：只认后端真实 Analysis 任务与计数', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    api.listTasks.mockReset()
    message.error.mockReset()
    localStorage.clear()
  })

  afterEach(() => {
    vi.useRealTimers()
    localStorage.clear()
  })

  it('抽屉关闭期间仍轮询；未读/活跃只认后端 unread_count/active_count 与 is_read，不写本地未读', async () => {
    const center = useTaskCenter({ userId: () => 'alice', intervalMs: 1000 })
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(11, 'running', { is_read: true })], total: 1, unread_count: 0, active_count: 1 },
    })
    center.start()
    await flush()
    expect(api.listTasks).toHaveBeenCalledWith({ page: 1, page_size: 50 })
    expect(center.items.value.map(t => t.id)).toEqual([11])
    expect(center.activeCount.value).toBe(1)
    expect(center.unreadCount.value).toBe(0)
    expect(localStorage.length).toBe(0)

    // 完成后即使抽屉没打开，未读仍由后端 is_read 决定；后端标为已读就不再本地造未读。
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(11, 'completed', { is_read: true })], total: 1, unread_count: 0, active_count: 0 },
    })
    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(api.listTasks).toHaveBeenCalledTimes(2)
    expect(center.activeCount.value).toBe(0)
    expect(center.unreadCount.value).toBe(0)
    expect(center.items.value[0].status).toBe('completed')
    expect(localStorage.length).toBe(0)

    // 后端 unread_count=1 时才显示未读；不依赖上一实例的内存/本地存储。
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(11, 'completed', { is_read: false })], total: 1, unread_count: 1, active_count: 0 },
    })
    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(center.unreadCount.value).toBe(1)
    center.stop()

    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(11, 'completed', { is_read: false })], total: 1, unread_count: 1, active_count: 0 },
    })
    const restored = useTaskCenter({ userId: () => 'alice', intervalMs: 1000 })
    restored.start()
    await flush()
    expect(restored.unreadCount.value).toBe(1)
    restored.stop()
  })

  it('分页时角标使用后端全局计数而非当前页条目数；后端口径的已取消/已失败不算活跃或未读', async () => {
    const center = useTaskCenter({ userId: () => 'alice', intervalMs: 0 })
    api.listTasks.mockResolvedValueOnce({
      data: {
        items: [task(2, 'cancelled', { is_read: true }), task(3, 'failed', { is_read: true })],
        total: 120, page: 1, page_size: 50, has_more: true, unread_count: 7, active_count: 3,
      },
    })
    center.start()
    await flush()
    expect(center.total.value).toBe(120)
    expect(center.hasMore.value).toBe(true)
    expect(center.activeCount.value).toBe(3)
    expect(center.unreadCount.value).toBe(7)
    center.stop()
  })

  it('旧响应缺少计数时仅以本次列表回退展示（不推导状态/不写回）', async () => {
    const center = useTaskCenter({ userId: () => 'alice', intervalMs: 0 })
    api.listTasks.mockResolvedValueOnce({
      data: {
        items: [
          task(1, 'running', { is_read: true }),
          task(2, 'completed', { is_read: false }),
          task(3, 'failed', { is_read: false }),
        ],
        total: 3,
      },
    })
    center.start()
    await flush()
    expect(center.activeCount.value).toBe(1)
    expect(center.unreadCount.value).toBe(2)
    expect(localStorage.length).toBe(0)
    center.stop()
  })

  it('切换用户清空内存数据并忽略旧用户迟到响应', async () => {
    const user = ref('alice')
    let resolveAlice!: (value: any) => void
    api.listTasks.mockReturnValueOnce(new Promise(resolve => { resolveAlice = resolve }))
    const center = useTaskCenter({ userId: () => user.value, intervalMs: 0 })
    center.start()
    await flush()
    expect(api.listTasks).toHaveBeenCalledTimes(1)

    user.value = 'bob'
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(2, 'running', { is_read: false, title: 'Bob 的真实分析' })], total: 1, unread_count: 2, active_count: 1 },
    })
    await flush()
    expect(center.items.value.map(item => item.id)).toEqual([2])
    expect(center.unreadCount.value).toBe(2)

    // alice 的迟到响应必须丢弃，不能污染 bob 的列表与计数。
    resolveAlice({
      data: { items: [task(1, 'completed', { is_read: false, title: 'Alice 的真实分析' })], total: 1, unread_count: 9, active_count: 0 },
    })
    await flush()
    expect(center.items.value.map(item => item.id)).toEqual([2])
    expect(center.items.value[0].title).toBe('Bob 的真实分析')
    expect(center.unreadCount.value).toBe(2)
    expect(center.activeCount.value).toBe(1)
    center.stop()
  })

  it('applyUpdated 只应用后端返回的真实对象：不创建未知任务，计数只按前后差异调整', async () => {
    const center = useTaskCenter({ userId: () => 'alice', intervalMs: 0 })
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(11, 'running', { is_read: true })], total: 1, unread_count: 0, active_count: 1 },
    })
    center.start()
    await flush()

    center.applyUpdated(task(11, 'failed', { is_read: false, error_message: '真实后端错误' }))
    expect(center.items.value[0]).toMatchObject({ id: 11, status: 'failed', is_read: false, error_message: '真实后端错误' })
    expect(center.activeCount.value).toBe(0)
    expect(center.unreadCount.value).toBe(1)

    center.applyUpdated(task(12, 'cancelled', { is_read: false }))
    expect(center.items.value.map(t => t.id)).toEqual([11])
    expect(center.activeCount.value).toBe(0)
    expect(center.unreadCount.value).toBe(1)
    center.stop()
  })

  it('刷新失败保留上次真实数据并提示错误，不乐观改状态', async () => {
    const center = useTaskCenter({ userId: () => 'alice', intervalMs: 0 })
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(11, 'running', { is_read: true })], total: 1, unread_count: 0, active_count: 1 },
    })
    center.start()
    await flush()

    api.listTasks.mockRejectedValueOnce({ response: { data: { detail: '数据库暂不可用' } } })
    await center.refresh(true)
    expect(center.items.value[0]).toMatchObject({ id: 11, status: 'running' })
    expect(center.activeCount.value).toBe(1)
    expect(center.error.value).toContain('任务加载失败：数据库暂不可用')
    expect(message.error).toHaveBeenCalledWith(expect.stringContaining('数据库暂不可用'))
    center.stop()
  })
})
