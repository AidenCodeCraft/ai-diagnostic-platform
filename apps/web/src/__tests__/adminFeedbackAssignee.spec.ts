import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, Fragment, h, nextTick, type VNode } from 'vue'

const api = vi.hoisted(() => ({
  listFeedbackAssignees: vi.fn(),
}))

vi.mock('@/api/feedbackOps', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/feedbackOps')>()
  return { ...actual, listFeedbackAssignees: api.listFeedbackAssignees }
})

import FeedbackAssigneeSelect from '@/components/admin/FeedbackAssigneeSelect.vue'

type Assignee = {
  id: number
  username: string | null
  display_name: string
  role: string
  role_label: string
  open_feedback_count: number
}

const alice: Assignee = {
  id: 3, username: 'alice', display_name: '爱丽丝', role: 'admin', role_label: '管理员', open_feedback_count: 4,
}
const engineer: Assignee = {
  id: 9, username: 'engineer9', display_name: 'engineer9', role: 'engineer', role_label: '工程师', open_feedback_count: 2,
}
const lisi: Assignee = {
  id: 14, username: 'lisi', display_name: '李四', role: 'developer', role_label: '开发者', open_feedback_count: 0,
}
const zhangsan: Assignee = {
  id: 11, username: 'zhangsan', display_name: '张三', role: 'developer', role_label: '开发者', open_feedback_count: 1,
}

function flattenVNodes(input: unknown): VNode[] {
  const out: VNode[] = []
  const visit = (node: any) => {
    if (node === null || node === undefined || node === false) return
    if (Array.isArray(node)) {
      node.forEach(visit)
      return
    }
    if (typeof node !== 'object') return
    if (node.type === Fragment) {
      visit(node.children)
      return
    }
    out.push(node as VNode)
  }
  visit(input)
  return out
}

const OptionStub = defineComponent({
  name: 'ElOptionStub',
  props: {
    label: String,
    value: { type: [String, Number], default: undefined },
    disabled: Boolean,
  },
  setup: () => () => null,
})

/** 只实现本组件依赖的 el-select 能力：选项渲染、v-model、可搜索过滤输入、清空按钮。 */
const SelectStub = defineComponent({
  name: 'ElSelectStub',
  inheritAttrs: false,
  props: {
    modelValue: { type: [String, Number] as any, default: undefined },
    placeholder: String,
    disabled: Boolean,
    loading: Boolean,
    filterable: Boolean,
    remote: Boolean,
    clearable: Boolean,
    remoteMethod: Function,
    loadingText: String,
    noDataText: String,
  },
  emits: ['update:modelValue', 'change'],
  setup(props, { slots, attrs, emit }) {
    const query = { value: '' }
    const readOptions = () => flattenVNodes(slots.default?.() ?? [])
      .filter(node => node.props && Object.prototype.hasOwnProperty.call(node.props, 'value'))
      .map(node => ({
        value: node.props!.value,
        label: node.props!.label !== undefined ? String(node.props!.label) : String(node.props!.value),
        disabled: Boolean(node.props!.disabled),
      }))

    return () => {
      const options = readOptions()
      const current = props.modelValue === null || props.modelValue === undefined ? '' : String(props.modelValue)
      return h('div', { class: 'el-select-stub' }, [
        h('select', {
          ...attrs,
          class: ['el-select', (attrs as any).class],
          value: current,
          disabled: props.disabled,
          onChange: (event: Event) => {
            const raw = (event.target as HTMLSelectElement).value
            const found = options.find(option => String(option.value) === raw)
            const next = raw === '' ? null : (found ? found.value : raw)
            emit('update:modelValue', next)
            emit('change', next)
          },
        }, [
          h('option', { value: '' }, props.placeholder || '请选择'),
          ...options.map(option => h('option', {
            value: String(option.value),
            disabled: option.disabled,
          }, option.label)),
        ]),
        props.filterable
          ? h('input', {
            'data-testid': 'assignee-filter',
            class: 'el-select-filter',
            value: query.value,
            placeholder: 'filter',
            onInput: (event: Event) => {
              query.value = (event.target as HTMLInputElement).value
              if (props.remote && typeof props.remoteMethod === 'function') props.remoteMethod(query.value)
            },
          })
          : null,
        props.clearable
          ? h('button', {
            'data-testid': 'assignee-clear',
            type: 'button',
            class: 'el-select-clear',
            disabled: props.disabled,
            onClick: () => {
              emit('update:modelValue', null)
              emit('change', null)
            },
          }, '清空')
          : null,
      ])
    }
  },
})

const stubs = { 'el-select': SelectStub, 'el-option': OptionStub }
const wrappers: VueWrapper<any>[] = []
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))

function mountSelect(props: Record<string, unknown> = {}) {
  const wrapper = mount(FeedbackAssigneeSelect, {
    props: { modelValue: null, debounceMs: 0, ...props },
    global: { stubs },
  })
  wrappers.push(wrapper)
  return wrapper
}

function optionTexts(wrapper: VueWrapper<any>): string[] {
  return wrapper.findAll('select option').map(option => option.text())
}

async function enterFilter(wrapper: VueWrapper<any>, text: string) {
  const input = wrapper.find('[data-testid="assignee-filter"]')
  await input.setValue(text)
  await nextTick()
}

beforeEach(() => {
  api.listFeedbackAssignees.mockReset()
  api.listFeedbackAssignees.mockResolvedValue({ items: [alice, engineer, lisi], total: 3 })
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
})

describe('FeedbackAssigneeSelect 反馈负责人选择器', () => {
  it('首次加载先回显「用户 #ID（加载中…）」，加载完成后展示显示名/用户名/角色/待办数', async () => {
    let resolveLoad: (value: any) => void = () => {}
    api.listFeedbackAssignees.mockImplementationOnce(() => new Promise((resolve) => { resolveLoad = resolve }))

    const wrapper = mountSelect({ modelValue: 7 })
    await nextTick()
    expect(api.listFeedbackAssignees).toHaveBeenCalledWith(undefined, 50)
    expect(wrapper.find('[data-testid="assignee-loading"]').exists()).toBe(true)
    expect(optionTexts(wrapper)).toContain('用户 #7（加载中…）')
    expect((wrapper.find('[data-testid="workflow-assignee"]').element as HTMLSelectElement).value).toBe('7')

    resolveLoad({ items: [alice, engineer, lisi], total: 3 })
    await flushPromises()

    expect(wrapper.find('[data-testid="assignee-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="assignee-hint"]').text()).toContain('仅列出启用中的')
    const texts = optionTexts(wrapper)
    // 显示名与用户名不同时同时展示两者；相同则只展示一次用户名
    expect(texts).toContain('爱丽丝（@alice） · 管理员 · 待办 4')
    expect(texts).toContain('engineer9 · 工程师 · 待办 2')
    expect(texts).toContain('李四（@lisi） · 开发者 · 待办 0')
    // 既有负责人不在候选列表中：保留原值并明确回退显示 ID，而不是清空或强行改成第一个人
    expect(texts).toContain('用户 #7（不在当前可选负责人列表中，保留原值）')
    expect((wrapper.find('[data-testid="workflow-assignee"]').element as HTMLSelectElement).value).toBe('7')
  })

  it('既有 assignee_id 在候选中时直接回显为已选中的负责人信息', async () => {
    const wrapper = mountSelect({ modelValue: 9 })
    await flushPromises()
    const select = wrapper.find('[data-testid="workflow-assignee"]').element as HTMLSelectElement
    expect(select.value).toBe('9')
    const selected = Array.from(select.options).find(option => option.selected)
    expect(selected?.text).toBe('engineer9 · 工程师 · 待办 2')
  })

  it('选择候选只发出真实数字 id，清空发出 null', async () => {
    const wrapper = mountSelect({ modelValue: null })
    await flushPromises()
    const select = wrapper.find('[data-testid="workflow-assignee"]')
    await select.setValue('3')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([3])
    await select.setValue('')
    expect(wrapper.emitted('update:modelValue')?.[1]).toEqual([null])
    expect(api.listFeedbackAssignees).toHaveBeenCalledTimes(1)
  })

  it('远程搜索：防抖前先本地过滤，防抖后调后端并更新待办数；不存在的候选不会凭空出现', async () => {
    api.listFeedbackAssignees.mockResolvedValueOnce({ items: [alice, engineer, lisi], total: 3 })
    let resolveRemote: (value: any) => void = () => {}
    api.listFeedbackAssignees.mockImplementationOnce(() => new Promise((resolve) => { resolveRemote = resolve }))

    const wrapper = mountSelect({ modelValue: null, debounceMs: 20 })
    await flushPromises()
    expect(api.listFeedbackAssignees).toHaveBeenCalledTimes(1)

    await enterFilter(wrapper, '工程')
    // 远程请求尚未到防抖时间：先显示已加载候选的本地匹配结果与加载提示
    expect(api.listFeedbackAssignees).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="assignee-loading"]').exists()).toBe(true)
    expect(optionTexts(wrapper)).toContain('engineer9 · 工程师 · 待办 2')
    expect(optionTexts(wrapper)).not.toContain('爱丽丝（@alice） · 管理员 · 待办 4')

    await sleep(40)
    expect(api.listFeedbackAssignees).toHaveBeenCalledTimes(2)
    expect(api.listFeedbackAssignees).toHaveBeenLastCalledWith('工程', 50)

    resolveRemote({
      items: [{ ...engineer, open_feedback_count: 5 }],
      total: 1,
    })
    await flushPromises()
    expect(wrapper.find('[data-testid="assignee-loading"]').exists()).toBe(false)
    const texts = optionTexts(wrapper)
    expect(texts).toContain('engineer9 · 工程师 · 待办 5')
    expect(texts).not.toContain('爱丽丝（@alice） · 管理员 · 待办 4')

    // 新关键字只在后端结果里存在：防抖到期前不出现，响应后才出现
    api.listFeedbackAssignees.mockResolvedValueOnce({ items: [zhangsan], total: 1 })
    await enterFilter(wrapper, '张')
    expect(optionTexts(wrapper)).not.toContain('张三（@zhangsan） · 开发者 · 待办 1')
    await sleep(40)
    await flushPromises()
    expect(api.listFeedbackAssignees).toHaveBeenLastCalledWith('张', 50)
    expect(optionTexts(wrapper)).toContain('张三（@zhangsan） · 开发者 · 待办 1')
  })

  it('远程加载失败时显示错误并退回本地缓存匹配，重试成功后恢复', async () => {
    api.listFeedbackAssignees.mockResolvedValueOnce({ items: [alice, engineer, lisi], total: 3 })
    api.listFeedbackAssignees.mockRejectedValueOnce({
      response: { data: { detail: '搜索服务暂不可用' } },
    })

    const wrapper = mountSelect({ modelValue: null, debounceMs: 0 })
    await flushPromises()
    await enterFilter(wrapper, '李')
    await sleep(10)
    await flushPromises()

    const error = wrapper.find('[data-testid="assignee-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('加载负责人候选失败：搜索服务暂不可用')
    expect(error.find('[data-testid="assignee-retry"]').exists()).toBe(true)
    // 失败时仍保留本地缓存中的李四，不伪造其他人的数据
    expect(optionTexts(wrapper)).toContain('李四（@lisi） · 开发者 · 待办 0')
    expect(optionTexts(wrapper)).not.toContain('爱丽丝（@alice） · 管理员 · 待办 4')

    api.listFeedbackAssignees.mockResolvedValueOnce({
      items: [{ ...lisi, open_feedback_count: 3 }],
      total: 1,
    })
    await wrapper.find('[data-testid="assignee-retry"]').trigger('click')
    await flushPromises()
    expect(api.listFeedbackAssignees).toHaveBeenLastCalledWith('李', 50)
    expect(wrapper.find('[data-testid="assignee-error"]').exists()).toBe(false)
    expect(optionTexts(wrapper)).toContain('李四（@lisi） · 开发者 · 待办 3')
  })

  it('清空负责人时恢复默认候选列表，已选中的负责人在过滤结果中仍按缓存人性化回显', async () => {
    const wrapper = mountSelect({ modelValue: 9, debounceMs: 0 })
    await flushPromises()

    api.listFeedbackAssignees.mockResolvedValueOnce({ items: [alice], total: 1 })
    await enterFilter(wrapper, '爱丽丝')
    await sleep(10)
    await flushPromises()
    // 远程结果只含 alice：当前选中 9 不在列表，但用缓存回显真实负责人信息而非裸 ID
    const filtered = optionTexts(wrapper)
    expect(filtered).toContain('爱丽丝（@alice） · 管理员 · 待办 4')
    expect(filtered).toContain('engineer9 · 工程师 · 待办 2')

    await wrapper.find('[data-testid="assignee-clear"]').trigger('click')
    await nextTick()
    const emitted = wrapper.emitted('update:modelValue') || []
    expect(emitted[emitted.length - 1]).toEqual([null])
    // 清空后退出搜索态，候选恢复为默认目录
    expect(optionTexts(wrapper)).toEqual(expect.arrayContaining([
      '爱丽丝（@alice） · 管理员 · 待办 4',
      'engineer9 · 工程师 · 待办 2',
      '李四（@lisi） · 开发者 · 待办 0',
    ]))
  })
})
