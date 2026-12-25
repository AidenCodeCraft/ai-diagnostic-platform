import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import {
  defineComponent, Fragment, h, inject, provide,
  type InjectionKey, type VNode,
} from 'vue'

const feedbackApi = vi.hoisted(() => ({
  listReviewItems: vi.fn(),
  getReviewItem: vi.fn(),
  updateReviewItem: vi.fn(),
  listKnowledgePaths: vi.fn(),
  checkApproval: vi.fn(),
  approveReviewItem: vi.fn(),
  rejectReviewItem: vi.fn(),
  batchReviewItems: vi.fn(),
}))

const ops = vi.hoisted(() => ({
  getFeedbackClusters: vi.fn(),
  updateFeedbackWorkflow: vi.fn(),
  createGoldenSampleFromFeedback: vi.fn(),
  listFeedbackAssignees: vi.fn(),
}))

const routeState = vi.hoisted(() => ({ query: {} as Record<string, any> }))
const routerPush = vi.hoisted(() => vi.fn())
const knowledgeApiMock = vi.hoisted(() => ({
  getKnowledgeIndex: vi.fn(),
  retryKnowledgeIndex: vi.fn(),
}))

const messages = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  info: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('@/api/feedback', () => feedbackApi)
vi.mock('@/api/feedbackOps', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/feedbackOps')>()
  return { ...actual, ...ops }
})
vi.mock('element-plus', () => ({ ElMessage: messages }))
vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ push: routerPush }),
}))
vi.mock('@/api/knowledge', () => knowledgeApiMock)

import Audit from '@/views/admin/Audit.vue'

// ── 轻量 Element Plus 交互替身（只实现页面实际依赖的 v-model / command / slot 行为） ──

type DropdownHandler = (command: string) => void
const DROPDOWN_COMMAND: InjectionKey<DropdownHandler> = Symbol('admin-test-dropdown')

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
        props.size ? `el-button--${props.size}` : '',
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
  props: { label: String, value: { type: [String, Number, Boolean], default: undefined }, disabled: Boolean },
  setup(_, { slots }) {
    return () => h('div', { class: 'el-option' }, slots.default?.())
  },
})

const SelectStub = defineComponent({
  name: 'ElSelectStub',
  inheritAttrs: false,
  props: {
    modelValue: { type: [String, Number, Boolean] as any, default: undefined },
    placeholder: String,
    disabled: Boolean,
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
        h('option', { value: '' }, props.placeholder || '请选择'),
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
  emits: ['update:modelValue', 'clear'],
  setup(props, { slots, attrs, emit }) {
    return () => {
      const tag = props.type === 'textarea' ? 'textarea' : 'input'
      const domAttrs: Record<string, any> = {
        ...attrs,
        class: ['el-input', (attrs as any).class],
        value: props.modelValue ?? '',
        placeholder: props.placeholder,
        onInput: (event: Event) => emit('update:modelValue', (event.target as HTMLInputElement).value),
      }
      if (tag === 'input') domAttrs.type = props.type || 'text'
      // 保留默认插槽（如搜索前缀）以覆盖模板里带 slot 的输入框
      if (slots.default) return h('span', { class: 'el-input-wrapper' }, [h(tag, domAttrs), slots.default()])
      return h(tag, domAttrs)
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
    step: Number,
    precision: Number,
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

const DialogStub = defineComponent({
  name: 'ElDialogStub',
  inheritAttrs: false,
  props: { modelValue: Boolean, title: { type: String, default: '' } },
  emits: ['update:modelValue'],
  setup(props, { slots, attrs }) {
    return () => props.modelValue
      ? h('div', {
        ...attrs,
        role: 'dialog',
        'aria-label': props.title,
        'data-title': props.title,
        class: ['el-dialog', (attrs as any).class],
      }, [
        h('div', { class: 'el-dialog__body' }, slots.default?.()),
        slots.footer ? h('div', { class: 'el-dialog__footer' }, slots.footer()) : null,
      ])
      : null
  },
})

const DropdownItemStub = defineComponent({
  name: 'ElDropdownItemStub',
  inheritAttrs: false,
  props: { command: { type: String, default: '' }, disabled: Boolean },
  setup(props, { slots }) {
    const dispatch = inject(DROPDOWN_COMMAND, () => {})
    return () => h('button', {
      type: 'button',
      class: ['el-dropdown-item', props.disabled ? 'is-disabled' : ''],
      disabled: props.disabled,
      'data-command': props.command,
      onClick: () => {
        if (!props.disabled) dispatch(props.command)
      },
    }, slots.default?.())
  },
})

const DropdownMenuStub = defineComponent({
  name: 'ElDropdownMenuStub',
  setup(_, { slots }) {
    return () => h('div', { class: 'el-dropdown-menu' }, slots.default?.())
  },
})

const DropdownStub = defineComponent({
  name: 'ElDropdownStub',
  emits: ['command'],
  setup(_, { slots, emit }) {
    provide(DROPDOWN_COMMAND, command => emit('command', command))
    return () => h('div', { class: 'el-dropdown' }, [
      slots.default?.(),
      h('div', { class: 'el-dropdown-menu-wrap' }, slots.dropdown?.()),
    ])
  },
})

const TableColumnStub = defineComponent({
  name: 'ElTableColumnStub',
  props: {
    label: String,
    prop: String,
    width: [String, Number],
    type: String,
    reserveSelection: Boolean,
    showOverflowTooltip: Boolean,
  },
  setup: () => () => null,
})

const TableStub = defineComponent({
  name: 'ElTableStub',
  props: {
    data: { type: Array as () => any[], default: () => [] },
    rowKey: { type: String, default: 'id' },
  },
  setup(props, { slots }) {
    return () => {
      const columns = (slots.default?.() ?? []).filter(
        node => (node.type as any)?.name === 'ElTableColumnStub' && Boolean(node.props),
      )
      const rows = props.data.map((row, rowIndex) => h('div', {
        class: 'audit-row',
        key: String(row[props.rowKey] ?? rowIndex),
        'data-row-id': row.id,
      }, [
        ...columns.map((column, columnIndex) => {
          const scoped = (column.children as any)?.default
          if (typeof scoped === 'function') {
            const rendered = scoped({ row, $index: rowIndex })
            return h('div', { class: 'stub-cell', key: columnIndex }, Array.isArray(rendered) ? rendered : [rendered])
          }
          const prop = column.props?.prop
          const value = prop ? row[prop] : ''
          return h('div', { class: 'stub-cell', key: columnIndex }, value === null || value === undefined ? '' : String(value))
        }),
      ]))
      return h('div', { class: 'el-table', 'data-row-key': props.rowKey }, rows)
    }
  },
})

const FormStub = defineComponent({
  name: 'ElFormStub',
  props: { labelWidth: String, model: Object },
  setup(_, { slots }) {
    return () => h('form', { class: 'el-form' }, slots.default?.())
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
  name: 'AdminDetailDrawerStub',
  inheritAttrs: false,
  props: {
    modelValue: Boolean,
    title: String,
    subtitle: String,
    loading: Boolean,
    chatLayout: Boolean,
    storageKey: String,
  },
  emits: ['update:modelValue', 'closed'],
  setup(props, { slots }) {
    return () => props.modelValue
      ? h('aside', { class: 'admin-detail-drawer', 'data-title': props.title }, slots.default?.())
      : null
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
  'el-dialog': DialogStub,
  'el-dropdown': DropdownStub,
  'el-dropdown-menu': DropdownMenuStub,
  'el-dropdown-item': DropdownItemStub,
  'el-form': FormStub,
  'el-form-item': FormItemStub,
  'el-tree': VoidStub,
  'el-icon': VoidStub,
  AdminDetailDrawer: DrawerStub,
  Search: VoidStub,
}

// ── Fixtures（形状对齐并发后端接口契约） ──────────────────────────────

const clusterFixture = {
  window_days: 30,
  since: '2026-11-23T00:00:00Z',
  total: 12,
  negative_total: 12,
  clusters: [
    { type_code: 'analysis_error', type_label: '分析错误', count: 8, pending: 2, approved: 4, rejected: 2, open: 3, closed: 5, impact_messages: 6, affected_messages: 17, impact_message_count: 9, message_count: 99 },
    { type_code: 'missing_step', type_label: '步骤遗漏', count: 4, pending: 1, approved: 2, rejected: 1, open: 2, closed: 2, affected_messages: 11, message_count: 88 },
  ],
  by_model: [{ model: 'deepseek-chat', count: 9, pending: 3 }],
  by_process_status: [
    { status: 'open', count: 3 },
    { status: 'triaged', count: 1 },
    { status: 'planned', count: 2 },
    { status: 'verifying', count: 2 },
    { status: 'closed', count: 4 },
  ],
  aging: [
    { key: '0-1d', label: '0-1天', count: 3 },
    { key: '1-3d', label: '1-3天', count: 3 },
    { key: '3-7d', label: '3-7天', count: 2 },
    { key: '7d+', label: '7天+', count: 4 },
  ],
  golden_linked: 3,
}

function makeRows(): any[] {
  return [
    {
      id: 'fb-1',
      type_code: 'analysis_error',
      type_label: '分析错误',
      title: '风扇异常',
      username: 'tester',
      status: 'pending',
      status_label: '待审核',
      kind: 'not_helpful',
      created_at: '2026-12-21T08:00:00Z',
      question: '风扇一直转怎么办？',
      answer_excerpt: '旧回答',
      // 后端审核列表历史 source 仍为 feedback，真实来源在 feedback_source。
      source: 'feedback',
      feedback_source: 'answer',
      is_active: true,
      model: 'deepseek-chat',
      answer_version: 2,
      receipt_no: 'RCPT-0001',
      process_status: 'verifying',
      assigned_to: 7,
      resolution_type: 'knowledge_updated',
      resolution_note: '已更新知识说明',
      golden_sample_id: null,
      golden_sample_status: null,
      resolved_at: null,
      age_days: 5,
    },
    {
      id: 'fb-2',
      type_code: 'missing_step',
      type_label: '步骤遗漏',
      title: '历史反馈',
      username: 'legacy',
      status: 'approved',
      status_label: '已通过',
      kind: 'not_helpful',
      created_at: '2026-12-18T08:00:00Z',
      question: '历史问题',
      source: 'feedback',
      feedback_source: 'platform',
      is_active: true,
      model: null,
      answer_version: null,
      receipt_no: null,
      process_status: 'closed',
      assigned_to: null,
      resolution_type: 'regression_passed',
      resolution_note: '回归通过',
      golden_sample_id: 41,
      golden_sample_status: 'approved',
      resolved_at: '2026-12-20T08:00:00Z',
      age_days: 2,
    },
  ]
}

let masterRows: any[] = []
let wrappers: VueWrapper<any>[] = []

function mountAudit() {
  const wrapper = mount(Audit, {
    global: {
      stubs,
      directives: { loading: () => {} },
    },
  })
  wrappers.push(wrapper)
  return wrapper
}

function rowOf(wrapper: VueWrapper<any>, id: string) {
  return wrapper.find(`.audit-row[data-row-id="${id}"]`)
}

async function openDetail(wrapper: VueWrapper<any>, id: string) {
  await rowOf(wrapper, id).find('.cell-link').trigger('click')
  await flushPromises()
}

beforeEach(() => {
  masterRows = makeRows()
  routeState.query = {}
  routerPush.mockReset()
  knowledgeApiMock.getKnowledgeIndex.mockReset()
  knowledgeApiMock.retryKnowledgeIndex.mockReset()
  feedbackApi.listReviewItems.mockImplementation(async () => ({
    items: masterRows.map(row => ({ ...row })),
    total: masterRows.length,
    type_options: [
      { code: 'analysis_error', label: '分析错误' },
      { code: 'missing_step', label: '步骤遗漏' },
    ],
    snapshot_at: '2026-12-23T08:00:00Z',
  }))
  feedbackApi.getReviewItem.mockImplementation(async (id: string) => ({
    ...(masterRows.find(row => row.id === id) || {}),
  }))
  feedbackApi.listKnowledgePaths.mockResolvedValue({ tree: [] })
  ops.getFeedbackClusters.mockResolvedValue(clusterFixture)
  ops.updateFeedbackWorkflow.mockResolvedValue({ ok: true })
  ops.createGoldenSampleFromFeedback.mockResolvedValue({ ok: true, created: true })
  ops.listFeedbackAssignees.mockResolvedValue({
    items: [
      {
        id: 9, username: 'engineer9', display_name: '工程师九', role: 'engineer',
        role_label: '工程师', open_feedback_count: 2,
      },
    ],
    total: 1,
  })
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
  vi.clearAllMocks()
})

describe('用户反馈审核页：反馈聚类与处置时效', () => {
  it('渲染四项摘要、类型聚类、模型/流程/时效分布，并支持时间范围与聚类快速筛选', async () => {
    const wrapper = mountAudit()
    await flushPromises()

    expect(ops.getFeedbackClusters).toHaveBeenCalledWith({ days: 30, source: 'answer' })

    const negative = wrapper.find('[data-testid="summary-negative"]')
    expect(negative.find('.summary-value').text()).toBe('12')
    expect(negative.text()).toContain('窗口负反馈数')
    expect(negative.text()).toContain('不是全部审核记录数')

    const pendingClosure = wrapper.find('[data-testid="summary-pending-closure"]')
    expect(pendingClosure.find('.summary-value').text()).toBe('8')
    expect(pendingClosure.text()).toContain('待闭环（未关闭）')
    expect(pendingClosure.text()).toContain('不是待审核数')

    const golden = wrapper.find('[data-testid="summary-golden"]')
    expect(golden.find('.summary-value').text()).toBe('3')
    expect(golden.text()).toContain('不代表样本已通过回归')

    const sla = wrapper.find('[data-testid="summary-sla"]')
    expect(sla.find('.summary-value').text()).toBe('6')
    expect(sla.text()).toContain('不是工单总数')

    const analysisCluster = wrapper.find('.cluster-item[data-type-code="analysis_error"]')
    expect(analysisCluster.exists()).toBe(true)
    expect(analysisCluster.text()).toContain('分析错误')
    expect(analysisCluster.text()).toContain('8 条')
    expect(analysisCluster.text()).toContain('待审核 2')
    expect(analysisCluster.text()).toContain('待闭环 3')
    expect(analysisCluster.text()).toContain('已关闭 5')
    expect(analysisCluster.text()).toContain('影响消息 6')
    expect(analysisCluster.text()).not.toContain('影响消息 17')
    expect(wrapper.find('.cluster-item[data-type-code="missing_step"]').text()).toContain('影响消息 11')

    const modelRow = wrapper.find('.model-row[data-model="deepseek-chat"]')
    expect(modelRow.exists()).toBe(true)
    expect(modelRow.text()).toContain('deepseek-chat')
    expect(modelRow.text()).toContain('9')
    expect(modelRow.text()).toContain('待审核 3')
    expect(modelRow.text()).toContain('影响消息 —')
    expect(modelRow.text()).not.toContain('影响消息 9')

    const verifying = wrapper.find('.process-dist-item[data-process-status="verifying"]')
    expect(verifying.exists()).toBe(true)
    expect(verifying.text()).toContain('验证中')
    expect(verifying.text()).toContain('2')

    const slaAging = wrapper.find('.aging-item[data-aging-key="3-7d"]')
    expect(slaAging.exists()).toBe(true)
    expect(slaAging.classes()).toContain('overdue')
    expect(slaAging.text()).toContain('2')

    // 点击聚类：列表回到第 1 页并带上 type_code 过滤
    await analysisCluster.trigger('click')
    await flushPromises()
    expect(feedbackApi.listReviewItems).toHaveBeenLastCalledWith(
      expect.objectContaining({ page: 1, type_code: 'analysis_error' }),
    )
    expect(wrapper.find('.cluster-item[data-type-code="analysis_error"]').classes()).toContain('active')

    // 再次点击同一聚类：清除类型过滤
    await wrapper.find('.cluster-item[data-type-code="analysis_error"]').trigger('click')
    await flushPromises()
    const listCallsAfterClear = feedbackApi.listReviewItems.mock.calls
    const afterClear = listCallsAfterClear[listCallsAfterClear.length - 1][0]
    expect(afterClear.type_code).toBeUndefined()
    expect(afterClear.page).toBe(1)

    // 切换统计窗口只影响聚类接口，不重拉审核列表
    const listCallsBefore = feedbackApi.listReviewItems.mock.calls.length
    await wrapper.find('.range-btn[data-days="7"]').trigger('click')
    await flushPromises()
    expect(ops.getFeedbackClusters).toHaveBeenLastCalledWith({ days: 7, source: 'answer' })
    expect(wrapper.find('.range-btn[data-days="7"]').classes()).toContain('active')
    expect(feedbackApi.listReviewItems.mock.calls.length).toBe(listCallsBefore)
  })

  it('聚类接口失败时显示不可用与重试，但不阻断审核列表；重试成功后恢复展示', async () => {
    ops.getFeedbackClusters.mockRejectedValueOnce(new Error('聚类服务维护中'))
    const wrapper = mountAudit()
    await flushPromises()

    const unavailable = wrapper.find('.ops-unavailable')
    expect(unavailable.exists()).toBe(true)
    expect(unavailable.text()).toContain('聚类数据暂不可用')
    expect(unavailable.text()).toContain('聚类服务维护中')
    expect(rowOf(wrapper, 'fb-1').text()).toContain('风扇异常')
    expect(rowOf(wrapper, 'fb-1').text()).toContain('验证中')

    const retry = unavailable.findAll('button').find(btn => btn.text().includes('重试'))
    expect(retry).toBeTruthy()
    await retry!.trigger('click')
    await flushPromises()

    expect(ops.getFeedbackClusters).toHaveBeenCalledTimes(2)
    expect(wrapper.find('.ops-unavailable').exists()).toBe(false)
    expect(wrapper.find('[data-testid="summary-negative"] .summary-value').text()).toBe('12')
  })
})

describe('用户反馈审核页：证据链与状态独立', () => {
  it('列表与详情展示回答模型、版本、回执、来源、知识入库状态与问题处理状态；已关联样本不可重复转换', async () => {
    const wrapper = mountAudit()
    await flushPromises()

    const first = rowOf(wrapper, 'fb-1')
    expect(first.text()).toContain('deepseek-chat')
    expect(first.text()).toContain('v2')
    expect(first.text()).toContain('RCPT-0001')
    expect(first.text()).toContain('回答反馈（answer）')
    expect(first.find('.status-stack').text()).toContain('待审核')
    expect(first.find('.status-stack').text()).toContain('验证中')
    expect(first.find('.evidence-cell').attributes('title')).toContain('问题处理：验证中')
    expect(first.find('[data-command="workflow"]').text()).toContain('处置')
    expect(first.find('[data-command="golden"]').exists()).toBe(true)

    const legacy = rowOf(wrapper, 'fb-2')
    expect(legacy.text()).toContain('—（旧记录）')
    expect(legacy.text()).toContain('平台反馈（platform）')
    expect(legacy.text()).not.toContain('来源 platform')
    expect(legacy.find('.evidence-cell').attributes('title')).toContain('来源：平台反馈（platform）')
    expect(legacy.find('.status-stack').text()).toContain('知识入库：通过')
    expect(legacy.find('.status-stack').text()).toContain('已关闭')
    const linked = legacy.find('[data-command="linked-sample"]')
    expect(linked.exists()).toBe(true)
    expect(linked.attributes('disabled')).toBeDefined()
    expect(linked.text()).toContain('已关联样本 #41')
    expect(legacy.find('[data-command="golden"]').exists()).toBe(false)

    await openDetail(wrapper, 'fb-1')
    expect(feedbackApi.getReviewItem).toHaveBeenCalledWith('fb-1')
    const drawer = wrapper.find('.admin-detail-drawer')
    expect(drawer.exists()).toBe(true)
    const text = drawer.text()
    expect(text).toContain('回答模型')
    expect(text).toContain('deepseek-chat')
    expect(text).toContain('回答版本')
    expect(text).toContain('v2')
    expect(text).toContain('回执编号')
    expect(text).toContain('RCPT-0001')
    expect(text).toContain('回答反馈（answer）')
    expect(text).toContain('验证中')
    expect(text).toContain('用户 #7')
    expect(text).toContain('已更新知识说明')
    expect(drawer.find('.detail-actions').text()).toContain('处置')
    expect(drawer.find('.detail-actions').text()).toContain('转黄金样本')
  })
})

describe('用户反馈审核页：处置工作流', () => {
  it('保存处置时提交 PATCH 载荷，成功后同步列表与已打开详情，并刷新聚类', async () => {
    ops.updateFeedbackWorkflow.mockResolvedValueOnce({
      ok: true,
      feedback: {
        id: 'fb-1',
        process_status: 'planned',
        assigned_to: 9,
        resolution_type: 'model_updated',
        resolution_note: '已安排模型侧改进',
      },
    })

    const wrapper = mountAudit()
    await flushPromises()
    await openDetail(wrapper, 'fb-1')

    await rowOf(wrapper, 'fb-1').find('[data-command="workflow"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="处置反馈"]')
    expect(dialog.exists()).toBe(true)
    await flushPromises()

    const statusSelect = dialog.find('[data-testid="workflow-status"]')
    expect((statusSelect.element as HTMLSelectElement).value).toBe('verifying')
    const closedOption = statusSelect.findAll('option').find(opt => opt.text().includes('已关闭'))
    expect(closedOption).toBeTruthy()
    expect((closedOption!.element as HTMLOptionElement).disabled).toBe(false)
    expect(dialog.find('[data-testid="closed-needs-golden"]').exists()).toBe(false)
    const manualHint = dialog.find('[data-testid="manual-close-hint"]')
    expect(manualHint.exists()).toBe(true)
    expect(manualHint.text()).toContain('处置类型')
    expect(manualHint.text()).toContain('处置说明')
    expect(manualHint.text()).toContain('回归证据校验')

    await statusSelect.setValue('planned')
    expect(dialog.find('[data-testid="closed-needs-golden"]').exists()).toBe(false)
    const assigneeSelect = dialog.find('[data-testid="workflow-assignee"]')
    expect(assigneeSelect.text()).toContain('工程师九')
    expect(assigneeSelect.text()).toContain('工程师')
    expect(assigneeSelect.text()).toContain('待办 2')
    await assigneeSelect.setValue('9')
    await dialog.find('[data-testid="workflow-resolution-type"]').setValue('model_updated')
    await dialog.find('[data-testid="workflow-note"]').setValue('  已安排模型侧改进  ')
    await dialog.find('[data-testid="workflow-submit"]').trigger('click')
    await flushPromises()

    expect(ops.updateFeedbackWorkflow).toHaveBeenCalledTimes(1)
    expect(ops.updateFeedbackWorkflow).toHaveBeenCalledWith('fb-1', {
      process_status: 'planned',
      assigned_to: 9,
      resolution_type: 'model_updated',
      resolution_note: '已安排模型侧改进',
    })
    expect(wrapper.find('.el-dialog[data-title="处置反馈"]').exists()).toBe(false)
    expect(ops.getFeedbackClusters).toHaveBeenCalledTimes(2)
    expect(messages.success).toHaveBeenCalled()

    const updatedRow = rowOf(wrapper, 'fb-1')
    expect(updatedRow.find('.status-stack').text()).toContain('待审核')
    expect(updatedRow.find('.status-stack').text()).toContain('处理中')
    const drawer = wrapper.find('.admin-detail-drawer')
    expect(drawer.exists()).toBe(true)
    expect(drawer.text()).toContain('处理中')
    expect(drawer.text()).toContain('用户 #9')
    expect(drawer.text()).toContain('模型已更新')
    expect(drawer.text()).toContain('已安排模型侧改进')
  })

  it('处置保存失败时保留弹窗、已填内容与后端错误，不更新行', async () => {
    ops.updateFeedbackWorkflow.mockRejectedValueOnce({
      response: { data: { detail: '负责人不存在，请选择有效用户' } },
    })

    const wrapper = mountAudit()
    await flushPromises()
    await rowOf(wrapper, 'fb-1').find('[data-command="workflow"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="处置反馈"]')
    await dialog.find('[data-testid="workflow-status"]').setValue('ignored')
    await dialog.find('[data-testid="workflow-note"]').setValue('重复问题，暂不处理')
    await dialog.find('[data-testid="workflow-submit"]').trigger('click')
    await flushPromises()

    const stillOpen = wrapper.find('.el-dialog[data-title="处置反馈"]')
    expect(stillOpen.exists()).toBe(true)
    expect(stillOpen.find('.dialog-error').text()).toContain('负责人不存在')
    expect((stillOpen.find('[data-testid="workflow-status"]').element as HTMLSelectElement).value).toBe('ignored')
    expect((stillOpen.find('[data-testid="workflow-note"]').element as HTMLTextAreaElement).value).toBe('重复问题，暂不处理')
    expect(messages.error).toHaveBeenCalled()
    expect(messages.success).not.toHaveBeenCalled()
    expect(rowOf(wrapper, 'fb-1').find('.status-stack').text()).toContain('验证中')
    expect(ops.getFeedbackClusters).toHaveBeenCalledTimes(1)
  })

  it('人工关闭：未关联黄金样本且无回归证据也可选择 closed，提交人工处置类型与说明成功', async () => {
    masterRows[0] = {
      ...masterRows[0],
      process_status: 'verifying',
      resolution_type: null,
      resolution_note: null,
      golden_sample_id: null,
      golden_sample_status: null,
      regression_evidence: null,
    }
    ops.updateFeedbackWorkflow.mockResolvedValueOnce({
      ok: true,
      feedback: {
        id: 'fb-1',
        process_status: 'closed',
        assigned_to: 7,
        resolution_type: 'product_fix',
        resolution_note: '已修复产品缺陷并发布',
        regression_evidence: null,
        resolved_at: '2026-12-25T02:00:00Z',
      },
    })

    const wrapper = mountAudit()
    await flushPromises()
    await openDetail(wrapper, 'fb-1')
    await rowOf(wrapper, 'fb-1').find('[data-command="workflow"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="处置反馈"]')
    const statusSelect = dialog.find('[data-testid="workflow-status"]')
    const closedOption = statusSelect.findAll('option').find(opt => opt.text().includes('已关闭'))!
    expect((closedOption.element as HTMLOptionElement).disabled).toBe(false)

    // 进入 closed 不自动填 regression_passed，保持原有空处置类型；也不因缺少黄金样本而禁用
    await statusSelect.setValue('closed')
    expect((dialog.find('[data-testid="workflow-resolution-type"]').element as HTMLSelectElement).value).toBe('')
    expect(dialog.find('[data-testid="closed-needs-golden"]').exists()).toBe(false)
    expect(ops.updateFeedbackWorkflow).not.toHaveBeenCalled()

    // 缺处置类型拦截
    await dialog.find('[data-testid="workflow-submit"]').trigger('click')
    await flushPromises()
    expect(ops.updateFeedbackWorkflow).not.toHaveBeenCalled()
    expect(dialog.find('.dialog-error').text()).toContain('处置类型')
    expect(dialog.exists()).toBe(true)

    // 人工处置类型必须填写处置说明
    await dialog.find('[data-testid="workflow-resolution-type"]').setValue('product_fix')
    await dialog.find('[data-testid="workflow-submit"]').trigger('click')
    await flushPromises()
    expect(ops.updateFeedbackWorkflow).not.toHaveBeenCalled()
    expect(dialog.find('.dialog-error').text()).toContain('处置说明')

    // 填写说明后允许人工关闭提交（无黄金样本、无回归证据）
    await dialog.find('[data-testid="workflow-note"]').setValue('  已修复产品缺陷并发布  ')
    await dialog.find('[data-testid="workflow-submit"]').trigger('click')
    await flushPromises()

    expect(ops.updateFeedbackWorkflow).toHaveBeenCalledTimes(1)
    expect(ops.updateFeedbackWorkflow).toHaveBeenCalledWith('fb-1', {
      process_status: 'closed',
      assigned_to: 7,
      resolution_type: 'product_fix',
      resolution_note: '已修复产品缺陷并发布',
    })
    expect(wrapper.find('.el-dialog[data-title="处置反馈"]').exists()).toBe(false)
    expect(messages.success).toHaveBeenCalled()
    const drawer = wrapper.find('.admin-detail-drawer')
    expect(drawer.text()).toContain('产品缺陷修复')
    expect(drawer.text()).toContain('已修复产品缺陷并发布')
    expect(drawer.find('[data-testid="regression-evidence-card"]').exists()).toBe(false)
    expect(rowOf(wrapper, 'fb-1').find('.status-stack').text()).toContain('已关闭')
    expect(ops.getFeedbackClusters).toHaveBeenCalledTimes(2)
  })

  it('关闭不自动填 regression_passed；选择回归通过被后端 409 拒绝时保留表单并展示错误', async () => {
    masterRows[0] = {
      ...masterRows[0],
      process_status: 'verifying',
      resolution_type: null,
      resolution_note: null,
      golden_sample_id: 41,
      golden_sample_status: 'approved',
      regression_evidence: null,
    }
    ops.updateFeedbackWorkflow.mockRejectedValueOnce({
      response: { status: 409, data: { detail: '缺少逐样本回归证据：关联黄金样本须已通过审核，最新回归须整体通过' } },
    })

    const wrapper = mountAudit()
    await flushPromises()
    await openDetail(wrapper, 'fb-1')
    await rowOf(wrapper, 'fb-1').find('[data-command="workflow"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="处置反馈"]')
    await dialog.find('[data-testid="workflow-status"]').setValue('closed')
    expect((dialog.find('[data-testid="workflow-resolution-type"]').element as HTMLSelectElement).value).toBe('')
    expect(dialog.find('[data-testid="regression-evidence-hint"]').exists()).toBe(false)

    // regression_passed 保持可选，但标注需通过逐样本回归证据校验
    await dialog.find('[data-testid="workflow-resolution-type"]').setValue('regression_passed')
    const hint = dialog.find('[data-testid="regression-evidence-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('证据校验')
    expect(hint.text()).toContain('仅确定性重放')
    expect(hint.text()).toContain('不代表原回答模型已验证')

    await dialog.find('[data-testid="workflow-submit"]').trigger('click')
    await flushPromises()

    expect(ops.updateFeedbackWorkflow).toHaveBeenCalledTimes(1)
    expect(ops.updateFeedbackWorkflow).toHaveBeenCalledWith('fb-1', {
      process_status: 'closed',
      assigned_to: 7,
      resolution_type: 'regression_passed',
      resolution_note: null,
    })
    const stillOpen = wrapper.find('.el-dialog[data-title="处置反馈"]')
    expect(stillOpen.exists()).toBe(true)
    expect(stillOpen.find('.dialog-error').text()).toContain('缺少逐样本回归证据')
    expect((stillOpen.find('[data-testid="workflow-status"]').element as HTMLSelectElement).value).toBe('closed')
    expect((stillOpen.find('[data-testid="workflow-resolution-type"]').element as HTMLSelectElement).value)
      .toBe('regression_passed')
    expect(messages.error).toHaveBeenCalled()
    expect(messages.success).not.toHaveBeenCalled()
    expect(rowOf(wrapper, 'fb-1').find('.status-stack').text()).toContain('验证中')
    expect(ops.getFeedbackClusters).toHaveBeenCalledTimes(1)
  })

  it('暂不处理仍必须填写处置说明', async () => {
    const wrapper = mountAudit()
    await flushPromises()
    await rowOf(wrapper, 'fb-1').find('[data-command="workflow"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="处置反馈"]')
    await dialog.find('[data-testid="workflow-status"]').setValue('ignored')
    await dialog.find('[data-testid="workflow-note"]').setValue('   ')
    await dialog.find('[data-testid="workflow-submit"]').trigger('click')
    await flushPromises()
    expect(ops.updateFeedbackWorkflow).not.toHaveBeenCalled()
    expect(dialog.find('.dialog-error').text()).toContain('暂不处理')
  })

  it('人工关闭响应携带有效 regression_evidence 时同步更新详情并显示可选关联证据卡', async () => {
    const evidence = {
      run_id: 'run-1',
      sample_id: 41,
      sample_version: 2,
      scope: 'sample_level',
      tested_config: { provider: 'deepseek', model: 'deepseek-chat', replay_mode: 'deterministic' },
      original_answer_config_verified: false,
    }
    masterRows[0] = {
      ...masterRows[0],
      process_status: 'verifying',
      resolution_type: null,
      resolution_note: null,
      golden_sample_id: 41,
      golden_sample_status: 'approved',
      regression_evidence: null,
    }
    ops.updateFeedbackWorkflow.mockResolvedValueOnce({
      ok: true,
      feedback: {
        id: 'fb-1',
        process_status: 'closed',
        assigned_to: 7,
        resolution_type: 'model_updated',
        resolution_note: '模型侧已更新',
        regression_evidence: evidence,
      },
    })

    const wrapper = mountAudit()
    await flushPromises()
    await openDetail(wrapper, 'fb-1')
    expect(wrapper.find('.admin-detail-drawer [data-testid="regression-evidence-card"]').exists()).toBe(false)

    await rowOf(wrapper, 'fb-1').find('[data-command="workflow"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="处置反馈"]')
    await dialog.find('[data-testid="workflow-status"]').setValue('closed')
    await dialog.find('[data-testid="workflow-resolution-type"]').setValue('model_updated')
    await dialog.find('[data-testid="workflow-note"]').setValue('模型侧已更新')
    await dialog.find('[data-testid="workflow-submit"]').trigger('click')
    await flushPromises()

    expect(ops.updateFeedbackWorkflow).toHaveBeenCalledWith('fb-1', {
      process_status: 'closed',
      assigned_to: 7,
      resolution_type: 'model_updated',
      resolution_note: '模型侧已更新',
    })
    const card = wrapper.find('.admin-detail-drawer [data-testid="regression-evidence-card"]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('可选关联证据')
    expect(card.text()).toContain('仅确定性重放')
    expect(card.text()).toContain('不代表原回答模型已验证')
    expect(card.text()).toContain('deepseek-chat')
  })
})

describe('用户反馈审核页：转黄金样本', () => {
  it('期望答案默认为空并可留空提交，成功后同步列表与详情为已关联样本', async () => {
    ops.createGoldenSampleFromFeedback.mockResolvedValueOnce({
      ok: true,
      created: true,
      sample: {
        id: 77,
        question: '风扇一直转怎么办？',
        status: 'draft',
        sample_version: 1,
        source_type: 'feedback',
        source_feedback_id: 1,
      },
      feedback: {
        id: 'fb-1', golden_sample_id: 77, process_status: 'planned', golden_sample_status: 'draft',
        resolution_type: 'golden_sample_created',
      },
    })

    const wrapper = mountAudit()
    await flushPromises()
    await openDetail(wrapper, 'fb-1')
    await rowOf(wrapper, 'fb-1').find('[data-command="golden"]').trigger('click')

    const dialog = wrapper.find('.el-dialog[data-title="转黄金样本"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('勿直接复制原错误回答')
    const expected = dialog.find('[data-testid="golden-expected-answer"]')
    expect((expected.element as HTMLTextAreaElement).value).toBe('')

    await dialog.find('[data-testid="golden-submit"]').trigger('click')
    await flushPromises()

    expect(ops.createGoldenSampleFromFeedback).toHaveBeenCalledTimes(1)
    expect(ops.createGoldenSampleFromFeedback).toHaveBeenCalledWith('fb-1', { expected_answer: '' })
    expect(wrapper.find('.el-dialog[data-title="转黄金样本"]').exists()).toBe(false)
    expect(ops.getFeedbackClusters).toHaveBeenCalledTimes(2)
    expect(messages.success).toHaveBeenCalledWith(expect.stringContaining('已创建黄金样本 #77'))
    expect(messages.success).toHaveBeenCalledWith(expect.stringContaining('草稿'))

    const updatedRow = rowOf(wrapper, 'fb-1')
    expect(updatedRow.text()).toContain('样本 #77')
    expect(updatedRow.find('[data-command="golden"]').exists()).toBe(false)
    const linked = updatedRow.find('[data-command="linked-sample"]')
    expect(linked.exists()).toBe(true)
    expect(linked.attributes('disabled')).toBeDefined()
    expect(linked.text()).toContain('已关联样本 #77')

    const drawer = wrapper.find('.admin-detail-drawer')
    expect(drawer.text()).toContain('已关联样本 #77')
    expect(drawer.text()).toContain('草稿')
    expect(drawer.text()).toContain('已生成黄金样本')
    expect(updatedRow.find('.status-stack').text()).toContain('处理中')
    expect(drawer.find('.detail-actions').text()).not.toContain('转黄金样本')
  })

  it('用户填写期望答案、类别、设备型号时提交去空白后的值；created:false 也按已关联处理', async () => {
    ops.createGoldenSampleFromFeedback.mockResolvedValueOnce({
      ok: true,
      created: false,
      sample: {
        id: 88,
        question: '风扇一直转怎么办？',
        status: 'in_review',
        sample_version: 1,
        source_type: 'feedback',
        source_feedback_id: 1,
      },
      feedback: { id: 'fb-1', golden_sample_id: 88 },
    })

    const wrapper = mountAudit()
    await flushPromises()
    await rowOf(wrapper, 'fb-1').find('[data-command="golden"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="转黄金样本"]')
    await dialog.find('[data-testid="golden-expected-answer"]').setValue('  先核对温控阈值，再检查散热模组与风扇转速  ')
    await dialog.find('[data-testid="golden-category"]').setValue(' 显示异常 ')
    await dialog.find('[data-testid="golden-device-model"]').setValue(' L13 ')
    await dialog.find('[data-testid="golden-submit"]').trigger('click')
    await flushPromises()

    expect(ops.createGoldenSampleFromFeedback).toHaveBeenCalledWith('fb-1', {
      expected_answer: '先核对温控阈值，再检查散热模组与风扇转速',
      category: '显示异常',
      device_model: 'L13',
    })
    expect(messages.info).toHaveBeenCalledWith(expect.stringContaining('未重复创建'))
    expect(messages.info).toHaveBeenCalledWith(expect.stringContaining('#88'))
    expect(wrapper.find('.el-dialog[data-title="转黄金样本"]').exists()).toBe(false)
    const row = rowOf(wrapper, 'fb-1')
    expect(row.text()).toContain('样本 #88')
    expect(row.find('[data-command="golden"]').exists()).toBe(false)
    expect(row.find('[data-command="linked-sample"]').text()).toContain('已关联样本 #88')
    expect(ops.getFeedbackClusters).toHaveBeenCalledTimes(2)
  })

  it('转黄金样本失败时保留弹窗、填写内容与后端错误，不标记为已关联', async () => {
    ops.createGoldenSampleFromFeedback.mockRejectedValueOnce({
      response: { data: { detail: '样本来源反馈校验失败，请刷新后重试' } },
    })

    const wrapper = mountAudit()
    await flushPromises()
    await openDetail(wrapper, 'fb-1')
    await rowOf(wrapper, 'fb-1').find('[data-command="golden"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="转黄金样本"]')
    await dialog.find('[data-testid="golden-expected-answer"]').setValue('应由业务填写的正确答案')
    await dialog.find('[data-testid="golden-category"]').setValue('硬件')
    await dialog.find('[data-testid="golden-submit"]').trigger('click')
    await flushPromises()

    const stillOpen = wrapper.find('.el-dialog[data-title="转黄金样本"]')
    expect(stillOpen.exists()).toBe(true)
    expect(stillOpen.find('.dialog-error').text()).toContain('样本来源反馈校验失败')
    expect((stillOpen.find('[data-testid="golden-expected-answer"]').element as HTMLTextAreaElement).value)
      .toBe('应由业务填写的正确答案')
    expect((stillOpen.find('[data-testid="golden-category"]').element as HTMLInputElement).value).toBe('硬件')
    expect(messages.error).toHaveBeenCalled()
    expect(messages.success).not.toHaveBeenCalled()
    const row = rowOf(wrapper, 'fb-1')
    expect(row.text()).not.toContain('样本 #')
    expect(row.find('[data-command="golden"]').exists()).toBe(true)
    expect(row.find('[data-command="linked-sample"]').exists()).toBe(false)
    expect(wrapper.find('.admin-detail-drawer .detail-actions').text()).toContain('转黄金样本')
    expect(ops.getFeedbackClusters).toHaveBeenCalledTimes(1)
  })
})

describe('用户反馈审核页：P1 状态语义（M4）、索引状态（M2）、转样本直达（O1）与 query 定位', () => {
  it('M4：列表与详情用「知识入库 / 问题处理」区分两套状态，并说明相互独立', async () => {
    const wrapper = mountAudit()
    await flushPromises()

    const first = rowOf(wrapper, 'fb-1')
    expect(first.find('[data-testid="intake-tag"]').text()).toContain('知识入库：待审核')
    expect(first.find('[data-testid="process-badge"]').text()).toContain('问题处理：验证中')
    expect(first.text()).toContain('问题处理：验证中')

    const legacy = rowOf(wrapper, 'fb-2')
    expect(legacy.find('[data-testid="intake-tag"]').text()).toContain('知识入库：通过')
    expect(legacy.find('[data-testid="process-badge"]').text()).toContain('问题处理：已关闭')
    expect(legacy.text()).toContain('问题处理：已关闭')

    await openDetail(wrapper, 'fb-1')
    const drawer = wrapper.find('.admin-detail-drawer')
    expect(drawer.find('[data-testid="knowledge-intake-state"]').text()).toBe('待审核')
    expect(drawer.find('[data-testid="process-status-badge"]').text()).toBe('验证中')
    expect(drawer.text()).toContain('问题处理：验证中')
    expect(drawer.find('[data-testid="status-independence-hint"]').text()).toContain('知识入库与问题处理相互独立')
    expect(drawer.text()).not.toContain('审核状态：')
    expect(drawer.text()).not.toContain('处置状态：')

    // 处置弹窗的选项仍是同一套后端状态机，仅标签口径改为「问题处理」
    await rowOf(wrapper, 'fb-1').find('[data-command="workflow"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="处置反馈"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('问题处理状态')
    expect(dialog.find('[data-testid="workflow-status"]').exists()).toBe(true)
  })

  it('M2：详情按 knowledge_doc_id 读取索引状态；索引失败给出原因与待办，重试成功后刷新为已生效', async () => {
    feedbackApi.getReviewItem.mockResolvedValueOnce({
      ...masterRows[0],
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 12,
      process_status: 'closed',
      golden_sample_id: 41,
      golden_sample_status: 'approved',
    })
    knowledgeApiMock.getKnowledgeIndex.mockResolvedValueOnce({
      index_state: 'failed',
      index_error: 'embedding timeout',
      index_attempts: 2,
      index_updated_at: '2026-12-24T07:00:00Z',
    })

    const wrapper = mountAudit()
    await flushPromises()
    await openDetail(wrapper, 'fb-1')
    await flushPromises()

    expect(knowledgeApiMock.getKnowledgeIndex).toHaveBeenCalledWith(12)
    let drawer = wrapper.find('.admin-detail-drawer')
    expect(drawer.find('[data-testid="feedback-index-status"]').exists()).toBe(true)
    expect(drawer.find('[data-testid="index-state-tag"]').text()).toContain('索引失败：embedding timeout')
    expect(drawer.find('[data-testid="index-failed-todo"]').text()).toContain('待办')
    expect(drawer.find('[data-testid="index-failed-todo"]').text()).toContain('当前无法被检索')
    expect(drawer.find('[data-testid="retry-index-btn"]').exists()).toBe(true)

    knowledgeApiMock.retryKnowledgeIndex.mockResolvedValueOnce({
      ok: true,
      doc_id: 12,
      index_state: 'indexed',
      index_error: null,
      index_attempts: 3,
      index_updated_at: '2026-12-24T08:00:00Z',
    })
    knowledgeApiMock.getKnowledgeIndex.mockResolvedValueOnce({
      index_state: 'indexed',
      index_error: null,
      index_attempts: 3,
      index_updated_at: '2026-12-24T08:00:00Z',
    })
    await drawer.find('[data-testid="retry-index-btn"]').trigger('click')
    await flushPromises()

    expect(knowledgeApiMock.retryKnowledgeIndex).toHaveBeenCalledWith(12)
    expect(knowledgeApiMock.getKnowledgeIndex).toHaveBeenLastCalledWith(12)
    expect(messages.success).toHaveBeenCalledWith(expect.stringContaining('索引重试成功'))
    drawer = wrapper.find('.admin-detail-drawer')
    expect(drawer.find('[data-testid="index-state-tag"]').text()).toBe('已生效')
    expect(drawer.find('[data-testid="index-failed-todo"]').exists()).toBe(false)
    expect(drawer.find('[data-testid="retry-index-btn"]').exists()).toBe(false)
  })

  it('M2：待索引时如实显示「待索引」，不承诺可检索', async () => {
    feedbackApi.getReviewItem.mockResolvedValueOnce({
      ...masterRows[0],
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 13,
    })
    knowledgeApiMock.getKnowledgeIndex.mockResolvedValueOnce({
      index_state: 'pending',
      index_error: null,
      index_attempts: 0,
      index_updated_at: null,
    })

    const wrapper = mountAudit()
    await flushPromises()
    await openDetail(wrapper, 'fb-1')
    await flushPromises()

    const drawer = wrapper.find('.admin-detail-drawer')
    expect(drawer.find('[data-testid="index-state-tag"]').text()).toBe('待索引')
    expect(drawer.find('[data-testid="feedback-index-status"]').text()).toContain('当前不能保证可被检索')
    expect(drawer.find('[data-testid="retry-index-btn"]').exists()).toBe(false)
  })

  it('O1：转样本成功后可一键继续完善样本，跳转黄金集并携带样本与原反馈 id；期望答案仍留空', async () => {
    ops.createGoldenSampleFromFeedback.mockResolvedValueOnce({
      ok: true,
      created: true,
      sample: {
        id: 77,
        question: '风扇一直转怎么办？',
        expected_answer: '',
        status: 'draft',
        sample_version: 1,
        source_type: 'feedback',
        source_feedback_id: 1,
      },
      feedback: {
        id: 'fb-1',
        golden_sample_id: 77,
        process_status: 'planned',
        golden_sample_status: 'draft',
        resolution_type: 'golden_sample_created',
      },
    })

    const wrapper = mountAudit()
    await flushPromises()
    await openDetail(wrapper, 'fb-1')
    await rowOf(wrapper, 'fb-1').find('[data-command="golden"]').trigger('click')
    const dialog = wrapper.find('.el-dialog[data-title="转黄金样本"]')
    expect((dialog.find('[data-testid="golden-expected-answer"]').element as HTMLTextAreaElement).value).toBe('')
    await dialog.find('[data-testid="golden-submit"]').trigger('click')
    await flushPromises()

    expect(ops.createGoldenSampleFromFeedback).toHaveBeenCalledWith('fb-1', { expected_answer: '' })
    expect(messages.success).toHaveBeenCalledWith(expect.stringContaining('#77'))
    expect(messages.success).toHaveBeenCalledWith(expect.stringContaining('草稿'))

    const drawer = wrapper.find('.admin-detail-drawer')
    const steps = drawer.find('[data-testid="golden-next-steps"]')
    expect(steps.exists()).toBe(true)
    expect(steps.text()).toContain('未复制 AI 错误回答')
    expect(steps.text()).toContain('草稿')
    await drawer.find('[data-testid="golden-next-continue"]').trigger('click')
    expect(routerPush).toHaveBeenCalledWith({
      path: '/admin/quality',
      query: { sample_id: '77', feedback_id: '1' },
    })
    // 跳转只是导航：不自动关闭反馈、不自动通过样本审核
    expect(ops.updateFeedbackWorkflow).not.toHaveBeenCalled()
    expect(ops.createGoldenSampleFromFeedback).toHaveBeenCalledTimes(1)
  })

  it('Audit 读取 feedback_id query（纯数字补 fb- 前缀）：只打开详情，不预填关闭表单、不自动提交', async () => {
    routeState.query = { feedback_id: '1' }
    const linked = {
      ...masterRows[0],
      process_status: 'verifying',
      golden_sample_id: 41,
      golden_sample_status: 'approved',
      resolution_type: 'golden_sample_created',
    }
    feedbackApi.getReviewItem.mockImplementation(async (id: string) => (id === 'fb-1' ? { ...linked } : {}))

    const wrapper = mountAudit()
    await flushPromises()

    expect(feedbackApi.getReviewItem).toHaveBeenCalledWith('fb-1')
    const drawer = wrapper.find('.admin-detail-drawer')
    expect(drawer.exists()).toBe(true)
    expect(drawer.text()).toContain('验证中')
    expect(drawer.text()).toContain('已生成黄金样本')
    // 带黄金样本的反馈从 query 定位也只打开详情：不自动打开处置弹窗、不预填 closed/regression_passed、不提交
    expect(wrapper.find('.el-dialog[data-title="处置反馈"]').exists()).toBe(false)
    expect(ops.updateFeedbackWorkflow).not.toHaveBeenCalled()
  })

  it('Audit：未关联黄金样本的反馈从 query 定位时只打开详情，不预填关闭表单', async () => {
    routeState.query = { feedback_id: 'fb-1' }
    const wrapper = mountAudit()
    await flushPromises()

    expect(feedbackApi.getReviewItem).toHaveBeenCalledWith('fb-1')
    expect(wrapper.find('.admin-detail-drawer').exists()).toBe(true)
    expect(wrapper.find('.el-dialog[data-title="处置反馈"]').exists()).toBe(false)
    expect(ops.updateFeedbackWorkflow).not.toHaveBeenCalled()
  })
})
