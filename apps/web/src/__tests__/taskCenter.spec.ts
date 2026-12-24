import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import {
  TASK_UNREAD_LIMIT, taskUnreadStorageKey, useTaskCenter,
} from '@/composables/useTaskCenter'
import type { WorkspaceTask } from '@/api/workspace'

const api = vi.hoisted(() => ({ listTasks: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

const flush = async () => {
  for (let i = 0; i < 8; i += 1) await Promise.resolve()
}

function task(id: number, status: WorkspaceTask['status'], extra: Record<string, any> = {}): WorkspaceTask {
  return {
    id, title: `诊断任务 ${id}`, status, is_read: true,
    updated_at: '2026-12-24T08:00:00Z', ...extra,
  }
}

describe('useTaskCenter 后台轮询与持久未读', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    api.listTasks.mockReset()
    localStorage.clear()
  })

  afterEach(() => {
    vi.useRealTimers()
    localStorage.clear()
  })

  it('组件挂载后轮询：抽屉关闭期间 running→completed 也写本地未读，即使后端已标 is_read=true', async () => {
    let open = false
    const center = useTaskCenter({
      userId: () => 'alice', isOpen: () => open, intervalMs: 1000,
      storage: localStorage, now: () => 123456,
    })
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(11, 'running')], total: 1 } })
    center.start()
    await flush()
    expect(api.listTasks).toHaveBeenCalledWith({ page: 1, page_size: 50 })
    expect(center.activeCount.value).toBe(1)
    expect(center.unreadCount.value).toBe(0)

    // 关闭抽屉时也持续定时轮询；后端可把任务标成已读，但关闭期间的完成仍生成未读。
    expect(open).toBe(false)
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(11, 'completed', { is_read: true })], total: 1 } })
    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(api.listTasks).toHaveBeenCalledTimes(2)
    expect(center.activeCount.value).toBe(0)
    expect(center.unreadCount.value).toBe(1)
    expect(center.unreadRecords.value).toEqual([{
      id: 11, title: '诊断任务 11', status: 'completed', updatedAt: '2026-12-24T08:00:00Z', recordedAt: 123456,
    }])
    const persisted = JSON.parse(localStorage.getItem(taskUnreadStorageKey('alice')!) || '{}')
    expect(persisted.version).toBe(1)
    expect(persisted.entries.map((entry: any) => entry.id)).toEqual([11])
    center.stop()

    // 重新挂载/刷新后只从该用户的持久记录恢复未读，不依赖抽屉曾经打开。
    const restored = useTaskCenter({ userId: () => 'alice', isOpen: () => false, storage: localStorage })
    expect(restored.unreadCount.value).toBe(1)
    expect(restored.unreadRecords.value[0].id).toBe(11)
    restored.stop()
  })

  it('切换用户清空内存状态，仅从新用户 key 读未读，完成/失败写入不串号', async () => {
    const user = ref('alice')
    let open = false
    const center = useTaskCenter({
      userId: () => user.value, isOpen: () => open, intervalMs: 1000,
      storage: localStorage, now: () => 10,
    })
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(1, 'running')], total: 1 } })
    center.start()
    await flush()

    api.listTasks.mockResolvedValueOnce({ data: { items: [task(1, 'completed', { is_read: true })], total: 1 } })
    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(center.unreadCount.value).toBe(1)
    const aliceKey = taskUnreadStorageKey('alice')!
    const aliceSaved = localStorage.getItem(aliceKey)
    expect(aliceSaved).toContain('"id":1')

    // 切到 bob：立即清空 alice 的未读/任务内存，不显示或继承 alice 的记录。
    user.value = 'bob'
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(2, 'running')], total: 1 } })
    await flush()
    expect(center.storageKey.value).toBe(taskUnreadStorageKey('bob'))
    expect(center.unreadCount.value).toBe(0)
    expect(center.unreadRecords.value).toEqual([])
    expect(center.activeCount.value).toBe(1)

    api.listTasks.mockResolvedValueOnce({ data: { items: [task(2, 'failed', { is_read: true })], total: 1 } })
    await vi.advanceTimersByTimeAsync(1000)
    await flush()
    expect(center.unreadRecords.value.map(record => record.id)).toEqual([2])
    const bobSaved = JSON.parse(localStorage.getItem(taskUnreadStorageKey('bob')!)!)
    expect(bobSaved.entries.map((entry: any) => entry.id)).toEqual([2])
    // alice 的持久未读不被覆盖或删除。
    expect(localStorage.getItem(aliceKey)).toBe(aliceSaved)
    center.stop()
  })

  it('切换用户时忽略旧用户迟到响应，不污染新用户任务或持久未读', async () => {
    const user = ref('alice')
    let resolveAlice!: (value: any) => void
    api.listTasks.mockReturnValueOnce(new Promise(resolve => { resolveAlice = resolve }))
    const center = useTaskCenter({
      userId: () => user.value, isOpen: () => false, intervalMs: 1000, storage: localStorage, now: () => 20,
    })
    center.start()
    await flush()
    expect(api.listTasks).toHaveBeenCalledTimes(1)

    user.value = 'bob'
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(2, 'completed', { is_read: false, title: 'Bob 的任务' })], total: 1 } })
    await flush()
    expect(center.unreadRecords.value.map(record => record.id)).toEqual([2])

    resolveAlice({ data: { items: [task(1, 'completed', { is_read: false, title: 'Alice 的任务' })], total: 1 } })
    await flush()
    expect(center.items.value.map(item => item.id)).toEqual([2])
    expect(center.unreadRecords.value.map(record => record.id)).toEqual([2])
    expect(localStorage.getItem(taskUnreadStorageKey('alice')!)).toBeNull()
    center.stop()
  })

  it('本地未读按用户 key 持久化并限制为 200 条（保留最新）', async () => {
    api.listTasks.mockResolvedValueOnce({ data: { items: [], total: 0 } })
    const center = useTaskCenter({
      userId: () => 42, isOpen: () => true, intervalMs: 1000, storage: localStorage, now: () => 30,
    })
    center.start()
    await flush()
    for (let id = 1; id <= TASK_UNREAD_LIMIT + 5; id += 1) {
      center.applyUpdated(task(id, id % 2 ? 'completed' : 'failed', { is_read: false }))
    }
    expect(center.unreadRecords.value).toHaveLength(TASK_UNREAD_LIMIT)
    expect(center.unreadRecords.value[0].id).toBe(TASK_UNREAD_LIMIT + 5)
    expect(center.unreadRecords.value[center.unreadRecords.value.length - 1].id).toBe(6)
    const saved = JSON.parse(localStorage.getItem(taskUnreadStorageKey(42)!)!)
    expect(saved.entries).toHaveLength(TASK_UNREAD_LIMIT)
    expect(saved.entries[0].id).toBe(TASK_UNREAD_LIMIT + 5)
    center.stop()
  })
})
