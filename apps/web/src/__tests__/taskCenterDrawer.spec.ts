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

  it('抽屉关闭时仍后台轮询，emit state-change 只反映后端 active_count/unread_count，不写本地未读', async () => {
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(3, 'running')], total: 1, unread_count: 0, active_count: 1 },
    })
    wrapper = mount(TaskCenterDrawer, {
      props: { modelValue: false, userId: 'alice' },
      global: { stubs: { 'el-drawer': DrawerStub } },
    })
    await flush()
    expect(api.listTasks).toHaveBeenCalledWith({ page: 1, page_size: 50 })
    expect(lastState()).toEqual({ activeCount: 1, unreadCount: 0 })

    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(3, 'completed', { is_read: true })], total: 1, unread_count: 1, active_count: 0 },
    })
    await vi.advanceTimersByTimeAsync(5000)
    await flush()
    expect(lastState()).toEqual({ activeCount: 0, unreadCount: 1 })
    expect(wrapper.emitted('state-change')!.length).toBeGreaterThanOrEqual(2)
    // 未读来自后端 unread_count/is_read，不再写入任何本地“持久未读”。
    expect(localStorage.length).toBe(0)
    expect(wrapper.find('[data-testid="task-center-summary"]').text()).toContain('未读 1 · 活跃 0 · 共 1 项')

    // 打开抽屉触发一次真实拉取，摘要以后端最新计数为准（is_read=false 的已完成任务仍是未读）。
    api.listTasks.mockResolvedValueOnce({
      data: { items: [task(3, 'completed', { is_read: false, title: '真实日志分析' })], total: 1, unread_count: 2, active_count: 0 },
    })
    await wrapper.setProps({ modelValue: true })
    await flush()
    expect(wrapper.find('[data-testid="task-center-summary"]').text()).toContain('未读 2 · 活跃 0 · 共 1 项')
    expect(wrapper.find('.tc-card .tc-title').text()).toBe('真实日志分析')
    expect(wrapper.find('.tc-card .tc-dot').exists()).toBe(true)
    expect(localStorage.length).toBe(0)
  })
})
