import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import FavoritesDrawer from '@/components/chat/ux/FavoritesDrawer.vue'

const api = vi.hoisted(() => ({
  listFavorites: vi.fn(), getFavoriteCitation: vi.fn(), updateFavorite: vi.fn(), deleteFavorite: vi.fn(),
}))
const messages = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }))
const messageBox = vi.hoisted(() => ({ confirm: vi.fn() }))
vi.mock('@/api/workspace', () => ({ workspaceApi: api }))
vi.mock('element-plus', () => ({ ElMessage: messages, ElMessageBox: messageBox }))

const DrawerStub = {
  props: ['modelValue', 'title'],
  emits: ['update:modelValue', 'open'],
  template: '<div v-if="modelValue" class="drawer-stub"><slot /></div>',
}
const DialogStub = {
  props: ['modelValue', 'title'],
  emits: ['update:modelValue'],
  template: '<div v-if="modelValue" class="dialog-stub"><slot /><slot name="footer" /></div>',
}
const mounted: VueWrapper<any>[] = []

function favorite(overrides: Record<string, any> = {}) {
  return {
    id: 5, title: '保险丝故障手册', question: '设备无法上电', content: '旧快照内容：先测供电。', excerpt: '旧快照内容',
    device_model: 'D-1', fault_code: 'E01', tags: ['电源'],
    source_model: 'deepseek-v3', source_version: 0, source_created_at: '2026-12-01T08:00:00Z',
    latest_version: 1, latest_model: 'deepseek-v4', has_newer_version: true, original_available: true,
    ...overrides,
  }
}

async function openWith(items: any[]) {
  api.listFavorites.mockResolvedValueOnce({ data: { items, total: items.length } })
  const wrapper = mount(FavoritesDrawer, {
    props: { modelValue: true },
    global: { stubs: { 'el-drawer': DrawerStub, 'el-dialog': DialogStub, 'el-input': true } },
  })
  mounted.push(wrapper)
  await wrapper.find('.fd-btn.primary').trigger('click')
  await flushPromises()
  return wrapper
}

describe('FavoritesDrawer 收藏来源版本与引用模式', () => {
  beforeEach(() => {
    Object.values(api).forEach(fn => fn.mockReset())
    Object.values(messages).forEach(fn => fn.mockReset())
    messageBox.confirm.mockReset()
  })

  afterEach(() => {
    while (mounted.length) mounted.pop()!.unmount()
  })

  it('展示来源版本/模型/时间与新版本提示，默认引用原快照', async () => {
    api.getFavoriteCitation.mockResolvedValueOnce({
      data: { id: 5, content: '原快照内容：先测供电。', version: 0, version_index: 0, title: '保险丝故障手册' },
    })
    const wrapper = await openWith([favorite()])
    const source = wrapper.find('[data-testid="favorite-source"]').text()
    expect(source).toContain('来源版本：v1')
    expect(source).toContain('模型：deepseek-v3')
    expect(source).toContain('来源时间：')
    expect(source).toContain('有更新版本')
    expect(source).toContain('v2')
    expect(source).toContain('deepseek-v4')

    const radios = wrapper.findAll('.fd-cite-choice input[type="radio"]')
    expect(radios).toHaveLength(2)
    expect((radios[0].element as HTMLInputElement).checked).toBe(true)
    expect((radios[1].element as HTMLInputElement).checked).toBe(false)
    expect(wrapper.find('.fd-cite-btn').text()).toBe('引用原快照')

    await wrapper.find('.fd-cite-btn').trigger('click')
    await flushPromises()
    expect(api.getFavoriteCitation).toHaveBeenCalledWith(5, 'snapshot')
    const cited = wrapper.emitted('cite')!
    expect(cited).toHaveLength(1)
    expect(cited[0][0]).toContain('【收藏背景：保险丝故障手册 · 原快照 v1】')
    expect(cited[0][0]).toContain('原快照内容：先测供电。')
    expect(cited[0][0]).not.toContain('最新版')
    expect(wrapper.emitted('update:modelValue')).toEqual([[false]])
    expect(messages.success).toHaveBeenCalledWith('已引用原快照并填入输入框，可继续编辑后发送')
  })

  it('选择“引用最新版”后调用 latest 参数并引用接口返回的新版内容', async () => {
    api.getFavoriteCitation.mockResolvedValueOnce({
      data: { id: 5, content: '最新版内容：检查保险丝与供电。', version: 1, version_index: 1, title: '保险丝故障手册' },
    })
    const wrapper = await openWith([favorite()])
    const latestRadio = wrapper.findAll('.fd-cite-choice input[type="radio"]')[1]
    await latestRadio.trigger('change')
    expect(wrapper.find('.fd-cite-btn').text()).toBe('引用最新版')
    await wrapper.find('.fd-cite-btn').trigger('click')
    await flushPromises()
    expect(api.getFavoriteCitation).toHaveBeenCalledTimes(1)
    expect(api.getFavoriteCitation).toHaveBeenCalledWith(5, 'latest')
    const cited = wrapper.emitted('cite')![0][0] as string
    expect(cited).toContain('【收藏背景：保险丝故障手册 · 最新版 v2】')
    expect(cited).toContain('最新版内容：检查保险丝与供电。')
    expect(cited).not.toContain('旧快照内容')
    expect(messages.success).toHaveBeenCalledWith('已引用最新版并填入输入框，可继续编辑后发送')
  })

  it('最新版不可用时明确回退原快照，不把原快照说成最新版', async () => {
    api.getFavoriteCitation.mockImplementation((id: number, mode: string) => {
      if (mode === 'latest') return Promise.reject({ response: { status: 404, data: { detail: '暂无更新版本' } } })
      return Promise.resolve({ data: { id, content: '旧快照内容：先测供电。', version: 0, version_index: 0 } })
    })
    const wrapper = await openWith([favorite()])
    await wrapper.findAll('.fd-cite-choice input[type="radio"]')[1].trigger('change')
    await wrapper.find('.fd-cite-btn').trigger('click')
    await flushPromises()
    expect(api.getFavoriteCitation.mock.calls).toEqual([[5, 'latest'], [5, 'snapshot']])
    const cited = wrapper.emitted('cite')![0][0] as string
    expect(cited).toContain('原快照 v1】')
    expect(cited).not.toContain('最新版 v2')
    expect(cited).toContain('旧快照内容：先测供电。')
    expect(cited).not.toContain('最新版')
    expect(messages.info).toHaveBeenCalledWith('最新版不可用，已回退引用原快照并填入输入框')
    expect(messages.success).not.toHaveBeenCalled()
  })

  it('旧收藏缺少版本字段时诚实显示“未记录”，引用接口未实现时以本地原快照回退', async () => {
    api.getFavoriteCitation.mockRejectedValueOnce({ response: { status: 404 } })
    const legacy = favorite({
      source_model: null, source_version: undefined, source_created_at: null,
      latest_version: undefined, latest_model: null, has_newer_version: undefined, original_available: undefined,
    })
    const wrapper = await openWith([legacy])
    expect(wrapper.find('[data-testid="favorite-source"]').text()).toContain('来源版本：旧收藏未记录')
    expect(wrapper.find('[data-testid="favorite-newer"]').exists()).toBe(false)
    expect(wrapper.find('.fd-cite-choice').exists()).toBe(false)
    expect(wrapper.find('.fd-cite-btn').text()).toBe('引用原快照')

    await wrapper.find('.fd-cite-btn').trigger('click')
    await flushPromises()
    expect(api.getFavoriteCitation).toHaveBeenCalledWith(5, 'snapshot')
    const cited = wrapper.emitted('cite')![0][0] as string
    // 旧收藏没有 source_version，只能诚实标为“原快照”，不能猜成 v1。
    expect(cited).toContain('原快照】')
    expect(cited).not.toContain('原快照 v1')
    expect(cited).toContain('旧快照内容：先测供电。')
    expect(messages.info).toHaveBeenCalledWith('引用接口不可用，已按原快照填入输入框')
  })

  it('原快照不可用时禁止默认原快照引用，并提示选择最新版', async () => {
    const unavailable = favorite({ original_available: false })
    const wrapper = await openWith([unavailable])
    const radios = wrapper.findAll('.fd-cite-choice input[type="radio"]')
    expect((radios[0].element as HTMLInputElement).disabled).toBe(true)
    expect((radios[1].element as HTMLInputElement).disabled).toBe(false)
    expect(wrapper.find('[data-testid="favorite-source"]').text()).toContain('原快照不可用')
    expect(wrapper.find('.fd-cite-btn').attributes('disabled')).toBeDefined()
    await radios[1].trigger('change')
    expect(wrapper.find('.fd-cite-btn').text()).toBe('引用最新版')
    expect(wrapper.find('.fd-cite-btn').attributes('disabled')).toBeUndefined()
  })
})
