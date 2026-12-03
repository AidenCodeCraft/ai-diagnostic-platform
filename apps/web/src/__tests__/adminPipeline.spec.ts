import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import Pipeline from '@/views/admin/Pipeline.vue'

const health = vi.hoisted(() => ({
  ingest: {
    total: 4,
    by_status: { succeeded: 3, failed: 1 },
    by_stage: {
      parse: { succeeded: 2 },
      template: { failed: 1, running: 1 },
    },
    failed: [{ task_id: '1:template:0', stage: 'template', error: 'boom' }],
    running_oldest_seconds: 130,
    healthy: false,
  },
  retrieval: {
    window_hours: 24,
    count: 10,
    zero_hit_rate: 0.2,
    ineffective_rate: 0.2,
    latency_ms: { p50: 120, p95: 480, max: 900 },
    conclusions: { answered: 8, ask_slot: 2 },
    conclusion_breakdown: [
      { conclusion: 'answered', label: '已回答', count: 8, share: 0.8, ineffective: false },
      { conclusion: 'ask_slot', label: '需补槽位', count: 2, share: 0.2, ineffective: true },
    ],
  },
  vector: {
    embedding_provider: 'HashingEmbedder',
    is_semantic: false,
    milvus_available: true,
    schema_error: null,
    entities: 292,
  },
  image_cost: {
    window_hours: 24,
    images: 3,
    by_status: { succeeded: 2, failed: 1 },
    by_path: { ocr: 2 },
    ocr_pages: 3,
    vision_input_tokens: 1300,
    vision_output_tokens: 300,
    estimated_cost_yuan: 0.0079,
    unit_prices: {},
  },
  generated_at: '2026-11-20T00:00:00Z',
}))

vi.mock('@/api/pipeline', () => ({
  pipelineApi: { health: vi.fn().mockResolvedValue({ data: health }) },
}))

// 页面只依赖 Element Plus 的容器/提示组件，这里给最小实现，
// 表格类组件不参与断言（数据用 metrics 区块展示）
vi.mock('element-plus', () => ({
  ElMessage: { error: vi.fn(), success: vi.fn(), warning: vi.fn() },
  ElCard: { template: '<section class="el-card"><slot name="header" /><slot /></section>' },
  ElAlert: { props: ['title'], template: '<div class="el-alert">{{ title }}</div>' },
  ElTag: { template: '<span class="el-tag"><slot /></span>' },
  ElButton: { template: '<button><slot /></button>' },
  ElSelect: { template: '<div><slot /></div>' },
  ElOption: { props: ['label'], template: '<div>{{ label }}</div>' },
  ElTable: { props: ['data'], template: '<div class="el-table" />' },
  ElTableColumn: { template: '<div />' },
}))

const stubs = {
  'el-card': { template: '<div class="el-card"><slot name="header" /><slot /></div>' },
  'el-alert': { props: ['title'], template: '<div class="el-alert">{{ title }}</div>' },
  'el-tag': { template: '<span class="el-tag"><slot /></span>' },
  'el-button': { template: '<button><slot /></button>' },
  'el-select': { template: '<div><slot /></div>' },
  'el-option': { props: ['label'], template: '<div>{{ label }}</div>' },
  'el-table': true,
  'el-table-column': true,
}

describe('运行监控页', () => {
  it('渲染预处理链与检索质量', async () => {
    const wrapper = mount(Pipeline, { global: { stubs } })
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('预处理链')
    expect(text).toContain('检索质量')
    expect(text).toContain('20.0%')          // 零命中率
    expect(text).toContain('1:template:0')   // 失败任务
  })

  it('费用统计已迁出运行监控', async () => {
    const wrapper = mount(Pipeline, { global: { stubs } })
    await flushPromises()

    const text = wrapper.text()
    expect(text).not.toContain('截图识别成本')
    expect(text).not.toContain('Token 消耗统计')
  })

  it('embedding 是哈希兜底时给出明确告警', async () => {
    const wrapper = mount(Pipeline, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('哈希兜底')
  })

  it('时间范围首项为「当天」', async () => {
    const wrapper = mount(Pipeline, { global: { stubs } })
    await flushPromises()
    const text = wrapper.text()
    expect(text).toContain('当天')
    expect(text).not.toContain('近 24 小时')
  })

  it('时间展示不带时区后缀', async () => {
    const wrapper = mount(Pipeline, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('UTC+08:00')
  })

  it('检索质量给出提问数 / 已回答数 / 有效率', async () => {
    const wrapper = mount(Pipeline, { global: { stubs } })
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('提问数')
    expect(text).toContain('已回答数')
    expect(text).toContain('有效率')
    // count=10、answered=8 → 有效率 80.0%
    expect(text).toContain('80.0%')
  })

  it('当天无检索记录时，提问数与已回答数为 0、有效率显示「—」', async () => {
    // 回归用例：此前用滚动 24 小时窗口，会把昨天的记录算进「当天」，
    // 导致一天没有对话也显示「提问数 1 / 已回答 1 / 有效率 100%」。
    const empty = JSON.parse(JSON.stringify(health))
    empty.retrieval.count = 0
    empty.retrieval.conclusions = {}
    empty.retrieval.conclusion_breakdown = []
    empty.retrieval.zero_hit_rate = null
    empty.retrieval.ineffective_rate = null
    empty.retrieval.latency_ms = { p50: null, p95: null, p99: null, max: null }
    const api = await import('@/api/pipeline')
    ;(api.pipelineApi.health as any).mockResolvedValueOnce({ data: empty })

    const wrapper = mount(Pipeline, { global: { stubs } })
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('提问数')
    expect(text).toContain('已回答数')
    // 两种情况都不允许出现 100.0% 的「有效率」
    expect(text).not.toContain('100.0%')
    // 无数据时给出明确说明，而不是静默显示比率
    expect(text).toContain('没有检索记录')
  })
})
