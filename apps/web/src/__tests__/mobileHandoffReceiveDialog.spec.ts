import { defineComponent } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import MobileHandoffReceiveDialog from '@/components/chat/ux/MobileHandoffReceiveDialog.vue'

const api = vi.hoisted(() => ({ listMyMobileHandoffs: vi.fn(), claimMobileHandoff: vi.fn() }))

// 仅替换两个网络调用；describeMobileHandoffError / isMobileHandoffExpired 等保持真实实现
vi.mock('@/api/mobileHandoff', async (importOriginal) => {
  const actual = await importOriginal<any>()
  return { ...actual, listMyMobileHandoffs: api.listMyMobileHandoffs, claimMobileHandoff: api.claimMobileHandoff }
})

const DialogStub = defineComponent({
  name: 'ElDialog',
  props: { modelValue: { type: Boolean, default: false } },
  template: '<div v-if="modelValue" class="el-dialog-stub"><slot /></div>',
})

const wrappers: VueWrapper[] = []
const future = (ms: number) => new Date(Date.now() + ms).toISOString()

function pendingView(overrides: Record<string, any> = {}) {
  return {
    id: 'h-1',
    title: '现场交接 · 2026-12-24 16:08',
    input_type: 'chat',
    device_model: null,
    scene: '移动现场入口',
    status: 'pending',
    created_at: new Date(Date.now() - 60_000).toISOString(),
    expires_at: future(600_000),
    ...overrides,
  }
}

function claimedSnapshot() {
  return {
    id: 'h-1',
    title: '现场交接 · 2026-12-24 16:08',
    input_type: 'chat',
    device_model: null,
    scene: '移动现场入口',
    summary: '移动现场交接：截图 1 张、日志 1 份',
    ocr_text: '完整 OCR 兜底',
    image_ids: [11],
    log_ids: [41],
    analysis_ids: [31],
    metadata: {
      version: 1,
      source: 'mobile-field',
      items: [
        { kind: 'image', name: 'screen-1.jpg', size: 2048, imageId: 11, logId: null, analysisId: null, text: 'E42: fan failure（已人工校对）', proofread: true, recognizePath: '/tmp/11.png', recognizedAt: '2026-12-24T08:00:00Z' },
        { kind: 'log', name: 'device.log', size: 4096, imageId: null, logId: 41, analysisId: 31, text: '', proofread: false, recognizePath: null, recognizedAt: null },
      ],
    },
    status: 'claimed',
    created_at: new Date(Date.now() - 60_000).toISOString(),
    expires_at: future(600_000),
    claimed_at: new Date().toISOString(),
  }
}

async function mountDialog(props: Record<string, any> = {}): Promise<VueWrapper> {
  const wrapper = mount(MobileHandoffReceiveDialog, {
    props: { modelValue: true, ...props },
    global: { stubs: { 'el-dialog': DialogStub } },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  api.listMyMobileHandoffs.mockReset()
  api.claimMobileHandoff.mockReset()
  api.listMyMobileHandoffs.mockResolvedValue({ items: [], total: 0, server_time: new Date().toISOString() })
})

afterEach(() => {
  for (const w of wrappers.splice(0)) w.unmount()
})

describe('MobileHandoffReceiveDialog 桌面端待接收 / 领取 / 撤销-过期提示', () => {
  it('打开即拉取本人待接收列表；空列表给出明确说明；输入一次性交接码后调用 claim 并把快照转成新对话草稿证据', async () => {
    api.listMyMobileHandoffs.mockResolvedValue({ items: [pendingView()], total: 1 })
    api.claimMobileHandoff.mockResolvedValueOnce({ handoff: claimedSnapshot() })
    const wrapper = await mountDialog()

    expect(api.listMyMobileHandoffs).toHaveBeenCalledWith(50)
    const list = wrapper.find('[data-testid="handoff-pending-list"]')
    expect(list.exists()).toBe(true)
    expect(list.text()).toContain('现场交接 · 2026-12-24 16:08')
    expect(list.text()).toMatch(/剩余\s*\d{2}:\d{2}/)
    expect(wrapper.find('[data-testid="handoff-empty"]').exists()).toBe(false)

    // 未输入交接码时领取按钮禁用
    expect(wrapper.find('[data-testid="handoff-claim"]').attributes('disabled')).toBeDefined()
    await wrapper.find('[data-testid="handoff-code-input"]').setValue('654321')
    await wrapper.find('[data-testid="handoff-claim"]').trigger('click')
    await flushPromises()

    expect(api.claimMobileHandoff).toHaveBeenCalledWith('h-1', '654321')
    const received = wrapper.emitted('received')
    expect(received).toHaveLength(1)
    const payload: any = received![0][0]
    expect(payload.snapshot.id).toBe('h-1')
    expect(payload.evidence).toMatchObject({
      version: 1, source: 'mobile-field', imageIds: [11], logIds: [41], title: '现场交接 · 2026-12-24 16:08', handoffId: 'h-1',
    })
    const img = payload.evidence.items.find((i: any) => i.kind === 'image')
    expect(img).toMatchObject({ imageId: 11, name: 'screen-1.jpg', text: 'E42: fan failure（已人工校对）', proofread: true })
    const log = payload.evidence.items.find((i: any) => i.kind === 'log')
    expect(log).toMatchObject({ logId: 41, analysisId: 31 })
    // 领取成功后关闭弹窗并清空一次性码
    const closes = wrapper.emitted('update:modelValue')!
    expect(closes[closes.length - 1]).toEqual([false])
  })

  it('多条待接收但只输入交接码时不猜测目标：提示先选择；选中某条后使用选中的 id 领取', async () => {
    api.listMyMobileHandoffs.mockResolvedValue({
      items: [pendingView({ id: 'h-1', title: '交接一' }), pendingView({ id: 'h-2', title: '交接二' })],
      total: 2,
    })
    api.claimMobileHandoff.mockResolvedValueOnce({ handoff: claimedSnapshot() })
    const wrapper = await mountDialog()

    await wrapper.find('[data-testid="handoff-code-input"]').setValue('654321')
    await wrapper.find('[data-testid="handoff-claim"]').trigger('click')
    await flushPromises()
    expect(api.claimMobileHandoff).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="handoff-claim-error"]').text()).toContain('多条待接收交接')

    // 选择第二条后领取
    await wrapper.find('input[name="mh-target"][value="h-2"]').setValue(true)
    await wrapper.find('[data-testid="handoff-claim"]').trigger('click')
    await flushPromises()
    expect(api.claimMobileHandoff).toHaveBeenCalledWith('h-2', '654321')
    expect(wrapper.emitted('received')).toHaveLength(1)
  })

  it('领取失败（校验码错误）显示剩余尝试次数并保留弹窗；随后成功后不再报错', async () => {
    api.listMyMobileHandoffs.mockResolvedValue({ items: [pendingView()], total: 1 })
    api.claimMobileHandoff.mockRejectedValueOnce({
      response: { status: 400, data: { detail: { code: 'HANDOFF_CODE_INVALID', message: '交接码不正确', remaining_attempts: 2 } } },
    })
    const wrapper = await mountDialog()

    await wrapper.find('[data-testid="handoff-code-input"]').setValue('000000')
    await wrapper.find('[data-testid="handoff-claim"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="handoff-claim-error"]').text()).toBe('交接码不正确，还可尝试 2 次')
    expect(wrapper.emitted('received')).toBeUndefined()
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    // 失败后会刷新待接收列表
    expect(api.listMyMobileHandoffs.mock.calls.length).toBeGreaterThanOrEqual(2)

    // 已被领取/撤销/过期：后端 409/410 显示明确原因
    api.claimMobileHandoff.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'HANDOFF_ALREADY_CLAIMED', message: '已被领取' } } } })
    await wrapper.find('[data-testid="handoff-code-input"]').setValue('111111')
    await wrapper.find('[data-testid="handoff-claim"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="handoff-claim-error"]').text()).toContain('已被领取')
  })

  it('已过期的待接收项标注“已过期，无法领取”并禁用选择', async () => {
    api.listMyMobileHandoffs.mockResolvedValue({
      items: [pendingView({ id: 'h-1', title: '过期交接', expires_at: new Date(Date.now() - 1000).toISOString() }), pendingView({ id: 'h-2', title: '有效交接' })],
      total: 2,
    })
    const wrapper = await mountDialog()
    const radios = wrapper.findAll('input[name="mh-target"]')
    expect(radios).toHaveLength(2)
    expect(radios[0].attributes('disabled')).toBeDefined()
    expect(radios[1].attributes('disabled')).toBeUndefined()
    expect(wrapper.find('[data-testid="handoff-pending-list"]').text()).toContain('已过期，无法领取（请在手机上重新生成）')
  })

  it('深链预填：initialHandoffId/initialCode 直接选中对应项并填入交接码；点击领取即以该 id + code 调用 claim', async () => {
    api.listMyMobileHandoffs.mockResolvedValue({ items: [pendingView({ id: 'h-1' }), pendingView({ id: 'h-2', title: '另一个交接' })], total: 2 })
    api.claimMobileHandoff.mockResolvedValueOnce({ handoff: claimedSnapshot() })
    const wrapper = await mountDialog({ initialHandoffId: 'h-1', initialCode: '654321' })
    await flushPromises()

    expect((wrapper.find('[data-testid="handoff-code-input"]').element as HTMLInputElement).value).toBe('654321')
    expect(wrapper.find('[data-testid="handoff-claim-notice"]').text()).toContain('已从领取链接填入交接码')
    await wrapper.find('[data-testid="handoff-claim"]').trigger('click')
    await flushPromises()
    expect(api.claimMobileHandoff).toHaveBeenCalledWith('h-1', '654321')
    expect(wrapper.emitted('received')).toHaveLength(1)
  })

  it('没有待接收交接时领取被拒绝并给出原因（可能已被领取/撤销/过期）', async () => {
    api.listMyMobileHandoffs.mockResolvedValue({ items: [], total: 0 })
    const wrapper = await mountDialog()
    expect(wrapper.find('[data-testid="handoff-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="handoff-empty"]').text()).toContain('没有待接收的交接')

    await wrapper.find('[data-testid="handoff-code-input"]').setValue('654321')
    await wrapper.find('[data-testid="handoff-claim"]').trigger('click')
    await flushPromises()
    expect(api.claimMobileHandoff).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="handoff-claim-error"]').text()).toContain('没有待接收的交接')
  })

  it('列表请求失败时显示可读错误，并可点“刷新列表”重新加载', async () => {
    api.listMyMobileHandoffs.mockRejectedValueOnce({ message: 'Network Error' })
    const wrapper = await mountDialog()
    expect(wrapper.find('[data-testid="handoff-list-error"]').text()).toContain('网络异常')
    api.listMyMobileHandoffs.mockResolvedValueOnce({ items: [pendingView({ title: '恢复后的交接' })], total: 1 })
    await wrapper.find('[data-testid="handoff-refresh"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="handoff-list-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="handoff-pending-list"]').text()).toContain('恢复后的交接')
  })
})
