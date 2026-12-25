import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

import ChatMessageList from '@/components/chat/ChatMessageList.vue'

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
  return reactive<any>({
    id: '12',
    role: 'assistant',
    session_id: 7,
    _persisted: true,
    _dbId: 12,
    content: '当前版回答 B',
    createdAt: 1700000000000,
    model: 'model-beta',
    activeVersion: 1,
    versions: [
      { content: '旧版回答 A', model: 'model-alpha', sources: [] },
      { content: '当前版回答 B', model: 'model-beta', sources: [] },
    ],
    ...overrides,
  })
}

function mountList(msg: any) {
  const wrapper = mount(ChatMessageList, {
    props: { messages: [msg], loading: false, chatId: 7, sessionModel: 'session-model-fallback' },
    attachTo: document.body,
  })
  mounted.push(wrapper)
  return wrapper
}

const RAW_METADATA = {
  trace_id: 'trace-secret-8f3a91',
  internal_status: 'vendor-debug-raw-status',
  retrieval: { raw_chunks: ['内部检索片段-绝不应展示'], score: 0.913 },
  token_usage: { prompt: 1234, completion: 567 },
  debug: 'INTERNAL_METADATA_SENTINEL',
}

describe('普通回答卡不泄露原始内部 metadata', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    setActivePinia(createPinia())
    feedbackApi.listFeedbackTypes.mockResolvedValue({ items: [] })
    feedbackApi.listFeedbackReceipts.mockResolvedValue({ items: [] })
    feedbackApi.submitFeedback.mockResolvedValue({ ok: true, id: 1, kind: 'not_helpful' })
    feedbackApi.updateFeedbackReceipt.mockResolvedValue({})
    feedbackApi.withdrawFeedbackReceipt.mockResolvedValue({ ok: true })
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()?.unmount()
    document.body.innerHTML = ''
    setActivePinia(createPinia())
  })

  it('默认渲染和展开更多菜单都不展示原始 metadata JSON，只保留有意义的模型/版本', async () => {
    const msg = answerMsg({
      metadata: RAW_METADATA,
      _metadata: RAW_METADATA,
      rawMetadata: RAW_METADATA,
    })
    const wrapper = mountList(msg)
    await flushPromises()

    const html = wrapper.html()
    const text = wrapper.text()
    for (const forbidden of [
      'trace-secret-8f3a91', 'vendor-debug-raw-status', '内部检索片段-绝不应展示',
      'INTERNAL_METADATA_SENTINEL', 'trace_id', 'token_usage', 'raw_chunks', 'prompt',
      'completion', 'debug', 'retrieval', 'metadata', '0.913', '1234', '567',
    ]) {
      expect(html).not.toContain(forbidden)
      expect(text).not.toContain(forbidden)
    }

    // 对用户有意义的版本/模型信息仍正常展示
    expect(wrapper.find('.msg-model-label').text()).toContain('model-beta')
    expect(wrapper.find('.msg-model-version').text()).toBe('v2/2')

    // 展开「更多」菜单也不把内部字段带出来
    const more = wrapper.find('[data-testid="answer-action-more"]')
    expect(more.exists()).toBe(true)
    await more.trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="answer-actions-more-menu"]').exists()).toBe(true)
    expect(wrapper.html()).not.toContain('INTERNAL_METADATA_SENTINEL')
    expect(wrapper.html()).not.toContain('trace-secret-8f3a91')
    await more.trigger('click')
    await nextTick()
  })

  it('版本切换、重新生成、赞踩/反馈入口不受影响', async () => {
    const msg = answerMsg({ metadata: RAW_METADATA })
    const wrapper = mountList(msg)
    await flushPromises()

    // 重新生成仍对同一条消息发出事件
    const actionButtons = wrapper.findAll('.action-btn')
    expect(actionButtons.length).toBeGreaterThanOrEqual(2)
    const regen = actionButtons.find(b => b.text().includes('重新生成') || b.attributes('title')?.includes('重新生成') || b.attributes('aria-label')?.includes('重新生成')) || actionButtons[1]
    await regen.trigger('click')
    expect(wrapper.emitted('regenerate')).toBeTruthy()
    expect((wrapper.emitted('regenerate')![0][0] as any).id).toBe('12')

    // 反馈按钮仍存在
    expect(wrapper.find('[data-testid="answer-action-more"]').exists()).toBe(true)
    expect(actionButtons.length).toBeGreaterThanOrEqual(5)

    // 模拟父组件切换版本：显示与模型随版本变化，且仍不出现 metadata
    msg.activeVersion = 0
    msg.model = 'model-alpha'
    msg.content = '旧版回答 A'
    await nextTick()
    expect(wrapper.find('.msg-model-label').text()).toContain('model-alpha')
    expect(wrapper.find('.msg-model-version').text()).toBe('v1/2')
    expect(wrapper.text()).toContain('旧版回答 A')
    const afterHtml = wrapper.html()
    for (const forbidden of ['trace-secret-8f3a91', 'INTERNAL_METADATA_SENTINEL', 'vendor-debug-raw-status', '内部检索片段-绝不应展示', 'token_usage']) {
      expect(afterHtml).not.toContain(forbidden)
    }
    expect(wrapper.find('[data-testid="answer-action-more"]').exists()).toBe(true)
    expect(wrapper.findAll('.action-btn').length).toBeGreaterThanOrEqual(5)
  })
})
