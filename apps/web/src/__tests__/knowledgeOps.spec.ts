import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

const client = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  delete: vi.fn(),
}))
vi.mock('@/api/client', () => ({ default: client }))

const message = vi.hoisted(() => ({
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
  info: vi.fn(),
}))
const messageBox = vi.hoisted(() => ({
  confirm: vi.fn(),
  prompt: vi.fn(),
  alert: vi.fn(),
}))
vi.mock('element-plus', () => ({ ElMessage: message, ElMessageBox: messageBox }))

const knowledgeApi = vi.hoisted(() => ({
  tree: vi.fn(),
  categories: vi.fn(),
  templates: vi.fn(),
  formatPreview: vi.fn(),
  list: vi.fn(),
  search: vi.fn(),
  get: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  delete: vi.fn(),
  listKnowledgeIndexIssues: vi.fn(),
  retryKnowledgeIndex: vi.fn(),
  getKnowledgeIndex: vi.fn(),
}))
vi.mock('@/api/knowledge', () => ({
  knowledgeApi,
  listKnowledgeIndexIssues: knowledgeApi.listKnowledgeIndexIssues,
  retryKnowledgeIndex: knowledgeApi.retryKnowledgeIndex,
  getKnowledgeIndex: knowledgeApi.getKnowledgeIndex,
}))

const userStore = vi.hoisted(() => ({ isAdmin: true }))
vi.mock('@/stores/user', () => ({ useUserStore: () => userStore }))

// 编辑器与预览不是本页运营能力的重点；轻量 mock，避免加载真实的 markdown 依赖。
vi.mock('@/plugins/markdownEditor', () => ({
  default: {
    name: 'VMdEditor',
    props: ['modelValue', 'height', 'leftToolbar', 'rightToolbar', 'toolbar', 'disabledMenus'],
    emits: ['update:modelValue', 'upload-image'],
    template: '<div class="stub-md-editor">{{ modelValue }}</div>',
    Preview: {
      name: 'VMdPreview',
      props: ['text'],
      template: '<div class="stub-md-preview">{{ text }}</div>',
    },
  },
}))

import { knowledgeOpsApi } from '@/api/knowledgeOps'
import KnowledgeBase from '@/views/KnowledgeBase.vue'

// ---------------------------------------------------------------------------
// Element Plus 轻量 stub（仅测试用；真实页面仍由 Element Plus 渲染）
// ---------------------------------------------------------------------------

const ButtonStub = defineComponent({
  name: 'ElButton',
  props: {
    type: String,
    size: String,
    plain: Boolean,
    loading: Boolean,
    disabled: Boolean,
    text: Boolean,
  },
  setup(props, { slots, attrs }) {
    return () =>
      h(
        'button',
        {
          ...attrs,
          class: ['el-button', 'stub-button', typeof attrs.class === 'string' ? attrs.class : ''],
          disabled: Boolean(props.disabled || props.loading),
          'data-type': props.type || '',
        },
        slots.default?.(),
      )
  },
})

const InputStub = defineComponent({
  name: 'ElInput',
  props: {
    modelValue: { type: [String, Number], default: '' },
    type: { type: String, default: 'text' },
    placeholder: { type: String, default: '' },
    clearable: Boolean,
    size: String,
    rows: [String, Number],
    prefixIcon: [Object, Function],
  },
  emits: ['update:modelValue', 'input'],
  setup(props, { emit, attrs, slots }) {
    return () => {
      const isTextarea = props.type === 'textarea'
      return h(
        isTextarea ? 'textarea' : 'input',
        {
          ...attrs,
          class: ['el-input', 'stub-input', attrs.class],
          type: isTextarea ? undefined : props.type || 'text',
          value: props.modelValue ?? '',
          placeholder: props.placeholder,
          onInput: (event: Event) => {
            const value = (event.target as HTMLInputElement | HTMLTextAreaElement).value
            emit('update:modelValue', value)
            emit('input', value)
          },
        },
        isTextarea ? slots.default?.() : undefined,
      )
    }
  },
})

const SelectStub = defineComponent({
  name: 'ElSelect',
  props: {
    modelValue: { type: [String, Number], default: '' },
    placeholder: String,
    clearable: Boolean,
    filterable: Boolean,
    size: String,
  },
  emits: ['update:modelValue', 'change'],
  template:
    '<select class="el-select stub-select" :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value); $emit(\'change\', $event.target.value)"><slot /></select>',
})

const OptionStub = defineComponent({
  name: 'ElOption',
  props: { label: [String, Number], value: [String, Number], disabled: Boolean },
  template: '<option :value="value">{{ label }}</option>',
})

const TagStub = defineComponent({
  name: 'ElTag',
  props: { type: String, size: String },
  setup(props, { slots }) {
    return () =>
      h(
        'span',
        {
          class: ['el-tag', 'stub-tag', props.type ? `el-tag--${props.type}` : ''],
          'data-type': props.type || '',
        },
        slots.default?.(),
      )
  },
})

const TooltipStub = defineComponent({
  name: 'ElTooltip',
  props: { content: String, placement: String, effect: String },
  setup(props, { slots }) {
    return () =>
      h(
        'span',
        { class: 'stub-tooltip', title: props.content || '', 'data-tooltip': props.content || '' },
        slots.default?.(),
      )
  },
})

const DialogStub = defineComponent({
  name: 'ElDialog',
  props: {
    modelValue: Boolean,
    title: String,
    width: String,
    top: String,
  },
  emits: ['update:modelValue'],
  setup(props, { slots }) {
    return () => (props.modelValue ? h('div', { class: 'stub-dialog' }, [slots.default?.(), slots.footer?.()]) : null)
  },
})

const PaginationStub = defineComponent({
  name: 'ElPagination',
  props: {
    total: { type: Number, default: 0 },
    pageSize: { type: Number, default: 20 },
    currentPage: { type: Number, default: 1 },
  },
  emits: ['update:currentPage', 'change'],
  setup(props, { emit }) {
    return () =>
      h('div', { class: 'stub-pagination' }, props.total > props.pageSize
        ? [
            h(
              'button',
              {
                class: 'page-next',
                onClick: () => {
                  const next = props.currentPage + 1
                  emit('update:currentPage', next)
                  emit('change', next)
                },
              },
              'next',
            ),
          ]
        : [])
  },
})

const TableColumnStub = defineComponent({
  name: 'ElTableColumn',
  props: {
    label: String,
    prop: String,
    width: [String, Number],
    minWidth: [String, Number],
    type: String,
    fixed: [String, Boolean],
    showOverflowTooltip: [String, Boolean],
    reserveSelection: Boolean,
    selectable: Function,
  },
  setup() {
    return () => null
  },
})

/**
 * el-table 在测试里需要真正把每一列的作用域插槽渲染出来，才能验证
 * 「引用/命中」「最后验证」「健康状态」等运营列及行内快捷操作。
 * 这里用 render function 读取 el-table-column 的 VNode 及 default 插槽，
 * 把真实行数据交给列插槽，再输出成普通 table。
 */
const TableStub = defineComponent({
  name: 'ElTable',
  props: {
    data: { type: Array as () => any[], default: () => [] },
    rowKey: [String, Function],
    stripe: Boolean,
  },
  emits: ['selection-change'],
  setup(props, { slots, expose }) {
    expose({ clearSelection: vi.fn() })
    return () => {
      const rawColumns: any[] = slots.default?.() || []
      const columns = rawColumns.filter(
        (node: any) =>
          node && node.type && node.props && (node.props.label !== undefined || node.props.prop !== undefined || node.props.type !== undefined),
      )
      const header = h(
        'thead',
        h(
          'tr',
          columns.map((col: any) => {
            const label = col.props.label ?? col.props.prop ?? col.props.type ?? ''
            return h('th', { 'data-col': label }, col.props.label ?? col.props.prop ?? '')
          }),
        ),
      )
      const body = h(
        'tbody',
        (props.data as any[]).map((row: any) =>
          h(
            'tr',
            columns.map((col: any) => {
              const label = col.props.label ?? col.props.prop ?? col.props.type ?? ''
              const slotFn = (col.children as any)?.default
              let cell: any = ''
              if (typeof slotFn === 'function') cell = slotFn({ row })
              else if (col.props.prop) cell = row?.[col.props.prop] ?? ''
              return h('td', { 'data-col': label }, cell)
            }),
          ),
        ),
      )
      return h('table', { class: 'stub-table' }, [header, body])
    }
  },
})

const DropdownStub = defineComponent({
  name: 'ElDropdown',
  props: { trigger: String },
  emits: ['command'],
  setup(_props, { slots }) {
    return () => h('div', { class: 'stub-dropdown' }, [slots.default?.(), slots.dropdown?.()])
  },
})
const DropdownMenuStub = defineComponent({
  name: 'ElDropdownMenu',
  setup(_props, { slots }) {
    return () => h('div', { class: 'stub-dropdown-menu' }, slots.default?.())
  },
})
const DropdownItemStub = defineComponent({
  name: 'ElDropdownItem',
  props: { command: [String, Number], divided: Boolean, disabled: Boolean },
  setup(props, { slots }) {
    return () => h('button', { class: 'stub-dropdown-item', disabled: Boolean(props.disabled) }, slots.default?.())
  },
})

const SimpleSlotStub = (name: string) =>
  defineComponent({
    name,
    setup(_props, { slots }) {
      return () => h('div', slots.default?.())
    },
  })

const stubs: Record<string, any> = {
  'el-button': ButtonStub,
  'el-button-group': SimpleSlotStub('ElButtonGroup'),
  'el-input': InputStub,
  'el-select': SelectStub,
  'el-option': OptionStub,
  'el-tag': TagStub,
  'el-tooltip': TooltipStub,
  'el-dialog': DialogStub,
  'el-pagination': PaginationStub,
  'el-table': TableStub,
  'el-table-column': TableColumnStub,
  'el-dropdown': DropdownStub,
  'el-dropdown-menu': DropdownMenuStub,
  'el-dropdown-item': DropdownItemStub,
  'el-upload': SimpleSlotStub('ElUpload'),
  'el-form': SimpleSlotStub('ElForm'),
  'el-form-item': SimpleSlotStub('ElFormItem'),
  'el-icon': SimpleSlotStub('ElIcon'),
  'el-breadcrumb': SimpleSlotStub('ElBreadcrumb'),
  'el-breadcrumb-item': SimpleSlotStub('ElBreadcrumbItem'),
  'v-md-editor': {
    name: 'VMdEditor',
    props: ['modelValue'],
    template: '<div class="stub-md-editor">{{ modelValue }}</div>',
  },
}

// ---------------------------------------------------------------------------
// 测试数据
// ---------------------------------------------------------------------------

function makeItem(overrides: Record<string, any> = {}) {
  return {
    id: 1,
    title: '文档',
    category: '网络',
    doc_type: 'note',
    status: 'active',
    is_pinned: false,
    created_at: '2026-12-20T08:00:00Z',
    updated_at: '2026-12-22T08:00:00Z',
    last_verified_at: null,
    cited_count: 0,
    unique_session_count: 0,
    citations_7d: 0,
    negative_count: 0,
    last_cited_at: null,
    age_days: 3,
    health_status: 'unused',
    health_label: '未命中',
    ...overrides,
  }
}

function makeOps(overrides: Record<string, any> = {}) {
  return {
    items: [
      makeItem({
        id: 11,
        title: '路由器掉线排查',
        cited_count: 7,
        unique_session_count: 4,
        citations_7d: 2,
        negative_count: 2,
        last_cited_at: '2026-12-23T03:20:00Z',
        last_verified_at: null,
        health_status: 'risk',
        health_label: '有负反馈',
      }),
      makeItem({
        id: 12,
        title: '串口驱动手册',
        category: '串口',
        doc_type: 'manual',
        status: 'archived',
        is_pinned: true,
        cited_count: 0,
        citations_7d: 0,
        negative_count: 0,
        last_verified_at: '2026-12-21T06:00:00Z',
        updated_at: '2026-12-21T06:00:00Z',
        health_status: 'unused',
        health_label: '未命中',
      }),
      makeItem({
        id: 14,
        title: 'SQL注入排查',
        cited_count: 3,
        citations_7d: 0,
        negative_count: 0,
        last_cited_at: '2026-12-22T03:20:00Z',
        last_verified_at: '2026-12-18T03:20:00Z',
        health_status: 'stale',
        health_label: '待验证',
      }),
      makeItem({
        id: 15,
        title: '串口日志分析',
        cited_count: 12,
        citations_7d: 1,
        negative_count: 0,
        last_cited_at: '2026-12-23T03:20:00Z',
        last_verified_at: '2026-12-22T03:20:00Z',
        health_status: 'healthy',
        health_label: '正常',
      }),
      makeItem({
        id: 16,
        title: '网络资料',
        doc_type: 'folder',
        cited_count: 0,
        citations_7d: 0,
        negative_count: 0,
        last_cited_at: null,
        last_verified_at: null,
        health_status: 'unused',
        health_label: '未命中',
      }),
    ],
    total: 25,
    page: 1,
    page_size: 20,
    summary: {
      total: 25,
      active: 20,
      archived: 5,
      cited: 5,
      uncited: 7,
      with_negative: 2,
      unverified: 4,
      verified: 21,
      stale_unverified: 2,
      cited_7d: 3,
    },
    zero_hit_questions: [
      {
        question: '找不到串口驱动怎么办',
        frequency: 3,
        last_asked_at: '2026-12-23T01:00:00Z',
        recent_trace_id: 987,
      },
    ],
    ...overrides,
  }
}

let currentOps: any
let wrappers: VueWrapper<any>[] = []

function mountKB() {
  const wrapper = mount(KnowledgeBase, {
    global: {
      stubs,
      directives: { loading: () => {} },
    },
  })
  wrappers.push(wrapper)
  return wrapper
}

function opsParams(wrapper: VueWrapper<any>, index = -1) {
  const calls = client.get.mock.calls.filter((call) => call[0] === '/admin/knowledge/ops')
  const call = index < 0 ? calls[calls.length - 1] : calls[index]
  return call?.[1]?.params
}

function batchButton(wrapper: VueWrapper<any>, text: string) {
  const button = wrapper
    .findAll('[data-testid="kb-batch-bar"] button')
    .find((item) => item.text().trim() === text)
  if (!button) throw new Error(`未找到批量操作按钮：${text}`)
  return button
}

beforeEach(() => {
  vi.clearAllMocks()
  sessionStorage.clear()
  userStore.isAdmin = true
  currentOps = makeOps()

  client.get.mockReset()
  client.post.mockReset()
  client.get.mockImplementation((url: string) => {
    if (url === '/admin/knowledge/ops') return Promise.resolve({ data: currentOps })
    return Promise.reject(new Error(`unexpected GET ${url}`))
  })
  client.post.mockResolvedValue({ data: { ok: true, updated: 2, skipped: 0 } })

  messageBox.confirm.mockReset()
  messageBox.confirm.mockResolvedValue('confirm')
  messageBox.prompt.mockReset()
  messageBox.prompt.mockResolvedValue({ value: '经典案例' })

  knowledgeApi.tree.mockReset()
  knowledgeApi.tree.mockResolvedValue({ data: { tree: [] } })
  knowledgeApi.categories.mockReset()
  knowledgeApi.categories.mockResolvedValue({ data: ['网络', '串口'] })
  knowledgeApi.templates.mockReset()
  knowledgeApi.templates.mockResolvedValue({ data: { templates: [] } })
  knowledgeApi.formatPreview.mockReset()
  knowledgeApi.formatPreview.mockResolvedValue({
    data: { quality_score: 60, status_hint: 'active', normalized_content: '', issues: [] },
  })
  knowledgeApi.list.mockReset()
  knowledgeApi.search.mockReset()
  knowledgeApi.get.mockReset()
  knowledgeApi.create.mockReset()
  knowledgeApi.update.mockReset()
  knowledgeApi.delete.mockReset()
  knowledgeApi.listKnowledgeIndexIssues.mockReset()
  knowledgeApi.listKnowledgeIndexIssues.mockResolvedValue({
    items: [], total: 0, page: 1, page_size: 20, counts: { pending: 0, failed: 0, indexed: 0 },
  })
  knowledgeApi.retryKnowledgeIndex.mockReset()
  knowledgeApi.getKnowledgeIndex.mockReset()
})

afterEach(() => {
  for (const wrapper of wrappers) wrapper.unmount()
  wrappers = []
})

// ---------------------------------------------------------------------------
// API 契约
// ---------------------------------------------------------------------------

describe('knowledgeOpsApi', () => {
  it('list 使用 GET /admin/knowledge/ops，传递筛选参数并解包 data', async () => {
    const payload = makeOps()
    client.get.mockResolvedValueOnce({ data: payload })

    const result = await knowledgeOpsApi.list({
      page: 2,
      page_size: 20,
      q: '路由',
      category: '网络',
      status: 'archived',
      sort: 'cited_desc',
      parent_id: 3,
    })

    expect(client.get).toHaveBeenCalledWith('/admin/knowledge/ops', {
      params: {
        page: 2,
        page_size: 20,
        q: '路由',
        category: '网络',
        status: 'archived',
        sort: 'cited_desc',
        parent_id: 3,
      },
    })
    expect(result).toBe(payload)
  })

  it('batch 使用 POST /admin/knowledge/batch，发送数字 ids 与动作', async () => {
    const payload = { ok: true, updated: 2, skipped: 0 }
    client.post.mockResolvedValueOnce({ data: payload })

    const result = await knowledgeOpsApi.batch({ ids: [11, 12], action: 'archive' })

    expect(client.post).toHaveBeenCalledWith('/admin/knowledge/batch', { ids: [11, 12], action: 'archive' })
    expect(result).toBe(payload)
  })
})

// ---------------------------------------------------------------------------
// 列表、摘要、运营列
// ---------------------------------------------------------------------------

describe('知识库运营列表', () => {
  it('使用运营列表作为主数据源，渲染摘要条与口径', async () => {
    const wrapper = mountKB()
    await flushPromises()

    expect(opsParams(wrapper)).toMatchObject({ page: 1, page_size: 20, sort: 'updated_desc' })
    expect(knowledgeApi.list).not.toHaveBeenCalled()
    expect(knowledgeApi.search).not.toHaveBeenCalled()

    const summary = wrapper.find('[data-testid="kb-ops-summary"]')
    const metric = (name: string) => summary.find(`[data-metric="${name}"] .ops-value`).text()
    expect(metric('total')).toBe('25')
    expect(metric('cited')).toBe('5')
    expect(metric('uncited')).toBe('7')
    expect(metric('with_negative')).toBe('2')
    expect(metric('unverified')).toBe('4')
    expect(metric('cited_7d')).toBe('3')

    const scope = wrapper.find('[data-testid="kb-summary-scope"]').text()
    expect(scope).toContain('已引用 = 至少被检索候选或回答引用一次')
    expect(scope).toContain('未命中 = 从未被引用')
    expect(scope).toContain('有负反馈 = 至少关联一条用户负反馈')
    expect(scope).toContain('未验证 = 从未人工标记验证')
    expect(scope).toContain('全库口径，不受当前搜索/筛选影响')
    expect(scope).toContain('总文档含文件夹与已归档')
    expect(summary.text()).toContain('已引用')
    expect(summary.text()).toContain('未命中')
    expect(summary.text()).toContain('有负反馈')
    expect(summary.text()).toContain('未验证')
  })

  it('展示引用/命中、负反馈、最后验证、健康状态列与行内运营操作', async () => {
    const wrapper = mountKB()
    await flushPromises()

    const headers = wrapper.findAll('th').map((th) => th.text())
    for (const label of ['名称', '分类', '类型', '状态', '引用/命中', '负反馈', '最后验证', '健康状态', '更新时间']) {
      expect(headers).toContain(label)
    }

    const rows = wrapper.findAll('tbody tr')
    expect(rows.length).toBe(5)

    // 已引用文档：次数、最近引用、原文 tooltip、近 7 日引用
    const citedCell = rows[0].find('td[data-col="引用/命中"]')
    expect(citedCell.find('.cited-count').text()).toBe('7')
    expect(citedCell.find('.cited-count').attributes('title')).toBe(
      '被检索候选或回答引用，同文档每会话/消息至多计一次',
    )
    expect(citedCell.text()).toContain('最近')
    expect(citedCell.text()).toContain('近7日 2')

    // 未命中文档：0 次、从未引用
    expect(rows[1].find('td[data-col="引用/命中"] .cited-count').text()).toBe('0')
    expect(rows[1].find('td[data-col="引用/命中"]').text()).toContain('从未引用')

    // 负反馈：>0 用红色 danger badge，0 显示 —，文件夹也显示 —
    expect(rows[0].find('td[data-col="负反馈"] .el-tag--danger').text()).toBe('2')
    expect(rows[1].find('td[data-col="负反馈"]').text().trim()).toBe('—')
    expect(rows[4].find('td[data-col="负反馈"]').text().trim()).toBe('—')

    // 最后验证：未验证不能拿 updated_at 冒充
    expect(rows[0].find('td[data-col="最后验证"]').text().trim()).toBe('未验证')
    expect(rows[0].find('td[data-col="最后验证"] .el-tag--info').exists()).toBe(true)
    expect(rows[1].find('td[data-col="最后验证"]').text().trim()).not.toBe('未验证')
    expect(rows[4].find('td[data-col="最后验证"]').text().trim()).toBe('—')

    // 健康状态四种映射：risk=danger、unused=info、stale=warning、healthy=success
    expect(rows[0].find('td[data-col="健康状态"] .el-tag--danger').text()).toBe('有负反馈')
    expect(rows[0].find('td[data-col="健康状态"] .stub-tooltip').attributes('data-tooltip')).toContain('负反馈')
    expect(rows[1].find('td[data-col="健康状态"] .el-tag--info').text()).toBe('未命中')
    expect(rows[2].find('td[data-col="健康状态"] .el-tag--warning').text()).toBe('待验证')
    expect(rows[3].find('td[data-col="健康状态"] .el-tag--success').text()).toBe('正常')
    expect(rows[4].find('td[data-col="健康状态"]').text().trim()).toBe('—')

    // 保留行内编辑/验证/归档/启用的更多操作；文件夹不提供运营批量目标
    expect(rows[0].text()).toContain('编辑')
    expect(rows[0].text()).toContain('标记已验证')
    expect(rows[0].text()).toContain('归档')
    expect(rows[1].text()).toContain('启用')
    expect(wrapper.find('[data-testid="kb-status-filter"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="kb-category-filter"]').exists()).toBe(true)
  })

  it('切换排序与筛选传 sort/status/category，并在筛选变化时复位第一页', async () => {
    const wrapper = mountKB()
    await flushPromises()

    expect(opsParams(wrapper)).toMatchObject({ page: 1, sort: 'updated_desc' })

    // 去第 2 页
    await wrapper.find('.page-next').trigger('click')
    await flushPromises()
    expect(opsParams(wrapper)).toMatchObject({ page: 2 })

    // 排序变化：传 sort，回到第一页
    await wrapper.find('[data-testid="kb-sort"]').setValue('negative_desc')
    await flushPromises()
    expect(opsParams(wrapper)).toMatchObject({ page: 1, sort: 'negative_desc' })

    // 状态筛选
    await wrapper.find('[data-testid="kb-status-filter"]').setValue('archived')
    await flushPromises()
    expect(opsParams(wrapper)).toMatchObject({ page: 1, status: 'archived' })

    // 分类筛选，与状态叠加
    await wrapper.find('[data-testid="kb-category-filter"]').setValue('网络')
    await flushPromises()
    expect(opsParams(wrapper)).toMatchObject({ page: 1, status: 'archived', category: '网络' })

    // 全程没有退回旧列表/搜索接口
    expect(knowledgeApi.list).not.toHaveBeenCalled()
    expect(knowledgeApi.search).not.toHaveBeenCalled()
  })

  it('零命中提问可一键打开现有新建表单并预填草稿标题与正文', async () => {
    const wrapper = mountKB()
    await flushPromises()

    const panel = wrapper.find('[data-testid="kb-zero-hit"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('找不到串口驱动怎么办')
    expect(panel.text()).toContain('被问 3 次')
    expect(panel.text()).toContain('987')
    expect(panel.text()).toContain('近 30 天')

    const draftButton = panel.findAll('button').find((button) => button.text().trim() === '新建草稿')
    expect(draftButton).toBeTruthy()
    await draftButton!.trigger('click')
    await flushPromises()

    expect(wrapper.find('.kb-editor-page').exists()).toBe(true)
    const titleInput = wrapper.find('input[placeholder="标题（必填）"]')
    expect((titleInput.element as HTMLInputElement).value).toBe('找不到串口驱动怎么办')
    expect(wrapper.find('.stub-md-editor').text()).toContain('用户原问题')
    expect(wrapper.find('.stub-md-editor').text()).toContain('找不到串口驱动怎么办')
    // 只是打开新建草稿，尚未保存/创建
    expect(knowledgeApi.create).not.toHaveBeenCalled()
  })
})

// ---------------------------------------------------------------------------
// 批量运营操作
// ---------------------------------------------------------------------------

describe('知识库运营批量操作', () => {
  it('选中文档后批量归档需确认，发送数字 ids，成功后清空选择并刷新', async () => {
    const wrapper = mountKB()
    await flushPromises()

    const table = wrapper.findComponent({ name: 'ElTable' })
    expect(table.exists()).toBe(true)
    table.vm.$emit('selection-change', [currentOps.items[0], currentOps.items[1]])
    await flushPromises()

    expect(wrapper.find('[data-testid="kb-batch-bar"]').text()).toContain('已选 2 项')
    const archive = batchButton(wrapper, '归档')
    expect(archive.attributes('disabled')).toBeUndefined()

    await archive.trigger('click')
    await flushPromises()

    expect(messageBox.confirm).toHaveBeenCalledTimes(1)
    expect(String(messageBox.confirm.mock.calls[0][0])).toContain('不会删除文档数据')
    expect(String(messageBox.confirm.mock.calls[0][0])).toContain('2 篇文档')
    expect(client.post).toHaveBeenCalledTimes(1)
    expect(client.post).toHaveBeenCalledWith('/admin/knowledge/batch', { ids: [11, 12], action: 'archive' })
    expect(message.success).toHaveBeenCalledWith('已归档 2 项')
    expect(wrapper.find('[data-testid="kb-batch-bar"]').text()).toContain('已选 0 项')

    const opsCalls = client.get.mock.calls.filter((call) => call[0] === '/admin/knowledge/ops')
    expect(opsCalls.length).toBeGreaterThanOrEqual(2)
  })

  it('修改分类先输入新分类并确认，batch body 携带 category', async () => {
    const wrapper = mountKB()
    await flushPromises()

    const table = wrapper.findComponent({ name: 'ElTable' })
    table.vm.$emit('selection-change', [currentOps.items[0], currentOps.items[2]])
    await flushPromises()

    messageBox.prompt.mockResolvedValueOnce({ value: ' 经典案例 ' })
    await batchButton(wrapper, '修改分类').trigger('click')
    await flushPromises()

    expect(messageBox.prompt).toHaveBeenCalledTimes(1)
    expect(messageBox.confirm).toHaveBeenCalledTimes(1)
    expect(String(messageBox.confirm.mock.calls[0][0])).toContain('经典案例')
    expect(client.post).toHaveBeenCalledWith('/admin/knowledge/batch', {
      ids: [11, 14],
      action: 'set_category',
      category: '经典案例',
    })
    expect(message.success).toHaveBeenCalledWith('已修改分类 2 项')
  })

  it('批量接口失败时提示错误并保留选择，不误报成功', async () => {
    const wrapper = mountKB()
    await flushPromises()

    const table = wrapper.findComponent({ name: 'ElTable' })
    table.vm.$emit('selection-change', [currentOps.items[0]])
    await flushPromises()

    client.post.mockRejectedValueOnce({ response: { data: { detail: '无权操作这些文档' } } })
    await batchButton(wrapper, '标记已验证').trigger('click')
    await flushPromises()

    expect(message.error).toHaveBeenCalledWith('无权操作这些文档')
    expect(message.success).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="kb-batch-bar"]').text()).toContain('已选 1 项')
  })

  it('文件夹不在可批量选择范围内，选择事件中的文件夹被过滤', async () => {
    const wrapper = mountKB()
    await flushPromises()

    const table = wrapper.findComponent({ name: 'ElTable' })
    table.vm.$emit('selection-change', [currentOps.items[0], currentOps.items[4]])
    await flushPromises()

    expect(wrapper.find('[data-testid="kb-batch-bar"]').text()).toContain('已选 1 项')
  })
})

describe('知识库索引状态（M2）', () => {
  it('管理员列表展示索引失败待办，重试索引调用真实 API 并在成功后刷新移除待办', async () => {
    knowledgeApi.listKnowledgeIndexIssues
      .mockResolvedValueOnce({
        items: [
          {
            doc_id: 3,
            title: '串口驱动排查手册',
            doc_type: 'faq',
            index_state: 'failed',
            index_error: 'embedding timeout',
            index_attempts: 2,
            index_updated_at: '2026-12-24T07:00:00Z',
          },
        ],
        total: 1,
        page: 1,
        page_size: 20,
        counts: { pending: 0, failed: 1, indexed: 4 },
      })
      .mockResolvedValue({
        items: [],
        total: 0,
        page: 1,
        page_size: 20,
        counts: { pending: 0, failed: 0, indexed: 5 },
      })
    knowledgeApi.retryKnowledgeIndex.mockResolvedValueOnce({
      ok: true,
      doc_id: 3,
      index_state: 'indexed',
      index_error: null,
      index_attempts: 3,
      index_updated_at: '2026-12-24T07:05:00Z',
    })

    const wrapper = mountKB()
    await flushPromises()

    expect(wrapper.findAll('th').map((th) => th.text())).toContain('索引状态')
    const banner = wrapper.find('[data-testid="kb-index-issues"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('串口驱动排查手册')
    expect(banner.text()).toContain('索引失败')
    expect(banner.text()).toContain('原因：embedding timeout')
    expect(banner.text()).toContain('待办')
    const retry = wrapper.find('[data-testid="kb-retry-index"]')
    expect(retry.exists()).toBe(true)
    expect(retry.text()).toContain('重试索引')

    await retry.trigger('click')
    await flushPromises()

    expect(knowledgeApi.retryKnowledgeIndex).toHaveBeenCalledWith(3)
    expect(message.success).toHaveBeenCalledWith('索引重试成功，文档已生效并可被检索')
    expect(wrapper.find('[data-testid="kb-index-issues"]').exists()).toBe(false)
  })

  it('重试索引 HTTP 200 但 ok=false 时提示失败原因，不误报成功', async () => {
    knowledgeApi.retryKnowledgeIndex.mockResolvedValueOnce({
      ok: false,
      doc_id: 3,
      index_state: 'failed',
      index_error: 'milvus unavailable',
      index_attempts: 3,
      index_updated_at: '2026-12-24T07:06:00Z',
    })
    knowledgeApi.listKnowledgeIndexIssues.mockResolvedValue({
      items: [
        {
          doc_id: 3,
          title: '串口驱动排查手册',
          doc_type: 'faq',
          index_state: 'failed',
          index_error: 'milvus unavailable',
          index_attempts: 3,
          index_updated_at: '2026-12-24T07:06:00Z',
        },
      ],
      total: 1,
      page: 1,
      page_size: 20,
      counts: { pending: 0, failed: 1, indexed: 4 },
    })

    const wrapper = mountKB()
    await flushPromises()

    await wrapper.find('[data-testid="kb-retry-index"]').trigger('click')
    await flushPromises()

    expect(knowledgeApi.retryKnowledgeIndex).toHaveBeenCalledWith(3)
    expect(message.success).not.toHaveBeenCalled()
    expect(message.error).toHaveBeenCalledWith('索引重试失败：milvus unavailable')
    expect(wrapper.find('[data-testid="kb-index-issues"]').text()).toContain('milvus unavailable')
  })
})
