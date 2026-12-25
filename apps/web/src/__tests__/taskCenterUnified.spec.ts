import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import TaskCenterDrawer from '@/components/chat/ux/TaskCenterDrawer.vue'
import {
  canCancelTask, canRetryTask, normalizeTaskStatus, taskProgress, taskRetryLabel, taskStage, taskStatusLabel, taskTitle,
} from '@/utils/taskState'
import {
  markQueueFailure, registerUploadReselectHandler, registerUploadRetryHandler, resetUploadQueueForTests,
  syncUploadQueue, uploadQueueState, type UploadQueueItem,
} from '@/composables/useUploadQueue'

const api = vi.hoisted(() => ({
  listTasks: vi.fn(), getTask: vi.fn(), updateTask: vi.fn(), retryTask: vi.fn(), cancelTask: vi.fn(),
}))
const message = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: message }))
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
    api.getTask.mockReset()
    api.updateTask.mockReset()
    api.retryTask.mockReset()
    api.cancelTask.mockReset()
    message.error.mockReset()
    message.success.mockReset()
    message.info.mockReset()
    message.warning.mockReset()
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
    expect(queueTab.text()).toBe('本地上传队列')
    expect(wrapper!.findAll('.tc-card')).toHaveLength(2)
    expect(wrapper!.find('[data-testid="upload-queue"]').exists()).toBe(false)
    expect(summaryText()).toContain('未读 0 · 活跃 1 · 共 60 项 · 已加载 2 项')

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
    expect(panel.text()).toContain('本地 2 项')
    expect(wrapper!.find('[data-testid="task-center-queue-note"]').text()).toContain('不计入诊断任务')
    expect(wrapper!.find('[data-testid="task-center-queue-note"]').text()).toContain('不代表服务器任务状态')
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
    expect(summaryText()).toContain('未读 0 · 活跃 0 · 共 60 项 · 已加载 50 项')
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
    expect(summaryText()).toContain('未读 0 · 活跃 0 · 共 60 项 · 已加载 60 项')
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
    expect(panel.text()).toContain('本地 3 项')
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

    // 重新选择：调用已注册 reselect 处理器并广播 reselect 事件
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

function realTask(id: number, status: string, extra: Record<string, any> = {}) {
  return {
    id, analysis_id: id, title: `日志分析 ${id}`, kind: 'analysis', status, is_read: true,
    log_id: 100 + id, log_name: `device-${id}.log`, stage: null, progress: null,
    error_message: null, result_summary: null, session_id: null,
    created_at: '2026-12-24T08:00:00Z', updated_at: '2026-12-24T08:01:00Z', completed_at: null,
    ...extra,
  }
}
function serverList(items: any[], extra: Record<string, any> = {}) {
  return {
    data: {
      items, total: items.length, page: 1, page_size: 50,
      active_count: items.filter(t => ['pending', 'queued', 'running'].includes(String(t.status))).length,
      unread_count: items.filter(t => t.is_read === false).length,
      ...extra,
    },
  }
}
async function flushAsync() {
  for (let i = 0; i < 30; i += 1) await Promise.resolve()
}
const cardByTitle = (title: string) => wrapper!.findAll('.tc-card').find(c => c.find('.tc-title').text() === title)
const buttonByText = (card: any, text: string) => card.findAll('.tc-actions button').find((b: any) => b.text() === text)
const actionTexts = (card: any) => card.findAll('.tc-actions button').map((b: any) => b.text())

describe('TaskCenterDrawer 只读写真实后端 Analysis 任务', () => {
  beforeEach(() => {
    api.listTasks.mockReset()
    api.getTask.mockReset()
    api.updateTask.mockReset()
    api.retryTask.mockReset()
    api.cancelTask.mockReset()
    message.error.mockReset()
    message.success.mockReset()
    message.info.mockReset()
    message.warning.mockReset()
    resetUploadQueueForTests()
    localStorage.clear()
  })
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    resetUploadQueueForTests()
  })

  it('按后端真实状态/字段渲染：无确定进度用不定进度条；不编造状态、完成文案或摘要', async () => {
    const running = realTask(1, 'running', { title: 'dmesg 关键错误', progress: null, stage: null, is_read: true })
    const queued = realTask(2, 'queued', { title: '启动日志排队', progress: 0, stage: '排队中', is_read: false })
    const completed = realTask(3, 'completed', {
      title: '电源故障分析', progress: 100, stage: '已完成', is_read: true, result_summary: '电源模块无响应', session_id: 11,
    })
    const failed = realTask(4, 'failed', {
      title: '内核崩溃分析', progress: null, is_read: false, error_message: '解析超时：设备未返回',
    })
    const cancelled = realTask(5, 'cancelled', {
      title: '网卡日志分析', progress: null, is_read: false, error_message: '用户已取消',
    })
    api.listTasks.mockResolvedValueOnce(serverList([running, queued, completed, failed, cancelled]))
    mountDrawer()
    await flushAsync()

    expect(wrapper!.findAll('.tc-card')).toHaveLength(5)
    expect(summaryText()).toContain('未读 3 · 活跃 2 · 共 5 项 · 已加载 5 项')

    // running：后端未给进度 → 不定进度条，不渲染任何百分比/阶段
    const runningCard = cardByTitle('dmesg 关键错误')!
    expect(runningCard.classes()).toContain('status-running')
    expect(runningCard.find('.tc-status').text()).toBe('分析中')
    expect(runningCard.find('.tc-progress.indeterminate').exists()).toBe(true)
    expect(runningCard.find('.tc-progress.indeterminate').attributes('aria-label')).toContain('后端未提供确定进度')
    expect(runningCard.find('.tc-progress-bar').attributes('style')).toBeUndefined()
    expect(runningCard.find('.tc-progress-text').text()).toBe('分析中')
    expect(runningCard.find('.tc-progress-text').text()).not.toContain('%')
    expect(runningCard.find('.tc-failure').exists()).toBe(false)
    expect(runningCard.find('.tc-result').exists()).toBe(false)
    expect(actionTexts(runningCard)).toEqual(['标为未读', '取消任务'])
    expect(runningCard.find('.tc-meta').text()).toContain('任务 #1')
    expect(runningCard.find('.tc-meta').text()).toContain('日志 #101')
    expect(runningCard.find('.tc-meta').text()).toContain('类型：日志分析')

    // queued：后端给了确定进度 0 与真实阶段“排队中” → 如实展示 0% · 排队中，可取消排队
    const queuedCard = cardByTitle('启动日志排队')!
    expect(queuedCard.classes()).toContain('status-queued')
    expect(queuedCard.find('.tc-status').text()).toBe('排队中')
    expect(queuedCard.find('.tc-progress.indeterminate').exists()).toBe(false)
    expect(queuedCard.find('.tc-progress-bar').attributes('style')).toContain('width: 0%')
    expect(queuedCard.find('.tc-progress-text').text()).toBe('0% · 排队中')
    expect(actionTexts(queuedCard)).toEqual(['标为已读', '取消排队'])

    // completed：展示真实结果摘要与后端标题，不显示编造的进度/错误；可真实重跑，但不能取消
    const completedCard = cardByTitle('电源故障分析')!
    expect(completedCard.classes()).toContain('status-completed')
    expect(completedCard.find('.tc-status').text()).toBe('已完成')
    expect(completedCard.find('.tc-progress-wrap').exists()).toBe(false)
    expect(completedCard.find('.tc-failure').exists()).toBe(false)
    expect(completedCard.find('.tc-result').text()).toContain('结果摘要：')
    expect(completedCard.find('.tc-result').text()).toContain('电源模块无响应')
    expect(actionTexts(completedCard)).toEqual(['标为未读', '重试已完成任务', '定位到会话'])
    expect(buttonByText(completedCard, '取消任务')).toBeUndefined()
    expect(buttonByText(completedCard, '取消排队')).toBeUndefined()
    expect(completedCard.find('.tc-title').text()).not.toContain('已生成报告')

    // failed：展示真实错误原因；可重试失败任务，不可取消
    const failedCard = cardByTitle('内核崩溃分析')!
    expect(failedCard.classes()).toContain('status-failed')
    expect(failedCard.find('.tc-status').text()).toBe('失败')
    expect(failedCard.find('.tc-progress-wrap').exists()).toBe(false)
    expect(failedCard.find('.tc-failure').text()).toBe('失败原因：解析超时：设备未返回')
    expect(failedCard.find('.tc-failure.cancelled').exists()).toBe(false)
    expect(failedCard.find('.tc-result').exists()).toBe(false)
    expect(actionTexts(failedCard)).toEqual(['标为已读', '重试失败任务'])

    // cancelled：展示取消信息；可重试已取消任务，不可再次取消
    const cancelledCard = cardByTitle('网卡日志分析')!
    expect(cancelledCard.classes()).toContain('status-cancelled')
    expect(cancelledCard.find('.tc-status').text()).toBe('已取消')
    expect(cancelledCard.find('.tc-progress-wrap').exists()).toBe(false)
    expect(cancelledCard.find('.tc-failure.cancelled').text()).toBe('错误信息：用户已取消')
    expect(actionTexts(cancelledCard)).toEqual(['标为已读', '重试已取消任务'])

    expect(api.updateTask).not.toHaveBeenCalled()
    expect(api.retryTask).not.toHaveBeenCalled()
    expect(api.cancelTask).not.toHaveBeenCalled()
  })

  it('已完成任务可真实重跑但不能取消：请求期间禁用防重复且不乐观改状态，成功后以后端返回/刷新为准', async () => {
    const completed = realTask(8, 'completed', {
      title: '已完成的分析', is_read: true, progress: 100, stage: '已完成', result_summary: '原分析结论摘要',
    })
    const requeued = {
      ...completed, status: 'queued', progress: 0, stage: '排队中', result_summary: null, completed_at: null,
    }
    const pending = deferred<any>()
    api.listTasks.mockResolvedValueOnce(serverList([completed]))
    api.retryTask.mockReturnValueOnce(pending.promise)
    api.listTasks.mockResolvedValueOnce(serverList([requeued]))
    mountDrawer()
    await flushAsync()
    let card = cardByTitle('已完成的分析')!
    expect(card.find('.tc-status').text()).toBe('已完成')
    expect(actionTexts(card)).toEqual(['标为未读', '重试已完成任务'])
    expect(buttonByText(card, '取消任务')).toBeUndefined()
    expect(buttonByText(card, '取消排队')).toBeUndefined()

    await buttonByText(card, '重试已完成任务')!.trigger('click')
    expect(api.retryTask).toHaveBeenCalledTimes(1)
    expect(api.retryTask).toHaveBeenCalledWith(8)
    card = cardByTitle('已完成的分析')!
    expect(buttonByText(card, '重试中…')!.attributes('disabled')).toBeDefined()
    expect(card.findAll('.tc-actions button').every((b: any) => b.attributes('disabled') !== undefined)).toBe(true)
    // 后端响应前保持真实 completed（进度、摘要、状态均来自上次真实响应），不乐观改成 queued/running
    expect(card.classes()).toContain('status-completed')
    expect(card.find('.tc-status').text()).toBe('已完成')
    expect(card.find('.tc-progress-wrap').exists()).toBe(false)
    expect(card.find('.tc-result').text()).toContain('原分析结论摘要')
    expect(api.listTasks).toHaveBeenCalledTimes(1)
    await buttonByText(card, '重试中…')!.trigger('click')
    expect(api.retryTask).toHaveBeenCalledTimes(1)

    pending.resolve({ data: requeued })
    await flushAsync()
    card = cardByTitle('已完成的分析')!
    expect(card.classes()).toContain('status-queued')
    expect(card.find('.tc-status').text()).toBe('排队中')
    expect(card.find('.tc-result').exists()).toBe(false)
    expect(card.find('.tc-progress-text').text()).toBe('0% · 排队中')
    expect(buttonByText(card, '取消排队')).toBeTruthy()
    expect(buttonByText(card, '重试已完成任务')).toBeUndefined()
    expect(buttonByText(card, '重试中…')).toBeUndefined()
    expect(api.listTasks).toHaveBeenCalledTimes(2)
    expect(summaryText()).toContain('未读 0 · 活跃 1 · 共 1 项')
    expect(message.success).toHaveBeenCalledWith('已重新提交任务')
    expect(message.error).not.toHaveBeenCalled()
    expect(api.updateTask).not.toHaveBeenCalled()
    expect(api.cancelTask).not.toHaveBeenCalled()
    expect(api.getTask).not.toHaveBeenCalled()
  })

  it('标为已读/未读只 PATCH is_read；以后端返回与服务器刷新为准', async () => {
    const before = realTask(3, 'completed', { title: '读取状态分析', is_read: false, result_summary: '已完成' })
    api.listTasks.mockResolvedValueOnce(serverList([before]))
    api.updateTask.mockResolvedValueOnce({ data: { ...before, is_read: true } })
    api.listTasks.mockResolvedValueOnce(serverList([{ ...before, is_read: true }]))
    mountDrawer()
    await flushAsync()
    expect(summaryText()).toContain('未读 1 · 活跃 0 · 共 1 项')
    expect(cardByTitle('读取状态分析')!.find('.tc-dot').exists()).toBe(true)

    await buttonByText(cardByTitle('读取状态分析')!, '标为已读')!.trigger('click')
    await flushAsync()
    expect(api.updateTask).toHaveBeenCalledTimes(1)
    expect(api.updateTask.mock.calls[0][0]).toBe(3)
    expect(api.updateTask.mock.calls[0][1]).toEqual({ is_read: true })
    expect(Object.keys(api.updateTask.mock.calls[0][1])).toEqual(['is_read'])
    expect(api.listTasks).toHaveBeenCalledTimes(2)
    let card = cardByTitle('读取状态分析')!
    expect(card.find('.tc-dot').exists()).toBe(false)
    expect(card.classes()).not.toContain('unread')
    expect(buttonByText(card, '标为未读')).toBeTruthy()
    expect(summaryText()).toContain('未读 0 · 活跃 0 · 共 1 项')
    expect(message.error).not.toHaveBeenCalled()

    api.updateTask.mockResolvedValueOnce({ data: { ...before, is_read: false } })
    api.listTasks.mockResolvedValueOnce(serverList([before]))
    await buttonByText(cardByTitle('读取状态分析')!, '标为未读')!.trigger('click')
    await flushAsync()
    expect(api.updateTask).toHaveBeenCalledTimes(2)
    expect(api.updateTask.mock.calls[1][1]).toEqual({ is_read: false })
    expect(Object.keys(api.updateTask.mock.calls[1][1])).toEqual(['is_read'])
    card = cardByTitle('读取状态分析')!
    expect(card.find('.tc-dot').exists()).toBe(true)
    expect(card.classes()).toContain('unread')
    expect(buttonByText(card, '标为已读')).toBeTruthy()
    expect(summaryText()).toContain('未读 1 · 活跃 0 · 共 1 项')
    expect(api.retryTask).not.toHaveBeenCalled()
    expect(api.cancelTask).not.toHaveBeenCalled()
  })

  it('is_read 更新失败：不假装已读、不刷新伪造成功，保留未读并提示后端错误', async () => {
    const before = realTask(4, 'failed', { title: '失败未读分析', is_read: false, error_message: '磁盘只读' })
    api.listTasks.mockResolvedValueOnce(serverList([before]))
    api.updateTask.mockRejectedValueOnce({ response: { data: { detail: '仅允许修改 is_read 字段' } } })
    mountDrawer()
    await flushAsync()
    await buttonByText(cardByTitle('失败未读分析')!, '标为已读')!.trigger('click')
    await flushAsync()

    expect(api.updateTask).toHaveBeenCalledTimes(1)
    expect(api.updateTask).toHaveBeenCalledWith(4, { is_read: true })
    // 只有初始列表请求，没有把失败的 PATCH 当成成功后去刷新展示“已读”
    expect(api.listTasks).toHaveBeenCalledTimes(1)
    expect(message.error).toHaveBeenCalledWith('更新已读状态失败：仅允许修改 is_read 字段')
    expect(message.success).not.toHaveBeenCalled()
    const card = cardByTitle('失败未读分析')!
    expect(card.classes()).toContain('unread')
    expect(card.find('.tc-dot').exists()).toBe(true)
    expect(buttonByText(card, '标为已读')).toBeTruthy()
    expect(buttonByText(card, '标为未读')).toBeUndefined()
    expect(summaryText()).toContain('未读 1 · 活跃 0 · 共 1 项')
    expect(card.find('.tc-status').text()).toBe('失败')
  })

  it('失败任务重试：请求期间禁用防重复且不乐观改状态；成功后以后端返回与刷新为准变为排队中', async () => {
    const failed = realTask(5, 'failed', { title: '电源日志解析', is_read: true, error_message: '解析超时' })
    const queued = { ...failed, status: 'queued', progress: 0, stage: '排队中', error_message: null }
    const pending = deferred<any>()
    api.listTasks.mockResolvedValueOnce(serverList([failed]))
    api.retryTask.mockReturnValueOnce(pending.promise)
    api.listTasks.mockResolvedValueOnce(serverList([queued]))
    mountDrawer()
    await flushAsync()

    await buttonByText(cardByTitle('电源日志解析')!, '重试失败任务')!.trigger('click')
    expect(api.retryTask).toHaveBeenCalledTimes(1)
    expect(api.retryTask).toHaveBeenCalledWith(5)
    let card = cardByTitle('电源日志解析')!
    expect(buttonByText(card, '重试中…')!.attributes('disabled')).toBeDefined()
    expect(card.findAll('.tc-actions button').every((b: any) => b.attributes('disabled') !== undefined)).toBe(true)
    // 后端响应前保持真实的 failed，不乐观变 running/queued，也没有假进度
    expect(card.classes()).toContain('status-failed')
    expect(card.find('.tc-status').text()).toBe('失败')
    expect(card.find('.tc-failure').text()).toBe('失败原因：解析超时')
    expect(card.find('.tc-progress-wrap').exists()).toBe(false)
    expect(api.listTasks).toHaveBeenCalledTimes(1)
    await buttonByText(card, '重试中…')!.trigger('click')
    expect(api.retryTask).toHaveBeenCalledTimes(1)

    pending.resolve({ data: queued })
    await flushAsync()
    card = cardByTitle('电源日志解析')!
    expect(card.classes()).toContain('status-queued')
    expect(card.find('.tc-status').text()).toBe('排队中')
    expect(card.find('.tc-failure').exists()).toBe(false)
    expect(card.find('.tc-progress-text').text()).toBe('0% · 排队中')
    expect(buttonByText(card, '取消排队')).toBeTruthy()
    expect(buttonByText(card, '重试失败任务')).toBeUndefined()
    expect(buttonByText(card, '重试中…')).toBeUndefined()
    expect(api.listTasks).toHaveBeenCalledTimes(2)
    expect(summaryText()).toContain('未读 0 · 活跃 1 · 共 1 项')
    expect(message.success).toHaveBeenCalledWith('已重新提交任务')
    expect(message.error).not.toHaveBeenCalled()
  })

  it('重试失败：不乐观改状态、不发刷新伪装成功，保留失败卡片并提示后端错误', async () => {
    const failed = realTask(6, 'failed', { title: '重试被拒分析', is_read: true, error_message: '解析超时' })
    api.listTasks.mockResolvedValueOnce(serverList([failed]))
    api.retryTask.mockRejectedValueOnce({ response: { data: { detail: '任务状态不允许重试' } } })
    mountDrawer()
    await flushAsync()
    await buttonByText(cardByTitle('重试被拒分析')!, '重试失败任务')!.trigger('click')
    await flushAsync()

    expect(api.retryTask).toHaveBeenCalledTimes(1)
    expect(api.listTasks).toHaveBeenCalledTimes(1)
    const card = cardByTitle('重试被拒分析')!
    expect(card.classes()).toContain('status-failed')
    expect(card.find('.tc-status').text()).toBe('失败')
    expect(card.find('.tc-failure').text()).toBe('失败原因：解析超时')
    const retryBtn = buttonByText(card, '重试失败任务')!
    expect(retryBtn).toBeTruthy()
    expect(retryBtn.attributes('disabled')).toBeUndefined()
    expect(buttonByText(card, '重试中…')).toBeUndefined()
    expect(buttonByText(card, '取消任务')).toBeUndefined()
    expect(message.error).toHaveBeenCalledWith('重试失败：任务状态不允许重试')
    expect(message.success).not.toHaveBeenCalled()
    expect(summaryText()).toContain('活跃 0')
  })

  it('运行中任务取消：请求期间禁用防重复且不乐观改状态；成功后为 cancelled 并可重试，取消态重试再回排队中', async () => {
    const running = realTask(7, 'running', { title: '运行中的分析', is_read: false, progress: null })
    const cancelled = { ...running, status: 'cancelled', progress: null, error_message: '用户已取消' }
    const requeued = { ...running, status: 'queued', progress: 0, stage: '排队中', error_message: null }
    const pending = deferred<any>()
    api.listTasks.mockResolvedValueOnce(serverList([running]))
    api.cancelTask.mockReturnValueOnce(pending.promise)
    api.listTasks.mockResolvedValueOnce(serverList([cancelled]))
    mountDrawer()
    await flushAsync()
    expect(summaryText()).toContain('未读 1 · 活跃 1 · 共 1 项')

    await buttonByText(cardByTitle('运行中的分析')!, '取消任务')!.trigger('click')
    expect(api.cancelTask).toHaveBeenCalledTimes(1)
    expect(api.cancelTask).toHaveBeenCalledWith(7)
    let card = cardByTitle('运行中的分析')!
    expect(buttonByText(card, '操作中…')!.attributes('disabled')).toBeDefined()
    expect(card.findAll('.tc-actions button').every((b: any) => b.attributes('disabled') !== undefined)).toBe(true)
    // 后端响应前保持 running 与后端给出的不定进度，不乐观改成 cancelled/completed
    expect(card.classes()).toContain('status-running')
    expect(card.find('.tc-status').text()).toBe('分析中')
    expect(card.find('.tc-progress.indeterminate').exists()).toBe(true)
    expect(api.listTasks).toHaveBeenCalledTimes(1)
    await buttonByText(card, '操作中…')!.trigger('click')
    expect(api.cancelTask).toHaveBeenCalledTimes(1)

    pending.resolve({ data: cancelled })
    await flushAsync()
    card = cardByTitle('运行中的分析')!
    expect(card.classes()).toContain('status-cancelled')
    expect(card.find('.tc-status').text()).toBe('已取消')
    expect(card.find('.tc-failure.cancelled').text()).toBe('错误信息：用户已取消')
    expect(card.find('.tc-progress-wrap').exists()).toBe(false)
    expect(buttonByText(card, '重试已取消任务')).toBeTruthy()
    expect(buttonByText(card, '取消任务')).toBeUndefined()
    expect(buttonByText(card, '操作中…')).toBeUndefined()
    expect(api.listTasks).toHaveBeenCalledTimes(2)
    expect(summaryText()).toContain('未读 1 · 活跃 0 · 共 1 项')
    expect(message.success).toHaveBeenCalledWith('任务已取消')
    expect(message.error).not.toHaveBeenCalled()

    // 取消态可重试，后端返回 queued 后恢复为可取消的排队任务
    api.retryTask.mockResolvedValueOnce({ data: requeued })
    api.listTasks.mockResolvedValueOnce(serverList([requeued]))
    await buttonByText(card, '重试已取消任务')!.trigger('click')
    await flushAsync()
    expect(api.retryTask).toHaveBeenCalledTimes(1)
    expect(api.retryTask).toHaveBeenCalledWith(7)
    card = cardByTitle('运行中的分析')!
    expect(card.classes()).toContain('status-queued')
    expect(card.find('.tc-status').text()).toBe('排队中')
    expect(buttonByText(card, '取消排队')).toBeTruthy()
    expect(buttonByText(card, '重试已取消任务')).toBeUndefined()
    expect(api.listTasks).toHaveBeenCalledTimes(3)
    expect(summaryText()).toContain('活跃 1')
    expect(message.success).toHaveBeenCalledWith('已重新提交任务')
  })

  it('取消失败：保持运行中可再次操作，不发刷新伪装成功，提示后端错误', async () => {
    const running = realTask(8, 'running', { title: '取消失败保持', is_read: true })
    api.listTasks.mockResolvedValueOnce(serverList([running]))
    api.cancelTask.mockRejectedValueOnce({ response: { data: { detail: '任务已经结束' } } })
    mountDrawer()
    await flushAsync()
    await buttonByText(cardByTitle('取消失败保持')!, '取消任务')!.trigger('click')
    await flushAsync()

    expect(api.cancelTask).toHaveBeenCalledTimes(1)
    expect(api.listTasks).toHaveBeenCalledTimes(1)
    const card = cardByTitle('取消失败保持')!
    expect(card.classes()).toContain('status-running')
    expect(card.find('.tc-status').text()).toBe('分析中')
    expect(card.find('.tc-progress.indeterminate').exists()).toBe(true)
    const cancelBtn = buttonByText(card, '取消任务')!
    expect(cancelBtn).toBeTruthy()
    expect(cancelBtn.attributes('disabled')).toBeUndefined()
    expect(buttonByText(card, '操作中…')).toBeUndefined()
    expect(buttonByText(card, '重试失败任务')).toBeUndefined()
    expect(buttonByText(card, '重试已取消任务')).toBeUndefined()
    expect(message.error).toHaveBeenCalledWith('取消失败：任务已经结束')
    expect(message.success).not.toHaveBeenCalled()
    expect(summaryText()).toContain('活跃 1')
  })

  it('本地上传项不计入诊断任务数量/状态；后端为空时任务页签为空态，本地队列只在本地上传队列展示', async () => {
    uploadQueueState.items = [
      queueItem({ id: 'local-upload', name: 'local-only.log', status: 'uploading', progress: 42, speedBps: 2048 }),
      queueItem({ id: 'local-failed', name: 'local-failed.log', status: 'failed', error: '网络中断' }),
    ]
    api.listTasks.mockResolvedValueOnce(serverList([]))
    mountDrawer()
    await flushAsync()

    // 本地有 2 个上传项，但任务页签仍然后端 0 项、0 活跃，不出现伪卡片或伪服务器状态
    expect(wrapper!.findAll('.tc-card')).toHaveLength(0)
    expect(summaryText()).toContain('未读 0 · 活跃 0 · 共 0 项 · 已加载 0 项')
    expect(wrapper!.find('.tc-empty').text()).toContain('纯文本问答不会创建诊断任务')
    expect(wrapper!.find('.tc-empty').text()).not.toContain('local-only.log')
    expect(wrapper!.find('[data-testid="task-tab-tasks"]').text()).toContain('0')
    const queueTab = wrapper!.find('[data-testid="task-tab-queue"]')
    expect(queueTab.text()).toBe('本地上传队列2')
    expect(wrapper!.text()).not.toContain('local-only.log')

    await queueTab.trigger('click')
    const panel = wrapper!.find('[data-testid="upload-queue"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('本地 2 项')
    expect(panel.text()).toContain('local-only.log')
    expect(panel.text()).toContain('local-failed.log')
    expect(panel.text()).not.toContain('正在分析')
    expect(panel.text()).not.toContain('已完成')
    expect(wrapper!.find('[data-testid="task-center-queue-note"]').text()).toContain('不计入诊断任务')
    expect(wrapper!.find('[data-testid="task-center-summary"]').exists()).toBe(false)
    expect(wrapper!.findAll('.tc-card')).toHaveLength(0)
    expect(api.listTasks).toHaveBeenCalledTimes(1)
    expect(api.retryTask).not.toHaveBeenCalled()
    expect(api.cancelTask).not.toHaveBeenCalled()
    expect(api.updateTask).not.toHaveBeenCalled()
  })
})

describe('taskState 只映射后端真值，不编造状态/进度', () => {
  it('状态别名归一化，未知状态保持未知且不可重试/取消', () => {
    expect(normalizeTaskStatus('pending')).toBe('queued')
    expect(normalizeTaskStatus('queued')).toBe('queued')
    expect(normalizeTaskStatus('canceled')).toBe('cancelled')
    expect(normalizeTaskStatus('RUNNING')).toBe('running')
    expect(taskStatusLabel('pending')).toBe('排队中')
    expect(taskStatusLabel('canceled')).toBe('已取消')
    expect(taskStatusLabel('completed')).toBe('已完成')
    expect(taskStatusLabel('weird')).toBe('状态未知')
    expect(canRetryTask('weird')).toBe(false)
    expect(canCancelTask('weird')).toBe(false)
    expect(canRetryTask('completed')).toBe(true)
    expect(canCancelTask('completed')).toBe(false)
    expect(canRetryTask('failed')).toBe(true)
    expect(canRetryTask('cancelled')).toBe(true)
    expect(canRetryTask('running')).toBe(false)
    expect(canRetryTask('queued')).toBe(false)
    expect(canCancelTask('pending')).toBe(true)
    expect(canCancelTask('queued')).toBe(true)
    expect(canCancelTask('running')).toBe(true)
    expect(taskRetryLabel('failed')).toBe('重试失败任务')
    expect(taskRetryLabel('cancelled')).toBe('重试已取消任务')
    expect(taskRetryLabel('completed')).toBe('重试已完成任务')
  })

  it('进度只接受后端 0–100 的数值；缺失/非法一律不定进度', () => {
    expect(taskProgress({ progress: 0 })).toBe(0)
    expect(taskProgress({ progress: 37 })).toBe(37)
    expect(taskProgress({ progress: 100 })).toBe(100)
    expect(taskProgress({ progress: null })).toBeNull()
    expect(taskProgress({ progress: undefined })).toBeNull()
    expect(taskProgress({ progress: -1 })).toBeNull()
    expect(taskProgress({ progress: 101 })).toBeNull()
    expect(taskProgress({ progress: Number.NaN })).toBeNull()
    expect(taskProgress({ progress: '50' as any })).toBeNull()
  })

  it('阶段只取后端 stage 字段（running 无 stage 时用状态文案）；标题只用后端标题或中性回退', () => {
    expect(taskStage({ status: 'running', stage: ' 正在解析日志 ', error_message: null })).toBe('正在解析日志')
    expect(taskStage({ status: 'running', stage: null, error_message: null })).toBe('分析中')
    expect(taskStage({ status: 'queued', stage: '排队中', error_message: null })).toBe('排队中')
    expect(taskStage({ status: 'queued', stage: null, error_message: null })).toBe('')
    expect(taskStage({ status: 'failed', stage: null, error_message: '解析超时' })).toBe('')
    expect(taskTitle({ id: 7, title: ' dmesg.log ', result_summary: null } as any)).toBe('dmesg.log')
    expect(taskTitle({ id: 7, title: '   ', result_summary: null } as any)).toBe('日志分析 #7')
    expect(taskTitle({ id: 7, title: '', result_summary: null } as any)).not.toContain('已生成报告')
  })
})
