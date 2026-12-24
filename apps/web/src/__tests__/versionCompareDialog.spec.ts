import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'
import VersionCompareDialog from '@/components/chat/ux/VersionCompareDialog.vue'

const messages = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('element-plus', () => ({ ElMessage: messages }))

const DialogStub = defineComponent({
  props: ['modelValue'],
  emits: ['update:modelValue', 'open'],
  mounted() { this.$emit('open') },
  template: '<div v-if="modelValue" class="dialog-stub"><slot /><slot name="footer" /></div>',
})

let wrapper: VueWrapper<any> | null = null

const answerMsg = {
  id: 'm1', _dbId: 42, activeVersion: 2,
  content: '检查保险丝是否熔断，并测量供电电压。',
  versions: [
    { content: '检查保险丝是否熔断。', model: 'model-a', createdAt: '2026-03-01 08:00', sources: [{ title: '维修手册A' }] },
    { content: '检查保险丝是否熔断。', model: 'model-b', createdAt: '2026-03-01 08:05', sources: [{ title: '维修手册B' }] },
    { content: '检查保险丝是否熔断，并测量供电电压。', createdAt: '2026-03-01 08:10', sources: ['现场截图'] },
  ],
}

async function mountDialog(msg: any = answerMsg, extra: Record<string, any> = {}) {
  wrapper = mount(VersionCompareDialog, {
    props: { modelValue: true, msg, userMsg: '无法上电怎么办？', ...extra },
    global: { stubs: { 'el-dialog': DialogStub } },
  })
  await wrapper.vm.$nextTick()
  return wrapper
}

function col(w: VueWrapper<any>, side: 'left' | 'right') {
  return w.find(`[data-testid="vc-col-${side}"]`)
}

describe('VersionCompareDialog 真实版本标注', () => {
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.clearAllMocks()
  })

  it('打开时默认选中最后两个版本下标，左右栏与下拉项只用真实 v 序号/时间/模型，不写“较旧/较新/旧版/新版”', async () => {
    const w = await mountDialog()
    expect(col(w, 'left').find('[data-testid="vc-col-title"]').text()).toBe('v2 · 左侧所选')
    expect(col(w, 'right').find('[data-testid="vc-col-title"]').text()).toBe('v3 · 右侧所选')
    const leftText = col(w, 'left').text()
    const rightText = col(w, 'right').text()
    expect(leftText).toContain('模型：model-b')
    expect(leftText).toContain('2026-03-01 08:05')
    expect(leftText).toContain('维修手册B')
    expect(rightText).toContain('模型：未知模型')
    expect(rightText).toContain('2026-03-01 08:10')
    expect(rightText).toContain('现场截图')
    const leftOptions = w.find('[data-testid="vc-left-select"]').findAll('option').map(o => o.text())
    const rightOptions = w.find('[data-testid="vc-right-select"]').findAll('option').map(o => o.text())
    const expectedOptions = [
      'v1 · 2026-03-01 08:00 · model-a',
      'v2 · 2026-03-01 08:05 · model-b',
      'v3 · 2026-03-01 08:10 · 未知模型 · 当前显示',
    ]
    expect(leftOptions).toEqual(expectedOptions)
    expect(rightOptions).toEqual(expectedOptions)
    const all = w.text()
    for (const banned of ['较旧', '较新', '旧版', '新版', '上一版']) expect(all).not.toContain(banned)
    // v3 显式标为当前显示版本，左侧 v2 不是当前版本，可切设为当前
    expect(col(w, 'right').find('[data-testid="vc-current-badge"]').exists()).toBe(true)
    expect(col(w, 'left').find('[data-testid="vc-current-badge"]').exists()).toBe(false)
    expect(col(w, 'left').find('[data-testid="vc-set-current"]').exists()).toBe(true)
    expect(col(w, 'right').find('[data-testid="vc-set-current"]').exists()).toBe(false)
    // 两侧问题来自传入的问题字符串
    expect(col(w, 'left').text()).toContain('无法上电怎么办？')
    expect(col(w, 'right').text()).toContain('无法上电怎么办？')
  })

  it('反向选择（左 v3 / 右 v2）保持所选归属，差异方向按左侧 → 右侧解释', async () => {
    const w = await mountDialog()
    await w.find('[data-testid="vc-left-select"]').setValue('2')
    await w.find('[data-testid="vc-right-select"]').setValue('1')
    expect(col(w, 'left').find('[data-testid="vc-col-title"]').text()).toBe('v3 · 左侧所选')
    expect(col(w, 'right').find('[data-testid="vc-col-title"]').text()).toBe('v2 · 右侧所选')
    expect(col(w, 'left').text()).toContain('测量供电电压')
    expect(col(w, 'left').text()).toContain('2026-03-01 08:10')
    expect(col(w, 'right').text()).toContain('2026-03-01 08:05')
    expect(w.find('[data-testid="vc-summary"]').text()).toContain('v3 → v2')
    // 左侧（v3）相对右侧多出的内容在左侧栏以红色删除样式标出；右侧栏没有新增标记
    expect(col(w, 'left').find('pre .vc-removed').exists()).toBe(true)
    expect(col(w, 'left').find('pre .vc-added').exists()).toBe(false)
    expect(col(w, 'right').find('pre .vc-added').exists()).toBe(false)
    expect(col(w, 'right').find('pre .vc-removed').exists()).toBe(false)
    // 当前显示版本仍是 v3（左侧），不会因右侧选了 v2 就改标当前
    expect(col(w, 'left').find('[data-testid="vc-current-badge"]').exists()).toBe(true)
    expect(col(w, 'right').find('[data-testid="vc-current-badge"]').exists()).toBe(false)
  })

  it('任意非相邻两版（v1 与 v3）分别对应各自内容、来源与元数据', async () => {
    const w = await mountDialog()
    await w.find('[data-testid="vc-left-select"]').setValue('0')
    await w.find('[data-testid="vc-right-select"]').setValue('2')
    expect(col(w, 'left').find('[data-testid="vc-col-title"]').text()).toBe('v1 · 左侧所选')
    expect(col(w, 'right').find('[data-testid="vc-col-title"]').text()).toBe('v3 · 右侧所选')
    expect(col(w, 'left').text()).toContain('model-a')
    expect(col(w, 'left').text()).toContain('维修手册A')
    expect(col(w, 'right').text()).toContain('现场截图')
    expect(col(w, 'right').find('pre .vc-added').exists()).toBe(true)
    expect(w.find('[data-testid="vc-summary"]').text()).toContain('v1 → v3')
    // 此时仅右侧 v3 是当前显示版本
    expect(col(w, 'left').find('[data-testid="vc-current-badge"]').exists()).toBe(false)
    expect(col(w, 'right').find('[data-testid="vc-current-badge"]').exists()).toBe(true)
  })

  it('左右选同一版本时如实标为同一版本，不偷偷改选相邻版本', async () => {
    const w = await mountDialog()
    await w.find('[data-testid="vc-left-select"]').setValue('2')
    await w.find('[data-testid="vc-right-select"]').setValue('2')
    expect(col(w, 'left').find('[data-testid="vc-col-title"]').text()).toBe('v3 · 左侧所选')
    expect(col(w, 'right').find('[data-testid="vc-col-title"]').text()).toBe('v3 · 右侧所选')
    expect(w.findAll('[data-testid="vc-same-version"]')).toHaveLength(2)
    expect(w.find('[data-testid="vc-summary"]').text()).toContain('同一版本')
    expect(col(w, 'left').text()).toContain('测量供电电压')
    expect(col(w, 'right').text()).toContain('测量供电电压')
    expect(col(w, 'left').find('pre .vc-added').exists()).toBe(false)
    expect(col(w, 'left').find('pre .vc-removed').exists()).toBe(false)
    expect(col(w, 'right').find('pre .vc-added').exists()).toBe(false)
    expect(col(w, 'right').find('pre .vc-removed').exists()).toBe(false)
  })

  it('版本缺时间/模型/activeVersion 时诚实显示未知，不伪造当前版本', async () => {
    const sparse = {
      id: 'm2', content: '乙',
      versions: [{ content: '甲' }, { content: '乙' }],
    }
    const w = await mountDialog(sparse)
    expect(col(w, 'left').text()).toContain('未知时间')
    expect(col(w, 'right').text()).toContain('未知时间')
    expect(col(w, 'left').text()).toContain('该版本记录未包含时间')
    expect(col(w, 'right').text()).toContain('该版本记录未包含时间')
    expect(col(w, 'left').text()).toContain('未知模型')
    expect(col(w, 'right').text()).toContain('未知模型')
    expect(w.findAll('option').map(o => o.text()).every(t => t.includes('时间未知') && t.includes('未知模型'))).toBe(true)
    // activeVersion 缺失：两侧都不标“当前显示版本”，但仍可选择任意一侧设为当前
    expect(w.findAll('[data-testid="vc-current-badge"]')).toHaveLength(0)
    expect(w.findAll('[data-testid="vc-set-current"]')).toHaveLength(2)
    await col(w, 'right').find('[data-testid="vc-set-current"]').trigger('click')
    expect(w.emitted('switchVersion')).toEqual([[sparse, 1]])
    expect(messages.success).toHaveBeenCalledWith('已切换到 v2')
  })

  it('点击“设为当前版本”把所选侧的真实下标交给父组件；已是当前版本时不重复触发', async () => {
    const w = await mountDialog()
    expect(w.emitted('switchVersion')).toBeUndefined()
    await col(w, 'left').find('[data-testid="vc-set-current"]').trigger('click')
    expect(w.emitted('switchVersion')).toEqual([[answerMsg, 1]])
    expect(messages.success).toHaveBeenCalledWith('已切换到 v2')
  })

  it('单版本消息显示空态且不渲染对比控件', async () => {
    const single = { id: 'm3', content: '只有一版', versions: [{ content: '只有一版' }] }
    const w = await mountDialog(single)
    expect(w.find('.vc-empty').text()).toContain('只有一个版本')
    expect(w.find('.vc-toolbar').exists()).toBe(false)
  })
})
