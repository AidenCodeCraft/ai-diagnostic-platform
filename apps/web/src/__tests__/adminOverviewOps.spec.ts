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
    // funnel 与 models/daily 故意给不同数字，用来验证会话/回答优先取 funnel
    funnel: [
      { key: 'sessions', label: '对话会话', count: 47 },
      { key: 'answers', label: '回答消息', count: 23 },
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
      // 黄金集审核通过率：不是最近回归通过率，界面不应展示它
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

function metricItem(wrapper: VueWrapper, key: string) {
  return wrapper.find(`.metric-item[data-metric="${key}"]`)
}

function metricValue(wrapper: VueWrapper, key: string) {
  return metricItem(wrapper, key).find('.metric-value').text()
}

function metricCards(wrapper: VueWrapper) {
  return wrapper.findAll('.metric-item')
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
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

describe('Overview 核心经营指标', () => {
  it('加载后只渲染四张只读核心卡，准确展示口径并移除已下线的看板区域', async () => {
    const wrapper = mountOverview()
    expect(api.overview).toHaveBeenCalledWith(30)
    expect(wrapper.find('[role="status"]').text()).toContain('加载中')
    expect(wrapper.find('.refresh-btn').attributes('disabled')).toBeDefined()

    await flushPromises()
    expect(wrapper.find('.page-title').text()).toBe('运营概览')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    expect(wrapper.find('.refresh-btn').attributes('disabled')).toBeUndefined()
    expect(wrapper.find('.ops-meta').text()).toMatch(/快照时间：\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/)
    expect(wrapper.find('.ops-window').text()).toContain('近 30 天')

    const cards = metricCards(wrapper)
    expect(cards.length).toBe(4)
    expect(cards.map(card => card.find('.metric-label').text())).toEqual([
      '对话会话', '回答消息', '有帮助率', '最近回归通过率',
    ])
    expect(cards.map(card => card.find('.metric-value').text())).toEqual([
      '47', '23', '75.0%', '90.0%',
    ])
    expect(cards.map(card => card.find('.metric-def').text())).toEqual([
      '窗口内真实模型对话会话',
      '窗口内真实模型回答消息数',
      '有帮助 ÷（有帮助 + 无帮助），仅有效回答反馈',
      '最近一次回归的通过率，独立于用户评价',
    ])

    // 四张卡只读展示：不是按钮/链接，点击不触发路由跳转
    for (const card of cards) {
      expect(card.element.tagName).toBe('DIV')
      expect(card.find('button').exists()).toBe(false)
      expect(card.find('a').exists()).toBe(false)
      await card.trigger('click')
    }
    expect(push).not.toHaveBeenCalled()

    // 漏斗、四个口径分区、知识/反馈/黄金明细卡、模型表现表、每日趋势全部下线
    expect(wrapper.find('.funnel-panel').exists()).toBe(false)
    expect(wrapper.find('.funnel-step').exists()).toBe(false)
    expect(wrapper.find('.sections-grid').exists()).toBe(false)
    expect(wrapper.find('[data-section]').exists()).toBe(false)
    expect(wrapper.find('.model-table').exists()).toBe(false)
    expect(wrapper.find('.daily-table').exists()).toBe(false)
    expect(wrapper.find('.daily-scroll').exists()).toBe(false)
    expect(wrapper.find('.mini-bars').exists()).toBe(false)
    expect(wrapper.find('.table-scroll').exists()).toBe(false)
    expect(wrapper.find('table').exists()).toBe(false)
    expect(wrapper.findAll('.panel-title').map(el => el.text())).toEqual(['异动提醒'])

    const text = wrapper.text()
    for (const removed of [
      '运营闭环漏斗', '回答质量', '反馈闭环', '知识运营', '黄金集与回归', '模型表现', '每日趋势',
      '知识文档', '反馈总数', '零命中率', '黄金集通过率', '最近回归结果', '最近回归时间', '回答反馈对比',
    ]) {
      expect(text).not.toContain(removed)
    }
    expect(wrapper.find('.mock-banner').exists()).toBe(false)
  })

  it('有帮助率优先取 rates.helpful_rate，空值才回退 feedback.helpful_rate，0 不触发回退', async () => {
    api.overview
      .mockResolvedValueOnce(makeData({
        rates: { helpful_rate: 0.75, golden_pass_rate: 0.9 },
        feedback: { ...makeData().feedback, helpful_rate: 0.25 },
      }))
      .mockResolvedValueOnce(makeData({
        rates: { helpful_rate: null, golden_pass_rate: 0.9 },
        feedback: { ...makeData().feedback, helpful_rate: 0.625 },
      }))
      .mockResolvedValueOnce(makeData({
        rates: { helpful_rate: 0, golden_pass_rate: 0.9 },
        feedback: { ...makeData().feedback, helpful_rate: 0.625 },
      }))

    const preferred = mountOverview()
    await flushPromises()
    expect(metricValue(preferred, 'helpful_rate')).toBe('75.0%')

    const fallback = mountOverview()
    await flushPromises()
    expect(metricValue(fallback, 'helpful_rate')).toBe('62.5%')

    const zero = mountOverview()
    await flushPromises()
    expect(metricValue(zero, 'helpful_rate')).toBe('0.0%')
  })

  it('最近回归通过率只取 rates.golden_pass_rate，不拿黄金集通过率顶替，0 是真实值', async () => {
    api.overview
      .mockResolvedValueOnce(makeData({
        rates: { helpful_rate: 0.75, golden_pass_rate: 0.9 },
        golden: { ...makeData().golden, pass_rate: 0.1 },
      }))
      .mockResolvedValueOnce(makeData({
        rates: { helpful_rate: 0.75, golden_pass_rate: null },
        golden: { ...makeData().golden, pass_rate: 0.7 },
      }))
      .mockResolvedValueOnce(makeData({
        rates: { helpful_rate: 0.75, golden_pass_rate: 0 },
        golden: { ...makeData().golden, pass_rate: 0.7 },
      }))

    const independent = mountOverview()
    await flushPromises()
    expect(metricValue(independent, 'golden_pass_rate')).toBe('90.0%')
    expect(independent.text()).not.toContain('10.0%')

    const missing = mountOverview()
    await flushPromises()
    expect(metricValue(missing, 'golden_pass_rate')).toBe('—')

    const zero = mountOverview()
    await flushPromises()
    expect(metricValue(zero, 'golden_pass_rate')).toBe('0.0%')
  })

  it('会话/回答取 funnel 的 sessions/answers；funnel 在但缺对应项时显示 —，不拿 models/daily 顶替', async () => {
    api.overview
      .mockResolvedValueOnce(makeData())
      .mockResolvedValueOnce(makeData({
        funnel: [{ key: 'feedback', label: '已评价', count: 4 }],
      }))
      .mockResolvedValueOnce(makeData({
        funnel: [{ key: 'sessions', count: null }, { key: 'answers' }],
      }))

    const fromFunnel = mountOverview()
    await flushPromises()
    expect(metricValue(fromFunnel, 'sessions')).toBe('47')
    expect(metricValue(fromFunnel, 'answers')).toBe('23')

    const missing = mountOverview()
    await flushPromises()
    expect(metricValue(missing, 'sessions')).toBe('—')
    expect(metricValue(missing, 'answers')).toBe('—')
    expect(metricValue(missing, 'helpful_rate')).toBe('75.0%')

    const nullCounts = mountOverview()
    await flushPromises()
    expect(metricValue(nullCounts, 'sessions')).toBe('—')
    expect(metricValue(nullCounts, 'answers')).toBe('—')
  })

  it('funnel 缺失时先汇总过滤 Mock 后的 models，再回退 daily；0 与无数据口径正确', async () => {
    const withoutFunnel = makeData()
    delete withoutFunnel.funnel
    api.overview
      .mockResolvedValueOnce(withoutFunnel)
      .mockResolvedValueOnce(makeData({ funnel: [], models: [] }))
      .mockResolvedValueOnce(makeData({
        funnel: [],
        models: [{ model: 'mock-llm', sessions: 9, answers: 9, is_mock: true }],
        daily: [],
      }))
      .mockResolvedValueOnce(makeData({
        funnel: [],
        models: [{ model: 'deepseek-chat', sessions: 0, answers: 0 }],
      }))

    const fromModels = mountOverview()
    await flushPromises()
    // Mock 行已剔除：会话 30 + 10 = 40，回答 12 + 8 = 20（不是含 mock 的 44 / 23）
    expect(metricValue(fromModels, 'sessions')).toBe('40')
    expect(metricValue(fromModels, 'answers')).toBe('20')
    expect(fromModels.text()).not.toContain('mock-llm')
    expect(fromModels.text()).not.toContain('演示')

    const fromDaily = mountOverview()
    await flushPromises()
    // models 为空才回退 daily：会话 12 + 0 = 12，回答 20 + 20 = 20
    expect(metricValue(fromDaily, 'sessions')).toBe('12')
    expect(metricValue(fromDaily, 'answers')).toBe('20')

    const onlyMock = mountOverview()
    await flushPromises()
    expect(metricValue(onlyMock, 'sessions')).toBe('—')
    expect(metricValue(onlyMock, 'answers')).toBe('—')

    const zeroModels = mountOverview()
    await flushPromises()
    // models 非空且汇总为 0 时，0 是真实值，不再回退 daily
    expect(metricValue(zeroModels, 'sessions')).toBe('0')
    expect(metricValue(zeroModels, 'answers')).toBe('0')
  })

  it('null 显示 —，0 是真实值照常展示，不产生 NaN/Infinity', async () => {
    api.overview
      .mockResolvedValueOnce(makeData({
        funnel: [{ key: 'sessions', count: null }, { key: 'answers', count: null }],
        rates: { helpful_rate: null, golden_pass_rate: null },
        feedback: { ...makeData().feedback, helpful: 0, not_helpful: 0, helpful_rate: null },
      }))
      .mockResolvedValueOnce(makeData({
        funnel: [{ key: 'sessions', count: 0 }, { key: 'answers', count: 0 }],
        rates: { helpful_rate: 0, golden_pass_rate: 0 },
      }))

    const emptyValues = mountOverview()
    await flushPromises()
    expect(metricCards(emptyValues).map(card => card.find('.metric-value').text())).toEqual(['—', '—', '—', '—'])
    expect(emptyValues.text()).not.toContain('NaN')
    expect(emptyValues.text()).not.toContain('Infinity')
    expect(emptyValues.text()).not.toContain('0.0%')

    const zeroValues = mountOverview()
    await flushPromises()
    expect(metricCards(zeroValues).map(card => card.find('.metric-value').text())).toEqual(['0', '0', '0.0%', '0.0%'])
    expect(zeroValues.text()).not.toContain('暂无运营数据')
  })

  it('快照时间为空时不渲染快照行；window_days 缺失时沿用请求天数', async () => {
    const withoutWindowDays = makeData()
    delete withoutWindowDays.window_days
    api.overview
      .mockResolvedValueOnce(makeData({ generated_at: null }))
      .mockResolvedValueOnce(withoutWindowDays)

    const noSnapshot = mountOverview()
    await flushPromises()
    expect(noSnapshot.find('.ops-meta').exists()).toBe(false)
    expect(metricCards(noSnapshot).length).toBe(4)

    const noWindow = mountOverview()
    await flushPromises()
    expect(noWindow.find('.ops-meta').exists()).toBe(true)
    expect(noWindow.find('.ops-window').text()).toContain('近 30 天')
  })

  it('历史 mock 字段与 Mock 模型行不进入界面；只有 mock 字段的响应按空态处理', async () => {
    const mockPayload = {
      active: true,
      provider: 'mock',
      model: 'mock-llm',
      sessions: 3,
      cost: 0,
      token: 1234,
      alert: '存在 3 个未关闭的 Mock 会话',
    }
    api.overview
      .mockResolvedValueOnce(makeData({ mock: mockPayload }))
      .mockResolvedValueOnce({ mock: mockPayload })

    const withData = mountOverview()
    await flushPromises()
    expect(withData.find('.mock-banner').exists()).toBe(false)
    expect(withData.find('.mock-tag').exists()).toBe(false)
    expect(withData.text()).not.toContain('Mock 演示')
    expect(withData.text()).not.toContain('mock-llm')
    expect(withData.text()).not.toContain('存在 3 个未关闭的 Mock 会话')
    expect(withData.text()).not.toContain('演示')
    expect(metricCards(withData).length).toBe(4)
    expect(metricValue(withData, 'sessions')).toBe('47')

    const onlyMock = mountOverview()
    await flushPromises()
    expect(onlyMock.find('.panel-empty').text()).toContain('当前时间范围内暂无运营数据')
    expect(onlyMock.text()).not.toContain('Mock')
    expect(onlyMock.text()).not.toContain('mock-llm')
  })
})

describe('Overview 时间范围、加载、错误与空态', () => {
  it('默认近 30 天；切换范围、重复点击与刷新均正确请求并更新选中态、窗口文案和指标', async () => {
    api.overview.mockImplementation(async (d: number) => makeData({
      window_days: d,
      funnel: [{ key: 'sessions', count: d }, { key: 'answers', count: d * 2 }],
    }))
    const wrapper = mountOverview()
    expect(api.overview).toHaveBeenCalledTimes(1)
    expect(api.overview).toHaveBeenLastCalledWith(30)
    expect(wrapper.find('.refresh-btn').attributes('disabled')).toBeDefined()
    await flushPromises()
    expect(api.overview).toHaveBeenCalledTimes(1)

    expect(wrapper.findAll('.range-btn').map(b => b.text())).toEqual(['近 1 天', '近 7 天', '近 30 天', '近 90 天'])
    expect(wrapper.find('.range-btn.active').text()).toBe('近 30 天')
    expect(wrapper.find('.ops-window').text()).toContain('近 30 天')
    expect(metricValue(wrapper, 'sessions')).toBe('30')

    const range = (label: string) => wrapper.findAll('.range-btn').find(b => b.text() === label)!
    await range('近 7 天').trigger('click')
    expect(api.overview).toHaveBeenCalledTimes(2)
    expect(api.overview).toHaveBeenLastCalledWith(7)
    await flushPromises()
    expect(range('近 7 天').classes()).toContain('active')
    expect(range('近 30 天').classes()).not.toContain('active')
    expect(wrapper.find('.ops-window').text()).toContain('近 7 天')
    expect(metricValue(wrapper, 'sessions')).toBe('7')
    expect(metricValue(wrapper, 'answers')).toBe('14')

    // 已选中的范围再次点击不重复请求
    await range('近 7 天').trigger('click')
    await flushPromises()
    expect(api.overview).toHaveBeenCalledTimes(2)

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
    expect(wrapper.find('.ops-window').text()).toContain('近 90 天')
  })

  it('快速切换时间范围时丢弃过期响应', async () => {
    const slow = deferred<Record<string, any>>()
    const fast = deferred<Record<string, any>>()
    api.overview
      .mockImplementationOnce(() => slow.promise as any)
      .mockImplementationOnce(() => fast.promise as any)

    const wrapper = mountOverview()
    await wrapper.findAll('.range-btn').find(b => b.text() === '近 7 天')!.trigger('click')
    expect(api.overview).toHaveBeenNthCalledWith(1, 30)
    expect(api.overview).toHaveBeenNthCalledWith(2, 7)

    fast.resolve(makeData({
      window_days: 7,
      funnel: [{ key: 'sessions', count: 7 }, { key: 'answers', count: 14 }],
    }))
    await flushPromises()
    expect(metricValue(wrapper, 'sessions')).toBe('7')
    expect(metricValue(wrapper, 'answers')).toBe('14')
    expect(wrapper.find('.ops-window').text()).toContain('近 7 天')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)

    // 较慢的 30 天请求后返回，不能覆盖当前 7 天数据
    slow.resolve(makeData({
      window_days: 30,
      funnel: [{ key: 'sessions', count: 30 }, { key: 'answers', count: 60 }],
    }))
    await flushPromises()
    expect(metricValue(wrapper, 'sessions')).toBe('7')
    expect(metricValue(wrapper, 'answers')).toBe('14')
    expect(wrapper.find('.ops-window').text()).toContain('近 7 天')
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
  })

  it('加载失败显示错误态，重试成功后恢复四卡与异动提醒', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    api.overview.mockRejectedValueOnce(new Error('network down'))
    const wrapper = mountOverview()
    expect(wrapper.find('.refresh-btn').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[role="status"]').text()).toContain('加载中')
    await flushPromises()

    expect(wrapper.find('.error-state').exists()).toBe(true)
    expect(wrapper.find('[role="alert"]').text()).toContain('加载失败')
    expect(wrapper.find('[role="alert"]').text()).toContain('重试')
    expect(wrapper.find('.metric-item').exists()).toBe(false)
    expect(wrapper.find('.alerts-panel').exists()).toBe(false)
    expect(wrapper.find('.ops-meta').exists()).toBe(false)
    expect(wrapper.find('.ops-window').exists()).toBe(false)
    expect(wrapper.find('.mock-banner').exists()).toBe(false)
    expect(wrapper.find('.refresh-btn').attributes('disabled')).toBeUndefined()
    expect(errorSpy).toHaveBeenCalled()

    await wrapper.find('.retry-btn').trigger('click')
    await flushPromises()
    expect(api.overview).toHaveBeenCalledTimes(2)
    expect(api.overview).toHaveBeenLastCalledWith(30)
    expect(wrapper.find('.error-state').exists()).toBe(false)
    expect(metricCards(wrapper).length).toBe(4)
    expect(metricValue(wrapper, 'sessions')).toBe('47')
    expect(wrapper.find('.alert-item').exists()).toBe(true)
    expect(wrapper.find('.refresh-btn').attributes('disabled')).toBeUndefined()
  })

  it('响应没有任何可用字段时展示空态，而不是展示全 0 假数据', async () => {
    api.overview
      .mockResolvedValueOnce({})
      .mockResolvedValueOnce(null)

    const emptyObject = mountOverview()
    await flushPromises()
    expect(emptyObject.find('.panel-empty').text()).toContain('当前时间范围内暂无运营数据')
    expect(emptyObject.find('.metric-item').exists()).toBe(false)
    expect(emptyObject.find('.alert-item').exists()).toBe(false)
    expect(emptyObject.find('.alerts-panel').exists()).toBe(false)
    expect(emptyObject.find('.error-state').exists()).toBe(false)
    expect(emptyObject.find('.ops-meta').exists()).toBe(false)

    const nullResponse = mountOverview()
    await flushPromises()
    expect(nullResponse.find('.panel-empty').text()).toContain('当前时间范围内暂无运营数据')
    expect(nullResponse.find('.metric-item').exists()).toBe(false)
    expect(nullResponse.find('.error-state').exists()).toBe(false)
  })
})

describe('Overview 异动提醒与安全路由', () => {
  it('异动提醒展示严重度/标题/提示/计数，点击跳转到 route', async () => {
    const wrapper = mountOverview()
    await flushPromises()
    expect(wrapper.find('.alerts-panel .panel-title').text()).toBe('异动提醒')
    expect(wrapper.find('.alerts-panel .panel-hint').text()).toContain('1 条待关注')
    const alert = wrapper.find('.alert-item')
    expect(alert.exists()).toBe(true)
    expect(alert.find('.alert-sev').text()).toBe('高')
    expect(alert.text()).toContain('待审核反馈积压')
    expect(alert.text()).toContain('请尽快处理无帮助反馈')
    expect(alert.find('.alert-count').text()).toBe('3')
    expect(alert.text()).toContain('查看 →')
    expect(alert.attributes('disabled')).toBeUndefined()

    await alert.trigger('click')
    expect(push).toHaveBeenCalledTimes(1)
    expect(push).toHaveBeenCalledWith('/admin/audit')
  })

  it('告警字段缺失时给安全默认值，count 0 不被吞掉，非法路由禁用', async () => {
    api.overview.mockResolvedValueOnce(makeData({
      alerts: [{ key: 'unrouted_alert', hint: '', count: 0, route: '/admin/not-exist' }],
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const alert = wrapper.find('.alert-item')
    expect(alert.exists()).toBe(true)
    expect(alert.find('.alert-sev').text()).toBe('低')
    expect(alert.find('.alert-sev').classes()).toContain('low')
    expect(alert.text()).toContain('unrouted_alert')
    expect(alert.text()).toContain('0')
    expect(alert.attributes('disabled')).toBeDefined()
    expect(alert.text()).not.toContain('查看 →')
    await alert.trigger('click')
    expect(push).not.toHaveBeenCalled()
  })

  it('alerts 为空时显示暂无异常提醒，不自行造告警', async () => {
    api.overview.mockResolvedValueOnce(makeData({ alerts: [] }))
    const wrapper = mountOverview()
    await flushPromises()
    expect(wrapper.find('.alerts-panel').text()).toContain('暂无异常提醒')
    expect(wrapper.find('.alerts-panel .panel-hint').exists()).toBe(false)
    expect(wrapper.findAll('.alert-item').length).toBe(0)
  })

  it('旧页面路由映射到新 tab 地址，并谨慎合并/保留 query 与 hash', async () => {
    api.overview.mockResolvedValueOnce(makeData({
      alerts: [
        { key: 'stats', title: '回答质量', route: '/admin/stats' },
        { key: 'stats_query', title: '回答质量带参数', route: '/admin/stats?tab=old&days=7#top' },
        { key: 'regression', title: '失败归因', route: '/admin/regression-failures' },
        { key: 'regression_query', title: '失败归因带参数', route: '/admin/regression-failures?model=qwen#list' },
        { key: 'candidates', title: '知识候选', route: '/admin/knowledge-candidates?from=alert' },
        { key: 'knowledge', title: '知识库', route: '/admin/knowledge?tab=docs' },
        { key: 'admin_root', title: '后台根路径', route: '/admin' },
      ],
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const alerts = wrapper.findAll('.alert-item')
    expect(alerts.length).toBe(7)
    for (const alert of alerts) {
      expect(alert.attributes('disabled')).toBeUndefined()
      expect(alert.text()).toContain('查看 →')
    }
    for (const alert of alerts) await alert.trigger('click')
    expect(push.mock.calls.map(call => call[0])).toEqual([
      '/admin/audit?tab=satisfaction',
      '/admin/audit?tab=satisfaction&days=7#top',
      '/admin/quality?tab=attribution',
      '/admin/quality?tab=attribution&model=qwen#list',
      '/admin/knowledge-inbox?from=alert',
      '/knowledge?tab=docs',
      '/admin/overview',
    ])
  })

  it('白名单保留其余真实路由，旧页面子路径、未知路径、外链与协议路由禁用', async () => {
    const enabledRoutes = [
      '/admin/overview',
      '/admin/quality?tab=regression',
      '/knowledge',
      '/admin/audit?tab=satisfaction',
      '/admin/knowledge-inbox',
      '/admin/users',
      '/admin/logs',
      '/admin/pipeline',
      '/admin/costs',
      '/admin/audit-logs',
      '/admin/settings',
      '/admin/about',
      '/chat',
    ]
    const rejectedRoutes: Array<[string, unknown]> = [
      ['stats_child', '/admin/stats/extra'],
      ['regression_child', '/admin/regression-failures/extra'],
      ['candidates_child', '/admin/knowledge-candidates/extra'],
      ['knowledge_child', '/admin/knowledge/extra'],
      ['unknown_admin', '/admin/not-exist'],
      ['unknown_top', '/not-exist'],
      ['external', 'https://evil.example/admin/overview'],
      ['javascript', 'javascript:alert(1)'],
      ['protocol_relative', '//evil.example/admin/overview'],
      ['backslash', '/admin\\overview'],
      ['empty', ''],
      ['blank', '   '],
      ['non_string', null],
    ]
    api.overview.mockResolvedValueOnce(makeData({
      alerts: [
        ...enabledRoutes.map((route, idx) => ({ key: `ok_${idx}`, title: `可跳转 ${idx}`, route })),
        ...rejectedRoutes.map(([key, route]) => ({ key, title: key, route })),
      ],
    }))
    const wrapper = mountOverview()
    await flushPromises()
    const alerts = wrapper.findAll('.alert-item')
    expect(alerts.length).toBe(enabledRoutes.length + rejectedRoutes.length)

    alerts.forEach((alert, idx) => {
      if (idx < enabledRoutes.length) {
        expect(alert.attributes('disabled'), `alerts[${idx}] 应可点击`).toBeUndefined()
        expect(alert.text()).toContain('查看 →')
      } else {
        // 未知/不存在/非站内路径：安全归一化为空 → 禁用、不显示跳转提示
        expect(alert.attributes('disabled'), `alerts[${idx}] 应禁用`).toBeDefined()
        expect(alert.text()).not.toContain('查看 →')
      }
    })

    for (const alert of alerts) await alert.trigger('click')
    expect(push).toHaveBeenCalledTimes(enabledRoutes.length)
    expect(push.mock.calls.map(call => call[0])).toEqual(enabledRoutes)
    for (const oldPath of ['/admin/stats', '/admin/regression-failures', '/admin/knowledge-candidates']) {
      expect(push).not.toHaveBeenCalledWith(oldPath)
    }
  })
})

describe('Overview 响应式安全与快捷 mock 兼容', () => {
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
      expect(wrapper.findAll('.metric-item').length).toBe(4)
      expect(metricValue(wrapper, 'sessions')).toBe('47')
      expect(metricValue(wrapper, 'golden_pass_rate')).toBe('90.0%')
      expect(wrapper.find('.page-title').text()).toBe('运营概览')
    } finally {
      vi.doUnmock('@/api/operations')
      vi.resetModules()
    }
  })
})
