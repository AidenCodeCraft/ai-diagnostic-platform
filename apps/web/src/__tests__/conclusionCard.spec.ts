import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ConclusionCard from '@/components/chat/ux/ConclusionCard.vue'

const api = vi.hoisted(() => ({ getConclusion: vi.fn(), regenerateConclusion: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

const mounted: VueWrapper<any>[] = []
const fullBasis = '已提供供电测量、保险丝状态与设备型号'

async function openWith(data: any) {
  api.getConclusion.mockResolvedValueOnce({ data })
  const wrapper = mount(ConclusionCard, { props: { sessionId: 3, messageId: 9, bodyCollapsed: false } })
  mounted.push(wrapper)
  await wrapper.find('.ux-conclusion-toggle').trigger('click')
  await flushPromises()
  return wrapper
}

describe('ConclusionCard 回答完整度语义', () => {
  beforeEach(() => {
    api.getConclusion.mockReset()
    api.regenerateConclusion.mockReset()
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()!.unmount()
  })

  it('高完整度显示新字段与依据，用绿色但不是“置信度”，且不误报缺失提醒', async () => {
    const wrapper = await openWith({
      summary: '保险丝熔断导致无法上电',
      completeness_level: 'high',
      completeness_label: '完整',
      completeness_basis: fullBasis,
      likely_cause: '输入保险丝熔断',
      next_steps: ['断电后检查保险丝'],
      generated_at: '2026-12-24T08:00:00Z',
    })
    expect(api.getConclusion).toHaveBeenCalledWith(3, 9)
    const pill = wrapper.find('[data-testid="completeness-pill"]')
    expect(pill.text()).toBe('回答完整度：完整')
    expect(pill.classes()).toContain('high')
    expect(wrapper.find('[data-testid="completeness-basis"]').text()).toContain(fullBasis)
    expect(wrapper.text()).toContain('保险丝熔断导致无法上电')
    expect(wrapper.find('[data-testid="completeness-reminder"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('置信度')
    expect(wrapper.html()).not.toContain('置信度')
  })

  it('旧缓存仅有数值 confidence 时显示中性灰的“未提供”，不冒充高完整度', async () => {
    const wrapper = await openWith({ summary: '旧缓存回答', confidence: 0.96, confidence_label: '' })
    const pill = wrapper.find('[data-testid="completeness-pill"]')
    expect(pill.text()).toBe('回答完整度：未提供')
    expect(pill.classes()).toContain('unknown')
    expect(pill.classes()).not.toContain('high')
    expect(pill.classes()).not.toContain('medium')
    expect(wrapper.find('[data-testid="completeness-basis"]').text()).toContain('未提供')
    expect(wrapper.find('[data-testid="completeness-basis"]').classes()).toContain('missing')
    // 缺依据时必须直接展示缺失信息提醒。
    expect(wrapper.find('[data-testid="completeness-reminder"]').text()).toContain('缺少回答完整度的判定依据')
    expect(wrapper.text()).not.toContain('置信度')
  })

  it('兼容旧 confidence_label；数值本身仍不作为完整度等级', async () => {
    const legacy = await openWith({ summary: '旧缓存回答', confidence: 0.9, confidence_label: '高' })
    const legacyPill = legacy.find('[data-testid="completeness-pill"]')
    expect(legacyPill.text()).toBe('回答完整度：高')
    expect(legacyPill.classes()).toContain('high')
    // 旧缓存没有 basis，不能静默省略缺失提醒。
    expect(legacy.find('[data-testid="completeness-reminder"]').exists()).toBe(true)

    api.getConclusion.mockResolvedValueOnce({ data: { summary: '未知等级', confidence: 0.1, confidence_label: 'unknown' } })
    const unknown = mount(ConclusionCard, { props: { sessionId: 3, messageId: 10, bodyCollapsed: false } })
    mounted.push(unknown)
    await unknown.find('.ux-conclusion-toggle').trigger('click')
    await flushPromises()
    expect(unknown.find('[data-testid="completeness-pill"]').text()).toBe('回答完整度：未提供')
    expect(unknown.find('[data-testid="completeness-pill"]').classes()).toContain('unknown')
  })

  it('中完整度使用琥珀警示，依据与摘要齐全时不触发缺失提醒', async () => {
    const wrapper = await openWith({
      summary: '可能是电源模块故障',
      completeness_level: 'medium',
      completeness_label: '部分',
      completeness_basis: '有供电测量，但缺少模块输出波形',
    })
    const pill = wrapper.find('[data-testid="completeness-pill"]')
    expect(pill.text()).toBe('回答完整度：部分')
    expect(pill.classes()).toContain('medium')
    expect(wrapper.find('[data-testid="completeness-reminder"]').exists()).toBe(false)
  })

  it('低完整度用红色并显示缺失信息提醒，空摘要也提醒', async () => {
    const low = await openWith({
      summary: '设备可能故障，建议检修',
      completeness_level: 'low',
      completeness_label: '不足',
      completeness_basis: '缺少日志与测量数据',
    })
    const pill = low.find('[data-testid="completeness-pill"]')
    expect(pill.text()).toBe('回答完整度：不足')
    expect(pill.classes()).toContain('low')
    expect(low.find('[data-testid="completeness-reminder"]').text()).toContain('当前回答完整度较低')

    const empty = await openWith({ summary: '   ', completeness_level: 'medium', completeness_label: '部分', completeness_basis: fullBasis })
    expect(empty.find('.ux-summary').text()).toBe('后端未返回可确认的结论摘要')
    expect(empty.find('[data-testid="completeness-reminder"]').text()).toContain('未返回可确认的结论摘要')
  })

  it('重新提取显示进行中文案并禁用，返回低完整度时即使期间折叠也自动展开提醒', async () => {
    const wrapper = await openWith({
      summary: '原结论', completeness_level: 'high', completeness_label: '完整', completeness_basis: fullBasis,
    })
    let resolveRegenerate!: (value: any) => void
    api.regenerateConclusion.mockReturnValueOnce(new Promise(resolve => { resolveRegenerate = resolve }))
    const action = wrapper.find('.ux-link-btn')
    expect(action.text()).toBe('重新提取要点')
    expect(action.attributes('title')).toContain('仅按本地规则')
    expect(action.attributes('title')).toContain('不调用模型')
    expect(action.attributes('title')).toContain('不会生成新诊断')
    await action.trigger('click')
    await flushPromises()
    expect(api.regenerateConclusion).toHaveBeenCalledWith(3, 9)
    expect(wrapper.find('.ux-link-btn').text()).toBe('提取中…')
    expect(wrapper.find('.ux-link-btn').attributes('disabled')).toBeDefined()

    // 用户在请求进行中折叠；低完整度结果返回后应自动重新展开缺失信息提醒。
    await wrapper.find('.ux-conclusion-toggle').trigger('click')
    expect(wrapper.find('.ux-conclusion-toggle').attributes('aria-expanded')).toBe('false')
    resolveRegenerate({
      data: {
        summary: '新结论仍缺依据', completeness_level: 'low', completeness_label: '不足', completeness_basis: '',
        extraction_mode: 'deterministic_rule', extraction_notice: '仅按本地规则重新提取要点，不调用模型',
      },
    })
    await flushPromises()
    expect(wrapper.find('.ux-conclusion-toggle').attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('[data-testid="completeness-reminder"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="completeness-reminder"]').text()).toContain('当前回答完整度较低')
    expect(wrapper.find('.ux-link-btn').text()).toBe('重新提取要点')
    expect(wrapper.find('.ux-link-btn').attributes('title')).toBe('仅按本地规则重新提取要点，不调用模型')
  })
})
