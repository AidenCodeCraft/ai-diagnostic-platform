import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import TaskCenterDrawer from '@/components/chat/ux/TaskCenterDrawer.vue'

const api = vi.hoisted(() => ({ listTasks: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }))
vi.mock('@/stores/user', () => ({ useUserStore: vi.fn() }))

const DrawerStub = { template: '<div class="drawer-stub"><slot /></div>' }
const flush = async () => { for (let i = 0; i < 8; i += 1) await Promise.resolve() }
let wrapper: VueWrapper<any> | null = null

function task(id: number, status: string, extra: Record<string, any> = {}) {
  return { id, title: `后台任务 ${id}`, status, is_read: true, updated_at: '2026-12-24T08:00:00Z', ...extra }
}
function lastState() {
  const events = wrapper!.emitted('state-change') || []
  return events[events.length - 1]?.[0]
}

describe('TaskCenterDrawer 向 ChatLayout 广播顶栏计数', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    api.listTasks.mockReset()
    localStorage.clear()
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.useRealTimers()
    localStorage.clear()
  })

  it('抽屉关闭时仍后台轮询，emit state-change 从 active 更新为 unread，并在打开时显示未读', async () => {
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(3, 'running')], total: 1 } })
    wrapper = mount(TaskCenterDrawer, {
      props: { modelValue: false, userId: 'alice' },
      global: { stubs: { 'el-drawer': DrawerStub } },
    })
    await flush()
    expect(api.listTasks).toHaveBeenCalledWith({ page: 1, page_size: 50 })
    expect(lastState()).toEqual({ activeCount: 1, unreadCount: 0 })

    api.listTasks.mockResolvedValueOnce({ data: { items: [task(3, 'completed', { is_read: true })], total: 1 } })
    await vi.advanceTimersByTimeAsync(5000)
    await flush()
    expect(lastState()).toEqual({ activeCount: 0, unreadCount: 1 })
    expect(wrapper.emitted('state-change')!.length).toBeGreaterThanOrEqual(2)
    // 持久未读已落库；打开后的抽屉摘要直接展示计数。
    expect(localStorage.getItem('dsh_task_center_unread_v1:alice')).toContain('"id":3')
    expect(wrapper.find('[data-testid="task-center-summary"]').text()).toContain('未读 1 · 共 1 项')
  })
})
