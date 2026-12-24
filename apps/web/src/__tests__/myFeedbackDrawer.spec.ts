import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const { clientGet, impl } = vi.hoisted(() => ({
  clientGet: vi.fn(),
  impl: { actualFetch: null as null | ((q?: any) => Promise<MyFeedbackPage>) },
}))
vi.mock('@/api/client', () => ({ default: { get: clientGet, post: vi.fn() } }))
vi.mock('@/api/myFeedback', async (importOriginal) => {
  const actual = await importOriginal<any>()
  impl.actualFetch = actual.fetchMyFeedback
  return { ...actual, fetchMyFeedback: vi.fn() }
})

import MyFeedbackDrawer from '@/components/chat/ux/MyFeedbackDrawer.vue'
import {
  fetchMyFeedback,
  normalizeMyFeedbackItem,
  normalizeMyFeedbackPage,
  MY_FEEDBACK_PAGE_SIZE,
  type MyFeedbackItem,
  type MyFeedbackPage,
} from '@/api/myFeedback'

const fetchMock = vi.mocked(fetchMyFeedback)

function makeItem(over: Partial<MyFeedbackItem> = {}): MyFeedbackItem {
  return {
    id: 1,
    receipt_no: 'R-20261224-0001',
    kind: 'not_helpful',
    type_code: 'wrong_answer',
    type_label: '回答不准确',
    content: '回答与手册不一致',
    question: '上电后仪表不亮',
    answer_excerpt: '请检查保险丝',
    session_id: 7,
    message_id: 12,
    answer_version: 1,
    model: 'deepseek',
    source: 'answer_feedback',
    is_active: true,
    status: 'pending',
    status_label: '待审核',
    process_status: 'pending_triage',
    process_label: '等待处理',
    resolution_type: null,
    resolution_label: null,
    resolution_note: null,
    resolved_at: null,
    created_at: '2026-12-24T08:00:00Z',
    updated_at: '2026-12-24T08:00:00Z',
    withdrawn_at: null,
    ...over,
  }
}

function pageOf(items: MyFeedbackItem[], over: Partial<MyFeedbackPage> = {}): MyFeedbackPage {
  return {
    items,
    total: items.length,
    page: 1,
    page_size: MY_FEEDBACK_PAGE_SIZE,
    has_more: false,
    ...over,
  }
}

function mountDrawer(props: { modelValue: boolean } = { modelValue: true }) {
  return mount(MyFeedbackDrawer, {
    props,
    global: {
      stubs: {
        ElDrawer: {
          props: ['modelValue'],
          template: '<div v-if="modelValue" class="el-drawer-stub"><slot /></div>',
        },
      },
    },
  })
}

describe('“我的反馈”抽屉（用户侧只读）', () => {
  beforeEach(() => {
    fetchMock.mockReset()
    clientGet.mockReset()
  })

  it('关闭状态不发起请求；打开后请求第 1 页（page_size=20），加载中显示 loading，完成后渲染条目', async () => {
    let resolveFirst!: (v: MyFeedbackPage) => void
    const pending = new Promise<MyFeedbackPage>(r => { resolveFirst = r })
    fetchMock.mockReturnValueOnce(pending)

    const wrapper = mountDrawer({ modelValue: false })
    await flushPromises()
    expect(fetchMock).not.toHaveBeenCalled()
    expect(wrapper.find('.el-drawer-stub').exists()).toBe(false)

    await wrapper.setProps({ modelValue: true })
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock).toHaveBeenCalledWith({ page: 1, page_size: 20 })
    expect(wrapper.find('[data-testid="my-feedback-loading"]').exists()).toBe(true)

    resolveFirst(pageOf([makeItem()]))
    await flushPromises()
    expect(wrapper.find('[data-testid="my-feedback-loading"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="my-feedback-item"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="my-feedback-type"]').text()).toBe('回答不准确')
    expect(wrapper.find('[data-testid="my-feedback-status"]').text()).toBe('待审核')
    expect(wrapper.find('[data-testid="my-feedback-content"]').text()).toBe('回答与手册不一致')
    expect(wrapper.find('[data-testid="my-feedback-created"]').text()).toMatch(/提交时间：\d{4}-\d{2}-\d{2} \d{2}:\d{2}/)
    expect(wrapper.find('[data-testid="my-feedback-process"]').text()).toBe('处理进度：等待处理')
    expect(wrapper.find('[data-testid="my-feedback-summary"]').text()).toBe('共 1 条，当前已显示 1 条')
    // 没有更多时显示到底提示、不显示加载更多按钮
    expect(wrapper.find('[data-testid="my-feedback-load-more"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="my-feedback-end"]').text()).toBe('已显示全部 1 条')
    // 待审核且无处理结果时，不显示处理回复/处理时间
    expect(wrapper.find('[data-testid="my-feedback-reply-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="my-feedback-resolved-at"]').exists()).toBe(false)
  })

  it('空态：无任何反馈时显示引导文案，不显示条目和加载更多', async () => {
    fetchMock.mockResolvedValueOnce(pageOf([]))
    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.find('[data-testid="my-feedback-empty"]').text()).toContain('还没有提交过反馈')
    expect(wrapper.find('[data-testid="my-feedback-empty"]').text()).not.toContain('<')
    expect(wrapper.findAll('[data-testid="my-feedback-item"]')).toHaveLength(0)
    expect(wrapper.find('[data-testid="my-feedback-load-more"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="my-feedback-end"]').exists()).toBe(false)
  })

  it('错误态：展示失败原因与重试；重试成功恢复列表', async () => {
    fetchMock.mockRejectedValueOnce(new Error('Network Error'))
    const wrapper = mountDrawer()
    await flushPromises()
    const err = wrapper.find('[data-testid="my-feedback-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('加载我的反馈失败：Network Error')
    expect(wrapper.find('[data-testid="my-feedback-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="my-feedback-load-more"]').exists()).toBe(false)

    fetchMock.mockResolvedValueOnce(pageOf([makeItem({ id: 5, status: 'approved', status_label: '已通过', resolution_label: '已采纳并修正', resolution_note: '已更新相关手册条目', resolved_at: '2026-12-25T02:30:00Z' })]))
    await wrapper.find('[data-testid="my-feedback-retry"]').trigger('click')
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock).toHaveBeenLastCalledWith({ page: 1, page_size: 20 })
    expect(wrapper.find('[data-testid="my-feedback-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="my-feedback-item"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="my-feedback-status"]').text()).toBe('已通过')
    expect(wrapper.find('[data-testid="my-feedback-status"]').classes()).toContain('mf-status--approved')
    expect(wrapper.find('[data-testid="my-feedback-reply"]').text()).toContain('处理回复：已更新相关手册条目')
    expect(wrapper.find('[data-testid="my-feedback-resolution"]').text()).toBe('处理结果：已采纳并修正')
    expect(wrapper.find('[data-testid="my-feedback-resolved-at"]').text()).toMatch(/处理时间：\d{4}-\d{2}-\d{2} \d{2}:\d{2}/)
  })

  it('服务端 detail 为字符串时错误信息优先展示该原因', async () => {
    fetchMock.mockRejectedValueOnce({ response: { data: { detail: '会话已过期，请重新登录' } }, message: 'Request failed with status code 401' })
    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.find('[data-testid="my-feedback-error"]').text()).toContain('加载我的反馈失败：会话已过期，请重新登录')
  })

  it('分页：has_more 时显示“加载更多”，点击请求下一页并追加、去重，到底后显示已显示全部', async () => {
    const first = [makeItem({ id: 1 }), makeItem({ id: 2, status: 'approved', status_label: '已通过' })]
    let resolveSecond!: (v: MyFeedbackPage) => void
    const pendingSecond = new Promise<MyFeedbackPage>(r => { resolveSecond = r })
    fetchMock.mockResolvedValueOnce({ items: first, total: 3, page: 1, page_size: 20, has_more: true })
    fetchMock.mockReturnValueOnce(pendingSecond)

    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.find('[data-testid="my-feedback-summary"]').text()).toBe('共 3 条，当前已显示 2 条')
    expect(wrapper.find('[data-testid="my-feedback-end"]').exists()).toBe(false)
    const more = wrapper.find('[data-testid="my-feedback-load-more"]')
    expect(more.exists()).toBe(true)
    expect(more.text()).toBe('加载更多')

    await more.trigger('click')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock).toHaveBeenNthCalledWith(2, { page: 2, page_size: 20 })
    // 加载中按钮禁用且显示加载中，重复点击不会再发请求
    expect(more.attributes('disabled')).toBeDefined()
    expect(more.text()).toBe('加载中…')
    await more.trigger('click')
    expect(fetchMock).toHaveBeenCalledTimes(2)

    // 第二页返回一条新条目 + 一条与第一页重复的旧条目（重复 id 不应重复渲染）
    resolveSecond({ items: [makeItem({ id: 3, status: 'rejected', status_label: '已驳回' }), makeItem({ id: 1 })], total: 3, page: 2, page_size: 20, has_more: false })
    await flushPromises()
    const cards = wrapper.findAll('[data-testid="my-feedback-item"]')
    expect(cards).toHaveLength(3)
    expect(wrapper.find('[data-testid="my-feedback-summary"]').text()).toBe('共 3 条，当前已显示 3 条')
    expect(wrapper.find('[data-testid="my-feedback-load-more"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="my-feedback-end"]').text()).toBe('已显示全部 3 条')
    const statuses = wrapper.findAll('[data-testid="my-feedback-status"]').map(s => s.text())
    expect(statuses).toEqual(['待审核', '已通过', '已驳回'])
  })

  it('加载更多失败：保留已加载条目并显示更多区域错误，重试同一页成功后恢复', async () => {
    fetchMock.mockResolvedValueOnce({ items: [makeItem({ id: 1 }), makeItem({ id: 2 })], total: 3, page: 1, page_size: 20, has_more: true })
    fetchMock.mockRejectedValueOnce(new Error('timeout of 30000ms exceeded'))
    const wrapper = mountDrawer()
    await flushPromises()
    await wrapper.find('[data-testid="my-feedback-load-more"]').trigger('click')
    await flushPromises()

    // 首屏条目仍在
    expect(wrapper.findAll('[data-testid="my-feedback-item"]')).toHaveLength(2)
    expect(wrapper.find('[data-testid="my-feedback-error"]').exists()).toBe(false)
    const moreErr = wrapper.find('[data-testid="my-feedback-more-error"]')
    expect(moreErr.exists()).toBe(true)
    expect(moreErr.text()).toContain('加载我的反馈失败：timeout of 30000ms exceeded')
    // 加载更多按钮恢复可点
    expect(wrapper.find('[data-testid="my-feedback-load-more"]').attributes('disabled')).toBeUndefined()

    fetchMock.mockResolvedValueOnce({ items: [makeItem({ id: 3 })], total: 3, page: 2, page_size: 20, has_more: false })
    await wrapper.find('[data-testid="my-feedback-more-retry"]').trigger('click')
    await flushPromises()
    expect(fetchMock).toHaveBeenNthCalledWith(3, { page: 2, page_size: 20 })
    expect(wrapper.find('[data-testid="my-feedback-more-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="my-feedback-item"]')).toHaveLength(3)
    expect(wrapper.find('[data-testid="my-feedback-end"]').exists()).toBe(true)
  })

  it('重新打开抽屉会重新拉取第一页并重置旧列表', async () => {
    fetchMock.mockResolvedValueOnce({ items: [makeItem({ id: 1 }), makeItem({ id: 2 })], total: 2, page: 1, page_size: 20, has_more: false })
    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.findAll('[data-testid="my-feedback-item"]')).toHaveLength(2)

    await wrapper.setProps({ modelValue: false })
    fetchMock.mockResolvedValueOnce(pageOf([makeItem({ id: 9 })]))
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock).toHaveBeenLastCalledWith({ page: 1, page_size: 20 })
    expect(wrapper.findAll('[data-testid="my-feedback-item"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="my-feedback-content"]').text()).toBe('回答与手册不一致')
  })

  it('关闭抽屉后，之前尚未返回的请求结果被丢弃，不会写入下一次打开的列表', async () => {
    let resolveA!: (v: MyFeedbackPage) => void
    let resolveB!: (v: MyFeedbackPage) => void
    fetchMock.mockReturnValueOnce(new Promise<MyFeedbackPage>(r => { resolveA = r }))
    const wrapper = mountDrawer()
    await nextTick()
    await wrapper.setProps({ modelValue: false })
    fetchMock.mockReturnValueOnce(new Promise<MyFeedbackPage>(r => { resolveB = r }))
    await wrapper.setProps({ modelValue: true })

    resolveA(pageOf([makeItem({ id: 1, content: '旧请求的反馈' })]))
    await flushPromises()
    // 旧响应失效，当前仍在等待本轮（第二次打开）的响应
    expect(wrapper.find('[data-testid="my-feedback-loading"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid="my-feedback-item"]')).toHaveLength(0)

    resolveB(pageOf([makeItem({ id: 2, content: '新请求的反馈' })]))
    await flushPromises()
    expect(wrapper.findAll('[data-testid="my-feedback-item"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="my-feedback-content"]').text()).toBe('新请求的反馈')
  })

  it('内容按纯文本渲染：HTML/脚本只作为文字显示，不产生任何元素、不执行事件处理器', async () => {
    const xss = '<img src=x onerror="window.__xss=1"> 与 <script>window.__xss=2</script> 以及 javascript:alert(1)'
    fetchMock.mockResolvedValueOnce(pageOf([
      makeItem({ id: 1, content: xss, resolution_note: '<svg onload="window.__xss=3"></svg>', resolution_type: 'note', resolution_label: '<b>已回复</b>', resolved_at: 'not-a-date' }),
    ]))
    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.find('[data-testid="my-feedback-content"]').text()).toBe(xss)
    expect(wrapper.find('[data-testid="my-feedback-content"]').text()).not.toContain('未填写文字说明')
    expect(wrapper.find('[data-testid="my-feedback-reply"]').text()).toContain('<svg onload="window.__xss=3"></svg>')
    expect(wrapper.find('[data-testid="my-feedback-resolution"]').text()).toContain('<b>已回复</b>')
    // 不解析为 DOM
    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.find('svg').exists()).toBe(false)
    expect(wrapper.find('script').exists()).toBe(false)
    expect(wrapper.find('b').exists()).toBe(false)
    // 仅允许作为转义后的文本出现，不出现真实标签
    expect(wrapper.html()).not.toContain('<img')
    expect(wrapper.html()).not.toContain('<svg')
    expect(wrapper.html()).not.toContain('<script')
    expect((window as any).__xss).toBeUndefined()
    // 无法解析的时间原样展示，不出现 Invalid Date
    expect(wrapper.find('[data-testid="my-feedback-resolved-at"]').text()).toBe('处理时间：not-a-date')
    expect(wrapper.html()).not.toContain('Invalid Date')
  })

  it('已驳回条目即使没有文字回复也明确显示“暂无文字回复”；已通过且有结果时展示处理结果字段', async () => {
    fetchMock.mockResolvedValueOnce(pageOf([
      makeItem({ id: 1, status: 'rejected', status_label: '已驳回', resolution_type: 'rejected', resolution_label: '暂不采纳', resolution_note: null, resolved_at: '2026-12-25T03:00:00Z' }),
      makeItem({ id: 2, status: 'approved', status_label: '已通过', resolution_type: 'fixed', resolution_label: null, resolution_note: '已修正', resolved_at: null }),
    ]))
    const wrapper = mountDrawer()
    await flushPromises()
    const cards = wrapper.findAll('[data-testid="my-feedback-item"]')
    expect(cards[0].find('[data-testid="my-feedback-reply-empty"]').text()).toBe('处理回复：暂无文字回复')
    expect(cards[0].find('[data-testid="my-feedback-resolution"]').text()).toBe('处理结果：暂不采纳')
    expect(cards[1].find('[data-testid="my-feedback-reply-empty"]').exists()).toBe(false)
    expect(cards[1].find('[data-testid="my-feedback-reply"]').text()).toContain('已修正')
    expect(cards[1].find('[data-testid="my-feedback-resolution"]').text()).toBe('处理结果：fixed')
  })

  it('详情区：展示回执号、补充说明、关联问题、关联回答摘录，仅使用安全投影字段', async () => {
    fetchMock.mockResolvedValueOnce(pageOf([
      makeItem({ id: 1, content: '', question: '为什么无法充电', answer_excerpt: '请检查充电枪', receipt_no: 'R-777', updated_at: '2026-12-24T09:15:00Z' }),
    ]))
    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.find('[data-testid="my-feedback-content"]').text()).toBe('为什么无法充电')
    expect(wrapper.find('details').exists()).toBe(true)
    const html = wrapper.text()
    expect(html).toContain('回执号：R-777')
    expect(html).toContain('关联回答摘录：请检查充电枪')
    expect(html).toContain('最近更新：')
  })

  it('数据缺失时不崩溃：无 type_label/status_label 时回退到类型码与状态键名', async () => {
    fetchMock.mockResolvedValueOnce(pageOf([
      makeItem({ id: 1, type_label: null, type_code: 'other', status: 'withdrawn', status_label: '', process_label: '', process_status: 'closed', content: null, question: null, answer_excerpt: null, created_at: null }),
    ]))
    const wrapper = mountDrawer()
    await flushPromises()
    expect(wrapper.find('[data-testid="my-feedback-type"]').text()).toBe('other')
    expect(wrapper.find('[data-testid="my-feedback-status"]').text()).toBe('已撤回')
    expect(wrapper.find('[data-testid="my-feedback-process"]').text()).toBe('处理进度：closed')
    expect(wrapper.find('[data-testid="my-feedback-content"]').text()).toBe('（未填写文字说明）')
    expect(wrapper.find('[data-testid="my-feedback-created"]').text()).toBe('提交时间：—')
    expect(wrapper.html()).not.toContain('undefined')
    expect(wrapper.html()).not.toContain('null')
  })
})

describe('myFeedback API 规整与请求', () => {
  beforeEach(() => {
    clientGet.mockReset()
    fetchMock.mockReset()
  })

  it('请求 GET /feedbacks/mine，只带 page/page_size（不带 user_id 等归属参数），分页参数被 clamp', async () => {
    clientGet.mockResolvedValue({ data: { items: [], total: 0, page: 1, page_size: 20, has_more: false } })
    await impl.actualFetch!()
    expect(clientGet).toHaveBeenCalledTimes(1)
    expect(clientGet).toHaveBeenCalledWith('/feedbacks/mine', { params: { page: 1, page_size: 20 } })
    const url: string = clientGet.mock.calls[0][0]
    const params = clientGet.mock.calls[0][1].params
    expect(url).not.toContain('user_id')
    expect(Object.keys(params).sort()).toEqual(['page', 'page_size'])
    expect(JSON.stringify(params)).not.toContain('alice')

    await impl.actualFetch!({ page: 0, page_size: 9999 })
    expect(clientGet).toHaveBeenLastCalledWith('/feedbacks/mine', { params: { page: 1, page_size: 100 } })
    await impl.actualFetch!({ page: 2.9, page_size: 0, status: 'approved' })
    expect(clientGet).toHaveBeenLastCalledWith('/feedbacks/mine', { params: { page: 2, page_size: 1, status: 'approved' } })
  })

  it('normalizeMyFeedbackItem 只重建白名单字段，不透传内部备注/路径/审核人/黄金样本引用', () => {
    const raw = {
      ...makeItem({ id: 42 }),
      admin_note: '内部备注：这个用户是内部测试账号',
      internal_note: '内部信息',
      reviewer_name: 'admin',
      assigned_to: 'developer',
      kb_path: '/app/backend/data/gold_samples/secret.jsonl',
      gold_sample_id: 99,
      index_error: 'traceback: /srv/secret',
      knowledge_path: 'docs/internal/secret.md',
    }
    const item = normalizeMyFeedbackItem(raw)!
    expect(item.id).toBe(42)
    expect(item.type_label).toBe('回答不准确')
    expect(item.resolution_note).toBeNull()
    for (const forbidden of ['admin_note', 'internal_note', 'reviewer_name', 'assigned_to', 'kb_path', 'gold_sample_id', 'index_error', 'knowledge_path']) {
      expect(item).not.toHaveProperty(forbidden)
    }
    expect(JSON.stringify(item)).not.toContain('内部备注')
    expect(JSON.stringify(item)).not.toContain('/app/backend/data')
    expect(JSON.stringify(item)).not.toContain('gold_samples')
  })

  it('normalizeMyFeedbackItem 丢弃非对象/缺合法 id 的脏数据，未知字段类型安全降级', () => {
    expect(normalizeMyFeedbackItem(null)).toBeNull()
    expect(normalizeMyFeedbackItem('x')).toBeNull()
    expect(normalizeMyFeedbackItem({})).toBeNull()
    expect(normalizeMyFeedbackItem({ id: '7' })).toBeNull()
    expect(normalizeMyFeedbackItem({ id: NaN })).toBeNull()
    const item = normalizeMyFeedbackItem({ id: 7, content: { evil: 1 }, resolution_note: ['a'], created_at: 123, total: 2 })!
    expect(item.content).toBeNull()
    expect(item.resolution_note).toBeNull()
    expect(item.created_at).toBeNull()
    expect(item.status).toBe('')
  })

  it('normalizeMyFeedbackPage：按 id 去重、保留服务端 total、缺失分页标志时按 total 推算 has_more', () => {
    const p = normalizeMyFeedbackPage({ items: [{ id: 1 }, { id: 1 }, { id: 2 }, 'bad', { id: null }], total: 5, page: 1, page_size: 2 })
    expect(p.items.map(i => i.id)).toEqual([1, 2])
    expect(p.total).toBe(5)
    expect(p.page).toBe(1)
    expect(p.page_size).toBe(2)
    expect(p.has_more).toBe(true)

    const last = normalizeMyFeedbackPage({ items: [{ id: 3 }], total: 3, page: 2, page_size: 2 })
    expect(last.has_more).toBe(false)

    // 服务端显式 has_more=false 时以服务端为准（即使按 total 推算看似还有更多）
    expect(normalizeMyFeedbackPage({ items: [{ id: 1 }], total: 5, page: 1, page_size: 2, has_more: false }).has_more).toBe(false)

    // 脏响应不抛错
    expect(normalizeMyFeedbackPage(null)).toEqual({ items: [], total: 0, page: 1, page_size: 20, has_more: false })
    expect(normalizeMyFeedbackPage({ items: 'oops', total: 'many' }, 3, 10)).toEqual({ items: [], total: 0, page: 3, page_size: 10, has_more: false })
    // total 小于实际条目数时以条目数为下界
    expect(normalizeMyFeedbackPage({ items: [{ id: 1 }, { id: 2 }], total: 1, page: 1, page_size: 20 }).total).toBe(2)
  })

  it('fetchMyFeedback 对真实响应做白名单规整并返回安全分页结构', async () => {
    clientGet.mockResolvedValue({
      data: {
        items: [{ ...makeItem({ id: 11, status: 'approved', status_label: '已通过', resolution_note: '已回复' }), admin_note: '禁止展示的内部备注', kb_path: '/internal/x.md' }],
        total: 1, page: 1, page_size: 20, has_more: false,
      },
    })
    const pageRes = await impl.actualFetch!({ page: 1 })
    expect(pageRes.items).toHaveLength(1)
    expect(pageRes.items[0].resolution_note).toBe('已回复')
    expect(JSON.stringify(pageRes)).not.toContain('内部备注')
    expect(JSON.stringify(pageRes)).not.toContain('/internal/')
  })
})
