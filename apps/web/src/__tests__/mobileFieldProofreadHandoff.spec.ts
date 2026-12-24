import { defineComponent, h, nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import MobileFieldEntry from '@/views/MobileFieldEntry.vue'
import {
  MOBILE_QUEUE_LS_KEY,
  __resetMobileQueueForTests,
  type MobileQueueItem,
} from '@/api/mobileQueue'
import { __resetPWAForTests } from '@/pwa'

const routerPush = vi.hoisted(() => vi.fn())
const handoffApi = vi.hoisted(() => ({ createMobileHandoff: vi.fn(), revokeMobileHandoff: vi.fn() }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPush }),
}))

// 只替换两个网络动作，错误描述/链接解析/过期判断等继续用真实实现
vi.mock('@/api/mobileHandoff', async (importOriginal) => {
  const actual = await importOriginal<any>()
  return {
    ...actual,
    createMobileHandoff: handoffApi.createMobileHandoff,
    revokeMobileHandoff: handoffApi.revokeMobileHandoff,
  }
})

const RouterLinkStub = defineComponent({
  name: 'RouterLink',
  props: { to: { type: [String, Object], required: true } },
  setup(props, { slots }) {
    return () => h('a', {
      'data-to': typeof props.to === 'string' ? props.to : JSON.stringify(props.to),
    }, slots.default ? slots.default() : [])
  },
})

const wrappers: VueWrapper[] = []

function recognizedImage(overrides: Partial<MobileQueueItem> = {}): MobileQueueItem {
  return {
    id: 'img-1',
    kind: 'image',
    name: 'screen-1.jpg',
    mime: 'image/jpeg',
    size: 2048,
    createdAt: 1_700_000_000_000,
    updatedAt: 1_700_000_000_000,
    status: 'recognized',
    attempts: 1,
    nextAttemptAt: null,
    requestId: 'req-img-1',
    remoteId: 11,
    recognizePath: '/tmp/mobile/11.png',
    text: 'E42: fam failure (raw OCR)',
    recognizedAt: 1_700_000_010_000,
    ...overrides,
  }
}

function recognizedLog(overrides: Partial<MobileQueueItem> = {}): MobileQueueItem {
  return {
    id: 'log-1',
    kind: 'log',
    name: 'device.log',
    mime: 'text/plain',
    size: 4096,
    createdAt: 1_699_999_990_000,
    updatedAt: 1_700_000_000_000,
    status: 'recognized',
    attempts: 1,
    nextAttemptAt: null,
    requestId: 'req-log-1',
    remoteId: 21,
    logId: 21,
    analysisId: 31,
    ...overrides,
  }
}

async function seedStorage(items: MobileQueueItem[]): Promise<void> {
  localStorage.setItem(MOBILE_QUEUE_LS_KEY, JSON.stringify(items))
}

async function mountPage(): Promise<VueWrapper> {
  const wrapper = mount(MobileFieldEntry, { global: { components: { RouterLink: RouterLinkStub } } })
  wrappers.push(wrapper)
  await flushPromises()
  await nextTick()
  return wrapper
}

function buttonByText(wrapper: VueWrapper, text: string) {
  return wrapper.findAll('button').find((b) => b.text().trim() === text)
}

beforeEach(async () => {
  sessionStorage.clear()
  localStorage.clear()
  routerPush.mockReset()
  handoffApi.createMobileHandoff.mockReset()
  handoffApi.revokeMobileHandoff.mockReset()
  await __resetMobileQueueForTests()
  __resetPWAForTests()
})

afterEach(async () => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  await __resetMobileQueueForTests()
  __resetPWAForTests()
  sessionStorage.clear()
  localStorage.clear()
})

describe('MobileFieldEntry 完成项 OCR 人工校对', () => {
  it('识别完成项可就地校对：保存后显示“已人工校对”徽标、原始 OCR 折叠可追溯、队列中两份文本都保留', async () => {
    await seedStorage([recognizedImage()])
    const wrapper = await mountPage()

    // 初始：展示原始 OCR，无徽标/原始 OCR 折叠块
    expect(wrapper.find('[data-testid="proofread-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="original-ocr"]').exists()).toBe(false)
    expect(wrapper.find('pre.ocr-text').text()).toContain('fam failure (raw OCR)')
    const start = wrapper.find('[data-testid="proofread-start"]')
    expect(start.text()).toBe('校对文本')

    await start.trigger('click')
    const input = wrapper.find('[data-testid="proofread-input"]')
    expect(input.exists()).toBe(true)
    expect((input.element as HTMLTextAreaElement).value).toBe('E42: fam failure (raw OCR)')

    const corrected = 'E42: fan failure — 检查冷却风扇转速\n（人工对照截图校对）'
    await input.setValue(corrected)
    await wrapper.find('[data-testid="proofread-save"]').trigger('click')
    await flushPromises()

    // 编辑态关闭，徽标出现，主文本看校对结果，原始 OCR 折叠保留
    expect(wrapper.find('[data-testid="proofread-input"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="proofread-badge"]').text()).toBe('已人工校对')
    expect(wrapper.find('pre.ocr-text').text()).toBe(corrected)
    const original = wrapper.find('[data-testid="original-ocr"]')
    expect(original.exists()).toBe(true)
    expect(original.find('summary').text()).toContain('查看原始 OCR')
    expect(original.find('pre.ocr-text--original').text()).toContain('E42: fam failure (raw OCR)')
    expect(wrapper.find('[data-testid="proofread-start"]').text()).toBe('修改校对')

    // 持久化：原始 text 未被覆盖，correctedText/proofreadAt 写入
    const stored = JSON.parse(localStorage.getItem(MOBILE_QUEUE_LS_KEY) || '[]')
    expect(stored).toHaveLength(1)
    expect(stored[0].text).toBe('E42: fam failure (raw OCR)')
    expect(stored[0].correctedText).toBe(corrected)
    expect(typeof stored[0].proofreadAt).toBe('number')
  })

  it('“带着结果去提问”使用校对后的最终文本（不再把错误 OCR 交给下游），并带校对标记', async () => {
    await seedStorage([recognizedImage()])
    const wrapper = await mountPage()

    await wrapper.find('[data-testid="proofread-start"]').trigger('click')
    const corrected = 'E42: fan failure（已校对）'
    await wrapper.find('[data-testid="proofread-input"]').setValue(corrected)
    await wrapper.find('[data-testid="proofread-save"]').trigger('click')
    await flushPromises()

    const ask = buttonByText(wrapper, '带着结果去提问')
    expect(ask).toBeTruthy()
    await ask!.trigger('click')
    await flushPromises()

    expect(routerPush).toHaveBeenCalledWith('/chat')
    const payload = JSON.parse(sessionStorage.getItem('mobilePendingEvidence') || 'null')
    expect(payload).toBeTruthy()
    expect(payload.source).toBe('mobile-field')
    expect(payload.imageIds).toEqual([11])
    expect(payload.items).toHaveLength(1)
    expect(payload.items[0]).toMatchObject({ kind: 'image', imageId: 11, name: 'screen-1.jpg', proofread: true, text: corrected })
    expect(JSON.stringify(payload)).not.toContain('fam failure (raw OCR)')
  })

  it('校对文本为空时拒绝保存并提示，不产生“已人工校对”徽标；取消可返回展示态', async () => {
    await seedStorage([recognizedImage()])
    const wrapper = await mountPage()

    await wrapper.find('[data-testid="proofread-start"]').trigger('click')
    await wrapper.find('[data-testid="proofread-input"]').setValue('   \n  ')
    await wrapper.find('[data-testid="proofread-save"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="proofread-error"]').text()).toContain('校对文本不能为空')
    expect(wrapper.find('[data-testid="proofread-input"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="proofread-badge"]').exists()).toBe(false)

    await wrapper.find('[data-testid="proofread-cancel"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="proofread-input"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="proofread-badge"]').exists()).toBe(false)
    expect(wrapper.find('pre.ocr-text').text()).toContain('E42: fam failure (raw OCR)')
  })

  it('刷新（重新挂载并仅从持久化存储恢复）后仍显示已人工校对徽标与校对文本，原始 OCR 仍是原文', async () => {
    await seedStorage([recognizedImage()])
    const first = await mountPage()
    await first.find('[data-testid="proofread-start"]').trigger('click')
    const corrected = 'E42: fan failure（刷新后仍在）'
    await first.find('[data-testid="proofread-input"]').setValue(corrected)
    await first.find('[data-testid="proofread-save"]').trigger('click')
    await flushPromises()
    const persisted = localStorage.getItem(MOBILE_QUEUE_LS_KEY) || ''

    // 模拟刷新：卸载页面、清空内存队列，只把持久化存储写回
    first.unmount()
    wrappers.splice(0)
    await __resetMobileQueueForTests()
    localStorage.setItem(MOBILE_QUEUE_LS_KEY, persisted)

    const again = await mountPage()
    expect(again.find('[data-testid="proofread-badge"]').text()).toBe('已人工校对')
    expect(again.find('pre.ocr-text').text()).toBe(corrected)
    expect(again.find('[data-testid="original-ocr"] pre.ocr-text--original').text()).toContain('E42: fam failure (raw OCR)')
    expect(again.find('[data-testid="proofread-start"]').text()).toBe('修改校对')

    // 再次校对从已校对文本开始编辑，原始 OCR 仍保留
    await again.find('[data-testid="proofread-start"]').trigger('click')
    expect((again.find('[data-testid="proofread-input"]').element as HTMLTextAreaElement).value).toBe(corrected)
  })

  it('仅 image 类型的已识别项有校对入口；日志项不显示校对按钮，仍可带着日志去提问', async () => {
    await seedStorage([recognizedLog()])
    const wrapper = await mountPage()
    expect(wrapper.find('[data-testid="proofread-start"]').exists()).toBe(false)
    const ask = buttonByText(wrapper, '带着结果去提问')
    await ask!.trigger('click')
    await flushPromises()
    const payload = JSON.parse(sessionStorage.getItem('mobilePendingEvidence') || 'null')
    expect(payload.logIds).toEqual([21])
    expect(payload.items[0]).toMatchObject({ kind: 'log', logId: 21, analysisId: 31, proofread: false })
  })
})

describe('MobileFieldEntry 跨设备交接码（调用真实后端契约）', () => {
  function createdHandoff(now = Date.now()) {
    return {
      handoff: {
        id: 'h-1',
        title: '现场交接',
        input_type: 'chat',
        device_model: null,
        scene: '移动现场入口',
        summary: '已完成 2 项',
        ocr_text: null,
        image_ids: [],
        log_ids: [],
        analysis_ids: [],
        metadata: null,
        status: 'pending',
        created_at: new Date(now).toISOString(),
        expires_at: new Date(now + 900_000).toISOString(),
        claimed_at: null,
        revoked_at: null,
      },
      code: '654321',
    }
  }

  it('已校对截图 + 日志生成交接码：请求体只含已上传 id 与校对文本，界面展示一次性码/有效期/领取链接', async () => {
    await seedStorage([recognizedImage(), recognizedLog()])
    handoffApi.createMobileHandoff.mockResolvedValueOnce(createdHandoff())
    const wrapper = await mountPage()

    const card = wrapper.find('[data-testid="mobile-handoff-card"]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('将携带：')
    expect(card.text()).toContain('截图 1 张')
    expect(card.text()).toContain('日志 1 份')

    // 先完成校对再生成
    await wrapper.find('[data-testid="proofread-start"]').trigger('click')
    const corrected = 'E42: fan failure（交接使用校对文本）'
    await wrapper.find('[data-testid="proofread-input"]').setValue(corrected)
    await wrapper.find('[data-testid="proofread-save"]').trigger('click')
    await flushPromises()

    const create = wrapper.find('[data-testid="handoff-create"]')
    expect(create.text()).toBe('生成跨设备交接码')
    await create.trigger('click')
    await flushPromises()

    expect(handoffApi.createMobileHandoff).toHaveBeenCalledTimes(1)
    const req = handoffApi.createMobileHandoff.mock.calls[0][0]
    expect(req).toMatchObject({
      input_type: 'chat',
      scene: '移动现场入口',
      image_ids: [11],
      log_ids: [21],
      analysis_ids: [31],
    })
    expect(req.title).toContain('现场交接')
    expect(req.title.length).toBeGreaterThanOrEqual(1)
    expect(req.title.length).toBeLessThanOrEqual(200)
    expect(req.ocr_text).toContain('【现场截图 #11 · screen-1.jpg】（已人工校对）')
    expect(req.ocr_text).toContain(corrected)
    expect(req.ocr_text).not.toContain('fam failure (raw OCR)')
    expect(req.summary).toContain('截图 1 张、日志 1 份')
    expect(Array.isArray(req.metadata.items)).toBe(true)
    expect(req.metadata.items.find((i: any) => i.imageId === 11)).toMatchObject({ text: corrected, proofread: true })
    // 不携带原始文件/blob/本地句柄
    expect(JSON.stringify(req)).not.toContain('"blob"')

    // 展示一次性码、有效期与可复制的领取链接
    expect(wrapper.find('[data-testid="handoff-code"]').text()).toBe('654321')
    expect(wrapper.find('[data-testid="handoff-validity"]').text()).toContain('只能领取一次')
    expect(wrapper.find('[data-testid="handoff-validity"]').text()).toMatch(/剩余\s*\d{2}:\d{2}/)
    const link = wrapper.find('.handoff-link').text()
    expect(link).toContain('/chat?handoff=h-1&code=654321')
    expect(wrapper.find('[data-testid="handoff-copy-code"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="handoff-copy-link"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="handoff-create"]').exists()).toBe(false)
    // 同浏览器接力入口仍然保留
    expect(wrapper.find('[data-testid="original-ocr"]').exists()).toBe(true)
    expect(buttonByText(wrapper, '带着结果去提问')).toBeTruthy()
  })

  it('未校对的已完成项仍可生成交接（使用原始 OCR）；重新生成会先撤销旧码', async () => {
    await seedStorage([recognizedImage()])
    handoffApi.createMobileHandoff
      .mockResolvedValueOnce(createdHandoff())
      .mockResolvedValueOnce({ ...createdHandoff(), code: '111222' })
    handoffApi.revokeMobileHandoff.mockResolvedValueOnce({ handoff: { ...createdHandoff().handoff, status: 'revoked' } })
    const wrapper = await mountPage()

    await wrapper.find('[data-testid="handoff-create"]').trigger('click')
    await flushPromises()
    const firstReq = handoffApi.createMobileHandoff.mock.calls[0][0]
    expect(firstReq.ocr_text).toContain('E42: fam failure (raw OCR)')
    expect(firstReq.ocr_text).not.toContain('已人工校对')
    expect(wrapper.find('[data-testid="handoff-code"]').text()).toBe('654321')

    await wrapper.find('[data-testid="handoff-regenerate"]').trigger('click')
    await flushPromises()
    expect(handoffApi.revokeMobileHandoff).toHaveBeenCalledWith('h-1')
    expect(handoffApi.createMobileHandoff).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="handoff-code"]').text()).toBe('111222')
  })

  it('撤销后界面明确提示“已撤销”并隐藏旧码，可重新生成', async () => {
    await seedStorage([recognizedImage()])
    const created = createdHandoff()
    handoffApi.createMobileHandoff.mockResolvedValueOnce(created)
    handoffApi.revokeMobileHandoff.mockResolvedValueOnce({ handoff: { ...created.handoff, status: 'revoked' } })
    const wrapper = await mountPage()

    await wrapper.find('[data-testid="handoff-create"]').trigger('click')
    await flushPromises()
    await wrapper.find('[data-testid="handoff-revoke"]').trigger('click')
    await flushPromises()

    expect(handoffApi.revokeMobileHandoff).toHaveBeenCalledWith('h-1')
    expect(wrapper.find('[data-testid="handoff-code"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="handoff-revoked-note"]').text()).toContain('已撤销')
    expect(wrapper.find('[data-testid="handoff-notice"]').text()).toContain('无法再领取')
    const again = wrapper.find('[data-testid="handoff-create"]')
    expect(again.text()).toBe('重新生成交接码')
    expect(wrapper.find('[data-testid="mobile-handoff-card"]').text()).not.toContain('654321')
  })

  it('生成失败时显示后端返回的明确错误（不展示假交接码），且不会误撤销/破坏已有同浏览器入口', async () => {
    await seedStorage([recognizedImage()])
    handoffApi.createMobileHandoff.mockRejectedValueOnce({
      response: { status: 403, data: { detail: { code: 'HANDOFF_MATERIAL_NOT_OWNED', message: '材料不属于当前账号', invalid: [11] } } },
    })
    const wrapper = await mountPage()

    await wrapper.find('[data-testid="handoff-create"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="handoff-code"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="handoff-error"]').text()).toContain('交接引用的材料不属于当前账号，无法领取')
    expect(wrapper.find('[data-testid="handoff-create"]').text()).toBe('生成跨设备交接码')
    expect(wrapper.find('[data-testid="handoff-copy-code"]').exists()).toBe(false)
    expect(buttonByText(wrapper, '带着结果去提问')).toBeTruthy()
  })
})
