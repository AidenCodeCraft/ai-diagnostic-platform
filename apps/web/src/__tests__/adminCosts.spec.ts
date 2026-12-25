import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import Costs from '@/views/admin/Costs.vue'

const health = vi.hoisted(() => ({
  ingest: { total: 4, by_status: {}, by_stage: {}, failed: [], running_oldest_seconds: 0, healthy: true },
  retrieval: { window_hours: 24, count: 0, zero_hit_rate: 0, latency_ms: {}, conclusions: {} },
  vector: { embedding_provider: 'HashingEmbedder', is_semantic: true, milvus_available: true },
  image_cost: {
    window_hours: 24,
    images: 3,
    by_status: { succeeded: 2, failed: 1 },
    by_path: { ocr: 2 },
    ocr_pages: 3,
    vision_input_tokens: 1300,
    vision_output_tokens: 300,
    estimated_cost_yuan: 0.0079,
    unit_prices: { ocr_per_page: 0.0015 },
    failed_images: 1,
    success_rate: 0.66,
    avg_cost_yuan: 0.0026,
    cached_reuses: 1,
    cache_reuse_rate: 0.33,
    path_details: [
      { path: 'ocr', label: 'OCR 文本提取', count: 2, tokens: 900, avg_tokens: 450, cost_yuan: 0.004, cost_share: 0.5 },
    ],
    accounts: [],
    daily_trend: [{ bucket: '11-20', images: 3, cost_yuan: 0.0079 }],
    trend_granularity: 'day',
  },
  token_usage: {
    window_hours: 24,
    prompt_tokens: 1300,
    completion_tokens: 300,
    total_tokens: 1600,
    calls: 4,
    estimated_calls: 1,
    estimated_share: 0.25,
    estimated_cost_yuan: 0.005,
    avg_cost_yuan: 0.00125,
    cached_tokens: 200,
    cache_hit_rate: 0.15,
    account_total: 1,
    account_limit: 20,
    account_truncated: false,
    accounts: [
      {
        user_id: 1,
        username: 'admin',
        tokens: 1600,
        calls: 4,
        cost_yuan: 0.005,
        scenes: [{ scene: 'chat', label: '对话问答（流式）', tokens: 1600, calls: 4, cost_yuan: 0.005, share: 1 }],
      },
    ],
    scenes: [{ scene: 'chat', label: '对话问答（流式）', tokens: 1600, calls: 4, cost_yuan: 0.005, share: 1 }],
    providers: [
      {
        provider: 'deepseek',
        provider_label: 'DeepSeek',
        tokens: 1000,
        calls: 2,
        cost_yuan: 0.003,
        share: 0.625,
        pricing: {
          model_key: null,
          input_per_million: 2,
          output_per_million: 8,
          source: 'provider',
        },
      },
      {
        provider: 'mock',
        provider_label: 'Mock（本地模拟）',
        tokens: 300,
        calls: 1,
        cost_yuan: 0.001,
        share: 0.1875,
        pricing: {
          model_key: null,
          input_per_million: 2,
          output_per_million: 8,
          source: 'provider',
        },
      },
      {
        provider: 'qwen',
        provider_label: '通义千问',
        tokens: 600,
        calls: 2,
        cost_yuan: 0.002,
        share: 0.375,
        pricing: {
          model_key: null,
          input_per_million: 1,
          output_per_million: 4,
          source: 'catalog',
        },
      },
      {
        provider: 'demo-preview',
        provider_label: 'Demo 演示',
        tokens: 150,
        calls: 1,
        cost_yuan: 0.0005,
        share: 0.09375,
      },
      {
        provider: 'internal-preview',
        provider_label: 'Demo 模型',
        tokens: 50,
        calls: 1,
        cost_yuan: 0.0002,
        share: 0.03125,
      },
    ],
    sessions: [
      { session_id: 7, username: 'admin', tokens: 1600, calls: 4, cost_yuan: 0.005, last_used_at: '2026-11-20T09:30:00Z' },
    ],
    session_limit: 10,
    trend: [{ bucket: '11-20', tokens: 1600, calls: 4, cost_yuan: 0.005 }],
    trend_granularity: 'day',
    price_catalog: [
      {
        model_key: 'deepseek-v4-flash',
        provider: 'deepseek',
        label: 'DeepSeek V4 Flash',
        input_per_million: 2,
        output_per_million: 8,
        cached_input_per_million: 0.04,
        off_peak_input_per_million: 1,
        off_peak_output_per_million: 4,
      },
    ],
    price_sources: { deepseek: 'provider' },
    generated_at: '2026-11-20T00:00:00Z',
  },
  generated_at: '2026-11-20T00:00:00Z',
}))

vi.mock('@/api/pipeline', () => ({
  pipelineApi: { health: vi.fn().mockResolvedValue({ data: health }) },
}))

vi.mock('element-plus', () => ({
  ElMessage: { error: vi.fn(), success: vi.fn(), warning: vi.fn() },
  ElCard: { template: '<section class="el-card"><slot name="header" /><slot /></section>' },
  ElTag: { template: '<span class="el-tag"><slot /></span>' },
  ElButton: { template: '<button><slot /></button>' },
  ElSelect: { template: '<div><slot /></div>' },
  ElOption: { props: ['label'], template: '<div>{{ label }}</div>' },
  ElTable: { props: ['data'], template: '<div class="el-table" />' },
  ElTableColumn: { template: '<div />' },
  // 两个 tab 都渲染，便于断言两边的文案
  ElTabs: { template: '<div class="el-tabs"><slot /></div>' },
  ElTabPane: { props: ['label'], template: '<section class="el-tab-pane">{{ label }}<slot /></section>' },
}))

const stubs = {
  'el-card': { template: '<div class="el-card"><slot name="header" /><slot /></div>' },
  'el-tag': { template: '<span class="el-tag"><slot /></span>' },
  'el-button': { template: '<button><slot /></button>' },
  'el-select': { template: '<div><slot /></div>' },
  'el-option': true,
  'el-table': true,
  'el-table-column': true,
  'el-tabs': { template: '<div><slot /></div>' },
  'el-tab-pane': { props: ['label'], template: '<section>{{ label }}<slot /></section>' },
}

describe('费用页', () => {
  it('渲染截图识别成本与 Token 消耗两块内容', async () => {
    const wrapper = mount(Costs, { global: { stubs } })
    await flushPromises()

    const text = wrapper.text()
    // 截图识别成本
    expect(text).toContain('截图识别成本')
    expect(text).toContain('1600')          // 视觉 tokens 合计（输入 1300 + 输出 300）
    expect(text).toContain('¥0.0079')       // 估算费用
    // Token 消耗
    expect(text).toContain('Token 消耗')
    expect(text).toContain('缓存命中率')
    expect(text).toContain('供应商分布')
    expect(text).toContain('消耗最高的会话')
    // 扁平结构：tab 之下不再重复同名卡片标题
    expect(text).not.toContain('Token 消耗统计')
  })

  it('title 为「费用」并带时间窗选择', async () => {
    const wrapper = mount(Costs, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).toContain('费用')
    expect(wrapper.text()).toContain('当天')
    expect(wrapper.text()).not.toContain('近 24 小时')
  })

  it('快照时间不带时区后缀', async () => {
    const wrapper = mount(Costs, { global: { stubs } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('UTC+08:00')
    expect(wrapper.text()).toContain('快照时间：')
  })

  it('会话 Top N 带账号与时间列，并在供应商分布上声明单价来源', async () => {
    const wrapper = mount(Costs, { global: { stubs } })
    await flushPromises()
    const text = wrapper.text()
    // 单价来源由「供应商分布与单价来源」表按行给出（定价注释块已按需求下线）
    expect(text).toContain('供应商分布与单价来源')
    expect(text).toContain('单价来源')
  })

  it('供应商分布隐藏 Mock/Demo 记账行，保留真实供应商顺序与费用汇总', async () => {
    const tableStub = {
      props: ['data'],
      template: `<div class="el-table">
        <div v-for="(row, index) in data || []" :key="row.provider || row.rowKey || index" class="stub-table-row">{{ row.provider }}|{{ row.provider_label }}|{{ row.tokens }}|{{ row.calls }}|{{ row.cost_yuan }}</div>
        <slot />
      </div>`,
    }
    const wrapper = mount(Costs, {
      global: { stubs: { ...stubs, 'el-table': tableStub } },
    })
    await flushPromises()

    const distribution = wrapper.findAll('.sub-block').find(
      block => block.find('.sub-title').exists() && block.find('.sub-title').text() === '供应商分布与单价来源',
    )
    expect(distribution, '存在真实供应商时应展示供应商分布').toBeTruthy()
    expect(distribution!.findAll('.stub-table-row').map(row => row.text())).toEqual([
      'deepseek|DeepSeek|1000|2|0.003',
      'qwen|通义千问|600|2|0.002',
    ])
    expect(distribution!.text()).not.toMatch(/mock|demo|演示/i)

    // 过滤只作用于展示行：调用次数、总 tokens 与估算费用仍保持后端汇总口径
    const metrics = wrapper.findAll('.metrics .metric')
    const metricValue = (label: string) => metrics.find(item => item.find('.k').text() === label)
      ?.find('.v').text()
    expect(metricValue('总 tokens')).toBe('1,600')
    expect(metricValue('估算费用')).toBe('¥0.0050')
    expect(wrapper.find('.pane-sub').text()).toContain('4 次调用')
  })
})
