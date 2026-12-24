import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

import ChatMessageList from '@/components/chat/ChatMessageList.vue'

// 重依赖打桩：只关心回答标题区的「实际模型 / 版本」展示与下载按钮
vi.mock('@/utils/markdown', () => ({
  renderMarkdown: (text: string) => `<p>${text}</p>`,
}))
vi.mock('@/utils/markdownLine', () => ({ anchorCandidate: () => null }))
vi.mock('@/composables/useFormat', () => ({
  useFormat: () => ({ formatFileSize: () => '0 B', fileIcon: () => '📄' }),
}))
vi.mock('@/api/chat', () => ({
  chatApi: { updateFeedback: vi.fn().mockResolvedValue({}) },
}))
vi.mock('@/api/knowledge', () => ({ knowledgeApi: {} }))
vi.mock('@/components/chat/KnowledgeImageGallery.vue', () => ({
  default: { name: 'KnowledgeImageGallery', template: '<div class="stub-gallery" />' },
}))

const feedbackApi = vi.hoisted(() => ({
  listFeedbackTypes: vi.fn(),
  submitFeedback: vi.fn(),
  listFeedbackReceipts: vi.fn(),
  updateFeedbackReceipt: vi.fn(),
  withdrawFeedbackReceipt: vi.fn(),
}))
vi.mock('@/api/feedback', () => feedbackApi)

const mounted: any[] = []

function answerMsg(overrides: Record<string, any> = {}) {
  return {
    id: '12',
    role: 'assistant',
    session_id: 7,
    _persisted: true,
    content: '先确认供电是否正常。',
    createdAt: 1700000000000,
    ...overrides,
  }
}

function mountList(msg: any, extraProps: Record<string, any> = {}) {
  const wrapper = mount(ChatMessageList, {
    props: { messages: [msg], loading: false, chatId: 7, sessionModel: 'session-model-fallback', ...extraProps },
    attachTo: document.body,
  })
  mounted.push(wrapper)
  return wrapper
}

describe('回答消息模型 / 版本展示', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    feedbackApi.listFeedbackTypes.mockResolvedValue({ items: [] })
    feedbackApi.listFeedbackReceipts.mockResolvedValue({ items: [] })
    feedbackApi.submitFeedback.mockResolvedValue({ ok: true, id: 1, kind: 'not_helpful' })
    feedbackApi.updateFeedbackReceipt.mockResolvedValue({})
    feedbackApi.withdrawFeedbackReceipt.mockResolvedValue({ ok: true })
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()?.unmount()
    document.body.innerHTML = ''
  })

  it('显示 active version 自带的模型与版本号；版本切换后显示对应版本的模型', async () => {
    const msg = reactive<any>({
      id: '12',
      role: 'assistant',
      content: '当前版回答 B',
      model: 'model-beta',
      createdAt: 1700000000000,
      activeVersion: 1,
      _persisted: true,
      versions: [
        { content: '旧版回答 A', model: 'model-alpha', sources: [] },
        { content: '当前版回答 B', model: 'model-beta', sources: [] },
      ],
    })
    const wrapper = mountList(msg)
    await flushPromises()

    expect(wrapper.find('.msg-model-label').text()).toContain('model-beta')
    expect(wrapper.find('.msg-model-label').text()).not.toContain('model-alpha')
    expect(wrapper.find('.msg-model-label').text()).not.toContain('session-model-fallback')
    expect(wrapper.find('.msg-model-version').text()).toBe('v2/2')

    // 模拟 ChatLayout.handleSwitchVersion：切到 v1（旧版本）并同步当前模型
    msg.activeVersion = 0
    msg.model = 'model-alpha'
    msg.content = '旧版回答 A'
    await nextTick()
    expect(wrapper.find('.msg-model-label').text()).toContain('model-alpha')
    expect(wrapper.find('.msg-model-version').text()).toBe('v1/2')

    // 旧版本没有记录 model 时：不能沿用新版本模型，应回退会话模型
    msg.versions[0].model = undefined
    msg.model = undefined
    await nextTick()
    expect(wrapper.find('.msg-model-label').text()).toContain('session-model-fallback')
    expect(wrapper.find('.msg-model-label').text()).not.toContain('model-alpha')
    expect(wrapper.find('.msg-model-label').text()).not.toContain('model-beta')
  })

  it('active version.model 优先于顶层 msg.model 与会话模型', async () => {
    const msg = answerMsg({
      model: 'stale-top-model',
      content: '回答 B',
      activeVersion: 1,
      versions: [
        { content: '回答 A', model: 'model-alpha', sources: [] },
        { content: '回答 B', model: 'model-beta', sources: [] },
      ],
    })
    const wrapper = mountList(msg)
    await flushPromises()

    expect(wrapper.find('.msg-model-label').text()).toContain('model-beta')
    expect(wrapper.find('.msg-model-label').text()).not.toContain('stale-top-model')
    expect(wrapper.find('.msg-model-label').text()).not.toContain('session-model-fallback')
    expect(wrapper.find('.msg-model-version').text()).toBe('v2/2')
  })

  it('旧消息无 versions/model 时回退 props.sessionModel；再没有则显示未知模型', async () => {
    const msg = answerMsg({ content: '历史回答' })
    const wrapper = mountList(msg)
    await flushPromises()

    expect(wrapper.find('.msg-model-label').text()).toContain('session-model-fallback')
    expect(wrapper.find('.msg-model-version').text()).toBe('v1/1')

    await wrapper.setProps({ sessionModel: '' })
    await nextTick()
    expect(wrapper.find('.msg-model-label').text()).toContain('未知模型')
  })

  it('新版本有 model、旧版本缺 model：旧版本不沿用新版本模型', async () => {
    const msg = reactive<any>({
      id: '12',
      role: 'assistant',
      content: '新回答',
      model: 'model-beta',
      createdAt: 1700000000000,
      activeVersion: 1,
      versions: [
        { content: '旧回答', sources: [] },
        { content: '新回答', model: 'model-beta', sources: [] },
      ],
    })
    const wrapper = mountList(msg)
    await flushPromises()
    expect(wrapper.find('.msg-model-label').text()).toContain('model-beta')

    msg.activeVersion = 0
    msg.model = undefined
    msg.content = '旧回答'
    await nextTick()
    expect(wrapper.find('.msg-model-version').text()).toBe('v1/2')
    expect(wrapper.find('.msg-model-label').text()).toContain('session-model-fallback')
    expect(wrapper.find('.msg-model-label').text()).not.toContain('model-beta')
  })

  it('Mock 模型的回答带演示模式标记', async () => {
    const wrapper = mountList(answerMsg({ content: '演示回答', model: 'mock' }))
    await flushPromises()

    const label = wrapper.find('.msg-model-label')
    expect(label.text()).toContain('mock')
    expect(label.classes()).toContain('mock')
    expect(label.find('.msg-mock-badge').text()).toBe('演示模式')
  })

  it('助手回答操作区不再有单独的下载图标；“导出…”按钮统一发出 openExport（携带消息上下文）', async () => {
    const msg = answerMsg({
      content: '回答 B',
      model: 'model-beta',
      activeVersion: 1,
      versions: [
        { content: '回答 A', model: 'model-alpha', sources: [] },
        { content: '回答 B', model: 'model-beta', sources: [] },
      ],
    })
    const wrapper = mountList(msg)
    await flushPromises()

    // 旧的独立“下载本条回答”图标与事件已移除（统一下载入口为 ExportDialog）
    expect(wrapper.find('.download-answer-btn').exists()).toBe(false)
    expect(wrapper.find('[content="下载本条回答"]').exists()).toBe(false)
    expect(wrapper.emitted('downloadAnswer')).toBeUndefined()

    const exportBtn = wrapper.find('.action-btn.export-msg-btn')
    expect(exportBtn.exists()).toBe(true)
    expect(exportBtn.text()).toBe('导出…')
    expect(exportBtn.attributes('title')).toBe('导出交付…')
    expect(wrapper.find('.message-actions').text()).not.toContain('下载')

    // 复制按钮仍保留
    expect(wrapper.findAll('el-tooltip').some(t => t.attributes('content') === '复制')).toBe(true)

    await exportBtn.trigger('click')
    const emitted = wrapper.emitted('openExport')
    expect(emitted).toBeTruthy()
    expect(emitted![0][0]).toMatchObject({ id: '12', role: 'assistant', model: 'model-beta', activeVersion: 1 })
  })

  it('用户消息不显示模型行、也没有下载/导出按钮', async () => {
    const wrapper = mountList(answerMsg({ id: '11', role: 'user', content: '请诊断', model: undefined, _persisted: false }))
    await flushPromises()
    expect(wrapper.find('.msg-model-row').exists()).toBe(false)
    expect(wrapper.find('.download-answer-btn').exists()).toBe(false)
    expect(wrapper.find('.export-msg-btn').exists()).toBe(false)
  })
})
