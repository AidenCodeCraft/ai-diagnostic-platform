import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import ChatMessageList from '@/components/chat/ChatMessageList.vue'

// ── 重依赖打桩：只关心「无帮助 → 反馈弹框 → 提交」这条链路 ──────────
vi.mock('@/utils/markdown', () => ({
  renderMarkdown: (text: string) => `<p>${text}</p>`,
}))
vi.mock('@/utils/markdownLine', () => ({ anchorCandidate: () => null }))
vi.mock('@/composables/useFormat', () => ({
  useFormat: () => ({ formatFileSize: () => '0 B', fileIcon: () => '📄' }),
}))
vi.mock('@/api/chat', () => ({
  chatApi: {
    resolveMessage: vi.fn().mockResolvedValue({}),
    updateFeedback: vi.fn().mockResolvedValue({}),
  },
}))
vi.mock('@/api/knowledge', () => ({ knowledgeApi: {} }))
vi.mock('../components/chat/KnowledgeImageGallery.vue', () => ({
  default: { name: 'KnowledgeImageGallery', template: '<div class="stub-gallery" />' },
}))

const feedbackApi = vi.hoisted(() => ({
  listFeedbackTypes: vi.fn(),
  submitFeedback: vi.fn(),
}))
vi.mock('@/api/feedback', () => feedbackApi)

const { chatApi } = await import('@/api/chat')

const TYPES = [
  { code: 'not_helpful', label: '没有帮助', order: 10, enabled: true },
  { code: 'device_type_wrong', label: '设备类型错误', order: 20, enabled: true },
  { code: 'keyword_wrong', label: '关键字错误', order: 30, enabled: true },
  { code: 'analysis_wrong', label: '分析错误', order: 40, enabled: true },
  { code: 'other', label: '其他', order: 50, enabled: true },
]

function assistantMsg(overrides: Record<string, any> = {}) {
  return {
    id: 42,
    role: 'assistant',
    session_id: 7,
    _persisted: true,
    content: '先确认供电是否正常。',
    createdAt: 1,
    ...overrides,
  }
}

// 挂在 document.body 上的组件必须逐个卸载，否则上一个用例的 Teleport
// 节点会残留在 body 里，导致下一个用例的全局 querySelector 命中旧弹框。
const mounted: any[] = []

function mountList(msg = assistantMsg()) {
  const wrapper = mount(ChatMessageList, {
    props: { messages: [msg], loading: false, chatId: 7 },
    attachTo: document.body,
  })
  mounted.push(wrapper)
  return wrapper
}

/** message-actions 里的按钮顺序：复制 / 重新生成 / 标注 / 有帮助 / 无帮助 */
function actionButton(wrapper: any, index: number) {
  const buttons = wrapper.findAll('.action-btn')
  return buttons[index]
}

describe('对话界面「无帮助」反馈', () => {
  beforeEach(() => {
    feedbackApi.listFeedbackTypes.mockReset().mockResolvedValue({ items: TYPES })
    feedbackApi.submitFeedback.mockReset().mockResolvedValue({ ok: true, id: 1, kind: 'not_helpful' })
    ;(chatApi.updateFeedback as any).mockClear()
  })

  afterEach(() => {
    while (mounted.length) {
      const wrapper = mounted.pop()
      wrapper?.unmount()
    }
    document.body.innerHTML = ''
  })

  it('点击「无帮助」弹出反馈弹框，含类型选择与非必填输入框', async () => {
    const wrapper = mountList()
    await flushPromises()

    // 弹框初始不存在
    expect(document.querySelector('.fb-dialog')).toBeNull()

    await actionButton(wrapper, 4).trigger('click')
    await flushPromises()

    const dialog = document.querySelector('.fb-dialog') as HTMLElement
    expect(dialog).not.toBeNull()
    // 提示语必须是需求指定的文案
    expect(dialog.querySelector('.fb-textarea')?.getAttribute('placeholder'))
      .toBe('我们想知道你对此回答不满意的原因')
    // 五个类型选项
    const labels = Array.from(dialog.querySelectorAll('.fb-type')).map(el => el.textContent?.trim())
    expect(labels).toEqual(['没有帮助', '设备类型错误', '关键字错误', '分析错误', '其他'])
    // 取消 / 提交
    const buttons = Array.from(dialog.querySelectorAll('.fb-btn')).map(el => el.textContent?.trim())
    expect(buttons).toEqual(['取消', '提交'])
  })

  it('提交后写入审核队列接口，并带上所选类型与说明', async () => {
    const wrapper = mountList()
    await flushPromises()
    await actionButton(wrapper, 4).trigger('click')
    await flushPromises()

    const dialog = document.querySelector('.fb-dialog') as HTMLElement
    // 选择「分析错误」
    const typeButtons = dialog.querySelectorAll('.fb-type')
    ;(typeButtons[3] as HTMLElement).click()
    await flushPromises()

    const textarea = dialog.querySelector('.fb-textarea') as HTMLTextAreaElement
    textarea.value = '回答没有定位到供电不足'
    textarea.dispatchEvent(new Event('input'))
    await flushPromises()

    // 点「提交」
    const submit = Array.from(dialog.querySelectorAll('.fb-btn'))
      .find(el => el.textContent?.trim() === '提交') as HTMLElement
    submit.click()
    await flushPromises()

    expect(feedbackApi.submitFeedback).toHaveBeenCalledTimes(1)
    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith({
      kind: 'not_helpful',
      session_id: 7,
      message_id: 42,
      type_code: 'analysis_wrong',
      content: '回答没有定位到供电不足',
    })
    // 提交成功后弹框关闭
    expect(document.querySelector('.fb-dialog')).toBeNull()
  })

  it('说明留空也可以提交（非必填）', async () => {
    const wrapper = mountList()
    await flushPromises()
    await actionButton(wrapper, 4).trigger('click')
    await flushPromises()

    const dialog = document.querySelector('.fb-dialog') as HTMLElement
    const submit = Array.from(dialog.querySelectorAll('.fb-btn'))
      .find(el => el.textContent?.trim() === '提交') as HTMLElement
    submit.click()
    await flushPromises()

    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'not_helpful', content: null }),
    )
  })

  it('点「有帮助」直接计入质量统计，不弹框', async () => {
    const wrapper = mountList()
    await flushPromises()

    await actionButton(wrapper, 3).trigger('click')
    await flushPromises()

    expect(document.querySelector('.fb-dialog')).toBeNull()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith({
      kind: 'helpful',
      session_id: 7,
      message_id: 42,
    })
  })
})
