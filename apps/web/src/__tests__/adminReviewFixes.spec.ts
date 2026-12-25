import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, Fragment, h, type Component, type VNode } from 'vue'

const failuresApi = vi.hoisted(() => ({
  listRegressionFailures: vi.fn(),
  getRegressionFailureOptions: vi.fn(),
  getRegressionFailure: vi.fn(),
  updateRegressionFailure: vi.fn(),
  requestFailureRerun: vi.fn(),
}))
vi.mock('@/api/regressionFailures', () => failuresApi)

const messages = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
  info: vi.fn(),
}))
const messageBox = vi.hoisted(() => ({ confirm: vi.fn() }))
vi.mock('element-plus', () => ({ ElMessage: messages, ElMessageBox: messageBox }))

import RegressionFailures from '@/views/admin/RegressionFailures.vue'

// ---------------------------------------------------------------------------
// 轻量 Element Plus 交互替身：只实现两个页面实际依赖的 v-model / 插槽行为。
// ---------------------------------------------------------------------------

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

const ButtonStub = defineComponent({
  name: 'ElButtonStub',
  inheritAttrs: false,
  props: { type: String, size: String, loading: Boolean, disabled: Boolean, plain: Boolean },
  setup(props, { slots, attrs }) {
    return () => h('button', {
      ...attrs,
      type: 'button',
      class: [
        'el-button',
        props.type ? `el-button--${props.type}` : '',
        (attrs as any).class,
      ],
      disabled: Boolean(props.disabled || props.loading),
    }, slots.default?.())
  },
})

const TagStub = defineComponent({
  name: 'ElTagStub',
  props: { type: String, size: String },
  setup(_, { slots }) {
    return () => h('span', { class: 'el-tag' }, slots.default?.())
  },
})

const OptionStub = defineComponent({
  name: 'ElOptionStub',
  props: {
    label: { type: [String, Number], default: '' },
    value: { type: [String, Number, Boolean] as any, default: undefined },
    disabled: Boolean,
  },
  setup(props) {
    return () => h('option', { value: props.value, disabled: props.disabled }, String(props.label ?? props.value ?? ''))
  },
})

const SelectStub = defineComponent({
  name: 'ElSelectStub',
  inheritAttrs: false,
  props: {
    modelValue: { type: [String, Number, Boolean] as any, default: undefined },
    placeholder: String,
    disabled: Boolean,
    clearable: Boolean,
  },
  emits: ['update:modelValue', 'change'],
  setup(props, { slots, attrs, emit }) {
    const readOptions = () => flattenVNodes(slots.default?.() ?? [])
      .filter(node => node.props && Object.prototype.hasOwnProperty.call(node.props, 'value'))
      .map((node) => {
        const raw = node.props!.value
        return {
          value: raw,
          label: node.props!.label !== undefined ? String(node.props!.label) : String(raw),
          disabled: Boolean(node.props!.disabled),
        }
      })

    return () => {
      const options = readOptions()
      const current = props.modelValue === null || props.modelValue === undefined ? '' : String(props.modelValue)
      return h('select', {
        ...attrs,
        class: ['el-select', (attrs as any).class],
        value: current,
        disabled: props.disabled,
        onChange: (event: Event) => {
          const raw = (event.target as HTMLSelectElement).value
          const found = options.find(option => String(option.value) === raw)
          const next = raw === '' ? undefined : (found ? found.value : raw)
          emit('update:modelValue', next)
          emit('change', next)
        },
      }, [
        ...(props.placeholder !== undefined ? [h('option', { value: '' }, props.placeholder)] : []),
        ...options.map(option => h('option', {
          value: String(option.value),
          disabled: option.disabled,
        }, option.label)),
      ])
    }
  },
})

const InputStub = defineComponent({
  name: 'ElInputStub',
  inheritAttrs: false,
  props: {
    modelValue: { type: [String, Number], default: '' },
    type: { type: String, default: 'text' },
    placeholder: String,
    clearable: Boolean,
  },
  emits: ['update:modelValue', 'change'],
  setup(props, { slots, attrs, emit }) {
    return () => {
      const tag = props.type === 'textarea' ? 'textarea' : 'input'
      const domAttrs: Record<string, any> = {
        ...attrs,
        class: ['el-input', (attrs as any).class],
        value: props.modelValue ?? '',
        placeholder: props.placeholder,
        onInput: (event: Event) => emit('update:modelValue', (event.target as HTMLInputElement | HTMLTextAreaElement).value),
      }
      if (tag === 'input') domAttrs.type = props.type || 'text'
      return h(tag, domAttrs, slots.default?.())
    }
  },
})

const InputNumberStub = defineComponent({
  name: 'ElInputNumberStub',
  inheritAttrs: false,
  props: {
    modelValue: { type: [Number, String] as any, default: null },
    min: Number,
    max: Number,
  },
  emits: ['update:modelValue', 'change'],
  setup(props, { attrs, emit }) {
    return () => h('input', {
      ...attrs,
      type: 'number',
      class: ['el-input-number', (attrs as any).class],
      value: props.modelValue ?? '',
      min: props.min,
      max: props.max,
      onInput: (event: Event) => {
        const raw = (event.target as HTMLInputElement).value.trim()
        const next = raw === '' ? null : Number(raw)
        emit('update:modelValue', next)
        emit('change', next)
      },
    })
  },
})

const FormStub = defineComponent({
  name: 'ElFormStub',
  props: { labelPosition: String },
  setup(_, { slots, attrs }) {
    return () => h('form', { ...attrs, class: ['el-form', (attrs as any).class] }, slots.default?.())
  },
})

const FormItemStub = defineComponent({
  name: 'ElFormItemStub',
  props: { label: String },
  setup(props, { slots }) {
    return () => h('div', { class: 'el-form-item' }, [
      props.label ? h('div', { class: 'el-form-item__label' }, props.label) : null,
      h('div', { class: 'el-form-item__content' }, slots.default?.()),
    ])
  },
})

const DrawerStub = defineComponent({
  name: 'ElDrawerStub',
  inheritAttrs: false,
  props: { modelValue: Boolean, title: String, size: [String, Number] },
  emits: ['update:modelValue', 'closed'],
  setup(props, { slots, attrs }) {
    return () => props.modelValue
      ? h('aside', {
        ...attrs,
        class: ['el-drawer', (attrs as any).class],
        'aria-label': props.title,
      }, [h('div', { class: 'el-drawer__body' }, slots.default?.())])
      : null
  },
})

const DialogStub = defineComponent({
  name: 'ElDialogStub',
  inheritAttrs: false,
  props: { modelValue: Boolean, title: String },
  emits: ['update:modelValue'],
  setup(props, { slots, attrs }) {
    return () => props.modelValue
      ? h('div', {
        ...attrs,
        role: 'dialog',
        'aria-label': props.title,
        class: ['el-dialog', (attrs as any).class],
      }, [slots.default?.(), slots.footer ? h('div', { class: 'el-dialog__footer' }, slots.footer()) : null])
      : null
  },
})

const TableColumnStub = defineComponent({
  name: 'ElTableColumnStub',
  props: {
    label: String,
    prop: String,
    width: [String, Number],
    minWidth: [String, Number],
    type: String,
    reserveSelection: Boolean,
    showOverflowTooltip: [String, Boolean],
    fixed: [String, Boolean],
    selectable: Function,
  },
  setup: () => () => null,
})

const TableStub = defineComponent({
  name: 'ElTableStub',
  props: {
    data: { type: Array as () => any[], default: () => [] },
    rowKey: { type: [String, Function], default: 'id' },
    stripe: Boolean,
  },
  setup(props, { slots }) {
    return () => {
      const columns = (slots.default?.() ?? []).filter((node: any) => {
        const name = node && node.type && (node.type as any).name
        return name === 'ElTableColumnStub'
      })
      const rows = (props.data as any[]).map((row, rowIndex) => h('div', {
        class: 'audit-row',
        key: String(typeof props.rowKey === 'function' ? props.rowKey(row) : row[props.rowKey] ?? rowIndex),
        'data-row-id': row.id,
      }, columns.map((column: any, columnIndex: number) => {
        const scoped = (column.children as any)?.default
        if (typeof scoped === 'function') {
          const rendered = scoped({ row, $index: rowIndex })
          return h('div', { class: 'stub-cell', key: columnIndex }, Array.isArray(rendered) ? rendered : [rendered])
        }
        const prop = column.props?.prop
        const value = prop ? row[prop] : ''
        return h('div', { class: 'stub-cell', key: columnIndex }, value === null || value === undefined ? '' : String(value))
      })))
      return h('div', { class: 'el-table' }, rows)
    }
  },
})

const VoidStub = defineComponent({ setup: () => () => null })

const stubs = {
  'el-button': ButtonStub,
  'el-select': SelectStub,
  'el-option': OptionStub,
  'el-input': InputStub,
  'el-input-number': InputNumberStub,
  'el-tag': TagStub,
  'el-table': TableStub,
  'el-table-column': TableColumnStub,
  'el-pagination': VoidStub,
  'el-drawer': DrawerStub,
  'el-dialog': DialogStub,
  'el-form': FormStub,
  'el-form-item': FormItemStub,
}

let wrappers: VueWrapper[] = []

function mountPage(component: Component): VueWrapper {
  const wrapper = mount(component, {
    global: {
      stubs,
      directives: { loading: {} },
    },
  })
  wrappers.push(wrapper)
  return wrapper
}

function findButton(wrapper: VueWrapper, text: string) {
  const button = wrapper.findAll('button').find(item => item.text().includes(text))
  if (!button) throw new Error(`未找到按钮：${text}；当前按钮：${wrapper.findAll('button').map(item => item.text()).join(' / ')}`)
  return button
}

beforeEach(() => {
  for (const fn of Object.values(failuresApi)) fn.mockReset()
  for (const fn of Object.values(messages)) fn.mockReset()
  messageBox.confirm.mockReset()
})

afterEach(() => {
  while (wrappers.length) {
    try {
      wrappers.pop()?.unmount()
    } catch {
      /* 已卸载 */
    }
  }
  vi.restoreAllMocks()
})

// ---------------------------------------------------------------------------
// RegressionFailures：归因保存的 status 语义、同步重跑实际响应脚注
// ---------------------------------------------------------------------------

function failureCase(overrides: Record<string, any> = {}): Record<string, any> {
  return {
    id: 7,
    run_id: 'run-20261224-failure-0001',
    sample_id: 12,
    stage: 'generation',
    question: '车辆无法上电，请定位原因',
    expected: '检查低压供电与保险丝',
    actual: '未给出结论',
    trace_id: 101,
    model: 'demo-llm',
    provider: 'mock',
    pipeline_version: 'v1',
    kb_version: 'v2',
    prompt_version: 'v1',
    hit_knowledge: [],
    cause_code: 'knowledge_missing',
    cause_note: '',
    status: 'open',
    assigned_to: null,
    rerun_run_id: null,
    created_at: '2026-12-24T01:00:00Z',
    updated_at: '2026-12-24T01:00:00Z',
    ...overrides,
  }
}

function failureDetail(overrides: Record<string, any> = {}): Record<string, any> {
  return {
    ...failureCase(),
    expected_answer: '检查低压供电与保险丝',
    actual_answer: '未给出结论',
    sample: null,
    trace: null,
    session: null,
    run: null,
    ...overrides,
  }
}

function setupFailureMocks(detailResponses: Record<string, any>[]) {
  failuresApi.listRegressionFailures.mockResolvedValue({
    items: [failureCase({ cause_code: null })],
    total: 1,
    page: 1,
    page_size: 20,
  })
  failuresApi.getRegressionFailureOptions.mockResolvedValue({
    cause_codes: [
      { code: 'knowledge_missing', label: '知识缺失' },
      { code: 'model_regression', label: '模型缺陷' },
    ],
    statuses: [
      { code: 'open', label: '待归因' },
      { code: 'triaged', label: '已归因' },
      { code: 'fixed', label: '已修复' },
      { code: 'ignored', label: '已忽略' },
    ],
  })
  let index = 0
  failuresApi.getRegressionFailure.mockImplementation(() => {
    const response = detailResponses[Math.min(index, detailResponses.length - 1)]
    index += 1
    return Promise.resolve(response)
  })
}

async function openFailureDetail(wrapper: VueWrapper) {
  await flushPromises()
  expect(failuresApi.listRegressionFailures).toHaveBeenCalledTimes(1)
  await findButton(wrapper, '对比与归因').trigger('click')
  await flushPromises()
  expect(wrapper.find('.el-drawer').exists()).toBe(true)
}

describe('RegressionFailures 归因与重跑语义', () => {
  it('首次 open 只填原因就保存时不发送 status，并同步后端自动流转后的 triaged 状态', async () => {
    setupFailureMocks([failureDetail({ status: 'open', cause_code: null })])
    failuresApi.updateRegressionFailure.mockResolvedValue(failureDetail({ status: 'triaged', cause_code: 'knowledge_missing' }))
    const wrapper = mountPage(RegressionFailures)
    await openFailureDetail(wrapper)

    const selects = wrapper.findAll('.attribution-form select')
    expect(selects.length).toBeGreaterThanOrEqual(2)
    await selects[0].setValue('knowledge_missing')
    await wrapper.find('.attribution-form textarea').setValue('  逐条核对日志后确认知识库缺少对应章节  ')
    await findButton(wrapper, '保存归因').trigger('click')
    await flushPromises()

    expect(failuresApi.updateRegressionFailure).toHaveBeenCalledTimes(1)
    const [id, payload] = failuresApi.updateRegressionFailure.mock.calls[0]
    expect(id).toBe(7)
    expect(payload.cause_code).toBe('knowledge_missing')
    expect(payload.note).toBe('逐条核对日志后确认知识库缺少对应章节')
    expect(payload).not.toHaveProperty('status')
    expect(payload.assigned_to).toBeNull()

    // 响应中的状态成为新的表单基线，后续不改状态仍不会重复发送 open。
    const refreshedSelects = wrapper.findAll('.attribution-form select')
    expect((refreshedSelects[1].element as HTMLSelectElement).value).toBe('triaged')
    expect(messages.success).toHaveBeenCalledWith('归因已保存')
  })

  it('人工真实改变状态时才发送 status 字段', async () => {
    setupFailureMocks([failureDetail({ status: 'open', cause_code: 'knowledge_missing' })])
    failuresApi.updateRegressionFailure.mockResolvedValue(failureDetail({ status: 'fixed', cause_code: 'knowledge_missing' }))
    const wrapper = mountPage(RegressionFailures)
    await openFailureDetail(wrapper)

    const statusSelect = wrapper.findAll('.attribution-form select')[1]
    await statusSelect.setValue('fixed')
    await findButton(wrapper, '保存归因').trigger('click')
    await flushPromises()

    expect(failuresApi.updateRegressionFailure).toHaveBeenCalledTimes(1)
    const payload = failuresApi.updateRegressionFailure.mock.calls[0][1]
    expect(payload.status).toBe('fixed')
    expect(payload.cause_code).toBe('knowledge_missing')
  })

  it('重跑成功返回 executed/result 后，脚注显示已执行和实际结果，不再保留旧请求提示', async () => {
    setupFailureMocks([
      failureDetail({ status: 'open', cause_code: 'knowledge_missing', rerun_run_id: 'req-old' }),
      failureDetail({ status: 'triaged', cause_code: 'knowledge_missing', rerun_run_id: 'rerun-ok-001' }),
    ])
    failuresApi.requestFailureRerun.mockResolvedValue({
      implemented: true,
      executed: true,
      status: 'failed',
      message: '选择性重跑完成：1 个样本，通过 0，失败 1，执行错误 0；1 条失败记录已回写。',
      rerun_run_id: 'rerun-ok-001',
      regression_run_id: 12,
      total_samples: 1,
      passed: 0,
      failed: 1,
      results: [{ case_id: 7, sample_id: 12, stage: 'generation', passed: false }],
      replay_mode: 'deterministic_conclusion_branch',
      limitations: '仅重放所选样本的确定性结论分支（不调用 LLM 生成完整回答）。',
    })
    const wrapper = mountPage(RegressionFailures)
    await openFailureDetail(wrapper)

    expect(wrapper.find('.rerun-link').text()).toContain('最近重跑请求：req-old')
    expect(wrapper.find('.rerun-link').text()).toContain('请求记录不代表已经执行或通过')

    await findButton(wrapper, '只重跑本失败项').trigger('click')
    await flushPromises()

    expect(failuresApi.requestFailureRerun).toHaveBeenCalledWith([7])
    expect(failuresApi.getRegressionFailure).toHaveBeenCalledTimes(2)
    const note = wrapper.find('.rerun-link')
    expect(note.text()).toContain('最近重跑结果：rerun-ok-001')
    expect(note.text()).toContain('已执行')
    expect(note.text()).toContain('结果：未通过')
    expect(note.text()).toContain('通过 0')
    expect(note.text()).toContain('未通过 1')
    expect(note.text()).not.toContain('请求记录不代表已经执行或通过')
    expect(wrapper.find('.rerun-limitation').text()).toContain('不调用 LLM 生成完整回答')
    expect(messages.success).toHaveBeenCalled()
  })

  it.each([
    { label: 'executed=false', payload: { implemented: false, executed: false, status: 'requested' } },
    { label: 'executed 缺失（未知）', payload: { implemented: true, status: 'unknown' } },
  ])('重跑 $label 时脚注仍提示请求记录不代表已执行或通过', async ({ payload }) => {
    const runId = 'rerun-pending-001'
    setupFailureMocks([
      failureDetail({ status: 'open', cause_code: 'knowledge_missing', rerun_run_id: 'req-old' }),
      failureDetail({ status: 'open', cause_code: 'knowledge_missing', rerun_run_id: runId }),
    ])
    failuresApi.requestFailureRerun.mockResolvedValue({
      ...payload,
      message: '重跑请求已记录，尚未执行',
      rerun_run_id: runId,
    })
    const wrapper = mountPage(RegressionFailures)
    await openFailureDetail(wrapper)

    await findButton(wrapper, '只重跑本失败项').trigger('click')
    await flushPromises()

    const note = wrapper.find('.rerun-link')
    expect(note.text()).toContain(`最近重跑请求：${runId}`)
    expect(note.text()).toContain('请求记录不代表已经执行或通过')
    expect(note.text()).not.toContain('已执行')
    expect(wrapper.find('.rerun-limitation').exists()).toBe(false)
  })
})
