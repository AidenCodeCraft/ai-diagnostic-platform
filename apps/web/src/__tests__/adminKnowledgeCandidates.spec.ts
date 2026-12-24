import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

const client = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}))

vi.mock('@/api/client', () => ({ default: client }))

import {
  knowledgeCandidatesApi,
  type KnowledgeCandidateItem,
  type KnowledgeCandidateListResponse,
  type KnowledgeCandidateListParams,
} from '@/api/knowledgeCandidates'
import KnowledgeCandidates from '@/views/admin/KnowledgeCandidates.vue'

let wrappers: VueWrapper[] = []

beforeEach(() => {
  client.get.mockReset()
  client.post.mockReset()
  wrappers = []
})

afterEach(() => {
  for (const wrapper of wrappers) wrapper.unmount()
  wrappers = []
})

function candidate(overrides: Partial<KnowledgeCandidateItem> = {}): KnowledgeCandidateItem {
  return {
    id: 101,
    user_id: 7,
    username: 'alice',
    source_type: 'favorite',
    source_id: 55,
    title: '设备离线排查手册',
    content: '先确认网关供电与上行链路，再检查设备心跳和固件版本，最后核对最近一次配置下发记录。',
    question: '设备离线如何排查？',
    note: '来自收藏备注',
    status: 'pending',
    status_label: '待审核',
    knowledge_doc_id: null,
    has_knowledge_doc: false,
    reviewer_id: null,
    reviewer_name: null,
    reviewed_at: null,
    review_note: null,
    index_state: null,
    index_error: null,
    created_at: '2026-12-24T08:00:00Z',
    updated_at: '2026-12-24T08:00:00Z',
    ...overrides,
  }
}

function pageOf(
  items: KnowledgeCandidateItem[],
  overrides: Partial<KnowledgeCandidateListResponse> = {},
): KnowledgeCandidateListResponse {
  return {
    items,
    total: items.length,
    page: 1,
    page_size: 20,
    has_more: false,
    ...overrides,
  }
}

function mountPage(): VueWrapper {
  const wrapper = mount(KnowledgeCandidates)
  wrappers.push(wrapper)
  return wrapper
}

function listCall(index: number): { url: string; params: KnowledgeCandidateListParams } {
  const call = client.get.mock.calls[index]
  if (!call) throw new Error(`缺少第 ${index + 1} 次列表请求`)
  return { url: call[0], params: call[1]?.params }
}

// ---------------------------------------------------------------------------
// API 契约
// ---------------------------------------------------------------------------

describe('knowledgeCandidatesApi 契约', () => {
  it('list 使用 GET /admin/knowledge-candidates 并透传状态与分页参数', async () => {
    const payload = pageOf([candidate()])
    client.get.mockResolvedValueOnce({ data: payload })

    const result = await knowledgeCandidatesApi.list({ status: 'pending', page: 2, page_size: 20 })

    expect(client.get).toHaveBeenCalledTimes(1)
    expect(client.get).toHaveBeenCalledWith('/admin/knowledge-candidates', {
      params: { status: 'pending', page: 2, page_size: 20 },
    })
    expect(result).toBe(payload)
  })

  it('review 使用 POST /admin/knowledge-candidates/{id}/review 并发送 decision + 可选 note', async () => {
    const approved = candidate({ status: 'approved', status_label: '已通过' })
    const payload = { ok: true, item: approved }
    client.post.mockResolvedValueOnce({ data: payload })

    const result = await knowledgeCandidatesApi.review(101, { decision: 'approve', note: '符合规范' })

    expect(client.post).toHaveBeenCalledTimes(1)
    expect(client.post).toHaveBeenCalledWith('/admin/knowledge-candidates/101/review', {
      decision: 'approve',
      note: '符合规范',
    })
    expect(result).toBe(payload)
  })

  it('无备注时请求体只包含 decision', async () => {
    const rejected = candidate({ status: 'rejected', status_label: '已驳回' })
    client.post.mockResolvedValueOnce({ data: { ok: true, item: rejected } })

    await knowledgeCandidatesApi.review(101, { decision: 'reject' })

    expect(client.post).toHaveBeenCalledWith('/admin/knowledge-candidates/101/review', { decision: 'reject' })
  })
})

// ---------------------------------------------------------------------------
// 列表加载、摘要、状态与失败
// ---------------------------------------------------------------------------

describe('知识候选列表加载与展示', () => {
  it('默认加载待审核列表，展示来源、提交人、时间、摘要，并支持展开全文', async () => {
    let resolveList!: (value: unknown) => void
    client.get.mockReturnValueOnce(new Promise(resolve => { resolveList = resolve }))
    const wrapper = mountPage()

    expect(wrapper.find('[data-testid="candidates-loading"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="candidates-total"]').text()).toContain('共 0 条')

    const longContent = `${'排查步骤：先检查供电与上行链路。'.repeat(12)}尾部唯一标记`
    resolveList({ data: pageOf([candidate({ content: longContent })]) })
    await flushPromises()

    expect(wrapper.find('[data-testid="candidates-loading"]').exists()).toBe(false)
    expect(listCall(0).url).toBe('/admin/knowledge-candidates')
    expect(listCall(0).params).toEqual({ page: 1, page_size: 20, status: 'pending' })
    expect(wrapper.find('[data-testid="candidates-total"]').text()).toContain('共 1 条')
    expect(wrapper.find('[data-testid="candidates-total"]').text()).toContain('待审核候选')

    const rows = wrapper.findAll('[data-testid="candidate-row"]')
    expect(rows).toHaveLength(1)
    const row = rows[0]
    expect(row.text()).toContain('#101')
    expect(row.text()).toContain('设备离线排查手册')
    expect(row.find('[data-testid="candidate-status"]').text()).toBe('待审核')
    expect(row.find('[data-testid="candidate-source"]').text()).toBe('用户收藏 #55')
    expect(row.find('[data-testid="candidate-submitter"]').text()).toBe('alice')
    expect(row.find('[data-testid="candidate-created-at"]').text()).toBe(new Date('2026-12-24T08:00:00Z').toLocaleString('zh-CN'))
    expect(row.text()).toContain('设备离线如何排查？')
    expect(row.text()).toContain('来自收藏备注')

    const summary = row.find('[data-testid="candidate-summary"]')
    expect(summary.text()).toContain('排查步骤：先检查供电与上行链路。')
    expect(summary.text()).toContain('…')
    expect(summary.text()).not.toContain('尾部唯一标记')

    const toggle = row.find('[data-testid="toggle-full-101"]')
    expect(toggle.text()).toBe('展开全文')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    await toggle.trigger('click')
    expect(row.find('[data-testid="candidate-summary"]').text()).toBe(longContent)
    expect(toggle.text()).toBe('收起全文')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    await toggle.trigger('click')
    expect(row.find('[data-testid="candidate-summary"]').text()).not.toContain('尾部唯一标记')

    expect(row.find('[data-testid="approve-101"]').text()).toBe('批准入库')
    expect(row.find('[data-testid="reject-101"]').text()).toBe('驳回')
  })

  it('列表为空时展示待审核空态，不显示分页器', async () => {
    client.get.mockResolvedValueOnce({ data: pageOf([]) })
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.find('[data-testid="candidates-empty"]').text()).toBe('当前暂无待审核的知识候选。')
    expect(wrapper.find('[data-testid="candidate-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="candidates-pager"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="candidates-total"]').text()).toContain('共 0 条')
  })

  it('加载失败时展示后端错误与重试，重试成功后恢复列表', async () => {
    client.get
      .mockRejectedValueOnce({ response: { data: { detail: '知识库服务不可用' } } })
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
    const wrapper = mountPage()
    await flushPromises()

    const errorBox = wrapper.find('[data-testid="candidates-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('加载知识候选失败：知识库服务不可用')
    expect(wrapper.find('[data-testid="candidates-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="candidate-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="candidates-loading"]').exists()).toBe(false)

    await wrapper.find('[data-testid="candidates-retry"]').trigger('click')
    await flushPromises()

    expect(client.get).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="candidates-error"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="candidate-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="candidates-total"]').text()).toContain('共 1 条')
  })

  it('筛选切换向真实状态参数取数；全部不传 status；非待审项无审核按钮并展示审核结果与索引状态', async () => {
    const approvedIndexed = candidate({
      id: 102,
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 80,
      has_knowledge_doc: true,
      reviewer_id: 1,
      reviewer_name: 'bob',
      reviewed_at: '2026-12-24T09:30:00Z',
      review_note: '内容准确，已入库',
      index_state: 'indexed',
    })
    const rejected = candidate({
      id: 103,
      status: 'rejected',
      status_label: '已驳回',
      reviewer_id: 1,
      reviewer_name: 'bob',
      reviewed_at: '2026-12-24T09:40:00Z',
      review_note: null,
      source_type: 'task',
      source_id: 9,
    })
    const approvedIndexFailed = candidate({
      id: 104,
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 88,
      has_knowledge_doc: true,
      reviewer_id: 2,
      reviewer_name: 'carol',
      reviewed_at: '2026-12-24T10:00:00Z',
      review_note: '可以入库',
      index_state: 'failed',
      index_error: '嵌入服务超时',
      source_type: 'answer',
      source_id: 3,
    })
    const anotherRejected = candidate({
      id: 105,
      status: 'rejected',
      status_label: '已驳回',
      reviewer_id: 2,
      reviewer_name: 'carol',
      reviewed_at: '2026-12-24T10:10:00Z',
      review_note: '与已有知识重复',
    })
    client.get
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
      .mockResolvedValueOnce({ data: pageOf([approvedIndexed, rejected], { total: 2 }) })
      .mockResolvedValueOnce({ data: pageOf([approvedIndexFailed]) })
      .mockResolvedValueOnce({ data: pageOf([anotherRejected]) })
      .mockResolvedValueOnce({ data: pageOf([candidate({ id: 106 })]) })
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.find('[data-testid="filter-pending"]').attributes('aria-pressed')).toBe('true')
    await wrapper.find('[data-testid="filter-all"]').trigger('click')
    await flushPromises()

    expect(listCall(1).params).toEqual({ page: 1, page_size: 20 })
    expect(listCall(1).params).not.toHaveProperty('status')
    expect(wrapper.find('[data-testid="filter-all"]').attributes('aria-pressed')).toBe('true')
    expect(wrapper.find('[data-testid="filter-pending"]').attributes('aria-pressed')).toBe('false')
    expect(wrapper.find('[data-testid="candidates-total"]').text()).toContain('共 2 条')
    expect(wrapper.find('[data-testid="candidates-total"]').text()).toContain('全部状态候选')

    let rows = wrapper.findAll('[data-testid="candidate-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('#102')
    expect(rows[0].find('[data-testid="candidate-status"]').text()).toBe('已通过')
    expect(rows[0].find('[data-testid="candidate-index-state"]').text()).toBe('已建立索引')
    const result102 = rows[0].find('[data-testid="candidate-review-result"]').text()
    expect(result102).toContain('审核人：bob')
    expect(result102).toContain('审核备注：内容准确，已入库')
    expect(result102).toContain('知识文档 #80')
    expect(result102).toContain('已建立索引')
    expect(result102).toContain(new Date('2026-12-24T09:30:00Z').toLocaleString('zh-CN'))
    expect(wrapper.find('[data-testid="approve-102"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="reject-102"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="note-102"]').exists()).toBe(false)

    expect(rows[1].text()).toContain('#103')
    expect(rows[1].find('[data-testid="candidate-status"]').text()).toBe('已驳回')
    expect(rows[1].find('[data-testid="candidate-source"]').text()).toBe('诊断任务 #9')
    expect(rows[1].find('[data-testid="candidate-review-result"]').text()).toContain('审核备注：（无备注）')
    expect(wrapper.find('[data-testid="approve-103"]').exists()).toBe(false)

    await wrapper.find('[data-testid="filter-approved"]').trigger('click')
    await flushPromises()
    expect(listCall(2).params).toEqual({ page: 1, page_size: 20, status: 'approved' })
    rows = wrapper.findAll('[data-testid="candidate-row"]')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('#104')
    expect(rows[0].find('[data-testid="candidate-source"]').text()).toBe('优秀回答 #3')
    expect(rows[0].find('[data-testid="candidate-status"]').text()).toBe('已通过')
    expect(rows[0].find('[data-testid="candidate-status"]').classes()).toContain('status-warn')
    expect(rows[0].find('[data-testid="candidate-index-state"]').text()).toBe('索引失败')
    expect(rows[0].find('[data-testid="candidate-index-error"]').text()).toBe('索引失败：嵌入服务超时')
    expect(rows[0].find('[data-testid="candidate-review-result"]').text()).toContain('知识文档 #88')
    expect(rows[0].find('[data-testid="candidate-review-result"]').text()).not.toContain('已建立索引')
    expect(wrapper.find('[data-testid="approve-104"]').exists()).toBe(false)

    await wrapper.find('[data-testid="filter-rejected"]').trigger('click')
    await flushPromises()
    expect(listCall(3).params).toEqual({ page: 1, page_size: 20, status: 'rejected' })
    rows = wrapper.findAll('[data-testid="candidate-row"]')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('#105')
    expect(rows[0].find('[data-testid="candidate-status"]').text()).toBe('已驳回')
    expect(rows[0].find('[data-testid="candidate-review-result"]').text()).toContain('审核备注：与已有知识重复')

    await wrapper.find('[data-testid="filter-pending"]').trigger('click')
    await flushPromises()
    expect(listCall(4).params).toEqual({ page: 1, page_size: 20, status: 'pending' })
    rows = wrapper.findAll('[data-testid="candidate-row"]')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('#106')
    expect(wrapper.find('[data-testid="approve-106"]').exists()).toBe(true)
  })
})

// ---------------------------------------------------------------------------
// 分页
// ---------------------------------------------------------------------------

describe('知识候选分页', () => {
  it('翻页按后端 page/has_more 取数与禁用，切换每页条数回到第 1 页', async () => {
    client.get
      .mockResolvedValueOnce({
        data: pageOf([candidate({ id: 101 }), candidate({ id: 102 })], { total: 45, page: 1, page_size: 20, has_more: true }),
      })
      .mockResolvedValueOnce({
        data: pageOf([candidate({ id: 121 })], { total: 45, page: 2, page_size: 20, has_more: true }),
      })
      .mockResolvedValueOnce({
        data: pageOf([candidate({ id: 141 })], { total: 45, page: 3, page_size: 20, has_more: false }),
      })
      .mockResolvedValueOnce({
        data: pageOf([candidate({ id: 101 })], { total: 5, page: 1, page_size: 10, has_more: false }),
      })
    const wrapper = mountPage()
    await flushPromises()

    expect(wrapper.find('[data-testid="pager-info"]').text()).toBe('共 45 条 · 第 1 / 3 页')
    expect((wrapper.find('[data-testid="pager-prev"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.find('[data-testid="pager-next"]').element as HTMLButtonElement).disabled).toBe(false)

    await wrapper.find('[data-testid="pager-next"]').trigger('click')
    await flushPromises()
    expect(listCall(1).params).toEqual({ page: 2, page_size: 20, status: 'pending' })
    expect(wrapper.find('[data-testid="pager-info"]').text()).toBe('共 45 条 · 第 2 / 3 页')
    expect(wrapper.findAll('[data-testid="candidate-row"]')[0].text()).toContain('#121')
    expect((wrapper.find('[data-testid="pager-prev"]').element as HTMLButtonElement).disabled).toBe(false)
    expect((wrapper.find('[data-testid="pager-next"]').element as HTMLButtonElement).disabled).toBe(false)

    await wrapper.find('[data-testid="pager-next"]').trigger('click')
    await flushPromises()
    expect(listCall(2).params).toEqual({ page: 3, page_size: 20, status: 'pending' })
    expect(wrapper.find('[data-testid="pager-info"]').text()).toBe('共 45 条 · 第 3 / 3 页')
    expect(wrapper.findAll('[data-testid="candidate-row"]')[0].text()).toContain('#141')
    expect((wrapper.find('[data-testid="pager-next"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.find('[data-testid="pager-prev"]').element as HTMLButtonElement).disabled).toBe(false)

    await wrapper.find('[data-testid="page-size"]').setValue('10')
    await flushPromises()
    expect(listCall(3).params).toEqual({ page: 1, page_size: 10, status: 'pending' })
    expect(wrapper.find('[data-testid="pager-info"]').text()).toBe('共 5 条 · 第 1 / 1 页')
    expect((wrapper.find('[data-testid="pager-prev"]').element as HTMLButtonElement).disabled).toBe(true)
    expect((wrapper.find('[data-testid="pager-next"]').element as HTMLButtonElement).disabled).toBe(true)
  })

  it('审核后当前页为空但总数仍大于 0 时自动退回上一有效页', async () => {
    client.get
      .mockResolvedValueOnce({
        data: pageOf([candidate({ id: 101 })], { total: 21, page: 1, page_size: 20, has_more: true }),
      })
      .mockResolvedValueOnce({
        data: pageOf([candidate({ id: 121 })], { total: 21, page: 2, page_size: 20, has_more: false }),
      })
      .mockResolvedValueOnce({
        data: pageOf([], { total: 20, page: 2, page_size: 20, has_more: false }),
      })
      .mockResolvedValueOnce({
        data: pageOf([candidate({ id: 120 })], { total: 20, page: 1, page_size: 20, has_more: false }),
      })
    client.post.mockResolvedValueOnce({
      data: {
        ok: true,
        item: candidate({
          id: 121,
          status: 'approved',
          status_label: '已通过',
          knowledge_doc_id: 91,
          has_knowledge_doc: true,
          index_state: 'indexed',
        }),
      },
    })
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.find('[data-testid="pager-next"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('[data-testid="candidate-row"]')[0].text()).toContain('#121')
    await wrapper.find('[data-testid="approve-121"]').trigger('click')
    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    expect(listCall(2).params).toEqual({ page: 2, page_size: 20, status: 'pending' })
    expect(listCall(3).params).toEqual({ page: 1, page_size: 20, status: 'pending' })
    expect(client.get).toHaveBeenCalledTimes(4)
    expect(wrapper.find('[data-testid="pager-info"]').text()).toBe('共 20 条 · 第 1 / 1 页')
    expect(wrapper.findAll('[data-testid="candidate-row"]')[0].text()).toContain('#120')
    expect(wrapper.find('[data-testid="review-notice"]').attributes('data-tone')).toBe('success')
  })
})

// ---------------------------------------------------------------------------
// 批准 / 驳回：确认、备注、按后端真实结果反馈
// ---------------------------------------------------------------------------

describe('知识候选审核操作', () => {
  it('批准需确认并携带裁剪后的备注；批准成功且索引 indexed 时才提示已建立索引，之后刷新列表', async () => {
    client.get
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
      .mockResolvedValueOnce({ data: pageOf([]) })
    client.post.mockResolvedValueOnce({
      data: {
        ok: true,
        item: candidate({
          status: 'approved',
          status_label: '已通过',
          knowledge_doc_id: 88,
          has_knowledge_doc: true,
          reviewer_id: 1,
          reviewer_name: 'admin',
          reviewed_at: '2026-12-24T09:00:00Z',
          review_note: '符合规范，可入库',
          index_state: 'indexed',
        }),
      },
    })
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.find('[data-testid="note-101"]').setValue('  符合规范，可入库  ')
    await wrapper.find('[data-testid="approve-101"]').trigger('click')

    expect(client.post).not.toHaveBeenCalled()
    const dialog = wrapper.find('[data-testid="review-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.find('#review-dialog-title').text()).toBe('确认批准入库')
    expect(dialog.text()).toContain('设备离线排查手册')
    expect(dialog.text()).toContain('批准后将把该候选写入知识库并尝试建立索引，建立成功后可能进入检索结果。')
    expect(dialog.text()).toContain('审核备注：符合规范，可入库')
    expect(dialog.find('[data-testid="confirm-review"]').text()).toBe('确认批准')

    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    expect(client.post).toHaveBeenCalledTimes(1)
    expect(client.post).toHaveBeenCalledWith('/admin/knowledge-candidates/101/review', {
      decision: 'approve',
      note: '符合规范，可入库',
    })
    expect(client.get).toHaveBeenCalledTimes(2)
    expect(listCall(1).params).toEqual({ page: 1, page_size: 20, status: 'pending' })

    expect(wrapper.find('[data-testid="review-dialog"]').exists()).toBe(false)
    const notice = wrapper.find('[data-testid="review-notice"]')
    expect(notice.exists()).toBe(true)
    expect(notice.attributes('data-tone')).toBe('success')
    expect(notice.text()).toContain('已批准入库并建立索引：知识文档 #88。')
    expect(wrapper.find('[data-testid="candidate-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="candidates-empty"]').text()).toBe('当前暂无待审核的知识候选。')
    expect(wrapper.find('[data-testid="candidates-total"]').text()).toContain('共 0 条')
  })

  it('批准入库成功但索引 failed 时如实提示索引失败与原因，不谎报已建立索引', async () => {
    client.get
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
      .mockResolvedValueOnce({ data: pageOf([]) })
    client.post.mockResolvedValueOnce({
      data: {
        ok: true,
        item: candidate({
          status: 'approved',
          status_label: '已通过',
          knowledge_doc_id: 88,
          has_knowledge_doc: true,
          index_state: 'failed',
          index_error: '嵌入服务超时',
        }),
      },
    })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.find('[data-testid="approve-101"]').trigger('click')
    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    expect(client.post).toHaveBeenCalledWith('/admin/knowledge-candidates/101/review', { decision: 'approve' })
    const notice = wrapper.find('[data-testid="review-notice"]')
    expect(notice.attributes('data-tone')).toBe('warning')
    expect(notice.attributes('role')).toBe('status')
    expect(notice.text()).toContain('已批准入库（知识文档 #88），但索引建立失败：嵌入服务超时')
    expect(notice.text()).toContain('当前索引未建立成功，请勿视为已可检索')
    expect(notice.text()).not.toContain('已建立索引')
    expect(notice.text()).not.toContain('已批准入库并建立索引')
    expect(wrapper.find('[data-testid="candidates-empty"]').exists()).toBe(true)
  })

  it('批准响应未返回知识文档信息时提示刷新核实，不宣称已入库索引成功', async () => {
    client.get
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
      .mockResolvedValueOnce({ data: pageOf([]) })
    client.post.mockResolvedValueOnce({
      data: {
        ok: true,
        item: candidate({
          status: 'approved',
          status_label: '已通过',
          knowledge_doc_id: null,
          has_knowledge_doc: false,
          index_state: null,
        }),
      },
    })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.find('[data-testid="approve-101"]').trigger('click')
    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    const notice = wrapper.find('[data-testid="review-notice"]')
    expect(notice.attributes('data-tone')).toBe('warning')
    expect(notice.text()).toContain('后端已接受批准请求，但响应未包含已入库的知识文档信息')
    expect(notice.text()).toContain('请刷新列表核实')
    expect(notice.text()).not.toContain('已建立索引')
    expect(notice.text()).not.toContain('已批准入库并建立索引')
  })

  it('批准响应 status 仍为 pending 时提示未确认，不伪造通过', async () => {
    client.get
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
    client.post.mockResolvedValueOnce({
      data: { ok: true, item: candidate({ status: 'pending', status_label: '待审核', has_knowledge_doc: false }) },
    })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.find('[data-testid="approve-101"]').trigger('click')
    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    const notice = wrapper.find('[data-testid="review-notice"]')
    expect(notice.attributes('data-tone')).toBe('warning')
    expect(notice.text()).toContain('后端未确认批准结果（当前状态：待审核）')
    expect(notice.text()).toContain('请刷新列表核实')
    expect(notice.text()).not.toContain('已批准入库')
    // 列表以刷新后的后端数据（仍待审核）为准，不本地伪造状态。
    expect(wrapper.find('[data-testid="candidate-status"]').text()).toBe('待审核')
    expect(wrapper.find('[data-testid="approve-101"]').exists()).toBe(true)
  })

  it('驳回可先取消；确认后无备注时不发送 note 字段，成功后以后端列表刷新并提示未创建文档', async () => {
    client.get
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
      .mockResolvedValueOnce({ data: pageOf([]) })
    client.post.mockResolvedValueOnce({
      data: {
        ok: true,
        item: candidate({
          status: 'rejected',
          status_label: '已驳回',
          reviewer_id: 1,
          reviewer_name: 'admin',
          reviewed_at: '2026-12-24T09:10:00Z',
          review_note: null,
        }),
      },
    })
    const wrapper = mountPage()
    await flushPromises()

    await wrapper.find('[data-testid="reject-101"]').trigger('click')
    let dialog = wrapper.find('[data-testid="review-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.find('#review-dialog-title').text()).toBe('确认驳回候选')
    expect(dialog.text()).toContain('驳回后不会创建知识文档，也不会进入检索')
    expect(dialog.text()).toContain('未填写审核备注')
    expect(dialog.find('[data-testid="confirm-review"]').text()).toBe('确认驳回')

    await wrapper.find('[data-testid="cancel-review"]').trigger('click')
    expect(wrapper.find('[data-testid="review-dialog"]').exists()).toBe(false)
    expect(client.post).not.toHaveBeenCalled()
    expect(client.get).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="candidate-status"]').text()).toBe('待审核')
    expect((wrapper.find('[data-testid="approve-101"]').element as HTMLButtonElement).disabled).toBe(false)

    await wrapper.find('[data-testid="reject-101"]').trigger('click')
    dialog = wrapper.find('[data-testid="review-dialog"]')
    expect(dialog.exists()).toBe(true)
    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    expect(client.post).toHaveBeenCalledTimes(1)
    const [url, body] = client.post.mock.calls[0]
    expect(url).toBe('/admin/knowledge-candidates/101/review')
    expect(body).toEqual({ decision: 'reject' })
    expect(Object.keys(body)).toEqual(['decision'])
    expect(client.get).toHaveBeenCalledTimes(2)
    const notice = wrapper.find('[data-testid="review-notice"]')
    expect(notice.attributes('data-tone')).toBe('success')
    expect(notice.text()).toContain('已驳回候选 #101「设备离线排查手册」，未创建知识文档。')
    expect(wrapper.find('[data-testid="review-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="candidate-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="candidates-empty"]').text()).toBe('当前暂无待审核的知识候选。')
  })

  it('驳回也携带非空备注', async () => {
    client.get
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
      .mockResolvedValueOnce({ data: pageOf([]) })
    client.post.mockResolvedValueOnce({
      data: {
        ok: true,
        item: candidate({
          status: 'rejected',
          status_label: '已驳回',
          review_note: '与已有手册重复',
        }),
      },
    })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.find('[data-testid="note-101"]').setValue('与已有手册重复')
    await wrapper.find('[data-testid="reject-101"]').trigger('click')
    expect(wrapper.find('[data-testid="review-dialog"]').text()).toContain('审核备注：与已有手册重复')
    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    expect(client.post).toHaveBeenCalledWith('/admin/knowledge-candidates/101/review', {
      decision: 'reject',
      note: '与已有手册重复',
    })
    expect(wrapper.find('[data-testid="review-notice"]').attributes('data-tone')).toBe('success')
  })

  it('审核被后端拒绝时展示真实错误，保留候选项与备注并允许重试，不刷新伪造成功', async () => {
    client.get.mockResolvedValueOnce({ data: pageOf([candidate()]) })
    client.post.mockRejectedValueOnce({
      response: { data: { detail: '该候选已通过审核，不能驳回' } },
      message: 'Request failed with status code 409',
    })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.find('[data-testid="note-101"]').setValue('等待再次确认')
    await wrapper.find('[data-testid="reject-101"]').trigger('click')
    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    expect(client.post).toHaveBeenCalledTimes(1)
    expect(client.get).toHaveBeenCalledTimes(1)
    const notice = wrapper.find('[data-testid="review-notice"]')
    expect(notice.exists()).toBe(true)
    expect(notice.attributes('data-tone')).toBe('error')
    expect(notice.attributes('role')).toBe('alert')
    expect(notice.text()).toContain('审核操作失败：该候选已通过审核，不能驳回')
    expect(notice.text()).toContain('刷新列表确认最新状态')
    expect(wrapper.find('[data-testid="review-dialog"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-testid="candidate-row"]')).toHaveLength(1)
    expect(wrapper.find('[data-testid="candidate-status"]').text()).toBe('待审核')
    expect((wrapper.find('[data-testid="note-101"]').element as HTMLTextAreaElement).value).toBe('等待再次确认')
    expect((wrapper.find('[data-testid="approve-101"]').element as HTMLButtonElement).disabled).toBe(false)
    expect((wrapper.find('[data-testid="reject-101"]').element as HTMLButtonElement).disabled).toBe(false)
  })

  it('审核成功响应格式异常时提示结果未确认，不伪造成功或刷新结果', async () => {
    client.get.mockResolvedValueOnce({ data: pageOf([candidate()]) })
    client.post.mockResolvedValueOnce({ data: { ok: true } })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.find('[data-testid="approve-101"]').trigger('click')
    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    const notice = wrapper.find('[data-testid="review-notice"]')
    expect(notice.attributes('data-tone')).toBe('error')
    expect(notice.text()).toContain('审核结果未确认：审核接口返回异常，请刷新列表确认审核结果。')
    expect(client.get).toHaveBeenCalledTimes(1)
    expect(wrapper.findAll('[data-testid="candidate-row"]')).toHaveLength(1)
    expect((wrapper.find('[data-testid="approve-101"]').element as HTMLButtonElement).disabled).toBe(false)
  })

  it('提交中忽略重复确认与取消，只有一个 POST 在途', async () => {
    let resolvePost!: (value: unknown) => void
    client.get
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
      .mockResolvedValueOnce({ data: pageOf([]) })
    client.post.mockReturnValueOnce(new Promise(resolve => { resolvePost = resolve }))
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.find('[data-testid="approve-101"]').trigger('click')

    const confirmButton = wrapper.find('[data-testid="confirm-review"]')
    await confirmButton.trigger('click')
    expect((confirmButton.element as HTMLButtonElement).disabled).toBe(true)
    expect(confirmButton.text()).toBe('提交中…')
    expect((wrapper.find('[data-testid="cancel-review"]').element as HTMLButtonElement).disabled).toBe(true)

    await confirmButton.trigger('click')
    await wrapper.find('[data-testid="cancel-review"]').trigger('click')
    expect(client.post).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="review-dialog"]').exists()).toBe(true)

    resolvePost({
      data: {
        ok: true,
        item: candidate({
          status: 'approved',
          status_label: '已通过',
          knowledge_doc_id: 88,
          has_knowledge_doc: true,
          index_state: 'indexed',
        }),
      },
    })
    await flushPromises()

    expect(client.post).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="review-dialog"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="review-notice"]').attributes('data-tone')).toBe('success')
    expect(wrapper.find('[data-testid="candidates-empty"]').exists()).toBe(true)
  })

  it('审核成功但刷新列表失败时保留真实的成功反馈，同时展示列表加载错误而非空态', async () => {
    client.get
      .mockResolvedValueOnce({ data: pageOf([candidate()]) })
      .mockRejectedValueOnce({ response: { data: { detail: '刷新接口超时' } } })
    client.post.mockResolvedValueOnce({
      data: {
        ok: true,
        item: candidate({
          status: 'approved',
          status_label: '已通过',
          knowledge_doc_id: 88,
          has_knowledge_doc: true,
          index_state: 'indexed',
        }),
      },
    })
    const wrapper = mountPage()
    await flushPromises()
    await wrapper.find('[data-testid="approve-101"]').trigger('click')
    await wrapper.find('[data-testid="confirm-review"]').trigger('click')
    await flushPromises()

    expect(client.post).toHaveBeenCalledTimes(1)
    expect(client.get).toHaveBeenCalledTimes(2)
    const notice = wrapper.find('[data-testid="review-notice"]')
    expect(notice.exists()).toBe(true)
    expect(notice.attributes('data-tone')).toBe('success')
    expect(notice.text()).toContain('已批准入库并建立索引：知识文档 #88。')
    const errorBox = wrapper.find('[data-testid="candidates-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('加载知识候选失败：刷新接口超时')
    expect(wrapper.find('[data-testid="candidates-empty"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="candidate-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="review-dialog"]').exists()).toBe(false)
  })
})
