import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import TaskCenterDrawer from '@/components/chat/ux/TaskCenterDrawer.vue'
import {
  markQueueFailure, registerUploadReselectHandler, registerUploadRetryHandler, resetUploadQueueForTests,
  syncUploadQueue, uploadQueueState, type UploadQueueItem,
} from '@/composables/useUploadQueue'

const api = vi.hoisted(() => ({ listTasks: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }))
vi.mock('@/stores/user', () => ({ useUserStore: vi.fn() }))

const DrawerStub = { template: '<div class="drawer-stub"><slot /></div>' }
const flush = async () => { for (let i = 0; i < 12; i += 1) await Promise.resolve() }
let wrapper: VueWrapper<any> | null = null

function task(id: number, status: string = 'completed', extra: Record<string, any> = {}) {
  return { id, title: `诊断任务 ${id}`, status, is_read: true, updated_at: '2026-12-24T08:00:00Z', ...extra }
}
function range(from: number, to: number, status: string = 'completed') {
  const list: any[] = []
  for (let id = from; id <= to; id += 1) list.push(task(id, status))
  return list
}
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: any) => void
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}
function queueItem(overrides: Partial<UploadQueueItem>): UploadQueueItem {
  return {
    id: 'x', kind: 'file', name: 'x.log', size: 1024, status: 'failed', progress: 0, speedBps: 0,
    retryCount: 0, nextRetryAt: 0, updatedAt: 1, ...overrides,
  }
}
function mountDrawer() {
  wrapper = mount(TaskCenterDrawer, {
    props: { modelValue: true, userId: 'alice' },
    global: { stubs: { 'el-drawer': DrawerStub } },
  })
  return wrapper
}
function summaryText() {
  return wrapper!.find('[data-testid="task-center-summary"]').text()
}

describe('TaskCenterDrawer 统一诊断中心：任务分页 + 上传队列页签', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    api.listTasks.mockReset()
    resetUploadQueueForTests()
    localStorage.clear()
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    registerUploadRetryHandler(null)
    registerUploadReselectHandler(null)
    resetUploadQueueForTests()
    vi.useRealTimers()
    localStorage.clear()
  })

  it('默认显示“诊断任务”页签；“上传队列”页签复用原队列面板并展示同一队列数据，可来回切换', async () => {
    api.listTasks.mockResolvedValueOnce({ data: { items: [task(1, 'running'), task(2, 'completed')], total: 60, has_more: true } })
    mountDrawer()
    await flush()

    const tasksTab = wrapper!.find('[data-testid="task-tab-tasks"]')
    const queueTab = wrapper!.find('[data-testid="task-tab-queue"]')
    expect(tasksTab.attributes('role')).toBe('tab')
    expect(queueTab.attributes('role')).toBe('tab')
    expect(tasksTab.classes()).toContain('active')
    expect(tasksTab.attributes('aria-selected')).toBe('true')
    expect(queueTab.attributes('aria-selected')).toBe('false')
    expect(tasksTab.text()).toContain('诊断任务')
    expect(tasksTab.text()).toContain('60')
    expect(queueTab.text()).toContain('上传队列')
    // 空队列时不显示计数徽标
    expect(queueTab.text()).toBe('上传队列')
    expect(wrapper!.findAll('.tc-card')).toHaveLength(2)
    expect(wrapper!.find('[data-testid="upload-queue"]').exists()).toBe(false)
    expect(summaryText()).toContain('未读 0 · 共 60 项 · 已加载 2 项')

    // 队列里有内容后，页签显示数量；切换后只显示原上传队列面板（不复制/隐藏原功能）
    uploadQueueState.items = [
      queueItem({ id: 'done', kind: 'image', name: 'shot.png', status: 'completed', progress: 100 }),
      queueItem({ id: 'failed-1', name: 'dmesg.log', status: 'failed', error: '上传中断' }),
    ]
    await wrapper!.vm.$nextTick()
    expect(queueTab.text()).toContain('上传队列')
    expect(queueTab.text()).toContain('2')

    await queueTab.trigger('click')
    expect(queueTab.classes()).toContain('active')
    expect(queueTab.attributes('aria-selected')).toBe('true')
    expect(tasksTab.classes()).not.toContain('active')
    expect(wrapper!.find('[data-testid="task-center-summary"]').exists()).toBe(false)
    expect(wrapper!.findAll('.tc-card')).toHaveLength(0)
    const panel = wrapper!.find('[data-testid="upload-queue"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('共 2 项')
    expect(panel.text()).toContain('shot.png')
    expect(panel.text()).toContain('dmesg.log')
    expect(panel.text()).toContain('上传中断')

    // 切回任务页签：任务列表仍在，未触发额外请求
    await tasksTab.trigger('click')
    expect(tasksTab.classes()).toContain('active')
    expect(wrapper!.findAll('.tc-card')).toHaveLength(2)
    expect(wrapper!.find('[data-testid="upload-queue"]').exists()).toBe(false)
    expect(api.listTasks).toHaveBeenCalledTimes(1)
  })

  it('加载更多：显示总数/已加载数；加载中禁用且不重复请求；追加按 id 去重；has_more=false 后隐藏按钮并显示已全部加载', async () => {
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 60, has_more: true } })
    mountDrawer()
    await flush()
    expect(summaryText()).toContain('未读 0 · 共 60 项 · 已加载 50 项')
    let button = wrapper!.find('[data-testid="task-load-more"]')
    expect(button.exists()).toBe(true)
    expect(button.text()).toBe('加载更多')
    expect(button.attributes('disabled')).toBeUndefined()
    expect(wrapper!.find('[data-testid="task-end"]').exists()).toBe(false)

    const page2 = deferred<any>()
    api.listTasks.mockReturnValueOnce(page2.promise)
    await button.trigger('click')
    await wrapper!.vm.$nextTick()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 2, page_size: 50 })
    // 加载中保留已有 50 条，不清空列表；按钮禁用并显示“加载中…”
    expect(summaryText()).toContain('已加载 50 项')
    expect(wrapper!.findAll('.tc-card')).toHaveLength(50)
    button = wrapper!.find('[data-testid="task-load-more"]')
    expect(button.text()).toBe('加载中…')
    expect(button.attributes('disabled')).toBeDefined()
    // 加载中重复点击不产生第二次请求
    await button.trigger('click')
    expect(api.listTasks).toHaveBeenCalledTimes(2)

    // 第二页混入与第一页重复的 id=50：按 id 去重，已有项优先保留
    page2.resolve({ data: { items: [task(50, 'completed', { title: '重复的 50' }), ...range(51, 60)], total: 60, has_more: false } })
    await flush()
    await wrapper!.vm.$nextTick()
    expect(wrapper!.findAll('.tc-card')).toHaveLength(60)
    const titles = wrapper!.findAll('.tc-card .tc-title').map(node => node.text())
    expect(new Set(titles).size).toBe(60)
    expect(titles[49]).toBe('诊断任务 50')
    expect(summaryText()).toContain('未读 0 · 共 60 项 · 已加载 60 项')
    expect(wrapper!.find('[data-testid="task-load-more"]').exists()).toBe(false)
    expect(wrapper!.find('[data-testid="task-end"]').exists()).toBe(true)
    expect(wrapper!.find('[data-testid="task-end"]').text()).toBe('已全部加载')
    expect(button.attributes('disabled')).toBeDefined() // 旧节点已被移除，不再可点
    expect(wrapper!.find('[data-testid="task-load-more"]').exists()).toBe(false)
  })

  it('后端 has_more=false 时不显示加载更多，直接显示“已全部加载”', async () => {
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 8), total: 8, has_more: false } })
    mountDrawer()
    await flush()
    expect(summaryText()).toContain('共 8 项 · 已加载 8 项')
    expect(wrapper!.findAll('.tc-card')).toHaveLength(8)
    expect(wrapper!.find('[data-testid="task-load-more"]').exists()).toBe(false)
    expect(wrapper!.find('[data-testid="task-end"]').exists()).toBe(true)
  })

  it('加载更多失败：保留已有条目、提示错误并显示“重试加载更多”，重试成功后追加并清除错误', async () => {
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 60, has_more: true } })
    mountDrawer()
    await flush()

    const page2 = deferred<any>()
    api.listTasks.mockReturnValueOnce(page2.promise)
    await wrapper!.find('[data-testid="task-load-more"]').trigger('click')
    await wrapper!.vm.$nextTick()
    page2.reject(new Error('offline'))
    await flush()
    await wrapper!.vm.$nextTick()

    expect(wrapper!.findAll('.tc-card')).toHaveLength(50)
    expect(summaryText()).toContain('共 60 项 · 已加载 50 项')
    expect(wrapper!.find('.tc-load-more-error').exists()).toBe(true)
    expect(wrapper!.find('.tc-load-more-error').text()).toBe('加载更多失败：offline')
    let button = wrapper!.find('[data-testid="task-load-more"]')
    expect(button.exists()).toBe(true)
    expect(button.text()).toBe('重试加载更多')
    expect(button.attributes('disabled')).toBeUndefined()
    expect(wrapper!.find('[data-testid="task-end"]').exists()).toBe(false)

    api.listTasks.mockResolvedValueOnce({ data: { items: range(51, 60), total: 60, has_more: false } })
    await button.trigger('click')
    await flush()
    await wrapper!.vm.$nextTick()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 2, page_size: 50 })
    expect(wrapper!.findAll('.tc-card')).toHaveLength(60)
    expect(wrapper!.find('.tc-load-more-error').exists()).toBe(false)
    expect(wrapper!.find('[data-testid="task-load-more"]').exists()).toBe(false)
    expect(wrapper!.find('[data-testid="task-end"]').exists()).toBe(true)
    expect(summaryText()).toContain('已加载 60 项')
  })

  it('状态筛选变化：重置回第一页并传 status 参数；切回全部时不带 status 且重新从第一页开始', async () => {
    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 50), total: 60, has_more: true } })
    mountDrawer()
    await flush()

    api.listTasks.mockResolvedValueOnce({ data: { items: [task(81, 'failed', { title: '失败任务 81' })], total: 1, has_more: false } })
    const select = wrapper!.find('#tc-status-filter')
    expect(select.exists()).toBe(true)
    expect(select.attributes('aria-label')).toBe('按任务状态筛选')
    await select.setValue('failed')
    await flush()
    await wrapper!.vm.$nextTick()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 1, page_size: 50, status: 'failed' })
    expect(wrapper!.findAll('.tc-card')).toHaveLength(1)
    expect(wrapper!.find('.tc-card .tc-title').text()).toBe('失败任务 81')
    expect(summaryText()).toContain('共 1 项 · 已加载 1 项')
    expect(wrapper!.find('[data-testid="task-load-more"]').exists()).toBe(false)
    expect(wrapper!.find('[data-testid="task-end"]').exists()).toBe(true)
    expect(wrapper!.find('.tc-filter-hint').text()).toContain('失败')

    api.listTasks.mockResolvedValueOnce({ data: { items: range(1, 3), total: 3, has_more: false } })
    await wrapper!.find('#tc-status-filter').setValue('')
    await flush()
    await wrapper!.vm.$nextTick()
    expect(api.listTasks).toHaveBeenLastCalledWith({ page: 1, page_size: 50 })
    expect(wrapper!.findAll('.tc-card')).toHaveLength(3)
    expect(wrapper!.find('.tc-filter-hint').exists()).toBe(false)
    expect(summaryText()).toContain('共 3 项 · 已加载 3 项')
  })

  it('队列页签内操作保持原事件语义：重试优先走已注册处理器（不重复广播）；缺处理器时广播 retry；移除/重选照常发出', async () => {
    api.listTasks.mockResolvedValueOnce({ data: { items: [], total: 0, has_more: false } })
    mountDrawer()
    await flush()

    // 真实接线：带 File 句柄的失败条目 → “重试此项”；刷新后缺句柄的失败条目 → “重新选择文件”
    syncUploadQueue([{ id: 1, name: 'boot.log', file: { size: 2048 }, error: '上传会失败' } as any])
    markQueueFailure('file:1', '上传失败')
    uploadQueueState.items.push(queueItem({ id: 'after-refresh', name: 'missing.log', status: 'failed', error: '请重新选择文件继续' }))
    uploadQueueState.items.push(queueItem({ id: 'done', kind: 'image', name: 'shot.png', status: 'completed', progress: 100 }))
    await wrapper!.vm.$nextTick()
    expect(wrapper!.find('[data-testid="task-tab-queue"]').text()).toContain('3')

    await wrapper!.find('[data-testid="task-tab-queue"]').trigger('click')
    const panel = wrapper!.find('[data-testid="upload-queue"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('共 3 项')
    const cards = panel.findAll('.uq-card')
    expect(cards).toHaveLength(3)

    const retryCard = cards.find(card => card.text().includes('boot.log'))!
    const retryButton = retryCard.find('.uq-actions button')
    expect(retryButton.text()).toBe('重试此项')
    // 尚未注册处理器（ChatLayout 未挂载）：广播 retry 事件兜底，兼容旧接线
    await retryButton.trigger('click')
    expect(wrapper!.emitted('retry')).toEqual([['file:1']])

    // 注册真实重试处理器后：直接调用，不再重复广播第二次 retry
    const handler = vi.fn()
    registerUploadRetryHandler(handler)
    await retryButton.trigger('click')
    expect(handler).toHaveBeenCalledTimes(1)
    expect(handler).toHaveBeenCalledWith('file:1')
    expect(wrapper!.emitted('retry')).toEqual([['file:1']])

    // 移除：只向上 emit remove，由 ChatLayout 的 removeQueuedItem 同步移除附件与队列
    const doneCard = cards.find(card => card.text().includes('shot.png'))!
    const removeButton = doneCard.find('.uq-link')
    expect(removeButton.text()).toBe('移除')
    await removeButton.trigger('click')
    expect(wrapper!.emitted('remove')).toEqual([['done']])
    expect(uploadQueueState.items.map(item => item.id)).toEqual(['file:1', 'after-refresh', 'done'])

    // 重新选择：调用已注册 reselect 处理器并广播 reselect 事件（与旧 UploadQueueDrawer 一致）
    const reselectHandler = vi.fn()
    registerUploadReselectHandler(reselectHandler)
    const missingCard = cards.find(card => card.text().includes('missing.log'))!
    const reselectButton = missingCard.find('.uq-actions button')
    expect(reselectButton.text()).toBe('重新选择文件')
    await reselectButton.trigger('click')
    const payload = { id: 'after-refresh', kind: 'file', name: 'missing.log' }
    expect(reselectHandler).toHaveBeenCalledTimes(1)
    expect(reselectHandler).toHaveBeenCalledWith(payload)
    expect(wrapper!.emitted('reselect')).toEqual([[payload]])
  })
})
