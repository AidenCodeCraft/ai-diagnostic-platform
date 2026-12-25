import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'

import ChatMessageList from '@/components/chat/ChatMessageList.vue'
import FavoriteDialog from '@/components/chat/ux/FavoriteDialog.vue'
import VersionCompareDialog from '@/components/chat/ux/VersionCompareDialog.vue'
import { useUserStore } from '@/stores/user'

// 重依赖打桩：只关心回答标题区的「实际模型 / 版本」展示与回答操作栏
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
    // 不把测试中登录的角色状态泄漏给同文件后续用例
    setActivePinia(createPinia())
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

  it('Mock 模型的历史回答不再显示演示模式徽标或水印，只保留实际模型名', async () => {
    const wrapper = mountList(answerMsg({ content: '演示回答', model: 'mock' }))
    await flushPromises()

    const label = wrapper.find('.msg-model-label')
    expect(label.text()).toContain('mock')
    expect(label.classes()).not.toContain('mock')
    expect(wrapper.find('.msg-mock-badge').exists()).toBe(false)
    expect(wrapper.find('[data-testid="mock-answer-watermark"]').exists()).toBe(false)
    expect(wrapper.find('.message-actions').text()).not.toContain('演示模式')
  })

  it('助手回答高阶操作收进“更多”：导出仍发出 openExport（携带消息上下文），触发后菜单关闭', async () => {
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

    // 高频动作仍直接外露，低频动作默认收起在“更多”中
    expect(wrapper.find('.message-actions [data-testid="answer-action-like"]').exists()).toBe(true)
    expect(wrapper.find('.message-actions [data-testid="answer-action-dislike"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="answer-action-more"]').exists()).toBe(true)
    expect(wrapper.find('.action-btn.export-msg-btn').exists()).toBe(false)
    expect(wrapper.find('[data-testid="answer-action-export"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="answer-actions-more-menu"]').exists()).toBe(false)

    await wrapper.find('[data-testid="answer-action-more"]').trigger('click')
    const exportBtn = wrapper.find('[data-testid="answer-action-export"]')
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
    expect(wrapper.find('[data-testid="answer-actions-more-menu"]').exists()).toBe(false)
  })

  it('用户消息不显示模型行，也没有回答操作栏与下载/导出按钮', async () => {
    const wrapper = mountList(answerMsg({ id: '11', role: 'user', content: '请诊断', model: undefined, _persisted: false }))
    await flushPromises()
    expect(wrapper.find('.msg-model-row').exists()).toBe(false)
    expect(wrapper.find('.download-answer-btn').exists()).toBe(false)
    expect(wrapper.find('.export-msg-btn').exists()).toBe(false)
    expect(wrapper.find('[data-testid="answer-action-more"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="answer-actions-more-menu"]').exists()).toBe(false)
  })

  it('更多菜单收起收藏、版本对比、管理员标注与快捷动作，操作后自动关闭', async () => {
    setActivePinia(createPinia())
    const userStore = useUserStore()
    userStore.user = { id: 1, username: 'admin', role: 'admin', is_active: true }
    const msg = answerMsg({
      _dbId: 99,
      model: 'model-beta',
      activeVersion: 1,
      versions: [
        { content: '回答 A', model: 'model-alpha', sources: [] },
        { content: '回答 B', model: 'model-beta', sources: [] },
      ],
    })
    const wrapper = mountList(msg)
    await flushPromises()

    // 收起状态：低频动作和快捷动作都不占据首屏
    expect(wrapper.find('[data-testid="answer-action-annotate"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="answer-action-favorite"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="answer-action-compare"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quick-action-checklist"]').exists()).toBe(false)

    await wrapper.find('[data-testid="answer-action-more"]').trigger('click')
    expect(wrapper.find('[data-testid="answer-actions-more-menu"]').attributes('role')).toBe('menu')
    expect(wrapper.find('[data-testid="answer-action-annotate"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="quick-action-checklist"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="quick-action-customer_reply"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="quick-action-knowledge_draft"]').exists()).toBe(true)
    const menuText = wrapper.find('[data-testid="answer-actions-more-menu"]').text()
    expect(menuText).not.toMatch(/继续追问|跟进回复|诊断摘要|工单/)
    // 快捷动作只保留精简后的三个 data-testid
    const quickKeys = wrapper.findAll('[data-testid^="quick-action-"]')
      .map(el => el.attributes('data-testid'))
    expect(quickKeys).toEqual([
      'quick-action-checklist', 'quick-action-customer_reply', 'quick-action-knowledge_draft',
    ])

    // 收藏：打开既有收藏弹窗并收起菜单
    await wrapper.find('[data-testid="answer-action-favorite"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="answer-actions-more-menu"]').exists()).toBe(false)
    expect(wrapper.findComponent(FavoriteDialog).props('modelValue')).toBe(true)
    wrapper.findComponent(FavoriteDialog).vm.$emit('update:modelValue', false)
    await nextTick()

    // 版本对比：打开既有版本对比弹窗并收起菜单（版本切换能力不删除）
    await wrapper.find('[data-testid="answer-action-more"]').trigger('click')
    await wrapper.find('[data-testid="answer-action-compare"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="answer-actions-more-menu"]').exists()).toBe(false)
    expect(wrapper.findComponent(VersionCompareDialog).props('modelValue')).toBe(true)
    wrapper.findComponent(VersionCompareDialog).vm.$emit('update:modelValue', false)
    await nextTick()

    // 管理员标注：仍发出 annotate 事件并收起菜单
    await wrapper.find('[data-testid="answer-action-more"]').trigger('click')
    await wrapper.find('[data-testid="answer-action-annotate"]').trigger('click')
    expect(wrapper.emitted('annotate')).toHaveLength(1)
    expect(wrapper.emitted('annotate')![0][0]).toMatchObject({ id: '12', _dbId: 99 })
    expect(wrapper.find('[data-testid="answer-actions-more-menu"]').exists()).toBe(false)
  })

  it('普通角色打开更多菜单仍可收藏/对比/导出，但看不到标注样本', async () => {
    setActivePinia(createPinia())
    const userStore = useUserStore()
    userStore.user = { id: 2, username: 'engineer', role: 'engineer', is_active: true }
    const wrapper = mountList(answerMsg({ _dbId: 99, versions: [{ content: 'A' }, { content: 'B' }] }))
    await flushPromises()
    await wrapper.find('[data-testid="answer-action-more"]').trigger('click')
    expect(wrapper.find('[data-testid="answer-action-annotate"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="answer-action-favorite"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="answer-action-compare"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="answer-action-export"]').exists()).toBe(true)
  })

  it('更多菜单支持 Escape、点击外部关闭，菜单内指针操作不会提前关闭', async () => {
    const wrapper = mountList(answerMsg())
    await flushPromises()
    const trigger = wrapper.find('[data-testid="answer-action-more"]')
    const open = async () => {
      await trigger.trigger('click')
      await nextTick()
      expect(wrapper.find('[data-testid="answer-actions-more-menu"]').exists()).toBe(true)
    }
    const menuPresent = () => wrapper.find('[data-testid="answer-actions-more-menu"]').exists()

    await open()
    wrapper.find('[data-testid="answer-actions-more-menu"]').element.dispatchEvent(
      new Event('pointerdown', { bubbles: true }),
    )
    await nextTick()
    expect(menuPresent()).toBe(true)

    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await nextTick()
    expect(menuPresent()).toBe(false)

    await open()
    const escape = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    document.dispatchEvent(escape)
    await nextTick()
    expect(menuPresent()).toBe(false)
    expect(escape.defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(trigger.element)

    // 再次打开并点击触发按钮关闭，之后可正常重新打开
    await open()
    await trigger.trigger('click')
    await nextTick()
    expect(menuPresent()).toBe(false)
    await open()
  })
})
