import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

const api = vi.hoisted(() => ({ overview: vi.fn() }))
vi.mock('@/api/operations', () => ({ operationsApi: api }))

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))

import Overview from '@/views/admin/Overview.vue'

function makeData(overrides: Record<string, any> = {}): Record<string, any> {
  return {
    generated_at: '2026-12-23T08:00:00Z',
    window_days: 30,
    funnel: [
      { key: 'sessions', label: '对话会话', count: 40 },
      { key: 'answers', label: '回答消息', count: 20 },
      { key: 'feedback', label: '已评价', count: 4 },
      { key: 'negative', label: '无帮助', count: 1 },
      { key: 'pending', label: '待处理反馈', count: 1 },
      { key: 'golden', label: '黄金样本', count: 10 },
      { key: 'regression', label: '最近回归通过', count: 9 },
    ],
    rates: {
      helpful_rate: 0.75,
      resolution_rate: 0.4,
      golden_pass_rate: 0.9,
      feedback_coverage: 0.2,
    },
    feedback: {
      helpful: 3,
      not_helpful: 1,
      total: 4,
      helpful_rate: 0.75,
      pending_review: 1,
      open: 2,
      closed: 1,
      golden_converted: 1,
      withdrawn: 0,
    },
    knowledge: {
      total: 12,
      active: 10,
      cited_docs: 6,
      uncited_docs: 6,
      zero_hit_questions: 0,
      zero_hit_rate: 0,
      needs_recheck: 1,
      verified: 7,
      unverified: 5,
      stale_unverified: 0,
    },
    golden: {
      total: 10,
      approved: 7,
      draft: 1,
      in_review: 1,
      needs_recheck: 1,
      pass_rate: 0.7,
      last_run_at: '2026-12-22T10:00:00Z',
      last_run_status: 'passed',
    },
    models: [
      {
        model: 'deepseek-chat',
        sessions: 30,
        answers: 12,
        helpful: 3,
        not_helpful: 1,
        helpful_rate: 0.75,
        tokens: 12000,
        estimated_cost: 0.0123,
      },
      {
        model: 'qwen-plus',
        sessions: 10,
        answers: 8,
        helpful: 0,
        not_helpful: 0,
        helpful_rate: null,
        tokens: 0,
        estimated_cost: null,
      },
      {
        model: 'mock-llm',
        sessions: 4,
        answers: 3,
        helpful: 0,
        not_helpful: 1,
        helpful_rate: 0,
        tokens: 100,
        estimated_cost: 0,
        is_mock: true,
      },
    ],
    daily: [
      { date: '2026-12-01', sessions: 12, answers: 20, helpful: 4, not_helpful: 2 },
      { date: '2026-12-02', sessions: 0, answers: 0, helpful: 0, not_helpful: 0 },
    ],
    alerts: [
      {
        key: 'pending_review_backlog',
        severity: 'high',
        title: '待审核反馈积压',
        hint: '请尽快处理无帮助反馈',
        count: 3,
        route: '/admin/audit',
      },
    ],
    ...overrides,
  }
}

let wrappers: VueWrapper[] = []

function mountOverview() {
  const wrapper = mount(Overview)
  wrappers.push(wrapper)
  return wrapper
}

function metricItem(wrapper: VueWrapper, label: string) {
  return wrapper.findAll('.metric-item').find(item => item.find('.metric-label').text() === label)
}

beforeEach(() => {
  api.overview.mockReset()
  push.mockReset()
  api.overview.mockResolvedValue(makeData())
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

describe('Overview 运营闭环看板渲染', () => {
  it('加载中展示占位，完成后以 30 天调用接口并渲染标题与四个口径分区', async () => {
    const wrapper = mountOverview()
    expect(api.overview).toHaveBeenCalledWith(30)
    expect(wrapper.find('[role="status"]').text()).toContain('加载中')

    await flushPromises()
    expect(wrapper.find('.page-title').text()).toBe('运营概览')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)

    for (const name of ['回答质量', '反馈闭环', '知识运营', '黄金集与回归']) {
      expect(wrapper.text()).toContain(name)
    }
    expect(wrapper.find('[data-section="quality"]').exists()).toBe(true)
    expect(wrapper.find('[data-section="feedback"]').exists()).toBe(true)
    expect(wrapper.find('[data-section="knowledge"]').exists()).toBe(true)
    expect(wrapper.find('[data-section="golden"]').exists()).toBe(true)

    // 页面明确区分：有帮助率不是回答成功率，也不等于黄金集通过率
    expect(wrapper.text()).toContain('不是回答成功率')
    expect(wrapper.text()).toContain('不等于黄金集通过率')
    // 运营概览只保留关键 KPI / 待处理与风险项：32 → 20 张卡
    const metrics = wrapper.findAll('.metric-item')
    expect(metrics.length).toBe(20)
    const labels = metrics.map(item => item.find('.metric-label').text())
    expect(labels).toEqual([
      '有帮助率', '反馈覆盖率', '解决率',
      '反馈总数', '待审核', '未关闭', '转黄金样本',
      '知识文档', '被引用文档', '未被引用文档', '零命中提问', '零命中率', '需复核', '过期未核验',
      '黄金样本', '黄金集通过率', '最近回归通过率', '需复核', '最近回归结果', '最近回归时间',
    ])
    for (const item of metrics) {
      expect(item.find('.metric-def').text().length).toBeGreaterThan(0)
    }
    // 没有 mock 字段时不显示演示流量提示
    expect(wrapper.find('.mock-banner').exists()).toBe(false)
  })

  it('清理重复指标卡：有帮助率只出现一次，回答/反馈/知识/黄金明细并入定义而不丢真实数值', async () => {
    const wrapper = mountOverview()
    await flushPromises()

    // 有帮助率不再在「回答质量」和「反馈闭环」各占一张卡
    expect(wrapper.findAll('.metric-item').filter(item => item.find('.metric-label').text() === '有帮助率')).toHaveLength(1)
    expect(wrapper.find('[data-section="feedback"]').text()).not.toContain('有帮助率')
    // 「回答消息」只在闭环漏斗里展示，不在 KPI 卡里重复
    expect(wrapper.findAll('.metric-label').map(el => el.text())).not.toContain('回答消息')
    // 反馈：总数 = 有帮助 + 无帮助；已关闭并入未关闭说明
    const feedback = metricItem(wrapper, '反馈总数')!
    expect(feedback.find('.metric-value').text()).toBe('4')
    expect(feedback.find('.metric-def').text()).toContain('有帮助 3')
    expect(feedback.find('.metric-def').text()).toContain('无帮助 1')
    expect(metricItem(wrapper, '未关闭')!.find('.metric-def').text()).toContain('已关闭 1')
    expect(metricItem(wrapper, '转黄金样本')!.find('.metric-def').text()).toContain('已撤回 0')
    // 知识：生效/已核验/未核验并入知识文档说明；零命中率仍保留独立 KPI
    const knowledge = metricItem(wrapper, '知识文档')!
    expect(knowledge.find('.metric-value').text()).toBe('12')
    expect(knowledge.find('.metric-def').text()).toContain('生效 10')
    expect(knowledge.find('.metric-def').text()).toContain('已核验 7')
    expect(knowledge.find('.metric-def').text()).toContain('未核验 5')
    expect(metricItem(wrapper, '零命中提问')!.find('.metric-value').text()).toBe('0')
    // 黄金：已通过/草稿/审核中并入黄金样本说明
    const golden = metricItem(wrapper, '黄金样本')!
    expect(golden.find('.metric-value').text()).toBe('10')
    expect(golden.find('.metric-def').text()).toContain('已通过 7')
    expect(golden.find('.metric-def').text()).toContain('草稿 1')
    expect(golden.find('.metric-def').text()).toContain('审核中 1')
  })

  it('零命中率为 0 时不再用警示色，有命中失败风险时才高亮', async () => {
    const wrapper = mountOverview()
    await flushPromises()
    expect(metricItem(wrapper, '零命中率')!.find('.metric-value').classes()).not.toContain('warn')
    expect(metricItem(wrapper, '需复核')!.find('.metric-value').classes()).toContain('warn')
    expect(metricItem(wrapper, '过期未核验')!.find('.metric-value').classes()).not.toContain('danger')
  })

  it('0 是真实数值照常展示：零命中率显示 0.0%，不显示 —', async () => {
    const wrapper = mountOverview()
    await flushPromises()

    const zeroHit = metricItem(wrapper, '零命中率')
    expect(zeroHit).toBeTruthy()
    expect(zeroHit!.find('.metric-value').text()).toBe('0.0%')
    expect(zeroHit!.text()).not.toContain('—')

    const stale = metricItem(wrapper, '过期未核验')
    expect(stale!.find('.metric-value').text()).toBe('0')

    const quality = wrapper.find('[data-section="quality"]')
    const rateItems = wrapper.findAll('[data-section="quality"] .metric-item')
    const helpfulRate = rateItems.find(item => item.find('.metric-label').text() === '有帮助率')!
    expect(helpfulRate.find('.metric-value').text()).toBe('75.0%')
    expect(helpfulRate.find('.metric-def').text()).toContain('仅有效回答反馈')
    expect(quality.text()).toContain('40.0%') // 解决率 0.4
  })

  it('null 比率显示 — 而不是 NaN/0%', async () => {
    api.overview.mockResolvedValue(makeData({
      rates: {
        helpful_rate: null,
        resolution_rate: null,
        golden_pass_rate: null,
        feedback_coverage: null,
      },
      feedback: {
        helpful: 0,
        not_helpful: 0,
        total: 0,
        helpful_rate: null,
        pending_review: 0,
        open: 0,
        closed: 0,
        golden_converted: 0,
        withdrawn: 0,
      },
      knowledge: {
        total: 0,
        active: 0,
        cited_docs: 0,
        uncited_docs: 0,
        zero_hit_questions: 0,
        zero_hit_rate: null,
        needs_recheck: 0,
        verified: 0,
        unverified: 0,
        stale_unverified: 0,
      },
      golden: {
        total: 0,
        approved: 0,
        draft: 0,
        in_review: 0,
        needs_recheck: 0,
        pass_rate: null,
        last_run_at: null,
        last_run_status: null,
      },
    }))
    const wrapper = mountOverview()
    await flushPromises()

    const qualityRate = wrapper.findAll('[data-section="quality"] .metric-item')
      .find(item => item.find('.metric-label').text() === '有帮助率')!
    expect(qualityRate.find('.metric-value').text()).toBe('—')
    expect(wrapper.text()).not.toContain('NaN')
    expect(metricItem(wrapper, '零命中率')!.find('.metric-value').text()).toBe('—')
    expect(metricItem(wrapper, '最近回归时间')!.find('.metric-value').text()).toBe('—')
    expect(metricItem(wrapper, '待审核')!.find('.metric-value').text()).toBe('0')
  })
})

describe('Overview 漏斗闭环', () => {
  it('按 funnel 顺序展示每项 count 与相对上一步（或回答消息）的转化率', async () => {
    const wrapper = mountOverview()
    await flushPromises()

    const steps = wrapper.findAll('.funnel-step')
    expect(steps.length).toBe(7)
    expect(steps.map(s => s.find('.funnel-label').text())).toEqual([
      '对话会话', '回答消息', '已评价', '无帮助', '待处理反馈', '黄金样本', '最近回归通过',
    ])
    expect(steps.map(s => s.find('.funnel-count').text())).toEqual(['40', '20', '4', '1', '1', '10', '9'])

    // 起点：会话不估算转化
    expect(steps[0].find('.funnel-rate').text()).toBe('流程起点')

    // 回答消息 / 对话会话 = 50.0%
    expect(steps[1].find('.funnel-rate').text()).toContain('转化 50.0%')
    expect(steps[1].find('.funnel-rate').text()).toContain('对话会话')
    // 已评价 / 回答消息 = 20.0%
    expect(steps[2].find('.funnel-rate').text()).toContain('转化 20.0%')
    expect(steps[2].find('.funnel-rate').text()).toContain('回答消息')
    // 无帮助 / 已评价 = 25.0%
    expect(steps[3].find('.funnel-rate').text()).toContain('转化 25.0%')
    expect(steps[3].find('.funnel-rate').text()).toContain('已评价')
    // 待处理反馈 / 无帮助 = 100.0%
    expect(steps[4].find('.funnel-rate').text()).toContain('转化 100.0%')
    expect(steps[4].find('.funnel-rate').text()).toContain('无帮助')
    // 黄金样本相对回答消息：10 / 20 = 50.0%
    expect(steps[5].find('.funnel-rate').text()).toContain('转化 50.0%')
    expect(steps[5].find('.funnel-rate').text()).toContain('回答消息')
    // 最近回归通过 / 黄金样本：9 / 10 = 90.0%
    expect(steps[6].find('.funnel-rate').text()).toContain('转化 90.0%')
    expect(steps[6].find('.funnel-rate').text()).toContain('黄金样本')

    // 每个环节都是原生 button，带 aria-label 与 type=button，可键盘聚焦/触发
    for (const step of steps) {
      expect(step.element.tagName).toBe('BUTTON')
      expect(step.attributes('type')).toBe('button')
      expect(step.attributes('aria-label')).toBeTruthy()
      expect((step.element as HTMLButtonElement).disabled).toBe(false)
    }
    expect(steps[2].attributes('aria-label')).toContain('已评价')
    expect(steps[2].attributes('aria-label')).toContain('20.0%')
  })

  it('点击漏斗环节跳转到对应路由', async () => {
    const wrapper = mountOverview()
    await flushPromises()
    const steps = wrapper.findAll('.funnel-step')

    await steps[0].trigger('click')
    expect(push).toHaveBeenLastCalledWith('/admin/logs')
    await steps[1].trigger('click')
    expect(push).toHaveBeenLastCalledWith('/admin/logs')
    await steps[2].trigger('click')
    expect(push).toHaveBeenLastCalledWith('/admin/stats')
    await steps[3].trigger('click')
    expect(push).toHaveBeenLastCalledWith('/admin/audit')
    await steps[4].trigger('click')
    expect(push).toHaveBeenLastCalledWith('/admin/audit')
    await steps[5].trigger('click')
    expect(push).toHaveBeenLastCalledWith('/admin/quality')
    await steps[6].trigger('click')
    expect(push).toHaveBeenLastCalledWith('/admin/quality')
    expect(push).toHaveBeenCalledTimes(7)
  })

  it('优先采用后端 funnel 顺序与 label；未知 key 用前一项作分母', async () => {
    api.overview.mockResolvedValue(makeData({
      funnel: [
        { key: 'sessions', label: '全部会话', count: 8 },
        { key: 'mystery', label: '自定义环节', count: 4 },
        { key: 'golden', label: '黄金样本', count: 2 },
      ],
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const steps = wrapper.findAll('.funnel-step')
    expect(steps.map(s => s.find('.funnel-label').text())).toEqual(['全部会话', '自定义环节', '黄金样本'])
    // 未知 key 无已知路由：禁用不可点，但仍是原生 button（可聚焦读 aria-label）
    expect(steps[1].attributes('disabled')).toBeDefined()
    expect(steps[1].find('.funnel-rate').text()).toContain('转化 50.0%')
    expect(steps[1].find('.funnel-rate').text()).toContain('全部会话')
    // golden 固定相对回答消息；funnel 里没有 answers → 显示 —，不估造
    expect(steps[2].find('.funnel-rate').text()).toContain('转化 —')
    expect(steps[2].find('.funnel-rate').text()).toContain('回答消息')
  })

  it('漏斗上一步为 0 时转化率显示 —，不出现 Infinity/NaN', async () => {
    api.overview.mockResolvedValue(makeData({
      funnel: [
        { key: 'sessions', label: '对话会话', count: 0 },
        { key: 'answers', label: '回答消息', count: 0 },
        { key: 'feedback', label: '已评价', count: 0 },
      ],
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const rates = wrapper.findAll('.funnel-rate').map(r => r.text())
    expect(rates[0]).toBe('流程起点')
    expect(rates[1]).toContain('转化 —')
    expect(rates[2]).toContain('转化 —')
    expect(wrapper.text()).not.toContain('NaN')
    expect(wrapper.text()).not.toContain('Infinity')
  })

  it('funnel 缺失时用反馈/黄金/模型汇总降级，不臆造最近回归通过数', async () => {
    const data = makeData()
    delete data.funnel
    api.overview.mockResolvedValue(data)
    const wrapper = mountOverview()
    await flushPromises()

    const steps = wrapper.findAll('.funnel-step')
    expect(steps.map(s => s.find('.funnel-label').text())).toEqual([
      '对话会话', '回答消息', '已评价', '无帮助', '待处理反馈', '黄金样本', '最近回归通过',
    ])
    expect(steps.map(s => s.find('.funnel-count').text())).toEqual(['44', '23', '4', '1', '1', '10', '—'])
    expect(steps[1].find('.funnel-rate').text()).toContain('转化 52.3%')
    // 降级口径下黄金样本相对降级后的回答消息 23：10 / 23 = 43.5%
    expect(steps[5].find('.funnel-rate').text()).toContain('转化 43.5%')
    expect(steps[6].find('.funnel-rate').text()).toContain('转化 —')
  })
})

describe('Overview 时间范围、加载与异常', () => {
  it('时间范围切换与刷新均带上 days 重新请求并更新 active 状态', async () => {
    api.overview.mockImplementation(async (d: number) => makeData({ window_days: d }))
    const wrapper = mountOverview()
    await flushPromises()
    expect(api.overview).toHaveBeenCalledTimes(1)
    expect(api.overview).toHaveBeenLastCalledWith(30)

    expect(wrapper.findAll('.range-btn').map(b => b.text())).toEqual(['近 1 天', '近 7 天', '近 30 天', '近 90 天'])
    expect(wrapper.find('.range-btn.active').text()).toBe('近 30 天')

    const range = (label: string) => wrapper.findAll('.range-btn').find(b => b.text() === label)!
    await range('近 7 天').trigger('click')
    await flushPromises()
    expect(api.overview).toHaveBeenCalledTimes(2)
    expect(api.overview).toHaveBeenLastCalledWith(7)
    expect(range('近 7 天').classes()).toContain('active')
    expect(range('近 30 天').classes()).not.toContain('active')
    expect(wrapper.find('.ops-window').text()).toContain('近 7 天')

    await range('近 1 天').trigger('click')
    await flushPromises()
    expect(api.overview).toHaveBeenLastCalledWith(1)

    await wrapper.find('.refresh-btn').trigger('click')
    await flushPromises()
    expect(api.overview).toHaveBeenCalledTimes(4)
    expect(api.overview).toHaveBeenLastCalledWith(1)

    await range('近 90 天').trigger('click')
    await flushPromises()
    expect(api.overview).toHaveBeenLastCalledWith(90)
    expect(range('近 90 天').classes()).toContain('active')
  })

  it('加载中刷新按钮禁用，加载失败显示错误态，重试成功后恢复看板', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    api.overview.mockRejectedValueOnce(new Error('network down'))
    const wrapper = mountOverview()
    expect(wrapper.find('.refresh-btn').attributes('disabled')).toBeDefined()
    await flushPromises()

    expect(wrapper.find('.error-state').exists()).toBe(true)
    expect(wrapper.find('.error-state').text()).toContain('加载失败')
    expect(wrapper.find('.funnel-step').exists()).toBe(false)
    expect(wrapper.find('.ops-window').exists()).toBe(false)
    expect(wrapper.find('.mock-banner').exists()).toBe(false)
    expect(errorSpy).toHaveBeenCalled()

    await wrapper.find('.retry-btn').trigger('click')
    await flushPromises()
    expect(api.overview).toHaveBeenCalledTimes(2)
    expect(api.overview).toHaveBeenLastCalledWith(30)
    expect(wrapper.find('.error-state').exists()).toBe(false)
    expect(wrapper.findAll('.funnel-step').length).toBe(7)
    expect(wrapper.find('.refresh-btn').attributes('disabled')).toBeUndefined()
  })

  it('响应没有任何可用字段时展示空态，而不是展示全 0 假数据', async () => {
    api.overview.mockResolvedValue({})
    const wrapper = mountOverview()
    await flushPromises()

    expect(wrapper.text()).toContain('暂无运营数据')
    expect(wrapper.find('.funnel-step').exists()).toBe(false)
    expect(wrapper.find('.metric-item').exists()).toBe(false)
    expect(wrapper.find('.error-state').exists()).toBe(false)
  })
})

describe('Overview 模型表现、异动提醒与每日趋势', () => {
  it('模型表现表展示会话/回答/评价/好评率/Token/估算费用，空费用显示 —', async () => {
    const wrapper = mountOverview()
    await flushPromises()

    const panel = wrapper.findAll('.ops-panel').find(p => p.text().includes('模型表现'))!
    const headers = panel.findAll('thead th').map(th => th.text())
    expect(headers).toEqual(['模型', '会话', '回答', '有帮助 / 无帮助', '有帮助率', 'Token', '估算费用'])
    expect(panel.text()).toContain('评价口径')

    const rows = panel.findAll('tbody tr')
    expect(rows.length).toBe(3)
    const cells = (i: number) => rows[i].findAll('td').map(td => td.text())

    expect(cells(0)).toEqual(['deepseek-chat', '30', '12', '3 / 1', '75.0%', '12,000', '估算 0.0123'])
    // total 为 0 / helpful_rate 为 null → —；estimated_cost 为 null → —；不臆造 ¥ 符号
    expect(cells(1)).toEqual(['qwen-plus', '10', '8', '0 / 0', '—', '0', '—'])
    expect(panel.text()).not.toContain('¥')
    // Mock 模型：演示标记 + 0.0% 照常显示 + 估算 0
    expect(cells(2)).toEqual(['演示mock-llm', '4', '3', '0 / 1', '0.0%', '100', '估算 0'])
    expect(rows[2].find('.mock-tag').text()).toBe('演示')
  })

  it('模型为空时显示空态', async () => {
    api.overview.mockResolvedValue(makeData({ models: [] }))
    const wrapper = mountOverview()
    await flushPromises()
    const panel = wrapper.findAll('.ops-panel').find(p => p.text().includes('模型表现'))!
    expect(panel.find('.panel-empty').text()).toContain('暂无模型调用数据')
    expect(panel.find('table').exists()).toBe(false)
  })

  it('异动提醒展示严重度/标题/提示/计数，点击跳转到 route', async () => {
    const wrapper = mountOverview()
    await flushPromises()
    const alert = wrapper.find('.alert-item')
    expect(alert.exists()).toBe(true)
    expect(alert.text()).toContain('高')
    expect(alert.text()).toContain('待审核反馈积压')
    expect(alert.text()).toContain('请尽快处理无帮助反馈')
    expect(alert.text()).toContain('3')
    expect(alert.attributes('disabled')).toBeUndefined()

    await alert.trigger('click')
    expect(push).toHaveBeenCalledTimes(1)
    expect(push).toHaveBeenCalledWith('/admin/audit')
  })

  it('外链/协议 route 的提醒禁用不可跳转', async () => {
    api.overview.mockResolvedValue(makeData({
      alerts: [
        { key: 'bad', severity: 'medium', title: '外链告警', hint: '不可点击', count: 2, route: 'https://evil.example/path' },
      ],
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const alert = wrapper.find('.alert-item')
    expect(alert.attributes('disabled')).toBeDefined()
    expect(alert.text()).toContain('中')
    await alert.trigger('click')
    expect(push).not.toHaveBeenCalled()
  })

  it('后端 knowledge 告警 route=/admin/knowledge 映射到真实存在的 /knowledge', async () => {
    api.overview.mockResolvedValue(makeData({
      alerts: [
        { key: 'knowledge_zero_hit', severity: 'high', title: '知识库零命中升高', hint: '建议补充或更新知识文档', count: 4, route: '/admin/knowledge' },
      ],
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const alert = wrapper.find('.alert-item')
    expect(alert.exists()).toBe(true)
    expect(alert.text()).toContain('知识库零命中升高')
    // /admin/knowledge 不是 router 中注册的路径：改写到 /knowledge 后按钮才可点击
    expect(alert.attributes('disabled')).toBeUndefined()
    expect(alert.text()).toContain('查看 →')
    await alert.trigger('click')
    expect(push).toHaveBeenCalledTimes(1)
    expect(push).toHaveBeenCalledWith('/knowledge')
  })

  it('保留合法 admin 路由（/admin/overview 等），未知或不存在路径禁用不跳转', async () => {
    api.overview.mockResolvedValue(makeData({
      alerts: [
        { key: 'to_overview', severity: 'low', title: '运营概览', hint: '合法 admin 路由', count: 1, route: '/admin/overview' },
        { key: 'to_admin_root', severity: 'low', title: '后台根路径', hint: '映射到运营概览', count: 1, route: '/admin' },
        { key: 'to_quality_query', severity: 'medium', title: '黄金集回归', hint: '保留查询串', count: 1, route: '/admin/quality?tab=regression' },
        { key: 'to_knowledge', severity: 'medium', title: '知识库', hint: '直接站内路由', count: 1, route: '/knowledge' },
        { key: 'unknown_admin', severity: 'medium', title: '未知后台页', hint: '不在路由表中', count: 1, route: '/admin/not-exist' },
        { key: 'unknown_extra', severity: 'medium', title: 'knowledge 子路径', hint: '不前缀放行', count: 1, route: '/admin/knowledge/extra' },
        { key: 'unknown_top', severity: 'medium', title: '未知前台页', hint: '会被 catch-all 吞掉', count: 1, route: '/not-exist' },
        { key: 'protocol', severity: 'medium', title: '脚本协议', hint: '拒绝', count: 1, route: 'javascript:alert(1)' },
        { key: 'protocol_relative', severity: 'medium', title: '协议相对外链', hint: '拒绝', count: 1, route: '//evil.example/admin/overview' },
        { key: 'backslash', severity: 'medium', title: '反斜杠路径', hint: '拒绝', count: 1, route: '/admin\\overview' },
      ],
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const alerts = wrapper.findAll('.alert-item')
    expect(alerts.length).toBe(10)
    const enabledKeys = ['to_overview', 'to_admin_root', 'to_quality_query', 'to_knowledge']
    const enabledIndexes = [0, 1, 2, 3]
    alerts.forEach((alert, idx) => {
      if (enabledIndexes.includes(idx)) {
        expect(alert.attributes('disabled'), `${enabledKeys[idx]} 应可点击`).toBeUndefined()
        expect(alert.text()).toContain('查看 →')
      } else {
        // 未知/不存在/非站内路径：安全归一化为空 → 禁用、不显示跳转提示
        expect(alert.attributes('disabled'), `alerts[${idx}] 应禁用`).toBeDefined()
        expect(alert.text()).not.toContain('查看 →')
      }
    })

    // 点击所有项：只有白名单/已映射的路径真正 push，其余（即使派发 click）也不跳转
    for (const alert of alerts) await alert.trigger('click')
    expect(push).toHaveBeenCalledTimes(4)
    expect(push.mock.calls.map(call => call[0])).toEqual([
      '/admin/overview',
      '/admin/overview',
      '/admin/quality?tab=regression',
      '/knowledge',
    ])
    expect(push).not.toHaveBeenCalledWith('/admin/not-exist')
    expect(push).not.toHaveBeenCalledWith('/admin/knowledge')
  })

  it('alerts 为空时显示暂无异常提醒，不自行造告警', async () => {
    api.overview.mockResolvedValue(makeData({ alerts: [] }))
    const wrapper = mountOverview()
    await flushPromises()
    expect(wrapper.find('.alerts-panel').text()).toContain('暂无异常提醒')
    expect(wrapper.findAll('.alert-item').length).toBe(0)
  })

  it('每日趋势用 CSS 迷你双条 + 表格展示，0 值日不丢行', async () => {
    const wrapper = mountOverview()
    await flushPromises()
    const rows = wrapper.findAll('.daily-table tbody tr')
    expect(rows.length).toBe(2)
    expect(rows[0].findAll('td').slice(0, 5).map(td => td.text())).toEqual([
      '2026-12-01', '12', '20', '4', '2',
    ])
    const bars = rows[0].findAll('.mini-bar')
    expect(bars.length).toBe(2)
    // 峰值 4 → 100%，无帮助 2 → 50%
    expect(bars[0].attributes('style')).toContain('width: 100%')
    expect(bars[1].attributes('style')).toContain('width: 50%')
    // 全 0 的行保留并显示 0 宽条
    expect(rows[1].findAll('td').slice(0, 5).map(td => td.text())).toEqual([
      '2026-12-02', '0', '0', '0', '0',
    ])
    expect(rows[1].findAll('.mini-bar')[0].attributes('style')).toContain('width: 0%')
    // 外层横向滚动，移动端可用
    expect(wrapper.find('.daily-scroll').exists()).toBe(true)
    expect(wrapper.find('.daily-scroll').classes()).toContain('table-scroll')
  })

  it('daily 为空时显示空态', async () => {
    api.overview.mockResolvedValue(makeData({ daily: [] }))
    const wrapper = mountOverview()
    await flushPromises()
    const panel = wrapper.findAll('.ops-panel').find(p => p.text().includes('每日趋势'))!
    expect(panel.find('.panel-empty').text()).toContain('暂无每日趋势数据')
    expect(panel.find('table').exists()).toBe(false)
  })

  it('后端返回可选 mock 字段时展示演示流量提示，不藏 mock 流量', async () => {
    api.overview.mockResolvedValue(makeData({
      mock: {
        active: true,
        provider: 'mock',
        model: 'mock-llm',
        sessions: 3,
        cost: 0,
        token: 1234,
        alert: '存在 3 个未关闭的 Mock 会话',
      },
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const banner = wrapper.find('.mock-banner')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('Mock 演示')
    expect(banner.text()).toContain('存在 3 个未关闭的 Mock 会话')
    expect(banner.text()).toContain('Mock 会话 3')
    expect(banner.text()).toContain('Mock Token 1,234')
  })
})

describe('Overview 响应式安全与快捷 mock 兼容', () => {
  it('后端 funnel 元素缺少 count 时显示 —，不崩溃', async () => {
    api.overview.mockResolvedValue(makeData({
      funnel: [{ key: 'feedback', label: '已评价' }, { key: 'answers', count: null }],
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const steps = wrapper.findAll('.funnel-step')
    expect(steps.length).toBe(2)
    expect(steps[0].find('.funnel-count').text()).toBe('—')
    expect(steps[0].find('.funnel-rate').text()).toContain('转化 —')
    expect(steps[1].find('.funnel-count').text()).toBe('—')
    // 非起点环节缺少基准/计数时只展示 —，不显示 NaN 也不把回答消息误标为流程起点
    expect(steps[1].find('.funnel-rate').text()).toContain('转化 —')
    expect(steps[1].find('.funnel-rate').text()).toContain('对话会话')
    expect(steps[1].text()).not.toContain('流程起点')
  })

  it('兼容只 mock 具名 getOperationsOverview 的测试写法', async () => {
    vi.resetModules()
    const named = vi.fn().mockResolvedValue(makeData())
    vi.doMock('@/api/operations', () => ({ getOperationsOverview: named }))
    try {
      const { default: FreshOverview } = await import('@/views/admin/Overview.vue')
      const wrapper = mount(FreshOverview)
      wrappers.push(wrapper)
      await flushPromises()
      expect(named).toHaveBeenCalledWith(30)
      expect(wrapper.findAll('.funnel-step').length).toBe(7)
      expect(wrapper.find('.page-title').text()).toBe('运营概览')
    } finally {
      vi.doUnmock('@/api/operations')
      vi.resetModules()
    }
  })
})
