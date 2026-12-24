import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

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
  listFeedbackReceipts: vi.fn(),
  updateFeedbackReceipt: vi.fn(),
  withdrawFeedbackReceipt: vi.fn(),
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

/** 按语义 class 定位反馈按钮（不依赖动作栏位置：管理员/质量角色会多出“标注为回归样本”按钮，普通角色不显示）。 */
function dislikeButton(wrapper: any) {
  return wrapper.find('[data-testid="answer-action-dislike"]')
}
function likeButton(wrapper: any) {
  return wrapper.find('[data-testid="answer-action-like"]')
}

describe('对话界面「无帮助」反馈', () => {
  beforeEach(() => {
    feedbackApi.listFeedbackTypes.mockReset().mockResolvedValue({ items: TYPES })
    feedbackApi.submitFeedback.mockReset().mockResolvedValue({ ok: true, id: 1, kind: 'not_helpful' })
    feedbackApi.listFeedbackReceipts.mockReset().mockResolvedValue({ items: [] })
    feedbackApi.updateFeedbackReceipt.mockReset().mockResolvedValue({})
    feedbackApi.withdrawFeedbackReceipt.mockReset().mockResolvedValue({ ok: true })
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

    await dislikeButton(wrapper).trigger('click')
    await flushPromises()

    const dialog = document.querySelector('.fb-dialog') as HTMLElement
    expect(dialog).not.toBeNull()
    // 中性提示语：说明可补充设备型号/错误码/缺失信息，而非要求长文本
    expect(dialog.querySelector('.fb-textarea')?.getAttribute('placeholder'))
      .toContain('设备型号')
    expect(dialog.querySelector('.fb-textarea')?.getAttribute('placeholder'))
      .toContain('错误码')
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
    await dislikeButton(wrapper).trigger('click')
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
      answer_version: 0,
      type_code: 'analysis_wrong',
      content: '回答没有定位到供电不足',
    })
    // 提交成功后弹框关闭
    expect(document.querySelector('.fb-dialog')).toBeNull()
  })

  it('说明留空也可以提交（非必填）', async () => {
    const wrapper = mountList()
    await flushPromises()
    await dislikeButton(wrapper).trigger('click')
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

    await likeButton(wrapper).trigger('click')
    await flushPromises()

    expect(document.querySelector('.fb-dialog')).toBeNull()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith({
      kind: 'helpful',
      session_id: 7,
      message_id: 42,
      answer_version: 0,
    })
  })
})

// ── PM-M3 反馈闭环：回执 / 版本归属 / 撤回 / 修改 / 防重 ────────────────
function deferred<T = any>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  let reject!: (reason?: any) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function submitButton(): HTMLButtonElement {
  const buttons = Array.from(document.querySelectorAll('.fb-btn')) as HTMLButtonElement[]
  return buttons.find(el => el.textContent?.trim() !== '取消') as HTMLButtonElement
}

function receiptText(): string {
  return (document.querySelector('[data-testid="feedback-receipt"]')?.textContent || '').replace(/\s+/g, ' ').trim()
}

describe('对话反馈闭环（回执为准）', () => {
  beforeEach(() => {
    feedbackApi.listFeedbackTypes.mockReset().mockResolvedValue({ items: TYPES })
    feedbackApi.submitFeedback.mockReset().mockResolvedValue({ ok: true, id: 1, kind: 'not_helpful' })
    feedbackApi.listFeedbackReceipts.mockReset().mockResolvedValue({ items: [] })
    feedbackApi.updateFeedbackReceipt.mockReset().mockResolvedValue({})
    feedbackApi.withdrawFeedbackReceipt.mockReset().mockResolvedValue({ ok: true })
    ;(chatApi.updateFeedback as any).mockClear()
  })

  afterEach(() => {
    while (mounted.length) {
      const wrapper = mounted.pop()
      wrapper?.unmount()
    }
    document.body.innerHTML = ''
  })

  it('提交无帮助后用后端回执展示工单号与待审核状态，并携带实际模型', async () => {
    feedbackApi.submitFeedback.mockReset().mockResolvedValue({
      ok: true, id: 2, receipt_no: 'FB-002', kind: 'not_helpful', status: 'pending',
      type_code: 'not_helpful', type_label: '没有帮助', content: null,
    })
    const wrapper = mountList(assistantMsg({ model: 'deepseek-v4-chat' }))
    await flushPromises()

    await dislikeButton(wrapper).trigger('click')
    await flushPromises()
    submitButton().click()
    await flushPromises()

    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith({
      kind: 'not_helpful',
      session_id: 7,
      message_id: 42,
      answer_version: 0,
      model: 'deepseek-v4-chat',
      type_code: 'not_helpful',
      content: null,
    })
    expect(document.querySelector('.fb-dialog')).toBeNull()
    expect(receiptText()).toContain('已记录反馈 · 工单 FB-002（待审核）')
    expect(dislikeButton(wrapper).classes()).toContain('active')
  })

  it('有帮助一键提交不弹框，成功后显示工单回执与待分诊状态', async () => {
    feedbackApi.submitFeedback.mockReset().mockResolvedValue({
      ok: true, id: 3, receipt_no: 'FB-HLP', kind: 'helpful', status: 'pending',
      message_id: 42, model: 'deepseek-v4-chat',
    })
    const wrapper = mountList(assistantMsg({ model: 'deepseek-v4-chat' }))
    await flushPromises()

    await likeButton(wrapper).trigger('click')
    await flushPromises()

    expect(document.querySelector('.fb-dialog')).toBeNull()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith({
      kind: 'helpful', session_id: 7, message_id: 42, answer_version: 0, model: 'deepseek-v4-chat',
    })
    expect(receiptText()).toContain('工单 FB-HLP（待分诊）')
    expect(likeButton(wrapper).classes()).toContain('active')
    expect(dislikeButton(wrapper).classes()).not.toContain('active')
  })

  it('有帮助提交失败不乐观显示标记，可原样重试成功', async () => {
    feedbackApi.submitFeedback.mockReset()
      .mockRejectedValueOnce(new Error('网络异常'))
      .mockResolvedValueOnce({ ok: true, id: 4, receipt_no: 'FB-HLP2', kind: 'helpful', status: 'pending' })
    const wrapper = mountList(assistantMsg({ model: 'deepseek-v4-chat' }))
    await flushPromises()

    await likeButton(wrapper).trigger('click')
    await flushPromises()
    expect(document.querySelector('[data-testid="feedback-receipt"]')).toBeNull()
    expect(likeButton(wrapper).classes()).not.toContain('active')
    expect(wrapper.find('.fb-action-error').text()).toContain('网络异常')

    await likeButton(wrapper).trigger('click')
    await flushPromises()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledTimes(2)
    expect(receiptText()).toContain('工单 FB-HLP2（待分诊）')
    expect(likeButton(wrapper).classes()).toContain('active')
  })

  it('有帮助连点只提交一次，提交中按钮禁用', async () => {
    const d = deferred()
    feedbackApi.submitFeedback.mockReset().mockReturnValueOnce(d.promise)
    const wrapper = mountList(assistantMsg({ model: 'deepseek-v4-chat' }))
    await flushPromises()

    const btn = likeButton(wrapper)
    await btn.trigger('click')
    expect((likeButton(wrapper).element as HTMLButtonElement).disabled).toBe(true)
    await likeButton(wrapper).trigger('click')
    await flushPromises()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledTimes(1)

    d.resolve({ ok: true, id: 5, receipt_no: 'FB-H1', kind: 'helpful', status: 'pending' })
    await flushPromises()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledTimes(1)
    expect(receiptText()).toContain('工单 FB-H1（待分诊）')
  })

  it('无帮助弹框提交中禁止重复提交与关闭/取消/遮罩，失败保留输入可重试', async () => {
    const wrapper = mountList(assistantMsg({ model: 'deepseek-v4-chat' }))
    await flushPromises()
    await dislikeButton(wrapper).trigger('click')
    await flushPromises()

    const textarea = document.querySelector('.fb-textarea') as HTMLTextAreaElement
    textarea.value = '初版说明'
    textarea.dispatchEvent(new Event('input'))
    await flushPromises()

    const d = deferred()
    feedbackApi.submitFeedback.mockReset().mockReturnValueOnce(d.promise)
    submitButton().click()
    await flushPromises()

    // 提交中：按钮禁用且文案变化，重复点击/关闭/取消/遮罩均不生效
    expect(submitButton().disabled).toBe(true)
    expect(submitButton().textContent?.trim()).toBe('提交中…')
    expect((document.querySelector('.fb-close') as HTMLButtonElement).disabled).toBe(true)
    expect(textarea.disabled).toBe(true)
    submitButton().click()
    submitButton().click()
    ;(document.querySelector('.fb-close') as HTMLButtonElement).click()
    document.querySelector('.fb-overlay')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledTimes(1)
    expect(document.querySelector('.fb-dialog')).not.toBeNull()

    // 失败：仍在弹框内、输入保留、错误可见、无任何本地回执
    d.reject({ response: { data: { detail: '服务暂不可用' } } })
    await flushPromises()
    expect(document.querySelector('.fb-dialog')).not.toBeNull()
    expect((document.querySelector('.fb-textarea') as HTMLTextAreaElement).value).toBe('初版说明')
    expect(document.querySelector('.fb-error')?.textContent).toContain('服务暂不可用')
    expect(document.querySelector('[data-testid="feedback-receipt"]')).toBeNull()
    expect(dislikeButton(wrapper).classes()).not.toContain('active')

    // 重试成功：关闭并显示后端回执
    feedbackApi.submitFeedback.mockResolvedValueOnce({
      ok: true, id: 6, receipt_no: 'FB-N6', kind: 'not_helpful', status: 'pending',
      type_code: 'not_helpful', content: '初版说明',
    })
    submitButton().click()
    await flushPromises()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledTimes(2)
    expect(document.querySelector('.fb-dialog')).toBeNull()
    expect(receiptText()).toContain('工单 FB-N6（待审核）')
    expect(dislikeButton(wrapper).classes()).toContain('active')
  })

  it('加载会话后按 message_id + answer_version 恢复回执，切版本不串标记', async () => {
    feedbackApi.listFeedbackReceipts.mockReset().mockResolvedValue({
      items: [
        { id: 11, receipt_no: 'FB-V1', kind: 'helpful', status: 'approved', answer_version: 0, message_id: 42, session_id: 7 },
        {
          id: 12, receipt_no: 'FB-V2', kind: 'not_helpful', status: 'pending', answer_version: 1,
          message_id: 42, session_id: 7, type_code: 'analysis_wrong', content: 'v2 仍有问题',
        },
        // 其它消息的回执不应被串到本条消息上
        { id: 13, receipt_no: 'FB-OTHER', kind: 'helpful', status: 'pending', answer_version: 1, message_id: 999, session_id: 7 },
      ],
    })
    const msg: any = reactive(assistantMsg({
      id: '42', _dbId: 42, model: 'm2', activeVersion: 1,
      versions: [
        { content: '第一版回答', model: 'm1' },
        { content: '第二版回答', model: 'm2' },
      ],
    }))
    const wrapper = mountList(msg)
    await flushPromises()

    expect(feedbackApi.listFeedbackReceipts).toHaveBeenCalledWith({ session_id: 7 })
    // 当前激活 v2 → 只显示 v2 的回执
    expect(receiptText()).toContain('工单 FB-V2（待审核）')
    expect(dislikeButton(wrapper).classes()).toContain('active')
    expect(likeButton(wrapper).classes()).not.toContain('active')
    expect(receiptText()).not.toContain('FB-V1')
    expect(receiptText()).not.toContain('FB-OTHER')

    // 切到 v1 → 显示 v1 的已采纳回执，互不覆盖
    msg.activeVersion = 0
    await flushPromises()
    expect(receiptText()).toContain('工单 FB-V1（已采纳）')
    expect(likeButton(wrapper).classes()).toContain('active')
    expect(dislikeButton(wrapper).classes()).not.toContain('active')
    expect(wrapper.find('.fb-receipt').classes()).toContain('approved')
  })

  it('旧反馈缺少 answer_version 时归到最新版本', async () => {
    feedbackApi.listFeedbackReceipts.mockReset().mockResolvedValue({
      items: [
        { id: 21, receipt_no: 'FB-LEGACY', kind: 'helpful', status: 'approved', message_id: 42, session_id: 7 },
      ],
    })
    const msg: any = reactive(assistantMsg({
      id: '42', _dbId: 42, model: 'm1', activeVersion: 0,
      versions: [{ content: 'v1', model: 'm1' }, { content: 'v2', model: 'm2' }],
    }))
    const wrapper = mountList(msg)
    await flushPromises()

    // v1 没有回执；回执归到最新版本 v2
    expect(document.querySelector('[data-testid="feedback-receipt"]')).toBeNull()
    expect(likeButton(wrapper).classes()).not.toContain('active')

    msg.activeVersion = 1
    await flushPromises()
    expect(receiptText()).toContain('工单 FB-LEGACY（已采纳）')
    expect(likeButton(wrapper).classes()).toContain('active')
  })

  it('加载回执失败只 warn，不影响聊天内容渲染', async () => {
    feedbackApi.listFeedbackReceipts.mockReset().mockRejectedValue(new Error('receipts down'))
    const wrapper = mountList()
    await flushPromises()
    expect(wrapper.text()).toContain('先确认供电是否正常')
    expect(document.querySelector('[data-testid="feedback-receipt"]')).toBeNull()
    expect(wrapper.find('.fb-action-error').exists()).toBe(false)
  })

  it('撤回调用 DELETE，成功后状态变更撤并允许再次评价', async () => {
    feedbackApi.listFeedbackReceipts.mockReset().mockResolvedValue({
      items: [{
        id: 31, receipt_no: 'FB-W1', kind: 'helpful', status: 'approved', answer_version: 0,
        message_id: 42, session_id: 7, model: 'm1',
      }],
    })
    const wrapper = mountList(assistantMsg({ model: 'm1' }))
    await flushPromises()
    expect(receiptText()).toContain('工单 FB-W1（已采纳）')
    expect(likeButton(wrapper).classes()).toContain('active')

    const withdrawBtn = document.querySelector('.fb-receipt-withdraw') as HTMLButtonElement
    expect(withdrawBtn).not.toBeNull()
    withdrawBtn.click()
    await flushPromises()

    expect(feedbackApi.withdrawFeedbackReceipt).toHaveBeenCalledWith('FB-W1')
    expect(receiptText()).toContain('工单 FB-W1（已撤回）')
    expect(document.querySelector('.fb-receipt-withdraw')).toBeNull()
    expect(likeButton(wrapper).classes()).not.toContain('active')
    expect(wrapper.find('.fb-receipt').classes()).toContain('withdrawn')

    // 再次评价：重新走后端提交并替换回执
    feedbackApi.submitFeedback.mockReset().mockResolvedValueOnce({
      ok: true, id: 32, receipt_no: 'FB-W2', kind: 'helpful', status: 'pending',
    })
    await likeButton(wrapper).trigger('click')
    await flushPromises()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith({
      kind: 'helpful', session_id: 7, message_id: 42, answer_version: 0, model: 'm1',
    })
    expect(receiptText()).toContain('工单 FB-W2（待分诊）')
    expect(likeButton(wrapper).classes()).toContain('active')
  })

  it('撤回失败显示错误且不改本地标记，可重试', async () => {
    feedbackApi.listFeedbackReceipts.mockReset().mockResolvedValue({
      items: [{
        id: 31, receipt_no: 'FB-W1', kind: 'helpful', status: 'approved', answer_version: 0,
        message_id: 42, session_id: 7,
      }],
    })
    feedbackApi.withdrawFeedbackReceipt.mockReset()
      .mockRejectedValueOnce({ response: { data: { detail: '撤回失败-测试' } } })
      .mockResolvedValueOnce({ ok: true })
    const wrapper = mountList()
    await flushPromises()

    ;(document.querySelector('.fb-receipt-withdraw') as HTMLButtonElement).click()
    await flushPromises()
    expect(receiptText()).toContain('工单 FB-W1（已采纳）')
    expect(document.querySelector('.fb-receipt-withdraw')).not.toBeNull()
    expect(likeButton(wrapper).classes()).toContain('active')
    expect(wrapper.find('.fb-action-error').text()).toContain('撤回失败-测试')

    ;(document.querySelector('.fb-receipt-withdraw') as HTMLButtonElement).click()
    await flushPromises()
    expect(feedbackApi.withdrawFeedbackReceipt).toHaveBeenCalledTimes(2)
    expect(receiptText()).toContain('工单 FB-W1（已撤回）')
    expect(wrapper.find('.fb-action-error').exists()).toBe(false)
  })

  it('再次点无帮助打开修改弹框并预填，PATCH 失败保留输入与标记，重试成功关闭', async () => {
    feedbackApi.listFeedbackReceipts.mockReset().mockResolvedValue({
      items: [{
        id: 41, receipt_no: 'FB-E1', kind: 'not_helpful', status: 'pending', type_code: 'keyword_wrong',
        content: '旧说明', answer_version: 0, message_id: 42, session_id: 7,
      }],
    })
    feedbackApi.updateFeedbackReceipt.mockReset()
      .mockRejectedValueOnce(new Error('修改失败-测试'))
      .mockResolvedValueOnce({
        id: 41, receipt_no: 'FB-E1', kind: 'not_helpful', status: 'pending', type_code: 'analysis_wrong',
        content: '新的说明', answer_version: 0,
      })
    const wrapper = mountList(assistantMsg({ model: 'm1' }))
    await flushPromises()

    await dislikeButton(wrapper).trigger('click')
    await flushPromises()
    let dialog = document.querySelector('.fb-dialog') as HTMLElement
    expect(dialog.querySelector('.fb-title')?.textContent).toContain('修改反馈')
    expect(dialog.querySelector('.fb-type.active')?.textContent?.trim()).toBe('关键字错误')
    expect((dialog.querySelector('.fb-textarea') as HTMLTextAreaElement).value).toBe('旧说明')

    // 修改类型与说明
    const typeButtons = dialog.querySelectorAll('.fb-type')
    ;(typeButtons[3] as HTMLElement).click()
    const textarea = dialog.querySelector('.fb-textarea') as HTMLTextAreaElement
    textarea.value = '新的说明'
    textarea.dispatchEvent(new Event('input'))
    await flushPromises()
    expect(submitButton().textContent?.trim()).toBe('保存修改')

    submitButton().click()
    await flushPromises()
    expect(feedbackApi.updateFeedbackReceipt).toHaveBeenCalledWith('FB-E1', {
      type_code: 'analysis_wrong', content: '新的说明', answer_version: 0,
    })
    // 失败：弹框仍在、输入保留、错误可见、回执未变
    expect(document.querySelector('.fb-dialog')).not.toBeNull()
    expect((document.querySelector('.fb-textarea') as HTMLTextAreaElement).value).toBe('新的说明')
    expect(document.querySelector('.fb-type.active')?.textContent?.trim()).toBe('分析错误')
    expect(document.querySelector('.fb-error')?.textContent).toContain('修改失败-测试')
    expect(receiptText()).toContain('工单 FB-E1（待审核）')
    expect(dislikeButton(wrapper).classes()).toContain('active')

    // 重试成功：关闭弹框，回执仍有效
    submitButton().click()
    await flushPromises()
    expect(feedbackApi.updateFeedbackReceipt).toHaveBeenCalledTimes(2)
    expect(document.querySelector('.fb-dialog')).toBeNull()
    expect(receiptText()).toContain('工单 FB-E1（待审核）')
    expect(dislikeButton(wrapper).classes()).toContain('active')
  })

  it('反馈类型只展示 enabled 项并按 order 排序，默认选中第一个可用类型', async () => {
    feedbackApi.listFeedbackTypes.mockReset().mockResolvedValue({
      items: [
        { ...TYPES[0], enabled: false },
        { code: 'disabled_one', label: '已停用项', order: 15, enabled: false },
        { ...TYPES[3], order: 40 },
        { ...TYPES[1], order: 20 },
      ],
    })
    feedbackApi.submitFeedback.mockReset().mockResolvedValue({
      ok: true, id: 51, receipt_no: 'FB-T1', kind: 'not_helpful', status: 'pending', type_code: 'device_type_wrong',
    })
    const wrapper = mountList()
    await flushPromises()
    await dislikeButton(wrapper).trigger('click')
    await flushPromises()

    const labels = Array.from(document.querySelectorAll('.fb-type')).map(el => el.textContent?.trim())
    expect(labels).toEqual(['设备类型错误', '分析错误'])
    expect(document.querySelector('.fb-type.active')?.textContent?.trim()).toBe('设备类型错误')

    submitButton().click()
    await flushPromises()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'not_helpful', type_code: 'device_type_wrong', content: null,
    }))
  })

  it('反馈类型加载失败使用确定性 fallback（仅「没有帮助」）且仍可提交', async () => {
    feedbackApi.listFeedbackTypes.mockReset().mockRejectedValue(new Error('types down'))
    feedbackApi.submitFeedback.mockReset().mockResolvedValue({
      ok: true, id: 52, receipt_no: 'FB-T2', kind: 'not_helpful', status: 'pending', type_code: 'not_helpful',
    })
    const wrapper = mountList()
    await flushPromises()
    await dislikeButton(wrapper).trigger('click')
    await flushPromises()

    const labels = Array.from(document.querySelectorAll('.fb-type')).map(el => el.textContent?.trim())
    expect(labels).toEqual(['没有帮助'])
    expect(document.querySelector('.fb-type.active')?.textContent?.trim()).toBe('没有帮助')

    submitButton().click()
    await flushPromises()
    expect(feedbackApi.submitFeedback).toHaveBeenCalledWith(expect.objectContaining({
      kind: 'not_helpful', type_code: 'not_helpful', content: null,
    }))
    expect(document.querySelector('.fb-dialog')).toBeNull()
    expect(receiptText()).toContain('工单 FB-T2（待审核）')
  })

  it('切换消息时关闭并重置反馈弹框内容', async () => {
    const a = assistantMsg({ id: 'a1', _dbId: 42 })
    const b = assistantMsg({ id: 'b1', _dbId: 43, content: '另一条回答内容' })
    const wrapper = mount(ChatMessageList, {
      props: { messages: [a, b], loading: false, chatId: 7 },
      attachTo: document.body,
    })
    mounted.push(wrapper)
    await flushPromises()

    await dislikeButton(wrapper).trigger('click')
    await flushPromises()
    const textarea = document.querySelector('.fb-textarea') as HTMLTextAreaElement
    textarea.value = '第一条消息的说明'
    textarea.dispatchEvent(new Event('input'))
    await flushPromises()
    expect((document.querySelector('.fb-textarea') as HTMLTextAreaElement).value).toBe('第一条消息的说明')

    // 消息列表被替换/切走 → 旧弹框关闭并重置
    await wrapper.setProps({ messages: [b] })
    await flushPromises()
    expect(document.querySelector('.fb-dialog')).toBeNull()

    await dislikeButton(wrapper).trigger('click')
    await flushPromises()
    const dialog = document.querySelector('.fb-dialog') as HTMLElement
    expect(dialog.querySelector('.fb-title')?.textContent).toContain('这个回答哪里可以更好？')
    expect((dialog.querySelector('.fb-textarea') as HTMLTextAreaElement).value).toBe('')
    expect(dialog.querySelector('.fb-error')).toBeNull()
  })
})
