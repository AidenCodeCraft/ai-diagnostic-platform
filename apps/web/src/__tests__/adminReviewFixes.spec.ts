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

const experimentsApi = vi.hoisted(() => ({
  createExperiment: vi.fn(),
  deleteExperiment: vi.fn(),
  getExperiment: vi.fn(),
  listExperiments: vi.fn(),
  runExperiment: vi.fn(),
  setExperimentTraffic: vi.fn(),
  getAdoptionState: vi.fn(),
  adoptExperimentWinner: vi.fn(),
  rollbackAdoption: vi.fn(),
}))
vi.mock('@/api/experiments', () => experimentsApi)

const adminApi = vi.hoisted(() => ({ getAvailableModels: vi.fn() }))
vi.mock('@/api/admin', () => ({ adminApi }))

const messages = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
  info: vi.fn(),
}))
const messageBox = vi.hoisted(() => ({ confirm: vi.fn() }))
vi.mock('element-plus', () => ({ ElMessage: messages, ElMessageBox: messageBox }))

import RegressionFailures from '@/views/admin/RegressionFailures.vue'
import Experiments from '@/views/admin/Experiments.vue'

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
  for (const fn of Object.values(experimentsApi)) fn.mockReset()
  experimentsApi.getAdoptionState.mockResolvedValue(adoptionState())
  adminApi.getAvailableModels.mockReset()
  adminApi.getAvailableModels.mockResolvedValue({ data: { models: [] } })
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

// ---------------------------------------------------------------------------
// Experiments：按 traffic_state / traffic_effective / traffic_ratio 展示实际流量状态
// ---------------------------------------------------------------------------

function experiment(overrides: Record<string, any> = {}): Record<string, any> {
  return {
    id: 21,
    name: '诊断模型灰度实验',
    description: '候选模型对比',
    scene: 'knowledge_qa',
    scene_label: '知识问答',
    status: 'completed',
    sample_ids: [1, 2, 3],
    total_samples: 5,
    traffic_ratio: 20,
    traffic_enabled: true,
    traffic_available: true,
    traffic_env_switch: 'EXPERIMENT_TRAFFIC_ENABLED',
    traffic_blocked_reason: null,
    traffic_state: 'active',
    traffic_effective: true,
    traffic_integration: 'routing_resolver',
    traffic_note: '',
    enabled_at: '2026-12-24T00:00:00Z',
    stopped_at: null,
    baseline_pass_rate: 0.9,
    gate_passed: true,
    gate_reason: '门禁通过',
    gate_result: { passed: true, reason: '门禁通过', checks: [] },
    recommendation: null,
    error_message: null,
    created_at: '2026-12-24T00:00:00Z',
    started_at: null,
    finished_at: null,
    variants: [
      {
        id: 1,
        experiment_id: 21,
        label: '候选 A',
        provider: 'mock',
        model: 'demo-llm',
        prompt_version: 'v1',
        status: 'completed',
        completed_count: 5,
        passed_count: 5,
        failed_count: 0,
        error_count: 0,
        avg_latency_ms: 10,
        total_tokens: 100,
        estimated_cost: 0,
        metrics: { pass_rate: 1 },
        error_message: null,
        results: [],
      },
    ],
    ...overrides,
  }
}

function setupExperimentMocks(detail: Record<string, any>) {
  const listItem = {
    id: detail.id,
    name: detail.name,
    status: detail.status,
    scene: detail.scene,
    scene_label: detail.scene_label,
    total_samples: detail.total_samples,
    variants: detail.variants,
    gate_passed: detail.gate_passed,
    gate_result: detail.gate_result,
    created_at: detail.created_at,
  }
  experimentsApi.listExperiments.mockResolvedValue({ items: [listItem], total: 1 })
  experimentsApi.getExperiment.mockResolvedValue(detail)
}

async function openExperimentDetail(wrapper: VueWrapper) {
  await flushPromises()
  const card = wrapper.find('.experiment-card')
  expect(card.exists()).toBe(true)
  await card.trigger('click')
  await flushPromises()
}

describe('Experiments 灰度状态展示', () => {
  it('traffic_enabled、traffic_state=active 且 traffic_effective 且比例>0 时显示生效中，按钮为停止', async () => {
    setupExperimentMocks(experiment())
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    expect(failuresApi.getRegressionFailure).not.toHaveBeenCalled()
    const status = wrapper.find('[data-testid="traffic-status"]')
    expect(status.text()).toContain('生效中')
    expect(status.text()).toContain('按 20% 计划比例灰度分流')
    expect(status.text()).not.toContain('已启用未生效')
    const stopButton = findButton(wrapper, '停止实验流量')
    expect((stopButton.element as HTMLButtonElement).disabled).toBe(false)
    expect(wrapper.find('[data-testid="traffic-switch-note"]').text()).toContain('traffic_enabled=true')
    expect(wrapper.find('[data-testid="traffic-switch-note"]').text()).toContain('当前已实际生效')
  })

  it('traffic_enabled=true 但 traffic_state=scheduled/traffic_effective=false 时显示已启用未生效与计划时间原因', async () => {
    setupExperimentMocks(experiment({
      traffic_enabled: true,
      traffic_state: 'scheduled',
      traffic_effective: false,
      traffic_ratio: 15,
      enabled_at: '2099-12-31T16:00:00Z',
    }))
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    const status = wrapper.find('[data-testid="traffic-status"]')
    expect(status.text()).toContain('已启用未生效')
    expect(status.text()).toContain('尚未到计划启用时间')
    expect(status.text()).not.toContain('生效中')
    // 按钮仍由后端 traffic_enabled 决定：计划已开启，所以按钮仍是「停止实验流量」且可点。
    const stopButton = findButton(wrapper, '停止实验流量')
    expect((stopButton.element as HTMLButtonElement).disabled).toBe(false)
    const note = wrapper.find('[data-testid="traffic-switch-note"]').text()
    expect(note).toContain('traffic_enabled=true')
    expect(note).toContain('停止实验流量')
    expect(note).toContain('尚未实际分流')
  })

  it('traffic_enabled=true 但 traffic_ratio=0 时即使后端 state=active/effective=true 也显示已启用未生效', async () => {
    setupExperimentMocks(experiment({
      traffic_enabled: true,
      traffic_state: 'active',
      traffic_effective: true,
      traffic_ratio: 0,
    }))
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    const status = wrapper.find('[data-testid="traffic-status"]')
    expect(status.text()).toContain('已启用未生效')
    expect(status.text()).toContain('计划流量比例为 0%')
    expect(status.text()).toContain('不会分流')
    expect(status.text()).not.toContain('生效中')
    const stopButton = findButton(wrapper, '停止实验流量')
    expect((stopButton.element as HTMLButtonElement).disabled).toBe(false)
    expect(wrapper.find('[data-testid="traffic-switch-note"]').text()).toContain('尚未实际分流')
  })

  it('traffic_state=blocked/traffic_effective=false 时显示已启用未生效并解释门禁原因', async () => {
    setupExperimentMocks(experiment({
      traffic_enabled: true,
      traffic_state: 'blocked',
      traffic_effective: false,
      gate_passed: false,
      gate_reason: '门禁未通过',
      gate_result: { passed: false, reason: '门禁未通过', checks: [] },
    }))
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    const status = wrapper.find('[data-testid="traffic-status"]')
    expect(status.text()).toContain('已启用未生效')
    expect(status.text()).toContain('门禁未通过')
    expect(status.text()).not.toContain('生效中')
    expect(findButton(wrapper, '停止实验流量').exists()).toBe(true)
  })

  it('traffic_enabled=false/traffic_state=disabled 时显示未启用（仅离线评测），按钮仍为按比例启用', async () => {
    setupExperimentMocks(experiment({
      traffic_enabled: false,
      traffic_state: 'disabled',
      traffic_effective: false,
      traffic_ratio: 15,
      gate_passed: true,
      gate_result: { passed: true, reason: '门禁通过', checks: [] },
    }))
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    const status = wrapper.find('[data-testid="traffic-status"]')
    expect(status.text()).toContain('未启用')
    expect(status.text()).toContain('仅离线评测')
    expect(status.text()).not.toContain('生效中')
    const enableButton = findButton(wrapper, '按比例启用实验流量')
    expect((enableButton.element as HTMLButtonElement).disabled).toBe(false)
    const note = wrapper.find('[data-testid="traffic-switch-note"]').text()
    expect(note).toContain('traffic_enabled=false')
    expect(note).toContain('按比例启用实验流量')
  })

  it('开启开关返回 scheduled 未生效时，成功提示不谎称实验流量已生效', async () => {
    const disabled = experiment({
      traffic_enabled: false,
      traffic_state: 'disabled',
      traffic_effective: false,
      traffic_ratio: 15,
    })
    const enabledScheduled = experiment({
      traffic_enabled: true,
      traffic_state: 'scheduled',
      traffic_effective: false,
      traffic_ratio: 15,
      enabled_at: '2099-12-31T16:00:00Z',
    })
    setupExperimentMocks(disabled)
    experimentsApi.setExperimentTraffic.mockResolvedValue(enabledScheduled)
    messageBox.confirm.mockResolvedValue('confirm')
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    await findButton(wrapper, '按比例启用实验流量').trigger('click')
    await flushPromises()

    expect(messageBox.confirm).toHaveBeenCalledTimes(1)
    expect(experimentsApi.setExperimentTraffic).toHaveBeenCalledWith(21, true)
    const successTexts = messages.success.mock.calls.map(call => String(call[0]))
    expect(successTexts.some(text => text.includes('尚未生效') && text.includes('尚未到计划启用时间'))).toBe(true)
    expect(successTexts).not.toContain('实验流量已启用')
    expect(successTexts).not.toContain('实验流量已生效')
    const status = wrapper.find('[data-testid="traffic-status"]').text()
    expect(status).toContain('已启用未生效')
    expect(status).toContain('尚未到计划启用时间')
  })
})

// ---------------------------------------------------------------------------
// Experiments：线上分流默认关闭时的诚实状态；默认路由采纳 / 回滚（以后端响应为准）
// ---------------------------------------------------------------------------

function adoptionState(overrides: Record<string, any> = {}): Record<string, any> {
  return {
    active: null,
    adoptable: [],
    rollback: { available: false, target: null, target_kind: null },
    history: [],
    traffic: {
      available: true,
      env_switch: 'EXPERIMENT_TRAFFIC_ENABLED',
      reason: null,
    },
    ...overrides,
  }
}

const TRAFFIC_ENV_OFF_REASON = '线上实验自动分流总开关未开启（EXPERIMENT_TRAFFIC_ENABLED=false），实验仅离线运行，不影响线上流量'

function offlineAdoptionState(overrides: Record<string, any> = {}): Record<string, any> {
  return adoptionState({
    traffic: {
      available: false,
      env_switch: 'EXPERIMENT_TRAFFIC_ENABLED',
      reason: TRAFFIC_ENV_OFF_REASON,
    },
    ...overrides,
  })
}

function adoptionExperiment(overrides: Record<string, any> = {}): Record<string, any> {
  const base = experiment()
  return experiment({
    traffic_enabled: false,
    traffic_available: false,
    traffic_state: 'disabled',
    traffic_effective: false,
    traffic_ratio: 20,
    traffic_blocked_reason: TRAFFIC_ENV_OFF_REASON,
    variants: [
      {
        ...base.variants[0],
        provider: 'deepseek',
        model: 'deepseek-chat',
        prompt_version: 'v2',
        label: '候选模型 B',
      },
    ],
    ...overrides,
  })
}

function adoptable(overrides: Record<string, any> = {}): Record<string, any> {
  return {
    experiment_id: 21,
    name: '诊断模型灰度实验',
    scene: 'knowledge_qa',
    variant_id: 1,
    provider: 'deepseek',
    model: 'deepseek-chat',
    prompt_version: 'v2',
    pass_rate: 1,
    avg_latency_ms: 820,
    is_active: false,
    ...overrides,
  }
}

function adoptionRecord(overrides: Record<string, any> = {}): Record<string, any> {
  return {
    adoption_id: 3,
    version: 3,
    experiment_id: 21,
    experiment_name: '诊断模型灰度实验',
    variant_id: 1,
    provider: 'deepseek',
    model: 'deepseek-chat',
    prompt_version: 'v2',
    scene: 'knowledge_qa',
    status: 'active',
    adopted_at: '2026-12-23T08:30:00Z',
    adopted_by: { id: 1, username: 'admin' },
    note: '离线效果更稳',
    previous: {
      kind: 'adoption',
      adoption_id: 2,
      experiment_id: 20,
      variant_id: 4,
      provider: 'mock',
      model: 'baseline-v1',
      prompt_version: 'v1',
      scene: 'knowledge_qa',
    },
    snapshot: {
      kind: 'experiment_winner',
      adoption_id: 3,
      experiment_id: 21,
      variant_id: 1,
      provider: 'deepseek',
      model: 'deepseek-chat',
      prompt_version: 'v2',
      pass_rate: 1,
      gate_passed: true,
      traffic_enabled_at_adoption: false,
      traffic_available_at_adoption: false,
    },
    ended_at: null,
    ended_by: null,
    ...overrides,
  }
}

describe('Experiments 默认路由采纳与回滚', () => {
  it('默认环境关闭线上自动分流时明确告知仍可离线实验，并禁用启用流量按钮', async () => {
    experimentsApi.getAdoptionState.mockResolvedValue(offlineAdoptionState())
    setupExperimentMocks(adoptionExperiment())
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    const globalBanner = wrapper.find('[data-testid="traffic-global-off"]')
    expect(globalBanner.exists()).toBe(true)
    expect(globalBanner.text()).toContain('线上自动分流未开启，仍可离线实验')
    expect(globalBanner.text()).toContain('EXPERIMENT_TRAFFIC_ENABLED=false')

    const detailBanner = wrapper.find('[data-testid="traffic-env-off"]')
    expect(detailBanner.exists()).toBe(true)
    expect(detailBanner.text()).toContain('线上自动分流未开启，仍可离线实验')
    expect(detailBanner.text()).toContain('EXPERIMENT_TRAFFIC_ENABLED=false')

    const status = wrapper.find('[data-testid="traffic-status"]').text()
    expect(status).toContain('未启用')
    expect(status).toContain('仅离线评测')
    expect(status).not.toContain('生效中')

    const enableButton = findButton(wrapper, '按比例启用实验流量')
    expect((enableButton.element as HTMLButtonElement).disabled).toBe(true)
    expect(wrapper.find('[data-testid="traffic-switch-note"]').text()).toContain('线上自动分流未开启')

    await enableButton.trigger('click')
    await flushPromises()
    expect(experimentsApi.setExperimentTraffic).not.toHaveBeenCalled()
    expect(messageBox.confirm).not.toHaveBeenCalled()
    expect(messages.success).not.toHaveBeenCalled()
  })

  it('后端记录已开启但环境总开关关闭时如实显示阻断原因，仍允许停止该计划', async () => {
    experimentsApi.getAdoptionState.mockResolvedValue(offlineAdoptionState())
    setupExperimentMocks(adoptionExperiment({
      traffic_enabled: true,
      traffic_available: false,
      traffic_state: 'blocked',
      traffic_effective: false,
      traffic_ratio: 20,
      traffic_blocked_reason: TRAFFIC_ENV_OFF_REASON,
    }))
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    const status = wrapper.find('[data-testid="traffic-status"]').text()
    expect(status).toContain('已启用未生效')
    expect(status).toContain('EXPERIMENT_TRAFFIC_ENABLED=false')
    expect(status).not.toContain('生效中')
    expect(wrapper.find('[data-testid="traffic-env-off"]').text()).toContain(TRAFFIC_ENV_OFF_REASON)

    const stopButton = findButton(wrapper, '停止实验流量')
    expect((stopButton.element as HTMLButtonElement).disabled).toBe(false)
    experimentsApi.setExperimentTraffic.mockResolvedValue(adoptionExperiment({
      traffic_enabled: false,
      traffic_available: false,
      traffic_state: 'disabled',
      traffic_effective: false,
      traffic_blocked_reason: TRAFFIC_ENV_OFF_REASON,
    }))
    await stopButton.trigger('click')
    await flushPromises()

    expect(messageBox.confirm).not.toHaveBeenCalled()
    expect(experimentsApi.setExperimentTraffic).toHaveBeenCalledWith(21, false)
    expect(messages.success).toHaveBeenCalledWith('实验流量已停止')
    expect(messages.error).not.toHaveBeenCalled()
  })

  it('后端未返回 traffic_available 时不确认可开启，启用按钮保持禁用', async () => {
    experimentsApi.getAdoptionState.mockResolvedValue(adoptionState())
    const detail = experiment({
      traffic_enabled: false,
      traffic_state: 'disabled',
      traffic_effective: false,
      traffic_ratio: 15,
    })
    delete detail.traffic_available
    setupExperimentMocks(detail)
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    expect(wrapper.find('[data-testid="traffic-env-off"]').text()).toContain('尚未确认线上自动分流是否开启')
    const enableButton = findButton(wrapper, '按比例启用实验流量')
    expect((enableButton.element as HTMLButtonElement).disabled).toBe(true)
    expect(wrapper.find('[data-testid="traffic-switch-note"]').text()).toContain('线上自动分流未开启')
  })

  it('默认路由面板展示后端返回的当前采用版本、来源实验、模型、时间与回滚目标', async () => {
    const active = adoptionRecord()
    const previousRecord = adoptionRecord({
      adoption_id: 2,
      version: 2,
      experiment_id: 20,
      experiment_name: '上一轮提示词实验',
      variant_id: 4,
      provider: 'mock',
      model: 'baseline-v1',
      prompt_version: 'v1',
      status: 'superseded',
      adopted_at: '2026-12-20T02:00:00Z',
      ended_at: '2026-12-23T08:30:00Z',
      previous: { kind: 'baseline', provider: 'mock', model: 'original-default' },
    })
    experimentsApi.getAdoptionState.mockResolvedValue(offlineAdoptionState({
      active,
      adoptable: [adoptable({ is_active: true })],
      rollback: { available: true, target: previousRecord, target_kind: 'adoption' },
      history: [active, previousRecord],
    }))
    setupExperimentMocks(adoptionExperiment())
    const wrapper = mountPage(Experiments)
    await flushPromises()

    expect(wrapper.find('[data-testid="adoption-active-version"]').text()).toBe('版本 v3')
    expect(wrapper.find('[data-testid="adoption-active-model"]').text()).toContain('deepseek / deepseek-chat')
    expect(wrapper.find('[data-testid="adoption-active-model"]').text()).toContain('v2')
    const source = wrapper.find('[data-testid="adoption-active-source"]').text()
    expect(source).toContain('诊断模型灰度实验')
    expect(source).toContain('#21')
    expect(source).toContain('变体 #1')
    expect(wrapper.find('[data-testid="adoption-active-time"]').text()).toBe(new Date(active.adopted_at).toLocaleString('zh-CN'))
    const panelText = wrapper.find('[data-testid="routing-panel"]').text()
    expect(panelText).toContain('admin')
    expect(panelText).toContain('离线效果更稳')
    expect(panelText).toContain('上一轮提示词实验')
    const rollbackTarget = wrapper.find('[data-testid="rollback-target"]').text()
    expect(rollbackTarget).toContain('版本 v2')
    expect(rollbackTarget).toContain('mock / baseline-v1')
    expect(rollbackTarget).toContain('上一轮提示词实验')
    const rollbackButton = findButton(wrapper, '一键回滚默认路由')
    expect((rollbackButton.element as HTMLButtonElement).disabled).toBe(false)

    await openExperimentDetail(wrapper)
    expect(wrapper.find('[data-testid="adopt-winner"]').text()).toBe('已是默认聊天路由')
    expect((wrapper.find('[data-testid="adopt-winner"]').element as HTMLButtonElement).disabled).toBe(true)
  })

  it('采纳胜者需确认，文案说明只影响默认聊天路由且不自动开启线上实验；成功后按后端响应刷新', async () => {
    experimentsApi.getAdoptionState
      .mockResolvedValueOnce(offlineAdoptionState({ adoptable: [adoptable()] }))
      .mockResolvedValueOnce(offlineAdoptionState({
        active: adoptionRecord({ adoption_id: 4, version: 4, adopted_at: '2026-12-24T09:00:00Z', note: null }),
        adoptable: [adoptable({ is_active: true })],
        rollback: { available: true, target: null, target_kind: 'baseline' },
        history: [adoptionRecord({ adoption_id: 4, version: 4, adopted_at: '2026-12-24T09:00:00Z', note: null })],
      }))
    const newActive = adoptionRecord({
      adoption_id: 4,
      version: 4,
      adopted_at: '2026-12-24T09:00:00Z',
      adopted_by: { id: 1, username: 'admin' },
      note: null,
      previous: { kind: 'baseline', provider: 'mock', model: 'original-default', scene: 'knowledge_qa' },
    })
    experimentsApi.adoptExperimentWinner.mockResolvedValue({
      adoption: newActive,
      active: newActive,
      unchanged: false,
      message: '已采纳实验 21 的胜者 deepseek/deepseek-chat 为默认模型路由（版本 4）',
    })
    messageBox.confirm.mockResolvedValue('confirm')
    setupExperimentMocks(adoptionExperiment())
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    expect(wrapper.find('[data-testid="adoption-empty"]').exists()).toBe(true)
    const adoptButton = wrapper.find('[data-testid="adopt-winner"]')
    expect(adoptButton.text()).toBe('采纳胜者为默认路由')
    expect((adoptButton.element as HTMLButtonElement).disabled).toBe(false)
    await adoptButton.trigger('click')
    await flushPromises()

    expect(messageBox.confirm).toHaveBeenCalledTimes(1)
    const [message, title, options] = messageBox.confirm.mock.calls[0]
    expect(title).toBe('采纳为默认聊天路由')
    expect(message).toContain('默认聊天模型路由')
    expect(message).toContain('deepseek / deepseek-chat')
    expect(message).toContain('不会自动开启线上实验流量')
    expect(message).toContain('不会开始、停止或修改已有实验分流计划')
    expect(options).toMatchObject({ type: 'warning', confirmButtonText: '确认采纳', cancelButtonText: '取消' })

    expect(experimentsApi.adoptExperimentWinner).toHaveBeenCalledTimes(1)
    expect(experimentsApi.adoptExperimentWinner).toHaveBeenCalledWith(21, { confirm: true, variant_id: 1 })
    expect(experimentsApi.setExperimentTraffic).not.toHaveBeenCalled()
    expect(messages.success).toHaveBeenCalledWith('已采纳实验 21 的胜者 deepseek/deepseek-chat 为默认模型路由（版本 4）')
    expect(messages.error).not.toHaveBeenCalled()
    expect(experimentsApi.getAdoptionState).toHaveBeenCalledTimes(2)

    expect(wrapper.find('[data-testid="adoption-active-version"]').text()).toBe('版本 v4')
    expect(wrapper.find('[data-testid="adoption-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="rollback-target"]').text()).toContain('采纳前的系统默认路由')
    const adoptAfter = wrapper.find('[data-testid="adopt-winner"]')
    expect(adoptAfter.text()).toBe('已是默认聊天路由')
    expect((adoptAfter.element as HTMLButtonElement).disabled).toBe(true)
    // 采纳不会自动打开线上实验分流：环境仍关闭时启用按钮依旧禁用。
    const enableButton = findButton(wrapper, '按比例启用实验流量')
    expect((enableButton.element as HTMLButtonElement).disabled).toBe(true)
    expect(wrapper.find('[data-testid="traffic-global-off"]').exists()).toBe(true)
  })

  it('采纳确认取消时不调用后端、不改变当前路由', async () => {
    experimentsApi.getAdoptionState.mockResolvedValue(offlineAdoptionState({ adoptable: [adoptable()] }))
    messageBox.confirm.mockRejectedValue('cancel')
    setupExperimentMocks(adoptionExperiment())
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)
    await wrapper.find('[data-testid="adopt-winner"]').trigger('click')
    await flushPromises()

    expect(messageBox.confirm).toHaveBeenCalledTimes(1)
    expect(experimentsApi.adoptExperimentWinner).not.toHaveBeenCalled()
    expect(experimentsApi.getAdoptionState).toHaveBeenCalledTimes(1)
    expect(messages.success).not.toHaveBeenCalled()
    expect(messages.error).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="adoption-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="adoption-active-version"]').exists()).toBe(false)
  })

  it('采纳被后端拒绝时展示真实错误且不伪造当前默认版本', async () => {
    experimentsApi.getAdoptionState.mockResolvedValue(offlineAdoptionState({ adoptable: [adoptable()] }))
    messageBox.confirm.mockResolvedValue('confirm')
    experimentsApi.adoptExperimentWinner.mockRejectedValue({
      response: { data: { detail: '门禁未通过，禁止采纳为默认路由：pass_rate 不达标' } },
      message: 'Request failed with status code 409',
    })
    setupExperimentMocks(adoptionExperiment())
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)
    await wrapper.find('[data-testid="adopt-winner"]').trigger('click')
    await flushPromises()

    expect(experimentsApi.adoptExperimentWinner).toHaveBeenCalledWith(21, { confirm: true, variant_id: 1 })
    expect(messages.success).not.toHaveBeenCalled()
    expect(messages.error).toHaveBeenCalledTimes(1)
    const errorText = String(messages.error.mock.calls[0][0])
    expect(errorText).toContain('采纳为默认模型路由失败')
    expect(errorText).toContain('门禁未通过，禁止采纳为默认路由：pass_rate 不达标')
    expect(experimentsApi.getAdoptionState).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="adoption-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="adoption-active-version"]').exists()).toBe(false)
    expect((wrapper.find('[data-testid="adopt-winner"]').element as HTMLButtonElement).disabled).toBe(false)
  })

  it('一键回滚需确认，成功后展示后端恢复的上一版本并保留基线回滚入口', async () => {
    const activeV3 = adoptionRecord()
    const activeV2 = adoptionRecord({
      adoption_id: 2,
      version: 2,
      experiment_id: 20,
      experiment_name: '上一轮提示词实验',
      variant_id: 4,
      provider: 'mock',
      model: 'baseline-v1',
      prompt_version: 'v1',
      adopted_at: '2026-12-20T02:00:00Z',
      previous: { kind: 'baseline', provider: 'mock', model: 'original-default', scene: 'knowledge_qa' },
    })
    const initial = offlineAdoptionState({
      active: activeV3,
      rollback: { available: true, target: activeV2, target_kind: 'adoption' },
      history: [activeV3, { ...activeV2, status: 'superseded' }],
    })
    const updated = offlineAdoptionState({
      active: activeV2,
      rollback: { available: true, target: null, target_kind: 'baseline' },
      history: [{ ...activeV3, status: 'rolled_back', ended_at: '2026-12-24T10:00:00Z', ended_by: { id: 1, username: 'admin' } }, activeV2],
    })
    experimentsApi.getAdoptionState.mockResolvedValueOnce(initial).mockResolvedValueOnce(updated)
    experimentsApi.rollbackAdoption.mockResolvedValue({
      rolled_back: { ...activeV3, status: 'rolled_back', ended_at: '2026-12-24T10:00:00Z' },
      active: activeV2,
      rollback: { available: true, target: null, target_kind: 'baseline' },
      restored: { kind: 'adoption', adoption_id: 2, provider: 'mock', model: 'baseline-v1', scene: 'knowledge_qa' },
      message: '已回滚采纳版本 3，恢复为采纳版本 2',
    })
    messageBox.confirm.mockResolvedValue('confirm')
    const wrapper = mountPage(Experiments)
    await flushPromises()

    const rollbackButton = findButton(wrapper, '一键回滚默认路由')
    await rollbackButton.trigger('click')
    await flushPromises()

    expect(messageBox.confirm).toHaveBeenCalledTimes(1)
    const [message, title, options] = messageBox.confirm.mock.calls[0]
    expect(title).toBe('回滚默认模型路由')
    expect(message).toContain('版本 v3')
    expect(message).toContain('deepseek / deepseek-chat')
    expect(message).toContain('回滚到 版本 v2')
    expect(message).toContain('不会自动开始或停止线上实验流量')
    expect(options).toMatchObject({ type: 'warning', confirmButtonText: '确认回滚', cancelButtonText: '取消' })
    expect(experimentsApi.rollbackAdoption).toHaveBeenCalledTimes(1)
    expect(experimentsApi.adoptExperimentWinner).not.toHaveBeenCalled()
    expect(messages.success).toHaveBeenCalledWith('已回滚采纳版本 3，恢复为采纳版本 2')
    expect(messages.error).not.toHaveBeenCalled()
    expect(experimentsApi.getAdoptionState).toHaveBeenCalledTimes(2)

    expect(wrapper.find('[data-testid="adoption-active-version"]').text()).toBe('版本 v2')
    expect(wrapper.find('[data-testid="adoption-active-model"]').text()).toContain('mock / baseline-v1')
    expect(wrapper.find('[data-testid="adoption-active-source"]').text()).toContain('上一轮提示词实验')
    expect(wrapper.find('[data-testid="rollback-target"]').text()).toContain('采纳前的系统默认路由')
    expect(wrapper.find('[data-testid="rollback-target"]').text()).toContain('original-default')
    expect(findButton(wrapper, '一键回滚默认路由').exists()).toBe(true)
  })

  it('回滚被后端拒绝时展示错误并保留当前版本，不做乐观回滚', async () => {
    const activeV3 = adoptionRecord()
    const activeV2 = adoptionRecord({ adoption_id: 2, version: 2 })
    experimentsApi.getAdoptionState.mockResolvedValue(offlineAdoptionState({
      active: activeV3,
      rollback: { available: true, target: activeV2, target_kind: 'adoption' },
      history: [activeV3, activeV2],
    }))
    messageBox.confirm.mockResolvedValue('confirm')
    experimentsApi.rollbackAdoption.mockRejectedValue({
      response: { data: { detail: '没有可回滚的 active 采用版本' } },
      message: 'Request failed with status code 409',
    })
    const wrapper = mountPage(Experiments)
    await flushPromises()
    await findButton(wrapper, '一键回滚默认路由').trigger('click')
    await flushPromises()

    expect(experimentsApi.rollbackAdoption).toHaveBeenCalledTimes(1)
    expect(messages.success).not.toHaveBeenCalled()
    expect(messages.error).toHaveBeenCalledTimes(1)
    const errorText = String(messages.error.mock.calls[0][0])
    expect(errorText).toContain('回滚默认模型路由失败')
    expect(errorText).toContain('没有可回滚的 active 采用版本')
    expect(experimentsApi.getAdoptionState).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="adoption-active-version"]').text()).toBe('版本 v3')
    expect(wrapper.find('[data-testid="adoption-active-model"]').text()).toContain('deepseek / deepseek-chat')
    expect(findButton(wrapper, '一键回滚默认路由').exists()).toBe(true)
  })

  it('默认路由状态加载失败时显示错误与重试，恢复前不提供采纳入口', async () => {
    experimentsApi.getAdoptionState
      .mockRejectedValueOnce({ response: { data: { detail: '采纳服务暂不可用' } }, message: 'timeout' })
      .mockResolvedValueOnce(offlineAdoptionState({ adoptable: [adoptable()] }))
    setupExperimentMocks(adoptionExperiment())
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)

    const errorBox = wrapper.find('[data-testid="adoption-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('加载默认模型路由状态失败')
    expect(errorBox.text()).toContain('采纳服务暂不可用')
    expect(wrapper.find('[data-testid="traffic-global-off"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="adoption-active-version"]').exists()).toBe(false)
    const adoptButton = wrapper.find('[data-testid="adopt-winner"]')
    expect((adoptButton.element as HTMLButtonElement).disabled).toBe(true)
    expect(wrapper.findAll('button').some(item => item.text().includes('一键回滚默认路由'))).toBe(false)

    await wrapper.find('[data-testid="adoption-retry"]').trigger('click')
    await flushPromises()
    expect(experimentsApi.getAdoptionState).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="adoption-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="adoption-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="traffic-global-off"]').exists()).toBe(true)
    const adoptAfterRetry = wrapper.find('[data-testid="adopt-winner"]')
    expect((adoptAfterRetry.element as HTMLButtonElement).disabled).toBe(false)
  })

  it('采纳后刷新路由状态失败时保留已成功的后端响应并展示过期警告，不谎报采纳失败', async () => {
    experimentsApi.getAdoptionState
      .mockResolvedValueOnce(offlineAdoptionState({ adoptable: [adoptable()] }))
      .mockRejectedValueOnce({ response: { data: { detail: '刷新接口超时' } }, message: 'timeout' })
    const newActive = adoptionRecord({
      adoption_id: 4,
      version: 4,
      adopted_at: '2026-12-24T09:00:00Z',
      note: null,
    })
    experimentsApi.adoptExperimentWinner.mockResolvedValue({
      adoption: newActive,
      active: newActive,
      unchanged: false,
      message: '已采纳实验 21 的胜者 deepseek/deepseek-chat 为默认模型路由（版本 4）',
    })
    messageBox.confirm.mockResolvedValue('confirm')
    setupExperimentMocks(adoptionExperiment())
    const wrapper = mountPage(Experiments)
    await openExperimentDetail(wrapper)
    await wrapper.find('[data-testid="adopt-winner"]').trigger('click')
    await flushPromises()

    expect(messages.success).toHaveBeenCalledWith('已采纳实验 21 的胜者 deepseek/deepseek-chat 为默认模型路由（版本 4）')
    expect(messages.error).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="adoption-active-version"]').text()).toBe('版本 v4')
    const stale = wrapper.find('[data-testid="adoption-stale"]')
    expect(stale.exists()).toBe(true)
    expect(stale.text()).toContain('刷新接口超时')
    expect(stale.text()).toContain('下方为上次成功加载的信息')
    expect((wrapper.find('[data-testid="adopt-winner"]').element as HTMLButtonElement).disabled).toBe(true)
  })
})
