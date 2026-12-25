import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createPinia } from 'pinia'
import { ElMessage } from 'element-plus'

import ChatLayout from '@/layouts/ChatLayout.vue'

/** 无 UI 组件桩：提供 scrollToBottom 等 ChatLayout 会调用的方法 */
const stub = vi.hoisted(() => ({
  template: '<div />',
  methods: { scrollToBottom() {} },
}))

/** 输入区桩：暴露输入框、发送与停止按钮，用于澄清补充与取消进行中的诊断重跑 */
const inputStub = vi.hoisted(() => ({
  props: ['modelValue', 'files', 'images', 'selectedModel', 'isUploading', 'isStreaming'],
  emits: ['update:modelValue', 'send', 'stop', 'fileInput', 'imageInput'],
  template: `
    <div class="input-stub">
      <input class="chat-input" :value="modelValue" @input="$emit('update:modelValue', $event.target.value)" />
      <button class="send-btn" @click="$emit('send', {})">发送</button>
      <button class="stop-btn" @click="$emit('stop')">停止</button>
    </div>`,
}))

/** 消息列表桩：暴露 messages/loading，提供重新生成、重试、编辑入口 */
const listStub = vi.hoisted(() => ({
  props: ['messages', 'loading'],
  emits: ['regenerate', 'editSend', 'retryAnalysis'],
  template: `
    <div class="list-stub">
      <span class="loading-flag">{{ loading }}</span>
      <button class="regen-btn" @click="$emit('regenerate', messages[1])">重新生成</button>
      <button class="retry-btn" @click="$emit('retryAnalysis', messages[1])">重试</button>
      <button class="edit-btn" @click="$emit('editSend', messages[0], '改过的提问')">编辑</button>
    </div>`,
}))

vi.mock('@/api/client', () => ({ default: { get: vi.fn(), post: vi.fn() } }))

const chatApiMock = vi.hoisted(() => ({
  listSessions: vi.fn(),
  getMessages: vi.fn(),
  getSessionAnalysis: vi.fn(),
  saveMessage: vi.fn(),
  createSession: vi.fn(),
  deleteSession: vi.fn(),
  updateSession: vi.fn(),
  updateMessage: vi.fn(),
  sendMessageStream: vi.fn(),
  runAnalysis: vi.fn(),
  runAnalysisAsync: vi.fn(),
  retryAnalysis: vi.fn(),
  getAnalysis: vi.fn(),
  getAnalysisResult: vi.fn(),
  getFeedback: vi.fn(),
}))
vi.mock('@/api/chat', () => ({ chatApi: chatApiMock }))

vi.mock('@/api/admin', () => ({ adminApi: { updateUser: vi.fn() } }))

vi.mock('@/stores/user', () => ({
  useUserStore: () => ({
    userName: '测试用户',
    isAdmin: false,
    user: null,
    logout: vi.fn(),
  }),
}))

vi.mock('@/utils/export', () => ({ exportChat: vi.fn() }))

vi.mock('@/composables/useChatBranch', () => ({
  useChatBranch: () => ({
    state: { currentBranchId: 'main' },
    currentBranch: null,
    branchCount: 1,
    createBranch: vi.fn(),
    switchBranch: vi.fn(),
    getBranches: () => [],
    reset: vi.fn(),
    deleteBranch: vi.fn(),
  }),
}))

vi.mock('@/components/chat/ChatSidebar.vue', () => ({ default: stub }))
vi.mock('@/components/chat/ChatMessageList.vue', () => ({ default: listStub }))
vi.mock('@/components/chat/ChatInputArea.vue', () => ({ default: inputStub }))
vi.mock('@/components/common/UserMenu.vue', () => ({ default: stub }))
vi.mock('@/components/common/SettingsDialog.vue', () => ({ default: stub }))
vi.mock('@/components/common/HelpDialog.vue', () => ({ default: stub }))
vi.mock('@/components/common/BranchPanel.vue', () => ({ default: stub }))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElMessageBox: { prompt: vi.fn(), confirm: vi.fn() },
}))

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: any) => void
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

async function mountChat() {
  const pinia = createPinia()
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: '/',
        component: ChatLayout,
        children: [
          { path: 'chat', component: stub },
          { path: 'knowledge', component: stub },
        ],
      },
    ],
  })
  router.push('/chat')
  await router.isReady()

  const wrapper = mount({ template: '<router-view />' }, {
    global: { plugins: [router, pinia] },
  })
  await flushPromises()
  await flushPromises()
  return wrapper
}

async function settle() {
  await flushPromises()
  await flushPromises()
  await flushPromises()
}

const USER_MESSAGE = { id: 1, role: 'user', content: '为什么报超速', created_at: '2026-01-01T00:00:00Z' }
const REPORT_CONTENT = '## 诊断报告\n旧诊断结论：先检查供电。'

function reportRow(overrides: Record<string, any> = {}) {
  return {
    id: 2,
    role: 'assistant',
    content: REPORT_CONTENT,
    status: 'ok',
    model: 'diag-model',
    analysis_id: 700,
    log_id: 88,
    created_at: '2026-01-01T00:00:01Z',
    ...overrides,
  }
}

describe('ChatLayout 诊断消息重新生成/重试与编辑', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    sessionStorage.clear()
    sessionStorage.setItem('user', JSON.stringify({ username: '测试用户' }))
    sessionStorage.setItem('activeChatId:测试用户', '42')
    chatApiMock.listSessions.mockResolvedValue({
      data: { items: [{ id: 42, title: '测试对话', model: 'mock' }] },
    })
    chatApiMock.getMessages.mockResolvedValue({ data: [USER_MESSAGE, reportRow()] })
    chatApiMock.getSessionAnalysis.mockResolvedValue({ data: { analysis: null } })
    chatApiMock.updateMessage.mockResolvedValue({ data: {} })
    chatApiMock.saveMessage.mockResolvedValue({ data: { id: 2 } })
    chatApiMock.sendMessageStream.mockResolvedValue(undefined)
    chatApiMock.runAnalysisAsync.mockResolvedValue({ data: { id: 900, status: 'pending' } })
    chatApiMock.runAnalysis.mockResolvedValue({ data: { id: 950, status: 'completed' } })
    chatApiMock.getAnalysis.mockResolvedValue({ data: { status: 'completed', model: 'diag-model' } })
    chatApiMock.getAnalysisResult.mockResolvedValue({
      data: {
        diagnosis_markdown: '## 诊断报告\n根因：电源故障（重新生成）',
        model: 'diag-model',
        sources: [{ title: '维修手册' }],
      },
    })
    chatApiMock.retryAnalysis.mockResolvedValue({ data: { id: 900 } })
  })

  it('刷新后无内存诊断缓存，诊断报告重新生成仍调用诊断端点而不是普通聊天', async () => {
    const wrapper = await mountChat()
    const list = wrapper.findComponent(listStub)
    expect((list.props('messages') as any[])[1].analysisId).toBe(700)
    expect((list.props('messages') as any[])[1].logId).toBe(88)

    await wrapper.find('.regen-btn').trigger('click')
    await settle()

    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)
    const [logId, model, userQuery, opts] = chatApiMock.runAnalysisAsync.mock.calls[0]
    expect(logId).toBe(88)
    expect(model).toBe('mock')
    expect(userQuery).toContain('为什么报超速')
    expect(opts).toMatchObject({ sessionId: 42 })
    expect(typeof opts.requestId).toBe('string')

    // 绝不能走普通聊天流式回答
    expect(chatApiMock.sendMessageStream).not.toHaveBeenCalled()
    expect(chatApiMock.retryAnalysis).not.toHaveBeenCalled()

    // 轮询并使用结果刷新报告正文/来源/模型
    expect(chatApiMock.getAnalysis).toHaveBeenCalledWith(900)
    expect(chatApiMock.getAnalysisResult).toHaveBeenCalledWith(900)
    expect(chatApiMock.saveMessage).not.toHaveBeenCalled()
    const pendingCall = chatApiMock.updateMessage.mock.calls.find(
      ([chatId, msgId, body]) => chatId === 42 && msgId === 2 && body?.status === 'pending',
    )
    expect(pendingCall).toBeTruthy()
    expect(pendingCall![2].content).toBe('')
    const linkCall = chatApiMock.updateMessage.mock.calls.find(
      ([, msgId, body]) => msgId === 2 && body?.analysis_id === 900,
    )
    expect(linkCall).toBeTruthy()
    const okCall = chatApiMock.updateMessage.mock.calls.find(
      ([, msgId, body]) => msgId === 2 && body?.status === 'ok',
    )
    expect(okCall).toBeTruthy()
    expect(okCall![2].content).toContain('根因：电源故障（重新生成）')
    expect(okCall![2].sources).toEqual([{ title: '维修手册' }])

    const updated = (list.props('messages') as any[]).find(m => m.id === '2')
    expect(updated.content).toContain('根因：电源故障（重新生成）')
    expect(updated.analysisId).toBe(900)
    expect(updated.status).toBe('ok')
    expect(updated.sources).toEqual([{ title: '维修手册' }])
    expect(list.props('loading')).toBe(false)
  })

  it('只有 analysis_id 没有 log_id 时先解析原分析任务再重跑诊断', async () => {
    chatApiMock.getMessages.mockResolvedValue({
      data: [USER_MESSAGE, reportRow({ log_id: null, analysis_id: 700 })],
    })
    chatApiMock.getAnalysis.mockImplementation((id: number) => {
      if (id === 700) return Promise.resolve({ data: { id: 700, status: 'completed', log_id: 88 } })
      return Promise.resolve({ data: { status: 'completed', model: 'diag-model' } })
    })

    const wrapper = await mountChat()
    await wrapper.find('.regen-btn').trigger('click')
    await settle()

    expect(chatApiMock.getAnalysis).toHaveBeenCalledWith(700)
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)
    expect(chatApiMock.runAnalysisAsync.mock.calls[0][0]).toBe(88)
    expect(chatApiMock.sendMessageStream).not.toHaveBeenCalled()
    expect(chatApiMock.getAnalysis).toHaveBeenCalledWith(900)
    expect(chatApiMock.getAnalysisResult).toHaveBeenCalledWith(900)
  })

  it('camelCase 持久化字段也不丢失诊断语义', async () => {
    chatApiMock.getMessages.mockResolvedValue({
      data: [USER_MESSAGE, reportRow({ analysis_id: undefined, log_id: undefined, analysisId: 701, logId: 89 })],
    })

    const wrapper = await mountChat()
    await wrapper.find('.regen-btn').trigger('click')
    await settle()

    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)
    expect(chatApiMock.runAnalysisAsync.mock.calls[0][0]).toBe(89)
    expect(chatApiMock.sendMessageStream).not.toHaveBeenCalled()
  })

  it('澄清后重新分析会同步并持久化 analysis_id/log_id，刷新后重新生成仍走诊断链路', async () => {
    const clarificationDetail = {
      diagnosis_markdown: '## 诊断报告\n还需确认设备型号。',
      needs_clarification: true,
      questions: [{ slot: 'device', label: '设备型号', options: ['D3C'] }],
      model: 'diag-model',
      sources: [],
    }
    const clarifiedDetail = {
      diagnosis_markdown: '根因：已确认 D3C 电源模块故障。',
      model: 'diag-model',
      sources: [{ title: '维修手册' }],
    }
    chatApiMock.getAnalysisResult.mockImplementation((id: number) => Promise.resolve({
      data: id === 950 ? clarifiedDetail : clarificationDetail,
    }))
    chatApiMock.saveMessage.mockImplementation((_chatId: number, role: string) => Promise.resolve({
      data: { id: role === 'assistant' ? 200 : 100 },
    }))

    const wrapper = await mountChat()
    const list = wrapper.findComponent(listStub)

    // 先通过一次诊断重新生成拿到澄清问题，进入待澄清状态
    await wrapper.find('.regen-btn').trigger('click')
    await settle()
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)
    let current = (list.props('messages') as any[]).find(m => m.id === '2')
    expect(current.clarification?.length).toBe(1)
    expect(current.analysisId).toBe(900)

    // 用户补充设备型号后触发 reanalyzeWithClarification
    const input = wrapper.findComponent(inputStub)
    await input.find('.chat-input').setValue('设备型号：D3C')
    await input.find('.send-btn').trigger('click')
    await settle()

    expect(chatApiMock.runAnalysis).toHaveBeenCalledTimes(1)
    expect(chatApiMock.runAnalysis.mock.calls[0][0]).toBe(88)
    expect(chatApiMock.runAnalysis.mock.calls[0][2]).toBe('设备型号：D3C')
    expect(chatApiMock.sendMessageStream).not.toHaveBeenCalled()

    const assistantSave = chatApiMock.saveMessage.mock.calls.find(([, role]) => role === 'assistant')
    expect(assistantSave).toBeTruthy()
    expect(assistantSave![2]).toBe(clarifiedDetail.diagnosis_markdown)
    expect(assistantSave![8]).toMatchObject({
      model: 'diag-model',
      analysis_id: 950,
      log_id: 88,
    })

    // 内存消息与持久化载荷同步
    const clarified = (list.props('messages') as any[]).find(m => m.role === 'assistant' && m.analysisId === 950)
    expect(clarified).toBeTruthy()
    expect(clarified.logId).toBe(88)
    expect(clarified._dbId).toBe(200)
    expect(clarified.content).toBe(clarifiedDetail.diagnosis_markdown)
    expect(clarified.sources).toEqual([{ title: '维修手册' }])
    expect(clarified.clarification).toBeUndefined()

    // 模拟刷新：从服务端恢复刚保存的行；正文故意不含旧报告标题，只能凭持久化的 ids 识别
    wrapper.unmount()
    const persistedContent = '根因：已确认 D3C 电源模块故障。'
    const persistedAssistant = {
      id: 200,
      role: 'assistant',
      content: persistedContent,
      sources: assistantSave![3],
      model: assistantSave![8].model,
      analysis_id: assistantSave![8].analysis_id,
      log_id: assistantSave![8].log_id,
      status: 'ok',
      created_at: '2026-01-01T00:00:02Z',
    }
    expect(persistedAssistant.analysis_id).toBe(950)
    expect(persistedAssistant.log_id).toBe(88)
    expect(persistedContent).not.toMatch(/^##\s*(?:诊断报告|故障诊断)/m)
    chatApiMock.getMessages.mockResolvedValue({
      data: [USER_MESSAGE, persistedAssistant],
    })
    vi.clearAllMocks()
    chatApiMock.getAnalysisResult.mockResolvedValue({
      data: { diagnosis_markdown: '## 诊断报告\n刷新后的新诊断结论', model: 'diag-model', sources: [] },
    })

    const refreshed = await mountChat()
    const refreshedList = refreshed.findComponent(listStub)
    const loaded = (refreshedList.props('messages') as any[])[1]
    expect(loaded.analysisId).toBe(950)
    expect(loaded.logId).toBe(88)
    expect(loaded.content).toBe(persistedContent)

    await refreshed.find('.regen-btn').trigger('click')
    await settle()

    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)
    expect(chatApiMock.runAnalysisAsync.mock.calls[0][0]).toBe(88)
    expect(chatApiMock.sendMessageStream).not.toHaveBeenCalled()
    expect(chatApiMock.runAnalysis).not.toHaveBeenCalled()
    expect(chatApiMock.getAnalysis).toHaveBeenCalledWith(900)
    expect(chatApiMock.getAnalysisResult).toHaveBeenCalledWith(900)
    const updatedAfterRefresh = (refreshedList.props('messages') as any[]).find(m => m.id === '200')
    expect(updatedAfterRefresh.content).toContain('刷新后的新诊断结论')
    expect(updatedAfterRefresh.status).toBe('ok')
  })

  it('诊断任务创建失败时落失败态并提示，不退回普通聊天', async () => {
    chatApiMock.runAnalysisAsync.mockRejectedValueOnce(new Error('队列不可用'))
    const wrapper = await mountChat()

    await wrapper.find('.regen-btn').trigger('click')
    await settle()

    expect(chatApiMock.sendMessageStream).not.toHaveBeenCalled()
    const failedCall = chatApiMock.updateMessage.mock.calls.find(
      ([, msgId, body]) => msgId === 2 && body?.status === 'failed',
    )
    expect(failedCall).toBeTruthy()
    expect(failedCall![2].error_message).toContain('分析失败：队列不可用')
    const updated = (wrapper.findComponent(listStub).props('messages') as any[]).find(m => m.id === '2')
    expect(updated.status).toBe('failed')
    expect(updated.errorMessage).toContain('分析失败：队列不可用')
    expect(wrapper.findComponent(listStub).props('loading')).toBe(false)
  })

  it('并发重试以最后一次为准，较早返回的旧响应不会污染报告', async () => {
    chatApiMock.getMessages.mockResolvedValue({
      data: [USER_MESSAGE, reportRow({ content: '', status: 'failed', error_message: '上次分析失败', errorMessage: '上次分析失败' })],
    })
    const first = deferred<any>()
    const second = deferred<any>()
    chatApiMock.runAnalysisAsync
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise)
    chatApiMock.getAnalysisResult.mockResolvedValue({
      data: { diagnosis_markdown: '## 诊断报告\n第二次的根因：轴承磨损', model: 'diag-model', sources: [] },
    })

    const wrapper = await mountChat()
    await wrapper.find('.retry-btn').trigger('click')
    await settle()
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)

    await wrapper.find('.retry-btn').trigger('click')
    await settle()
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(2)

    second.resolve({ data: { id: 902 } })
    await settle()
    expect(chatApiMock.getAnalysis).toHaveBeenCalledWith(902)
    expect(chatApiMock.getAnalysisResult).toHaveBeenCalledTimes(1)
    const list = wrapper.findComponent(listStub)
    let updated = (list.props('messages') as any[]).find(m => m.id === '2')
    expect(updated.content).toContain('第二次的根因：轴承磨损')
    expect(updated.status).toBe('ok')
    expect(list.props('loading')).toBe(false)

    // 旧请求这时才返回：必须被 run token 拦截，既不再轮询也不覆盖新结果
    first.resolve({ data: { id: 901 } })
    await settle()
    expect(chatApiMock.getAnalysis).not.toHaveBeenCalledWith(901)
    expect(chatApiMock.getAnalysisResult).toHaveBeenCalledTimes(1)
    updated = (list.props('messages') as any[]).find(m => m.id === '2')
    expect(updated.content).toContain('第二次的根因：轴承磨损')
    expect(updated.content).not.toContain('旧响应')
    expect(updated.status).toBe('ok')
  })

  it('停止诊断重跑后恢复旧的诊断报告，稍后返回的旧响应不再落库或污染 UI', async () => {
    const pending = deferred<any>()
    chatApiMock.runAnalysisAsync.mockImplementationOnce(() => pending.promise)
    const wrapper = await mountChat()
    const list = wrapper.findComponent(listStub)

    await wrapper.find('.regen-btn').trigger('click')
    await settle()
    expect(list.props('loading')).toBe(true)
    let current = (list.props('messages') as any[]).find(m => m.id === '2')
    expect(current.content).toBe('')
    expect(current.status).toBe('pending')
    expect(current.thinking?.active).toBe(true)

    await wrapper.findComponent(inputStub).find('.stop-btn').trigger('click')
    await settle()
    expect(list.props('loading')).toBe(false)
    current = (list.props('messages') as any[]).find(m => m.id === '2')
    expect(current.content).toBe(REPORT_CONTENT)
    expect(current.status).toBe('ok')
    expect(current.thinking?.active ?? false).toBe(false)
    const restoredCall = chatApiMock.updateMessage.mock.calls.find(
      ([, msgId, body]) => msgId === 2 && body?.content === REPORT_CONTENT && body?.status === 'ok',
    )
    expect(restoredCall).toBeTruthy()

    const updateCallsBefore = chatApiMock.updateMessage.mock.calls.length
    pending.resolve({ data: { id: 901 } })
    await settle()
    expect(chatApiMock.getAnalysis).not.toHaveBeenCalled()
    expect(chatApiMock.getAnalysisResult).not.toHaveBeenCalled()
    expect(chatApiMock.updateMessage.mock.calls.length).toBe(updateCallsBefore)
    current = (list.props('messages') as any[]).find(m => m.id === '2')
    expect(current.content).toBe(REPORT_CONTENT)
    expect(current.status).toBe('ok')
    expect(list.props('loading')).toBe(false)
  })

  it('编辑诊断消息被明确拒绝：不清空、不追加版本、不降级为普通聊天', async () => {
    const wrapper = await mountChat()
    const list = wrapper.findComponent(listStub)
    const before = (list.props('messages') as any[])[0]

    await wrapper.find('.edit-btn').trigger('click')
    await settle()

    expect(ElMessage.warning).toHaveBeenCalledWith(expect.stringContaining('诊断报告不支持编辑'))
    expect(chatApiMock.sendMessageStream).not.toHaveBeenCalled()
    expect(chatApiMock.runAnalysisAsync).not.toHaveBeenCalled()
    expect(chatApiMock.updateMessage).not.toHaveBeenCalled()
    expect(chatApiMock.saveMessage).not.toHaveBeenCalled()
    const after = (list.props('messages') as any[])[0]
    expect(after.content).toBe('为什么报超速')
    expect(after.versions).toBeUndefined()
    expect(before).toBe(after)
    expect(list.props('loading')).toBe(false)
  })

  it('普通聊天重新生成行为不变：仍走流式聊天，不调用诊断端点', async () => {
    chatApiMock.getMessages.mockResolvedValue({
      data: [
        USER_MESSAGE,
        { id: 2, role: 'assistant', content: '旧回答', created_at: '2026-01-01T00:00:01Z' },
      ],
    })
    const wrapper = await mountChat()

    await wrapper.find('.regen-btn').trigger('click')
    await settle()

    expect(chatApiMock.sendMessageStream).toHaveBeenCalledTimes(1)
    expect(chatApiMock.sendMessageStream.mock.calls[0][1]).toBe('为什么报超速')
    expect(chatApiMock.runAnalysisAsync).not.toHaveBeenCalled()
    expect(chatApiMock.retryAnalysis).not.toHaveBeenCalled()
    const resetCall = chatApiMock.updateMessage.mock.calls.find(
      ([, msgId, body]) => msgId === 2 && body?.active_version === 1,
    )
    expect(resetCall).toBeTruthy()
  })
})
