import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import QuickActionsDialog from '@/components/chat/ux/QuickActionsDialog.vue'

const runAction = vi.hoisted(() => vi.fn())
const messages = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: { runAction } }))
vi.mock('element-plus', () => ({ ElMessage: messages }))

const DialogStub = {
  props: ['modelValue', 'title'],
  emits: ['update:modelValue'],
  template: '<div v-if="modelValue" class="dialog-stub"><slot /></div>',
}
const mounted: VueWrapper<any>[] = []
let writeText: ReturnType<typeof vi.fn>

function buttons(wrapper: VueWrapper<any>) {
  return wrapper.findAll('.qa-confirm-actions button')
}

async function openAction(action: string, content: string) {
  runAction.mockResolvedValueOnce({
    data: { action, title: '草稿预览', content, requires_confirmation: true, requires_admin: action === 'knowledge_draft' },
  })
  const wrapper = mount(QuickActionsDialog, {
    props: { sessionId: 7, messageId: 11, question: '设备无法上电' },
    global: { stubs: { 'el-dialog': DialogStub } },
  })
  mounted.push(wrapper)
  await wrapper.find('.qa-trigger').trigger('click')
  const labels: Record<string, string> = {
    customer_reply: '客户可读回复',
    checklist: '生成排查清单',
    knowledge_draft: '知识草稿（需管理员审核）',
  }
  await wrapper.findAll('.qa-menu-item').find(b => b.text() === labels[action])!.trigger('click')
  await flushPromises()
  return wrapper
}

describe('快捷动作草稿编辑与客户回复语义', () => {
  beforeEach(() => {
    runAction.mockReset()
    messages.success.mockReset()
    messages.error.mockReset()
    writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()!.unmount()
  })

  it('客户可读回复可编辑，复制的是修订稿，且不提供填入/发送给 AI', async () => {
    const wrapper = await openAction('customer_reply', '您好，请先检查电源。')
    expect(runAction).toHaveBeenCalledWith(7, 11, 'customer_reply', '设备无法上电')

    const editor = wrapper.find('[data-testid="quick-action-editor"]')
    expect((editor.element as HTMLTextAreaElement).value).toBe('您好，请先检查电源。')
    expect(wrapper.find('.qa-warning').text()).toContain('不会发送给 AI，也不会自动发送给客户')
    await editor.setValue('您好，请先确认供电正常，并回复测量结果。')

    const labels = buttons(wrapper).map(b => b.text())
    expect(labels).toEqual(['复制给客户的回复', '取消'])
    expect(labels).not.toContain('发送给 AI')
    expect(labels).not.toContain('确认并发送为新消息')
    expect(labels).not.toContain('填入输入框')

    await buttons(wrapper)[0].trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('您好，请先确认供电正常，并回复测量结果。')
    expect(messages.success).toHaveBeenCalledWith('已复制给客户的回复；不会自动发送给客户')
    expect(wrapper.emitted('send')).toBeUndefined()
    expect(wrapper.emitted('fill')).toBeUndefined()
  })

  it('面向 AI 的草稿可先修订，再明确选择填入输入框或发送给 AI', async () => {
    const wrapper = await openAction('checklist', '1. 检查供电\n2. 检查保险丝')
    const editor = wrapper.find('[data-testid="quick-action-editor"]')
    const labels = buttons(wrapper).map(b => b.text())
    expect(labels).toEqual(['复制草稿', '填入输入框', '发送给 AI', '取消'])
    await editor.setValue('1. 检查供电电压\n2. 检查保险丝和接线')

    await buttons(wrapper)[1].trigger('click')
    expect(wrapper.emitted('fill')).toEqual([['1. 检查供电电压\n2. 检查保险丝和接线']])
    expect(wrapper.emitted('send')).toBeUndefined()
  })

  it('发送给 AI 只传递编辑后的文本；空白草稿禁用所有操作', async () => {
    const wrapper = await openAction('checklist', '原始草稿')
    const editor = wrapper.find('[data-testid="quick-action-editor"]')
    await editor.setValue('   ')
    expect(buttons(wrapper).slice(0, 3).every(b => b.attributes('disabled') !== undefined)).toBe(true)
    expect(buttons(wrapper)[3].attributes('disabled')).toBeUndefined()
    await buttons(wrapper)[1].trigger('click')
    await buttons(wrapper)[2].trigger('click')
    expect(wrapper.emitted('fill')).toBeUndefined()
    expect(wrapper.emitted('send')).toBeUndefined()

    await editor.setValue('请帮我继续排查：设备仍无法上电')
    await buttons(wrapper)[2].trigger('click')
    expect(wrapper.emitted('send')).toEqual([['请帮我继续排查：设备仍无法上电']])
  })

  it('知识草稿仅允许复制，不提供发送或写入入口', async () => {
    const wrapper = await openAction('knowledge_draft', '知识草稿正文')
    expect(buttons(wrapper).map(b => b.text())).toEqual(['复制知识草稿', '取消'])
    expect(wrapper.find('.qa-badge').text()).toBe('需管理员审核')
  })

  it('复制诊断摘要（保留 ticket_draft key）：入口/按钮/提示不承诺建单，仍可修订后复制且不提供发送', async () => {
    // 旧后端仍可能返回 "工单草稿" 标题；展示层也必须统一成“诊断摘要”语义。
    runAction.mockResolvedValueOnce({
      data: {
        action: 'ticket_draft',
        title: '工单草稿',
        content: '# 工单草稿\n\n**标题**：设备无法上电',
        requires_confirmation: true,
        requires_admin: false,
      },
    })
    const wrapper = mount(QuickActionsDialog, {
      props: { sessionId: 7, messageId: 11, question: '设备无法上电' },
      global: { stubs: { 'el-dialog': DialogStub } },
    })
    mounted.push(wrapper)
    await wrapper.find('.qa-trigger').trigger('click')
    const menuLabels = wrapper.findAll('.qa-menu-item').map(b => b.text())
    expect(menuLabels).toContain('复制诊断摘要')
    expect(menuLabels.join('|')).not.toMatch(/工单|生成工单/)

    await wrapper.findAll('.qa-menu-item').find(b => b.text() === '复制诊断摘要')!.trigger('click')
    await flushPromises()
    // action key 保持不变，兼容后端接口
    expect(runAction).toHaveBeenCalledWith(7, 11, 'ticket_draft', '设备无法上电')

    const dialog = wrapper.findComponent(DialogStub)
    expect(dialog.props('title')).toBe('诊断摘要预览')
    const preview = wrapper.find('[data-testid="quick-action-preview"]')
    expect(preview.find('.qa-warning').text()).toContain('诊断摘要')
    expect(preview.find('.qa-warning').text()).toContain('不会创建或提交工单')
    expect(preview.find('.qa-warning').text()).not.toContain('工单草稿')
    const editor = wrapper.find('[data-testid="quick-action-editor"]')
    expect((editor.element as HTMLTextAreaElement).value).toContain('# 工单草稿')
    await editor.setValue('## 诊断摘要\n\n设备无法上电，建议先测供电电压。')

    const labels = buttons(wrapper).map(b => b.text())
    expect(labels).toEqual(['复制诊断摘要', '取消'])
    expect(labels.join('|')).not.toContain('工单')
    expect(labels).not.toContain('发送给 AI')
    expect(labels).not.toContain('填入输入框')

    await buttons(wrapper)[0].trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith('## 诊断摘要\n\n设备无法上电，建议先测供电电压。')
    expect(messages.success).toHaveBeenCalledWith('已复制诊断摘要（当前未接入工单系统，不会创建工单）')
    expect(wrapper.emitted('send')).toBeUndefined()
    expect(wrapper.emitted('fill')).toBeUndefined()
  })

  it('复制诊断摘要进行中显示“整理诊断摘要”而不是生成工单', async () => {
    let resolveAction!: (value: any) => void
    runAction.mockReturnValueOnce(new Promise(resolve => { resolveAction = resolve }))
    const wrapper = mount(QuickActionsDialog, {
      props: { sessionId: 7, messageId: 11, question: '设备无法上电' },
      global: { stubs: { 'el-dialog': DialogStub } },
    })
    mounted.push(wrapper)
    await wrapper.find('.qa-trigger').trigger('click')
    await wrapper.findAll('.qa-menu-item').find(b => b.text() === '复制诊断摘要')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.qa-trigger').text()).toBe('正在整理诊断摘要…')
    expect(wrapper.text()).toContain('正在整理诊断摘要…')
    expect(wrapper.text()).not.toContain('工单')
    resolveAction({
      data: { action: 'ticket_draft', title: '复制诊断摘要', content: '# 诊断摘要\n\n设备无法上电', requires_confirmation: true, requires_admin: false },
    })
    await flushPromises()
    expect(wrapper.findComponent(DialogStub).props('title')).toBe('诊断摘要预览')
  })

  it('生成期间显示具体进度并禁用触发按钮和菜单，菜单保持打开直到成功', async () => {
    let resolveAction!: (value: any) => void
    runAction.mockReturnValueOnce(new Promise(resolve => { resolveAction = resolve }))
    const wrapper = mount(QuickActionsDialog, {
      props: { sessionId: 7, messageId: 11, question: '设备无法上电' },
      global: { stubs: { 'el-dialog': DialogStub } },
    })
    mounted.push(wrapper)
    await wrapper.find('.qa-trigger').trigger('click')
    await wrapper.findAll('.qa-menu-item').find(b => b.text() === '生成排查清单')!.trigger('click')
    await flushPromises()

    const trigger = wrapper.find('.qa-trigger')
    expect(trigger.text()).toBe('正在生成排查清单…')
    expect(trigger.attributes('disabled')).toBeDefined()
    expect(trigger.attributes('aria-busy')).toBe('true')
    expect(wrapper.find('.qa-menu').exists()).toBe(true)
    const activeItem = wrapper.findAll('.qa-menu-item').find(b => b.attributes('aria-busy') === 'true')!
    expect(activeItem.text()).toBe('正在生成排查清单…')
    expect(wrapper.findAll('.qa-menu-item').every(b => b.attributes('disabled') !== undefined)).toBe(true)

    // 派发 click 也不能绕过禁用态重复发请求。
    await trigger.trigger('click')
    await activeItem.trigger('click')
    await flushPromises()
    expect(runAction).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="quick-action-preview"]').exists()).toBe(false)

    resolveAction({
      data: { action: 'checklist', title: '草稿预览', content: '1. 检查供电', requires_confirmation: true },
    })
    await flushPromises()
    expect(wrapper.find('.qa-menu').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quick-action-preview"]').exists()).toBe(true)
    expect(wrapper.find('.qa-trigger').text()).toBe('⚡ 快捷动作')
  })

  it('失败时保留动作菜单与内联错误，Toast 不自动消失，重试成功后关闭菜单', async () => {
    runAction.mockRejectedValueOnce({ response: { data: { detail: '模型响应超时' } } })
    const wrapper = mount(QuickActionsDialog, {
      props: { sessionId: 7, messageId: 11, question: '设备无法上电' },
      global: { stubs: { 'el-dialog': DialogStub } },
    })
    mounted.push(wrapper)
    await wrapper.find('.qa-trigger').trigger('click')
    await wrapper.findAll('.qa-menu-item').find(b => b.text() === '生成排查清单')!.trigger('click')
    await flushPromises()

    expect(wrapper.find('.qa-menu').exists()).toBe(true)
    expect(wrapper.find('[data-testid="quick-action-error"]').text()).toContain('快捷动作生成失败：模型响应超时')
    expect(wrapper.find('.qa-retry-btn').text()).toBe('重试')
    expect(messages.error).toHaveBeenCalledWith({
      message: '快捷动作生成失败：模型响应超时', duration: 0, showClose: true,
    })
    expect(wrapper.find('.qa-trigger').attributes('disabled')).toBeUndefined()

    // 切换生成的动作（或关闭菜单后）时，内联错误仍留在该回答的动作区，可重试。
    runAction.mockResolvedValueOnce({
      data: { action: 'checklist', title: '草稿预览', content: '1. 重新检查供电', requires_confirmation: true },
    })
    await wrapper.find('.qa-retry-btn').trigger('click')
    await flushPromises()
    expect(runAction).toHaveBeenCalledTimes(2)
    expect(runAction).toHaveBeenLastCalledWith(7, 11, 'checklist', '设备无法上电')
    expect(wrapper.find('[data-testid="quick-action-error"]').exists()).toBe(false)
    expect(wrapper.find('.qa-menu').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quick-action-preview"]').exists()).toBe(true)
  })

  it('失败后关闭菜单，回答动作区仍保留错误与重试，点击重试可恢复', async () => {
    runAction.mockRejectedValueOnce(new Error('网络连接中断'))
    const wrapper = mount(QuickActionsDialog, {
      props: { sessionId: 7, messageId: 11, question: '设备无法上电' },
      global: { stubs: { 'el-dialog': DialogStub } },
    })
    mounted.push(wrapper)
    await wrapper.find('.qa-trigger').trigger('click')
    await wrapper.findAll('.qa-menu-item').find(b => b.text() === '生成排查清单')!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.qa-inline-error').exists()).toBe(true)
    // 用户主动收起菜单后，内联错误不会被 v-if=menuOpen 一并移除。
    await wrapper.find('.qa-trigger').trigger('click')
    expect(wrapper.find('.qa-menu').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quick-action-error"]').text()).toContain('快捷动作生成失败：网络连接中断')
    expect(wrapper.find('.qa-retry-btn').exists()).toBe(true)
  })
})
