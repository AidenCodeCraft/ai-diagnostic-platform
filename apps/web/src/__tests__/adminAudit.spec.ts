import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = vi.hoisted(() => ({
  listReviewItems: vi.fn(),
  getReviewItem: vi.fn(),
  updateReviewItem: vi.fn(),
  listKnowledgePaths: vi.fn(),
  checkApproval: vi.fn(),
  approveReviewItem: vi.fn(),
  rejectReviewItem: vi.fn(),
  batchReviewItems: vi.fn(),
}))

vi.mock('@/api/feedback', () => api)

const messages = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  info: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('element-plus', () => ({ ElMessage: messages }))

import Audit from '@/views/admin/Audit.vue'

const sampleRow = {
  id: 'fb-1',
  type_label: '分析错误',
  title: '示例提问',
  username: 'tester',
  session_title: '会话',
  status: 'pending',
  status_label: '待审核',
  created_at: null,
}

const stubs = {
  'el-button': {
    props: ['type', 'size', 'loading', 'plain', 'disabled'],
    template: '<button :class="[\'el-button\', type ? `el-button--${type}` : \'\', size ? `el-button--${size}` : \'\']"><slot /></button>',
  },
  'el-select': { template: '<div class="el-select"><slot /></div>' },
  'el-option': { props: ['label'], template: '<div class="el-option">{{ label }}</div>' },
  'el-input': {
    props: ['modelValue', 'placeholder'],
    template: '<div class="el-input" :data-placeholder="placeholder"><slot name="prefix" /></div>',
  },
  'el-icon': { template: '<i><slot /></i>' },
  'el-tag': { template: '<span class="el-tag"><slot /></span>' },
  'el-table': {
    props: ['data', 'rowKey'],
    template: '<div class="el-table" :data-row-key="rowKey"><slot /></div>',
  },
  'el-table-column': {
    props: ['label'],
    template: '<div class="el-table-column" :data-label="label"><slot :row="{}" /></div>',
  },
  'el-pagination': true,
  'el-dialog': true,
  'el-dropdown': true,
  'el-dropdown-menu': true,
  'el-dropdown-item': true,
  'el-form': true,
  'el-form-item': true,
  'el-tree': true,
  Search: true,
  'v-loading': true,
}

let wrappers: any[] = []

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

beforeEach(() => {
  api.listReviewItems.mockResolvedValue({ items: [sampleRow], total: 1, type_options: [] })
  api.listKnowledgePaths.mockResolvedValue({ tree: [] })
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
  document.body.innerHTML = ''
  vi.clearAllMocks()
})

describe('用户反馈页工具栏', () => {
  it('标题为「用户反馈」，且刷新按钮不在标题栏', async () => {
    const wrapper = mountAudit()
    await flushPromises()
    const head = wrapper.find('.page-head')
    expect(head.text()).toContain('用户反馈')
    expect(head.text()).not.toContain('刷新')
  })

  it('刷新按钮紧跟在搜索框之后，并使用 primary 样式', async () => {
    const wrapper = mountAudit()
    await flushPromises()

    const toolbar = wrapper.find('.audit-toolbar')
    const html = toolbar.html()
    const searchIndex = html.indexOf('搜索提问或内容')
    const refreshIndex = html.indexOf('刷新')
    expect(searchIndex).toBeGreaterThan(-1)
    expect(refreshIndex).toBeGreaterThan(searchIndex)

    const refresh = toolbar.findAll('button').find(btn => btn.text() === '刷新')
    expect(refresh).toBeTruthy()
    expect(refresh!.classes()).toContain('el-button--primary')
    // 与「用户管理」的「新建用户」一致：默认尺寸，不带 size="small"
    expect(refresh!.classes()).not.toContain('el-button--small')
  })

  it('刷新按钮可重新拉取列表', async () => {
    const wrapper = mountAudit()
    await flushPromises()
    expect(api.listReviewItems).toHaveBeenCalledTimes(1)

    const refresh = wrapper.findAll('button').find(btn => btn.text() === '刷新')
    await refresh!.trigger('click')
    await flushPromises()
    expect(api.listReviewItems).toHaveBeenCalledTimes(2)
  })

  it('状态筛选包含已驳回选项', async () => {
    const wrapper = mountAudit()
    await flushPromises()
    expect(wrapper.text()).toContain('已驳回')
  })

  it('表格带 row-key，避免 ElTable 的 row-key 断言报错', async () => {
    const wrapper = mountAudit()
    await flushPromises()
    expect(wrapper.find('.el-table').attributes('data-row-key')).toBe('id')
  })

  it('不再提供来源筛选与来源列', async () => {
    const wrapper = mountAudit()
    await flushPromises()
    expect(wrapper.text()).not.toContain('全部来源')
    expect(wrapper.text()).not.toContain('自进化候选')
    const labels = wrapper.findAll('.el-table-column').map(col => col.attributes('data-label'))
    expect(labels).not.toContain('来源')
  })

  it('状态筛选默认全部：首次请求不带 status', async () => {
    const wrapper = mountAudit()
    await flushPromises()
    void wrapper
    const params = api.listReviewItems.mock.calls[0][0]
    expect(params.status).toBeUndefined()
  })
})
