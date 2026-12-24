import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = vi.hoisted(() => ({
  listGoldenSamples: vi.fn(),
  listPendingSamples: vi.fn(),
  listSampleReviews: vi.fn(),
  getRetrievalTrace: vi.fn(),
  getGoldenSample: vi.fn(),
  getGoldenStats: vi.fn(),
  getRegressionGate: vi.fn(),
  getSampleSnapshot: vi.fn(),
}))

const routeState = vi.hoisted(() => ({ query: {} as Record<string, any> }))
const routerPush = vi.hoisted(() => vi.fn())

vi.mock('@/api/quality', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/quality')>()
  return {
    ...actual,
    listGoldenSamples: api.listGoldenSamples,
    listPendingSamples: api.listPendingSamples,
    listSampleReviews: api.listSampleReviews,
    getRetrievalTrace: api.getRetrievalTrace,
    getGoldenSample: api.getGoldenSample,
    getGoldenStats: api.getGoldenStats,
    getRegressionGate: api.getRegressionGate,
    getSampleSnapshot: api.getSampleSnapshot,
  }
})

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ push: routerPush }),
}))

import Quality from '@/views/admin/Quality.vue'

const paged = { items: [] as any[], total: 0, page: 1, page_size: 10 }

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
      '<button class="stub-tab-mine" @click="$emit(\'update:modelValue\', \'mine\'); $emit(\'tab-change\', \'mine\')">mine</button>' +
      '<button class="stub-tab-pending" @click="$emit(\'update:modelValue\', \'pending\'); $emit(\'tab-change\', \'pending\')">pending</button>' +
      '<button class="stub-tab-recheck" @click="$emit(\'update:modelValue\', \'recheck\'); $emit(\'tab-change\', \'recheck\')">recheck</button>' +
      '<button class="stub-tab-all" @click="$emit(\'update:modelValue\', \'all\'); $emit(\'tab-change\', \'all\')">all</button>' +
      '</div>',
  },
  'el-tab-pane': {
    props: ['label', 'name'],
    template: '<div class="stub-pane" :data-pane="name" :data-label="label"><slot /></div>',
  },
  'el-table': {
    props: ['data', 'rowClassName'],
    template:
      '<div class="stub-table" :data-rows="data ? data.length : 0">' +
      '<div v-for="(row, i) in (data || [])" :key="i" class="stub-row" :data-row-id="row && row.id" ' +
      ':class="typeof rowClassName === \'function\' ? rowClassName({ row, rowIndex: i }) : \'\'"><slot /></div></div>',
  },
  'el-table-column': {
    props: ['label', 'prop'],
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

function makeSample(overrides: Record<string, any> = {}) {
  return {
    id: 7,
    question: '待完善问题',
    expected_answer: '',
    expected_conclusion: 'answered',
    category: '显示异常',
    device_model: 'L13',
    status: 'draft',
    sample_version: 1,
    review_chain: [],
    review_step: 0,
    slots: null,
    kb_expected: [],
    log_expected: null,
    trace_id: null,
    pipeline_version: null,
    kb_version: null,
    prompt_version: null,
    replay_snapshot_ref: null,
    ...overrides,
  }
}

beforeEach(() => {
  routeState.query = {}
  routerPush.mockReset()
  api.listGoldenSamples.mockResolvedValue({ ...paged })
  api.listPendingSamples.mockResolvedValue({ ...paged })
  api.listSampleReviews.mockResolvedValue({ items: [] })
  api.getRetrievalTrace.mockResolvedValue(null)
  api.getGoldenSample.mockReset()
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
  vi.clearAllMocks()
})

describe('黄金样本页：query 定位样本（O1 下一步）', () => {
  it('按 sample_id 拉取样本、切到全部样本并高亮、打开详情；显示 query 带来的来源反馈并可返回原反馈', async () => {
    routeState.query = { sample_id: '7', feedback_id: '3' }
    const sample = makeSample()
    api.getGoldenSample.mockResolvedValueOnce(sample)
    api.listGoldenSamples.mockResolvedValue({ items: [sample], total: 1, page: 1, page_size: 20 })

    const wrapper = mountQuality()
    await flushPromises()

    expect(api.getGoldenSample).toHaveBeenCalledWith(7)
    const banner = wrapper.find('[data-testid="sample-focus-banner"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('已定位到样本 #7')
    expect(banner.text()).toContain('来源反馈 #3')
    const highlighted = wrapper.find('.stub-row.row-focus-sample')
    expect(highlighted.exists()).toBe(true)
    expect(highlighted.attributes('data-row-id')).toBe('7')

    // 详情已打开：期望答案为空时仍按草稿提示，不自动填充
    expect(wrapper.text()).toContain('待完善问题')
    expect(wrapper.text()).toContain('未填写 —— 该样本无法判定答案对错')
    expect(wrapper.find('[data-testid="sample-source-feedback"]').text()).toBe('反馈 #3')

    await wrapper.find('[data-testid="sample-return-feedback"]').trigger('click')
    expect(routerPush).toHaveBeenCalledWith({ path: '/admin/audit', query: { feedback_id: '3' } })
  })

  it('API 返回 source_feedback_id 时优先使用后端字段（query 回退只用于缺失时）', async () => {
    routeState.query = { sample_id: '7', feedback_id: '3' }
    const sample = makeSample({ source_feedback_id: 55, source_type: 'feedback' })
    api.getGoldenSample.mockResolvedValueOnce(sample)
    api.listGoldenSamples.mockResolvedValue({ items: [sample], total: 1, page: 1, page_size: 20 })

    const wrapper = mountQuality()
    await flushPromises()

    expect(wrapper.find('[data-testid="sample-source-feedback"]').text()).toBe('反馈 #55')
    await wrapper.find('[data-testid="sample-return-feedback"]').trigger('click')
    expect(routerPush).toHaveBeenCalledWith({ path: '/admin/audit', query: { feedback_id: '55' } })
  })

  it('无 sample_id query 时不触发定位；sample_id 仅接受正整数', async () => {
    const wrapper = mountQuality()
    await flushPromises()
    expect(api.getGoldenSample).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="sample-focus-banner"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="sample-return-feedback"]').exists()).toBe(false)
    wrapper.unmount()

    routeState.query = { sample_id: 'abc' }
    const second = mountQuality()
    await flushPromises()
    expect(api.getGoldenSample).not.toHaveBeenCalled()
    expect(second.find('[data-testid="sample-focus-banner"]').exists()).toBe(false)
  })

  it('sample_id 定位失败时提示且不崩溃', async () => {
    routeState.query = { sample_id: '999' }
    api.getGoldenSample.mockRejectedValueOnce({ response: { data: { detail: '样本不存在' } } })

    const wrapper = mountQuality()
    await flushPromises()

    expect(api.getGoldenSample).toHaveBeenCalledWith(999)
    expect(wrapper.find('[data-testid="sample-focus-banner"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="sample-source-feedback"]').exists()).toBe(false)
  })
})
