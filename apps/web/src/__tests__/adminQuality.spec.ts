import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = vi.hoisted(() => ({
  listGoldenSamples: vi.fn(),
  listPendingSamples: vi.fn(),
  listSampleReviews: vi.fn(),
  getRetrievalTrace: vi.fn(),
  createGoldenSample: vi.fn(),
  reviewGoldenSample: vi.fn(),
  confirmGoldenSample: vi.fn(),
  supersedeGoldenSample: vi.fn(),
  deleteGoldenSample: vi.fn(),
  // 体检条与回归门禁：页面挂载时会并行拉取，未 mock 会抛未处理的 rejection
  getGoldenStats: vi.fn(),
  getRegressionGate: vi.fn(),
  getSampleSnapshot: vi.fn(),
  captureSampleSnapshot: vi.fn(),
  goldenExportUrl: () => '/api/v1/quality/golden-samples/export?format=jsonl',
  roleLabel: (role: string) => role,
  sampleStatusLabel: (status: string) => status,
}))
vi.mock('@/api/quality', () => api)

import Quality from '@/views/admin/Quality.vue'

const paged = { items: [], total: 0, page: 1, page_size: 10 }

const stubs = {
  'el-button': {
    props: ['type', 'size'],
    template: '<button :class="[\'el-button\', type ? `el-button--${type}` : \'\']"><slot /></button>',
  },
  'el-input': {
    props: ['modelValue', 'placeholder', 'clearable'],
    emits: ['update:modelValue', 'clear', 'keyup'],
    template: '<input class="stub-input" :value="modelValue" :placeholder="placeholder" @input="$emit(\'update:modelValue\', $event.target.value)" />',
  },
  'el-select': {
    props: ['modelValue', 'placeholder', 'clearable'],
    template: '<div class="stub-select"><slot /></div>',
  },
  'el-option': { props: ['label', 'value'], template: '<div class="stub-option">{{ label }}</div>' },
  'el-tabs': {
    props: ['modelValue'],
    emits: ['update:modelValue', 'tab-change'],
    template:
      '<div class="stub-tabs"><slot />' +
      '<button class="stub-tab-all" @click="$emit(\'update:modelValue\', \'all\'); $emit(\'tab-change\', \'all\')">all</button>' +
      '</div>',
  },
  'el-tab-pane': { props: ['label', 'name'], template: '<div class="stub-pane"><slot /></div>' },
  'el-table': { template: '<div class="stub-table"><slot /></div>' },
  'el-table-column': { template: '<div class="stub-column" />' },
  'el-dropdown': { template: '<div class="stub-dropdown"><slot /></div>' },
  'el-dropdown-menu': { template: '<div><slot /></div>' },
  'el-dropdown-item': { template: '<div class="stub-dropdown-item"><slot /></div>' },
  'el-dialog': { template: '<div class="stub-dialog"><slot /></div>' },
  'el-drawer': { template: '<div class="stub-drawer"><slot /></div>' },
  'el-form': { template: '<div><slot /></div>' },
  'el-form-item': { template: '<div><slot /></div>' },
  'el-tag': { template: '<span class="stub-tag"><slot /></span>' },
  'el-pagination': {
    props: ['total', 'pageSize', 'pageSizes', 'currentPage'],
    template: '<div class="stub-pagination"><slot /></div>',
  },
  'el-icon': { template: '<i><slot /></i>' },
  'el-checkbox': { template: '<label><slot /></label>' },
  'el-descriptions': { template: '<div><slot /></div>' },
  'el-descriptions-item': { template: '<div><slot /></div>' },
  'el-timeline': { template: '<div><slot /></div>' },
  'el-timeline-item': { template: '<div><slot /></div>' },
  Search: { template: '<i class="stub-search-icon" />' },
}

let wrappers: any[] = []

function mountQuality() {
  const wrapper = mount(Quality, {
    global: { stubs, directives: { loading: () => {} } },
  })
  wrappers.push(wrapper)
  return wrapper
}

beforeEach(() => {
  api.listGoldenSamples.mockResolvedValue({ ...paged })
  api.listPendingSamples.mockResolvedValue({ ...paged })
  api.listSampleReviews.mockResolvedValue({ items: [] })
  api.getRetrievalTrace.mockResolvedValue(null)
  // 体检条：给一份「全空」的统计，让断言只关心工具栏与分页，不被数字干扰
  api.getGoldenStats.mockResolvedValue({
    total: 0,
    approved: 0,
    by_status: {},
    by_conclusion: {},
    by_category: {},
    coverage: {
      expected_answer: 0, slots: 0, device_model: 0, trace_id: 0,
      replay_snapshot_ref: 0, pipeline_version: 0, kb_version: 0, prompt_version: 0,
    },
    targets: { with_answer: 20, time_mismatch: 10 },
    missing_conclusions: [],
  })
  api.getRegressionGate.mockResolvedValue({
    latest: [], last_status: null, consecutive_failures: 0, total: 0, gates: {},
  })
  api.getSampleSnapshot.mockResolvedValue({ reference: '', snapshot: null })
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('黄金集页面搜索与筛选', () => {
  it('搜索框位于「新增」按钮左侧', async () => {
    const wrapper = mountQuality()
    await flushPromises()

    const toolbar = wrapper.find('.quality-toolbar')
    expect(toolbar.exists()).toBe(true)
    const html = toolbar.html()
    const inputAt = html.indexOf('stub-input')
    const createAt = html.indexOf('新增</button>')
    expect(inputAt).toBeGreaterThan(-1)
    expect(createAt).toBeGreaterThan(-1)
    expect(inputAt).toBeLessThan(createAt)
  })

  it('搜索框按问题文本输入后带 keyword 重新请求当前 tab', async () => {
    vi.useFakeTimers()
    const wrapper = mountQuality()
    await flushPromises()
    api.listPendingSamples.mockClear()

    await wrapper.find('input.stub-input').setValue('黑屏')
    await vi.advanceTimersByTime(1200)
    await flushPromises()

    expect(api.listPendingSamples).toHaveBeenCalledWith({
      page: 1,
      page_size: 10,
      keyword: '黑屏',
    })
  })

  it('状态筛选下拉框在「全部样本」tab 才出现，且位于搜索框右侧', async () => {
    const wrapper = mountQuality()
    await flushPromises()

    // 默认「待我审核」tab 的工具条里不显示状态筛选（新增弹窗内的下拉不算）
    expect(wrapper.find('.quality-toolbar .stub-select').exists()).toBe(false)

    await wrapper.find('.stub-tab-all').trigger('click')
    await flushPromises()

    const html = wrapper.find('.quality-toolbar').html()
    const inputAt = html.indexOf('stub-input')
    const selectAt = html.indexOf('stub-select')
    const createAt = html.indexOf('新增</button>')
    expect(selectAt).toBeGreaterThan(-1)
    expect(selectAt).toBeGreaterThan(inputAt)
    expect(selectAt).toBeLessThan(createAt)
  })

  it('状态筛选选项不含「待我审核」「待复核」', async () => {
    const wrapper = mountQuality()
    await flushPromises()
    await wrapper.find('.stub-tab-all').trigger('click')
    await flushPromises()

    const labels = wrapper
      .findAll('.quality-toolbar .stub-select .stub-option')
      .map((node) => node.text())
    expect(labels).toEqual(['草稿', '审核中', '已生效', '已驳回', '已失效'])
    expect(labels).not.toContain('待我审核')
    expect(labels).not.toContain('待复核')
  })

  it('切换状态筛选保留搜索关键词并回到第 1 页', async () => {
    const wrapper = mountQuality()
    await flushPromises()
    await wrapper.find('.stub-tab-all').trigger('click')
    await flushPromises()

    await wrapper.find('input.stub-input').setValue('GPS')
    api.listGoldenSamples.mockClear()
    await wrapper.vm.$nextTick()

    // 直接触发状态筛选变化
    const vm: any = wrapper.vm
    vm.statusFilter = 'approved'
    vm.onStatusChange()
    await flushPromises()

    expect(api.listGoldenSamples).toHaveBeenLastCalledWith({
      status: 'approved',
      keyword: 'GPS',
      page: 1,
      page_size: 10,
    })
  })
})
