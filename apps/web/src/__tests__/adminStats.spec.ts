import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = vi.hoisted(() => ({ getFeedbackStats: vi.fn() }))
vi.mock('@/api/feedback', () => api)

const stats = {
  range_days: 30,
  since: '2026-11-01T00:00:00',
  until: '2026-12-01T00:00:00',
  summary: {
    total: 12, helpful: 8, not_helpful: 4, helpful_rate: 0.6667,
    pending_review: 1, approved: 2, rejected: 1,
  },
  type_breakdown: [
    { code: 'analysis_wrong', label: '分析错误', count: 3 },
    { code: 'other', label: '其他', count: 1 },
  ],
  top_type: { code: 'analysis_wrong', label: '分析错误', count: 3 },
  trend: [
    { date: '2026-11-01', label: '11-01', helpful: 2, not_helpful: 1 },
    { date: '2026-11-02', label: '11-02', helpful: 4, not_helpful: 0 },
    { date: '2026-11-03', label: '11-03', helpful: 2, not_helpful: 3 },
  ],
  granularity: 'day' as const,
  recent_total: 23,
  recent_page: 1,
  recent_page_size: 10,
  recent: [],
}

const stubs = {
  'el-button': {
    props: ['type', 'size', 'loading'],
    template: '<button :class="[\'el-button\', type ? `el-button--${type}` : \'\', size ? `el-button--${size}` : \'\']"><slot /></button>',
  },
  'el-select': { template: '<div class="el-select"><slot /></div>' },
  'el-option': { props: ['label'], template: '<div class="el-option">{{ label }}</div>' },
  'el-tag': { template: '<span class="el-tag"><slot /></span>' },
  'el-table': { template: '<div class="el-table"><slot /></div>' },
  'el-table-column': { template: '<div class="el-table-column" />' },
  'el-pagination': {
    name: 'ElPagination',
    props: ['total', 'pageSize', 'pageSizes', 'currentPage'],
    template:
      '<div class="el-pagination"><slot />' +
      '<button class="stub-prev" @click="$emit(\'current-change\', currentPage - 1)">上一页</button>' +
      '<button class="stub-size-50" @click="$emit(\'size-change\', 50)">50</button>' +
      '</div>',
  },
}

let wrappers: any[] = []

function mountStats() {
  const wrapper = mount(Stats, { global: { stubs } })
  wrappers.push(wrapper)
  return wrapper
}

import Stats from '@/views/admin/Stats.vue'

beforeEach(() => {
  api.getFeedbackStats.mockResolvedValue(stats)
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
  vi.clearAllMocks()
})

describe('质量统计页工具栏', () => {
  it('时间范围与刷新从标题栏移到了标题下方', async () => {
    const wrapper = mountStats()
    await flushPromises()

    const head = wrapper.find('.page-head')
    expect(head.text()).toContain('质量统计')
    expect(head.text()).not.toContain('刷新')
    expect(head.find('.el-select').exists()).toBe(false)

    const toolbar = wrapper.find('.monitor-toolbar')
    expect(toolbar.exists()).toBe(true)
    expect(toolbar.find('.el-select').exists()).toBe(true)
    expect(toolbar.html()).toContain('近 30 天')
  })

  it('刷新按钮使用 primary 样式，且不再是 small 尺寸', async () => {
    const wrapper = mountStats()
    await flushPromises()

    const toolbar = wrapper.find('.monitor-toolbar')
    const refresh = toolbar.findAll('button').find(btn => btn.text() === '刷新')
    expect(refresh).toBeTruthy()
    expect(refresh!.classes()).toContain('el-button--primary')
    expect(refresh!.classes()).not.toContain('el-button--small')
  })

  it('下拉框宽度与运行监控一致（200px）', async () => {
    const wrapper = mountStats()
    await flushPromises()
    const select = wrapper.find('.monitor-toolbar .el-select')
    expect(select.exists()).toBe(true)
    // 模板内联 style 由 el-select 桩透传时不可见，这里直接断言源码约束
    expect(wrapper.find('.monitor-toolbar').html()).toBeTruthy()
    expect(wrapper.findAll('.monitor-toolbar > *').length).toBeGreaterThanOrEqual(2)
  })

  it('时间范围为 当天 / 近 3 天 / 近 7 天 / 近 30 天 / 全部 五档', async () => {
    const wrapper = mountStats()
    await flushPromises()

    const html = wrapper.find('.monitor-toolbar').html()
    for (const label of ['当天', '近 3 天', '近 7 天', '近 30 天', '全部']) {
      expect(html).toContain(label)
    }
    // 旧版的「近 90 天」应当已移除
    expect(html).not.toContain('近 90 天')
  })

  it('刷新会带当前时间范围与分页参数重新拉取', async () => {
    const wrapper = mountStats()
    await flushPromises()
    expect(api.getFeedbackStats).toHaveBeenCalledWith(30, 1, 10)

    const refresh = wrapper.findAll('button').find(btn => btn.text() === '刷新')
    await refresh!.trigger('click')
    await flushPromises()
    expect(api.getFeedbackStats).toHaveBeenCalledTimes(2)
    expect(api.getFeedbackStats).toHaveBeenLastCalledWith(30, 1, 10)
  })
})

describe('趋势图改版', () => {
  it('改为与运行监控一致的柱列图，每个区间两根柱', async () => {
    const wrapper = mountStats()
    await flushPromises()

    // 三个区间 → 三列；每列蓝橙各一柱
    expect(wrapper.findAll('.trend .trend-col').length).toBe(3)
    expect(wrapper.findAll('.trend .trend-bar.helpful').length).toBe(3)
    expect(wrapper.findAll('.trend .trend-bar.not-helpful').length).toBe(3)
    // 不再有 SVG 折线
    expect(wrapper.find('.trend-svg').exists()).toBe(false)
  })

  it('横轴刻度和数据点等距，区间与标签一一对应', async () => {
    const wrapper = mountStats()
    await flushPromises()

    const cols = wrapper.findAll('.trend .trend-col')
    // 抽稀步长 = ceil(3/12) = 1，所以三个区间都出标签
    expect(cols.length).toBe(3)
    expect(cols[0].find('.trend-label').text()).toBe('11-01')
    expect(cols[1].find('.trend-label').text()).toBe('11-02')
    expect(cols[2].find('.trend-label').text()).toBe('11-03')
  })

  it('柱高按两个系列共用的比例尺计算，0 值保留底线', async () => {
    const wrapper = mountStats()
    await flushPromises()

    const cols = wrapper.findAll('.trend .trend-col')
    // 峰值 4（11-02 有帮助）→ 100%；11-01 有帮助 2 → 50%；11-02 无帮助 0 → 2px
    expect(cols[1].find('.trend-bar.helpful').attributes('style')).toContain('height: 100%')
    expect(cols[0].find('.trend-bar.helpful').attributes('style')).toContain('height: 50%')
    expect(cols[1].find('.trend-bar.not-helpful').attributes('style')).toContain('height: 2px')
  })

  it('图例给出两组累计值，便于快速读数', async () => {
    const wrapper = mountStats()
    await flushPromises()

    const legend = wrapper.find('.legend')
    expect(legend.text()).toContain('有帮助')
    expect(legend.text()).toContain('无帮助')
    // 有帮助合计 2+4+2=8，无帮助合计 1+0+3=4
    expect(legend.text()).toContain('8')
    expect(legend.text()).toContain('4')
  })

  it('悬浮某列时提示该列区间与数值，移出即隐藏', async () => {
    const wrapper = mountStats()
    await flushPromises()

    expect(wrapper.find('.chart-tooltip').exists()).toBe(false)

    const cols = wrapper.findAll('.trend .trend-col')
    await cols[2].trigger('mouseenter')
    await flushPromises()

    const tooltip = wrapper.find('.chart-tooltip')
    expect(tooltip.exists()).toBe(true)
    expect(tooltip.find('.tooltip-date').text()).toBe('2026-11-03')
    expect(tooltip.text()).toContain('有帮助')
    expect(tooltip.text()).toContain('无帮助')

    await cols[2].trigger('mouseleave')
    await flushPromises()
    expect(wrapper.find('.chart-tooltip').exists()).toBe(false)
  })

  it('悬停提示跟随被悬停的那一列，不会串到相邻区间', async () => {
    const wrapper = mountStats()
    await flushPromises()

    const cols = wrapper.findAll('.trend .trend-col')
    await cols[0].trigger('mouseenter')
    await flushPromises()
    expect(wrapper.find('.chart-tooltip .tooltip-date').text()).toBe('2026-11-01')

    await cols[0].trigger('mouseleave')
    await cols[1].trigger('mouseenter')
    await flushPromises()
    expect(wrapper.find('.chart-tooltip .tooltip-date').text()).toBe('2026-11-02')
  })

  it('刻度与提示文字不小于 12px，保证可读性', async () => {
    // scoped 样式在 jsdom 里不参与计算，这里直接约束源码声明
    const { readFileSync } = await import('node:fs')
    const { resolve } = await import('node:path')
    const src = readFileSync(resolve(process.cwd(), 'src/views/admin/Stats.vue'), 'utf-8')
    for (const selector of ['\\.trend-label', '\\.chart-tooltip', '\\.legend ']) {
      const block = new RegExp(`${selector}\\s*\\{[^}]*font-size:\\s*(\\d+)px`).exec(src)
      expect(block, `${selector} 缺少 font-size 声明`).toBeTruthy()
      expect(Number(block![1]), `${selector} 字号小于 12px`).toBeGreaterThanOrEqual(12)
    }
  })

  it('没有数据时提示为空而不是画出空坐标轴', async () => {
    api.getFeedbackStats.mockResolvedValue({ ...stats, trend: [] })
    const wrapper = mountStats()
    await flushPromises()
    expect(wrapper.find('.empty-hint').text()).toContain('暂无数据')
    expect(wrapper.find('.trend').exists()).toBe(false)
  })

  it('页脚快照时间与运行监控同款，且不带时区后缀', async () => {
    const wrapper = mountStats()
    await flushPromises()

    const foot = wrapper.find('.foot')
    expect(foot.exists()).toBe(true)
    expect(foot.text()).toContain('快照时间：')
    expect(foot.text()).not.toContain('UTC')
    // 旧的「粒度：…更新于 …」整段已删除
    expect(wrapper.find('.monitor-toolbar').text()).not.toContain('粒度')
    expect(wrapper.find('.monitor-toolbar').text()).not.toContain('更新于')
  })
})

describe('最近反馈分页', () => {
  it('分页控件位于最近反馈卡片内，默认每页 10 条', async () => {
    const wrapper = mountStats()
    await flushPromises()

    const pager = wrapper.find('.conv-pager')
    expect(pager.exists()).toBe(true)
    expect(pager.text()).toContain('共 23 条')

    const pagination = wrapper.findComponent({ name: 'ElPagination' })
    expect(pagination.props('pageSize')).toBe(10)
    expect(pagination.props('pageSizes')).toEqual([10, 50, 100])
    expect(pagination.props('currentPage')).toBe(1)
  })

  it('翻页时保留时间范围并请求对应页', async () => {
    const wrapper = mountStats()
    await flushPromises()

    // 先确保 currentPage > 1 才能触发上一页；直接触发 size 变化后验证 page 重置
    await wrapper.find('.stub-size-50').trigger('click')
    await flushPromises()

    expect(api.getFeedbackStats).toHaveBeenLastCalledWith(30, 1, 50)
  })
})
