import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const qualityApi = vi.hoisted(() => ({
  listGoldenSamples: vi.fn(),
  listPendingSamples: vi.fn(),
  listSampleReviews: vi.fn(),
  getRetrievalTrace: vi.fn(),
  createGoldenSample: vi.fn(),
  reviewGoldenSample: vi.fn(),
  confirmGoldenSample: vi.fn(),
  supersedeGoldenSample: vi.fn(),
  deleteGoldenSample: vi.fn(),
  getGoldenStats: vi.fn(),
  getRegressionGate: vi.fn(),
  getSampleSnapshot: vi.fn(),
  captureSampleSnapshot: vi.fn(),
  exportGoldenSamples: vi.fn(),
  importGoldenSamples: vi.fn(),
  getImportTemplate: vi.fn(),
  getGoldenSample: vi.fn(),
  getSlotVocabulary: vi.fn(),
  roleLabel: (role: string) => role,
  sampleStatusLabel: (status: string) => ({ text: status, type: 'info' }),
}))
vi.mock('@/api/quality', () => qualityApi)

const failuresApi = vi.hoisted(() => ({
  listRegressionFailures: vi.fn(),
  getRegressionFailureOptions: vi.fn(),
  getRegressionFailure: vi.fn(),
  updateRegressionFailure: vi.fn(),
  requestFailureRerun: vi.fn(),
}))
vi.mock('@/api/regressionFailures', () => failuresApi)

// 路由 query 需要可响应，才能验证挂载后 query.tab 变为 attribution 的重定向场景
const routeHolder = vi.hoisted(() => ({ route: null as any }))
const routerPush = vi.hoisted(() => vi.fn())
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  const route = reactive({ query: {} as Record<string, any> })
  routeHolder.route = route
  return {
    useRoute: () => route,
    useRouter: () => ({ push: routerPush }),
  }
})

import Quality from '@/views/admin/Quality.vue'
import RegressionFailures from '@/views/admin/RegressionFailures.vue'

const stubs = {
  'el-button': {
    props: ['type', 'size'],
    template: '<button :class="[\'el-button\', type ? `el-button--${type}` : \'\']"><slot /></button>',
  },
  'el-input': {
    props: ['modelValue', 'placeholder', 'clearable', 'type'],
    emits: ['update:modelValue', 'clear', 'keyup'],
    template: '<input class="stub-input" :value="modelValue" :placeholder="placeholder" @input="$emit(\'update:modelValue\', $event.target.value)" />',
  },
  'el-input-number': {
    props: ['modelValue', 'min', 'max'],
    template: '<input class="stub-input-number" type="number" />',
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
      '<button class="stub-tab-mine" @click="$emit(\'update:modelValue\', \'mine\'); $emit(\'tab-change\', \'mine\')">mine</button>' +
      '<button class="stub-tab-pending" @click="$emit(\'update:modelValue\', \'pending\'); $emit(\'tab-change\', \'pending\')">pending</button>' +
      '<button class="stub-tab-recheck" @click="$emit(\'update:modelValue\', \'recheck\'); $emit(\'tab-change\', \'recheck\')">recheck</button>' +
      '<button class="stub-tab-all" @click="$emit(\'update:modelValue\', \'all\'); $emit(\'tab-change\', \'all\')">all</button>' +
      '<button class="stub-tab-attribution" @click="$emit(\'update:modelValue\', \'attribution\'); $emit(\'tab-change\', \'attribution\')">attribution</button>' +
      '</div>',
  },
  'el-tab-pane': {
    props: ['label', 'name'],
    template: '<div class="stub-pane" :data-pane="name" :data-label="label"><slot /></div>',
  },
  'el-table': {
    props: ['data'],
    template: '<div class="stub-table" :data-rows="data ? data.length : 0"><slot /></div>',
  },
  'el-table-column': {
    props: ['label', 'prop', 'type', 'width', 'minWidth', 'fixed', 'showOverflowTooltip', 'selectable'],
    template: '<div class="stub-column" :data-label="label" :data-prop="prop" />',
  },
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

function clearGoldenCalls() {
  qualityApi.listGoldenSamples.mockClear()
  qualityApi.listPendingSamples.mockClear()
  qualityApi.getGoldenStats.mockClear()
  qualityApi.getRegressionGate.mockClear()
  qualityApi.exportGoldenSamples.mockClear()
}

function expectNoGoldenCalls() {
  expect(qualityApi.listGoldenSamples).not.toHaveBeenCalled()
  expect(qualityApi.listPendingSamples).not.toHaveBeenCalled()
  expect(qualityApi.getGoldenStats).not.toHaveBeenCalled()
  expect(qualityApi.getRegressionGate).not.toHaveBeenCalled()
  expect(qualityApi.exportGoldenSamples).not.toHaveBeenCalled()
}

beforeEach(() => {
  routeHolder.route.query = {}
  routerPush.mockReset()
  qualityApi.listGoldenSamples.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10 })
  qualityApi.listPendingSamples.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10 })
  qualityApi.listSampleReviews.mockResolvedValue({ items: [] })
  qualityApi.getRetrievalTrace.mockResolvedValue(null)
  qualityApi.getGoldenSample.mockResolvedValue(null)
  qualityApi.getGoldenStats.mockResolvedValue({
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
  qualityApi.getRegressionGate.mockResolvedValue({
    latest: [], last_status: null, consecutive_failures: 0, total: 0, gates: {},
  })
  qualityApi.getSampleSnapshot.mockResolvedValue({ reference: '', snapshot: null })
  qualityApi.exportGoldenSamples.mockResolvedValue(new Blob(['']))
  failuresApi.getRegressionFailureOptions.mockResolvedValue({
    cause_codes: [{ code: 'knowledge_missing', label: '知识缺失' }],
    statuses: [{ code: 'open', label: '待归因' }],
  })
  failuresApi.listRegressionFailures.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 })
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
  vi.useRealTimers()
  vi.clearAllMocks()
})

describe('Quality 页签：失败归因（嵌入式工作台）', () => {
  it('最后一个页签是「失败归因」，默认停留在「我创建」且不挂载归因工作台', async () => {
    const wrapper = mountQuality()
    await flushPromises()

    const panes = wrapper.findAll('.stub-pane')
    expect(panes.map(pane => pane.attributes('data-pane'))).toEqual([
      'mine', 'pending', 'recheck', 'all', 'attribution',
    ])
    expect(panes[4].attributes('data-label')).toBe('失败归因')

    const vm: any = wrapper.vm
    expect(vm.activeTab).toBe('mine')
    expect(wrapper.find('.failure-page').exists()).toBe(false)
    expect(wrapper.find('.quality-toolbar').exists()).toBe(true)
    expect(qualityApi.listGoldenSamples).toHaveBeenCalledWith({
      mine: true,
      status: undefined,
      keyword: undefined,
      page: 1,
      page_size: 10,
    })
    expect(failuresApi.getRegressionFailureOptions).not.toHaveBeenCalled()
    expect(failuresApi.listRegressionFailures).not.toHaveBeenCalled()
  })

  it('切到 attribution 时不请求任何黄金样本 API，隐藏黄金工具条与体检条，并挂载嵌入式归因工作台', async () => {
    const wrapper = mountQuality()
    await flushPromises()
    clearGoldenCalls()

    await wrapper.find('.stub-tab-attribution').trigger('click')
    await flushPromises()

    const vm: any = wrapper.vm
    expect(vm.activeTab).toBe('attribution')
    expectNoGoldenCalls()
    expect(wrapper.find('.quality-toolbar').exists()).toBe(false)
    expect(wrapper.find('.quality-health').exists()).toBe(false)

    const pane = wrapper.find('.stub-pane[data-pane="attribution"]')
    const workbench = pane.find('.failure-page.embedded')
    expect(workbench.exists()).toBe(true)
    expect(workbench.find('.page-head').exists()).toBe(false)
    expect(workbench.find('.failure-toolbar').exists()).toBe(true)
    expect(workbench.text()).toContain('批量重跑选中')
    expect(failuresApi.getRegressionFailureOptions).toHaveBeenCalledTimes(1)
    expect(failuresApi.listRegressionFailures).toHaveBeenCalledTimes(1)
    expect(failuresApi.listRegressionFailures).toHaveBeenCalledWith({ page: 1, page_size: 20 })
  })

  it('归因页签激活时，搜索防抖、刷新与导出都安全跳过，不会误触黄金样本 API', async () => {
    vi.useFakeTimers()
    const wrapper = mountQuality()
    await flushPromises()
    await wrapper.find('.stub-tab-attribution').trigger('click')
    await flushPromises()
    clearGoldenCalls()

    const vm: any = wrapper.vm
    vm.keyword = '黑屏'
    await vi.advanceTimersByTime(1200)
    await flushPromises()
    await vm.refresh()
    await vm.onExport('jsonl')
    vm.onExport('advanced')
    await vm.confirmAdvancedExport()
    await flushPromises()

    expect(vm.activeTab).toBe('attribution')
    expect(vm.exportDialogVisible).toBe(false)
    expectNoGoldenCalls()
  })

  it('初始直达查询 ?tab=attribution 直接进入归因页签，不请求黄金列表与体检条', async () => {
    routeHolder.route.query = { tab: 'attribution' }

    const wrapper = mountQuality()
    await flushPromises()

    const vm: any = wrapper.vm
    expect(vm.activeTab).toBe('attribution')
    expect(wrapper.find('.quality-toolbar').exists()).toBe(false)
    expect(wrapper.find('.quality-health').exists()).toBe(false)
    const workbench = wrapper.find('.stub-pane[data-pane="attribution"] .failure-page.embedded')
    expect(workbench.exists()).toBe(true)
    expect(workbench.find('.failure-toolbar').exists()).toBe(true)
    expect(failuresApi.getRegressionFailureOptions).toHaveBeenCalledTimes(1)
    expect(failuresApi.listRegressionFailures).toHaveBeenCalledTimes(1)
    expectNoGoldenCalls()
  })

  it('从初始归因页签切回黄金页签时，按需加载黄金列表与体检条', async () => {
    routeHolder.route.query = { tab: 'attribution' }
    const wrapper = mountQuality()
    await flushPromises()
    clearGoldenCalls()

    await wrapper.find('.stub-tab-mine').trigger('click')
    await flushPromises()

    const vm: any = wrapper.vm
    expect(vm.activeTab).toBe('mine')
    expect(wrapper.find('.failure-page').exists()).toBe(false)
    expect(wrapper.find('.quality-toolbar').exists()).toBe(true)
    expect(wrapper.find('.quality-health').exists()).toBe(true)
    expect(qualityApi.listGoldenSamples).toHaveBeenCalledWith({
      mine: true,
      status: undefined,
      keyword: undefined,
      page: 1,
      page_size: 10,
    })
    expect(qualityApi.getGoldenStats).toHaveBeenCalledTimes(1)
    expect(qualityApi.getRegressionGate).toHaveBeenCalledTimes(1)
  })

  it.each([
    { label: '无 query 参数', query: {} },
    { label: '其它 tab 值', query: { tab: 'all' } },
    { label: '无关 query', query: { foo: 'bar' } },
  ])('$label 时仍默认「我创建」并按原逻辑加载黄金列表', async ({ query }) => {
    routeHolder.route.query = query

    const wrapper = mountQuality()
    await flushPromises()

    const vm: any = wrapper.vm
    expect(vm.activeTab).toBe('mine')
    expect(wrapper.find('.failure-page').exists()).toBe(false)
    expect(wrapper.find('.quality-toolbar').exists()).toBe(true)
    expect(qualityApi.listGoldenSamples).toHaveBeenCalledWith({
      mine: true,
      status: undefined,
      keyword: undefined,
      page: 1,
      page_size: 10,
    })
    expect(failuresApi.getRegressionFailureOptions).not.toHaveBeenCalled()
    expect(failuresApi.listRegressionFailures).not.toHaveBeenCalled()
  })

  it('挂载后 route.query.tab 变为 attribution 时切换页签（兼容旧路由重定向）', async () => {
    const wrapper = mountQuality()
    await flushPromises()
    const vm: any = wrapper.vm
    expect(vm.activeTab).toBe('mine')
    clearGoldenCalls()

    routeHolder.route.query = { tab: 'attribution' }
    await flushPromises()

    expect(vm.activeTab).toBe('attribution')
    expect(wrapper.find('.quality-toolbar').exists()).toBe(false)
    expect(wrapper.find('.quality-health').exists()).toBe(false)
    expect(wrapper.find('.failure-page.embedded').exists()).toBe(true)
    expect(failuresApi.getRegressionFailureOptions).toHaveBeenCalledTimes(1)
    expect(failuresApi.listRegressionFailures).toHaveBeenCalledTimes(1)
    expectNoGoldenCalls()
  })
})

describe('RegressionFailures embedded prop', () => {
  it('默认独立挂载保留页头；embedded 时隐藏页头并加 embedded 类', async () => {
    const standalone = mount(RegressionFailures, {
      global: { stubs, directives: { loading: () => {} } },
    })
    wrappers.push(standalone)
    await flushPromises()

    expect(standalone.find('.failure-page').exists()).toBe(true)
    expect(standalone.find('.failure-page').classes()).not.toContain('embedded')
    expect(standalone.find('.failure-page .page-head').exists()).toBe(true)
    expect(standalone.find('.page-head').text()).toContain('失败归因工作台')
    expect(failuresApi.getRegressionFailureOptions).toHaveBeenCalledTimes(1)
    expect(failuresApi.listRegressionFailures).toHaveBeenCalledTimes(1)

    failuresApi.getRegressionFailureOptions.mockClear()
    failuresApi.listRegressionFailures.mockClear()

    const embedded = mount(RegressionFailures, {
      props: { embedded: true },
      global: { stubs, directives: { loading: () => {} } },
    })
    wrappers.push(embedded)
    await flushPromises()

    expect(embedded.find('.failure-page').classes()).toContain('embedded')
    expect(embedded.find('.page-head').exists()).toBe(false)
    expect(embedded.find('.failure-toolbar').exists()).toBe(true)
    expect(failuresApi.getRegressionFailureOptions).toHaveBeenCalledTimes(1)
    expect(failuresApi.listRegressionFailures).toHaveBeenCalledTimes(1)
  })
})
