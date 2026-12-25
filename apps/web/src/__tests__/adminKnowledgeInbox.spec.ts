import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import type {
  KnowledgeInboxCounts,
  KnowledgeInboxItem,
  KnowledgeInboxListResponse,
} from '@/api/knowledgeInbox'

const inboxApi = vi.hoisted(() => ({
  listKnowledgeInbox: vi.fn(),
}))

const feedbackApi = vi.hoisted(() => ({
  listKnowledgePaths: vi.fn(),
  checkApproval: vi.fn(),
  approveReviewItem: vi.fn(),
  rejectReviewItem: vi.fn(),
}))

const candidatesApi = vi.hoisted(() => ({
  reviewKnowledgeCandidate: vi.fn(),
}))

const knowledgeApi = vi.hoisted(() => ({
  retryKnowledgeIndex: vi.fn(),
}))

vi.mock('@/api/knowledgeInbox', () => inboxApi)
vi.mock('@/api/feedback', () => feedbackApi)
vi.mock('@/api/knowledgeCandidates', () => candidatesApi)
vi.mock('@/api/knowledge', () => knowledgeApi)

import KnowledgeInboxView from '@/views/admin/KnowledgeInbox.vue'

// ── 测试数据（字段与后端统一 DTO 19 键一致） ─────────────────────────
function candidate(overrides: Partial<KnowledgeInboxItem> = {}): KnowledgeInboxItem {
  return {
    key: 'candidate:101',
    item_type: 'candidate',
    id: 101,
    source_type: 'favorite',
    title: 'E102 过温保护排查',
    content: '先检查冷却风扇与温度传感器，再确认散热风道是否堵塞。',
    question: '设备报 E102 过温如何处理？',
    submitter_name: 'alice',
    note: '现场已验证',
    status: 'pending',
    status_label: '待审核',
    knowledge_doc_id: null,
    index_state: null,
    index_error: null,
    created_at: '2026-12-24T08:00:00',
    reviewed_at: null,
    review_note: null,
    doc_type: null,
    category: null,
    ...overrides,
  }
}

function feedback(overrides: Partial<KnowledgeInboxItem> = {}): KnowledgeInboxItem {
  return {
    key: 'feedback:34',
    item_type: 'feedback',
    id: 34,
    source_type: 'answer',
    title: '为什么重启后仍报通信超时？',
    content: '按步骤重启后仍出现 E301 通信超时。',
    question: '为什么重启后仍报通信超时？',
    submitter_name: 'bob',
    note: null,
    status: 'pending',
    status_label: '待审核',
    knowledge_doc_id: null,
    index_state: null,
    index_error: null,
    created_at: '2026-12-24T07:30:00',
    reviewed_at: null,
    review_note: null,
    doc_type: null,
    category: null,
    ...overrides,
  }
}

const zeroCounts: KnowledgeInboxCounts = { pending: 0, approved: 0, rejected: 0, failed_index: 0 }

interface PageOptions {
  total?: number
  page?: number
  page_size?: number
  has_more?: boolean
  counts?: KnowledgeInboxCounts
}

function pageOf(items: KnowledgeInboxItem[], options: PageOptions = {}): KnowledgeInboxListResponse {
  const page = options.page ?? 1
  const pageSize = options.page_size ?? 20
  const total = options.total ?? items.length
  return {
    items,
    total,
    page,
    page_size: pageSize,
    has_more: options.has_more ?? page * pageSize < total,
    counts: options.counts ?? { ...zeroCounts },
  }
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

const wrappers: VueWrapper[] = []

function mountInbox(): VueWrapper {
  const wrapper = mount(KnowledgeInboxView)
  wrappers.push(wrapper)
  return wrapper
}

function tid(wrapper: VueWrapper, id: string) {
  return wrapper.find(`[data-testid="${id}"]`)
}

function row(wrapper: VueWrapper, key: string) {
  return tid(wrapper, `inbox-row-${key}`)
}

function lastListParams(): Record<string, unknown> {
  const calls = inboxApi.listKnowledgeInbox.mock.calls
  return calls[calls.length - 1]?.[0] as Record<string, unknown>
}

const approvedIndexedFeedback = feedback({
  key: 'feedback:35',
  id: 35,
  title: 'E301 通信超时排查',
  question: 'E301 通信超时排查',
  content: '检查网关供电与通讯线束后重启设备。',
  status: 'approved',
  status_label: '已通过',
  knowledge_doc_id: 88,
  index_state: 'indexed',
  index_error: null,
  doc_type: 'case',
  category: 'feedback',
  reviewed_at: '2026-12-24T09:00:00',
})

beforeEach(() => {
  vi.clearAllMocks()
  inboxApi.listKnowledgeInbox.mockReset()
  feedbackApi.listKnowledgePaths.mockReset()
  feedbackApi.checkApproval.mockReset()
  feedbackApi.approveReviewItem.mockReset()
  feedbackApi.rejectReviewItem.mockReset()
  candidatesApi.reviewKnowledgeCandidate.mockReset()
  knowledgeApi.retryKnowledgeIndex.mockReset()

  inboxApi.listKnowledgeInbox.mockResolvedValue(pageOf([candidate(), feedback()]))
  feedbackApi.listKnowledgePaths.mockResolvedValue({ tree: [] })
  feedbackApi.checkApproval.mockResolvedValue({
    ok: true,
    doc_type: 'case',
    parent_id: null,
    quality_score: 90,
    issues: [],
    errors: [],
  })
  feedbackApi.approveReviewItem.mockResolvedValue({
    ok: true,
    id: 'fb-34',
    doc_id: 77,
    quality_score: 90,
    issues: [],
    index_state: 'indexed',
    index_error: null,
  })
  feedbackApi.rejectReviewItem.mockResolvedValue({ ok: true, id: 'fb-34' })
  candidatesApi.reviewKnowledgeCandidate.mockResolvedValue({
    ok: true,
    item: {
      id: 101,
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 41,
      index_state: 'indexed',
      index_error: null,
    },
  })
  knowledgeApi.retryKnowledgeIndex.mockResolvedValue({
    ok: true,
    doc_id: 90,
    index_state: 'indexed',
    index_error: null,
  })
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
  document.body.innerHTML = ''
  vi.clearAllMocks()
})

// ── 统一列表与统计 ───────────────────────────────────────────────────
describe('知识收件箱：统一列表与统计', () => {
  it('加载统一候选+反馈列表：只传分页参数，六列与条目信息完整，统计取自后端 counts', async () => {
    const pendingCandidate = candidate()
    const pendingFeedback = feedback()
    const rejectedCandidate = candidate({
      key: 'candidate:102',
      id: 102,
      source_type: 'task',
      title: 'E301 通信超时排查',
      question: 'E301 通信超时如何排查？',
      submitter_name: 'carol',
      status: 'rejected',
      status_label: '已驳回',
      note: null,
      reviewed_at: '2026-12-24T10:00:00',
      review_note: '与现有知识重复',
      created_at: '2026-12-23T08:00:00',
    })
    const counts: KnowledgeInboxCounts = { pending: 2, approved: 1, rejected: 1, failed_index: 0 }
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([pendingCandidate, pendingFeedback, rejectedCandidate, approvedIndexedFeedback], { counts }),
    )

    const wrapper = mountInbox()
    await flushPromises()

    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(1)
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledWith({ page: 1, page_size: 20 })
    expect(lastListParams()).toEqual({ page: 1, page_size: 20 })

    expect(wrapper.find('.page-title').text()).toBe('知识收件箱')
    const desc = wrapper.find('.page-desc').text()
    expect(desc).toContain('统一处置')
    expect(desc).toContain('人工审核')
    expect(desc).toContain('进入知识库')

    expect(wrapper.findAll('thead th').map(th => th.text())).toEqual([
      '来源',
      '学到的知识 / 问题',
      '提交人 / 时间',
      '状态',
      '知识库文档 / 索引状态',
      '操作',
    ])
    expect(wrapper.findAll('tbody tr')).toHaveLength(4)

    for (const [key, value] of Object.entries({ pending: 2, approved: 1, rejected: 1, failed_index: 0 })) {
      expect(tid(wrapper, `inbox-count-${key}`).text()).toBe(String(value))
    }

    const candidateRow = row(wrapper, 'candidate:101')
    expect(candidateRow.text()).toContain('知识候选')
    expect(candidateRow.text()).toContain('用户收藏')
    expect(candidateRow.text()).toContain('#101')
    expect(candidateRow.text()).toContain('E102 过温保护排查')
    expect(candidateRow.text()).toContain('原问题')
    expect(candidateRow.text()).toContain('设备报 E102 过温如何处理？')
    expect(candidateRow.text()).toContain('先检查冷却风扇与温度传感器')
    expect(candidateRow.text()).toContain('提交备注')
    expect(candidateRow.text()).toContain('现场已验证')
    expect(candidateRow.find('.cell-submitter').text()).toContain('alice')
    expect(candidateRow.find('.cell-submitter').text()).toContain('2026')
    expect(tid(wrapper, 'inbox-status-candidate:101').text()).toBe('待审核')
    expect(tid(wrapper, 'approve-candidate:101').text()).toBe('批准入库')
    expect(tid(wrapper, 'reject-candidate:101').exists()).toBe(true)
    expect(candidateRow.text()).not.toContain('索引失败')
    expect(candidateRow.find('.cell-doc').text()).toContain('—')

    const feedbackRow = row(wrapper, 'feedback:34')
    expect(feedbackRow.text()).toContain('用户反馈')
    expect(feedbackRow.text()).toContain('回答反馈')
    expect(feedbackRow.text()).toContain('#34')
    expect(feedbackRow.text()).toContain('按步骤重启后仍出现 E301 通信超时')
    expect(feedbackRow.text()).toContain('bob')
    expect(feedbackRow.text()).not.toContain('原问题')
    expect(feedbackRow.findAll('.knowledge-question')).toHaveLength(0)
    expect(tid(wrapper, 'approve-feedback:34').text()).toBe('通过')
    expect(tid(wrapper, 'reject-feedback:34').exists()).toBe(true)

    const rejectedRow = row(wrapper, 'candidate:102')
    expect(rejectedRow.text()).toContain('诊断任务')
    expect(tid(wrapper, 'inbox-status-candidate:102').text()).toBe('已驳回')
    expect(tid(wrapper, 'inbox-review-note-candidate:102').text()).toBe('驳回原因：与现有知识重复')
    expect(tid(wrapper, 'approve-candidate:102').exists()).toBe(false)
    expect(tid(wrapper, 'reject-candidate:102').exists()).toBe(false)
    expect(rejectedRow.find('.cell-doc').text()).toContain('—')
    expect(tid(wrapper, 'inbox-doc-candidate:102').exists()).toBe(false)

    const approvedRow = row(wrapper, 'feedback:35')
    expect(tid(wrapper, 'inbox-status-feedback:35').text()).toBe('已通过')
    expect(tid(wrapper, 'inbox-doc-feedback:35').text()).toBe('知识文档 #88')
    expect(tid(wrapper, 'inbox-index-feedback:35').text()).toBe('已建立索引')
    expect(approvedRow.find('.cell-doc').text()).toContain('现场问题（case）')
    expect(approvedRow.find('.cell-doc').text()).toContain('feedback')
    expect(tid(wrapper, 'approve-feedback:35').exists()).toBe(false)
    expect(tid(wrapper, 'reject-feedback:35').exists()).toBe(false)

    expect(tid(wrapper, 'inbox-prev').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-next').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-summary').text()).toContain('共 4 条')
  })

  it('索引状态如实展示：failed 给原因与重试；pending 不算失败；未知/无文档不伪造成功或失败', async () => {
    const failedFeedback = feedback({
      key: 'feedback:40',
      id: 40,
      title: '索引失败反馈',
      question: '索引失败反馈',
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 90,
      index_state: 'failed',
      index_error: 'Embedding service unavailable',
      doc_type: 'case',
      category: 'feedback',
    })
    const pendingIndexFeedback = feedback({
      key: 'feedback:41',
      id: 41,
      title: '索引处理中反馈',
      question: '索引处理中反馈',
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 91,
      index_state: 'pending',
      index_error: null,
      doc_type: 'case',
      category: 'feedback',
    })
    const legacyApproved = candidate({
      key: 'candidate:55',
      id: 55,
      title: '旧数据已通过',
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 55,
      index_state: null,
      index_error: null,
      doc_type: 'manual',
      category: 'knowledge_candidate',
    })
    const orphanApproved = candidate({
      key: 'candidate:56',
      id: 56,
      title: '已通过但无真实文档',
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: null,
      index_state: null,
      index_error: null,
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf(
      [failedFeedback, pendingIndexFeedback, approvedIndexedFeedback, legacyApproved, orphanApproved, candidate()],
      { counts: { pending: 1, approved: 5, rejected: 0, failed_index: 1 } },
    ))

    const wrapper = mountInbox()
    await flushPromises()

    const failedRow = row(wrapper, 'feedback:40')
    expect(tid(wrapper, 'inbox-index-feedback:40').text()).toBe('索引失败')
    expect(tid(wrapper, 'inbox-index-error-feedback:40').text()).toContain('失败原因：Embedding service unavailable')
    expect(tid(wrapper, 'retry-index-feedback:40').text()).toBe('重试索引')
    expect(tid(wrapper, 'retry-index-feedback:40').attributes('disabled')).toBeUndefined()
    expect(failedRow.find('.cell-doc').text()).toContain('知识文档 #90')

    const pendingRow = row(wrapper, 'feedback:41')
    expect(tid(wrapper, 'inbox-index-feedback:41').text()).toBe('索引处理中（待索引）')
    expect(pendingRow.find('.cell-doc').text()).not.toContain('索引失败')
    expect(tid(wrapper, 'inbox-index-error-feedback:41').exists()).toBe(false)
    expect(tid(wrapper, 'retry-index-feedback:41').exists()).toBe(false)

    const indexedRow = row(wrapper, 'feedback:35')
    expect(tid(wrapper, 'inbox-index-feedback:35').text()).toBe('已建立索引')
    expect(tid(wrapper, 'inbox-index-error-feedback:35').exists()).toBe(false)
    expect(tid(wrapper, 'retry-index-feedback:35').exists()).toBe(false)

    const legacyRow = row(wrapper, 'candidate:55')
    expect(tid(wrapper, 'inbox-doc-candidate:55').text()).toBe('知识文档 #55')
    expect(tid(wrapper, 'inbox-index-candidate:55').text()).toBe('索引状态未记录')
    expect(legacyRow.find('.cell-doc').text()).not.toContain('已建立索引')
    expect(legacyRow.find('.cell-doc').text()).not.toContain('索引失败')
    expect(tid(wrapper, 'retry-index-candidate:55').exists()).toBe(false)
    expect(legacyRow.find('.cell-doc').text()).toContain('人工整理（manual）')
    expect(legacyRow.find('.cell-doc').text()).toContain('knowledge_candidate')

    const orphanRow = row(wrapper, 'candidate:56')
    expect(orphanRow.find('.cell-doc').text()).toContain('未关联有效知识文档')
    expect(tid(wrapper, 'inbox-doc-candidate:56').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-index-candidate:56').exists()).toBe(false)
    expect(tid(wrapper, 'retry-index-candidate:56').exists()).toBe(false)

    const pendingCandidateRow = row(wrapper, 'candidate:101')
    expect(pendingCandidateRow.find('.cell-doc').text()).toBe('—')
    expect(tid(wrapper, 'inbox-index-candidate:101').exists()).toBe(false)
    expect(tid(wrapper, 'retry-index-candidate:101').exists()).toBe(false)

    expect(tid(wrapper, 'inbox-count-failed_index').text()).toBe('1')
  })
})

// ── 筛选、分页、关键字 ───────────────────────────────────────────────
describe('知识收件箱：筛选、分页与关键字', () => {
  it('状态与来源筛选走后端、重置到第 1 页并保持组合；分页与每页条数生效', async () => {
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([candidate(), feedback()], { total: 40, page: 1, page_size: 20, has_more: true }),
    )
    const wrapper = mountInbox()
    await flushPromises()

    expect(lastListParams()).toEqual({ page: 1, page_size: 20 })
    expect(tid(wrapper, 'inbox-tab-all').attributes('aria-pressed')).toBe('true')
    expect(tid(wrapper, 'inbox-prev').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-next').attributes('disabled')).toBeUndefined()

    // 下一页：保留当前筛选，只带分页参数
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([candidate({ key: 'candidate:120', id: 120, title: '第 2 页候选' })], { total: 40, page: 2, page_size: 20 }),
    )
    await tid(wrapper, 'inbox-next').trigger('click')
    await flushPromises()
    expect(lastListParams()).toEqual({ page: 2, page_size: 20 })
    expect(tid(wrapper, 'inbox-prev').attributes('disabled')).toBeUndefined()
    expect(tid(wrapper, 'inbox-next').attributes('disabled')).toBeDefined()
    expect(row(wrapper, 'candidate:120').exists()).toBe(true)

    // 状态筛选：后端参数 status，页码回到 1
    const approvedCandidate = candidate({
      key: 'candidate:130',
      id: 130,
      title: '已通过候选',
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 41,
      index_state: 'indexed',
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([approvedCandidate], { counts: { pending: 1, approved: 1, rejected: 0, failed_index: 0 } }),
    )
    await tid(wrapper, 'inbox-tab-approved').trigger('click')
    await flushPromises()
    expect(lastListParams()).toEqual({ status: 'approved', page: 1, page_size: 20 })
    expect(tid(wrapper, 'inbox-tab-approved').attributes('aria-pressed')).toBe('true')
    expect(tid(wrapper, 'inbox-tab-all').attributes('aria-pressed')).toBe('false')
    expect(row(wrapper, 'candidate:130').exists()).toBe(true)

    // 来源筛选与状态组合
    const approvedFeedback = feedback({
      key: 'feedback:131',
      id: 131,
      title: '已通过反馈',
      question: '已通过反馈',
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 77,
      index_state: 'indexed',
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([approvedFeedback]))
    await tid(wrapper, 'inbox-type-filter').setValue('feedback')
    await flushPromises()
    expect(lastListParams()).toEqual({ status: 'approved', item_type: 'feedback', page: 1, page_size: 20 })
    expect(row(wrapper, 'feedback:131').exists()).toBe(true)

    // 每页条数：回到第 1 页并携带新 page_size
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([approvedFeedback], { page_size: 10 }))
    await tid(wrapper, 'inbox-page-size').setValue('10')
    await flushPromises()
    expect(lastListParams()).toEqual({ status: 'approved', item_type: 'feedback', page: 1, page_size: 10 })

    // 所有请求都不带后端不存在的 keyword / q / source 参数
    for (const [params] of inboxApi.listKnowledgeInbox.mock.calls) {
      expect(params).not.toHaveProperty('keyword')
      expect(params).not.toHaveProperty('q')
      expect(params).not.toHaveProperty('source')
    }
  })

  it('关键字只筛选当前页：不请求后端、不改变总条数与全局统计，可清空', async () => {
    const counts: KnowledgeInboxCounts = { pending: 5, approved: 4, rejected: 3, failed_index: 2 }
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([candidate(), feedback()], { total: 2, counts }))
    const wrapper = mountInbox()
    await flushPromises()
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(1)

    const keywordInput = tid(wrapper, 'inbox-keyword')
    await keywordInput.setValue('重启')
    expect(wrapper.findAll('tbody tr').map(tr => tr.attributes('data-testid'))).toEqual(['inbox-row-feedback:34'])
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(1)
    expect(tid(wrapper, 'inbox-summary').text()).toContain('共 2 条')
    expect(lastListParams()).toEqual({ page: 1, page_size: 20 })
    for (const [key, value] of Object.entries(counts)) {
      expect(tid(wrapper, `inbox-count-${key}`).text()).toBe(String(value))
    }

    // 也可匹配提交人
    await keywordInput.setValue('alice')
    expect(wrapper.findAll('tbody tr').map(tr => tr.attributes('data-testid'))).toEqual(['inbox-row-candidate:101'])

    // 当前页无匹配：空状态 + 清空按钮；仍不改变后端 total / counts
    await keywordInput.setValue('完全不存在的关键字xyz')
    expect(wrapper.findAll('tbody tr')).toHaveLength(0)
    expect(tid(wrapper, 'inbox-keyword-empty').exists()).toBe(true)
    expect(tid(wrapper, 'inbox-keyword-empty').text()).toContain('当前页没有匹配关键字')
    expect(tid(wrapper, 'inbox-summary').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-count-pending').text()).toBe('5')
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(1)
    await tid(wrapper, 'inbox-keyword-empty').find('button').trigger('click')
    await nextTick()
    expect((tid(wrapper, 'inbox-keyword').element as HTMLInputElement).value).toBe('')
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)

    // 行内清空
    await tid(wrapper, 'inbox-keyword').setValue('E102')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    await wrapper.find('.clear-keyword').trigger('click')
    await nextTick()
    expect((tid(wrapper, 'inbox-keyword').element as HTMLInputElement).value).toBe('')
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
  })

  it('长文截断并可展开/收起；反馈长问题以可折叠副标题展示，短问题不重复', async () => {
    const longContent = `先检查冷却风扇与温度传感器。${'甲'.repeat(180)}尾部标记ABC`
    const longQuestion = `为什么设备重启后仍然出现通信超时问题？${'疑'.repeat(180)}问题尾部标记XYZ`
    const longCandidate = candidate({ content: longContent })
    const longFeedback = feedback({
      key: 'feedback:88',
      id: 88,
      title: longQuestion.slice(0, 120),
      question: longQuestion,
      content: '用户补充说明：已按文档排查接线，仍失败。',
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([longCandidate, longFeedback, feedback()]))

    const wrapper = mountInbox()
    await flushPromises()

    const candidateRow = row(wrapper, 'candidate:101')
    const candidateText = candidateRow.find('.knowledge-text').text()
    expect(candidateText).toContain('先检查冷却风扇与温度传感器')
    expect(candidateText.length).toBeLessThanOrEqual(161)
    expect(candidateText.endsWith('…')).toBe(true)
    expect(candidateText).not.toContain('尾部标记ABC')
    const candidateToggle = tid(wrapper, 'toggle-full-candidate:101')
    expect(candidateToggle.text()).toBe('展开全文')
    expect(candidateToggle.attributes('aria-expanded')).toBe('false')
    await candidateToggle.trigger('click')
    expect(candidateRow.find('.knowledge-text').text()).toBe(longContent)
    expect(candidateRow.find('.knowledge-text').text()).toContain('尾部标记ABC')
    expect(candidateToggle.text()).toBe('收起')
    expect(candidateToggle.attributes('aria-expanded')).toBe('true')
    await candidateToggle.trigger('click')
    expect(candidateRow.find('.knowledge-text').text().endsWith('…')).toBe(true)

    const feedbackRow = row(wrapper, 'feedback:88')
    expect(feedbackRow.find('.knowledge-title').text()).toBe(longQuestion.slice(0, 120))
    const questionEl = feedbackRow.find('.knowledge-question')
    expect(questionEl.exists()).toBe(true)
    expect(questionEl.text()).toContain('完整问题')
    expect(questionEl.text()).toContain('…')
    expect(questionEl.text()).not.toContain('问题尾部标记XYZ')
    const feedbackToggle = tid(wrapper, 'toggle-full-feedback:88')
    expect(feedbackToggle.text()).toBe('展开全文')
    await feedbackToggle.trigger('click')
    expect(feedbackRow.find('.knowledge-question .knowledge-sub-text').text()).toBe(longQuestion)
    expect(feedbackRow.find('.knowledge-question').text()).toContain('问题尾部标记XYZ')
    expect(feedbackToggle.text()).toBe('收起')
    await feedbackToggle.trigger('click')
    expect(feedbackRow.find('.knowledge-question').text()).not.toContain('问题尾部标记XYZ')

    // 短反馈：title 即 question，不重复展示副标题，也不显示无意义的展开按钮
    const shortFeedbackRow = row(wrapper, 'feedback:34')
    expect(shortFeedbackRow.find('.knowledge-title').text()).toBe('为什么重启后仍报通信超时？')
    expect(shortFeedbackRow.findAll('.knowledge-question')).toHaveLength(0)
    expect(shortFeedbackRow.find('.expand-row').exists()).toBe(false)
  })
})

// ── 候选审核 ─────────────────────────────────────────────────────────
describe('知识收件箱：知识候选审核', () => {
  it('批准候选：调用真实 review 接口带备注、刷新列表+计数，仅在后端确认 indexed 时提示成功', async () => {
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([candidate()], { counts: { pending: 1, approved: 0, rejected: 0, failed_index: 0 } }),
    )
    const wrapper = mountInbox()
    await flushPromises()

    await tid(wrapper, 'approve-candidate:101').trigger('click')
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(true)
    expect(wrapper.find('.dialog-title').text()).toBe('批准知识候选入库')
    expect(wrapper.find('.dialog-effect').text()).toContain('后端')
    expect(tid(wrapper, 'inbox-note-input').attributes('maxlength')).toBe('1000')
    expect(wrapper.find('label[for="inbox-note-input"]').text()).toBe('审核备注（可选）')
    expect(tid(wrapper, 'inbox-doc-type').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-path-select').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeUndefined()

    await tid(wrapper, 'inbox-note-input').setValue('内容详实，批准入库')

    const approved = candidate({
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 41,
      index_state: 'indexed',
      index_error: null,
      doc_type: 'manual',
      category: 'knowledge_candidate',
      note: '现场已验证',
      review_note: '内容详实，批准入库',
      reviewed_at: '2026-12-24T10:05:00',
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([approved], { counts: { pending: 0, approved: 1, rejected: 0, failed_index: 0 } }),
    )

    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()

    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenCalledTimes(1)
    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenCalledWith(101, {
      decision: 'approve',
      note: '内容详实，批准入库',
    })
    expect(feedbackApi.approveReviewItem).not.toHaveBeenCalled()
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(2)
    expect(lastListParams()).toEqual({ page: 1, page_size: 20 })
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(false)

    const notice = tid(wrapper, 'inbox-notice')
    expect(notice.classes()).toContain('notice-success')
    expect(notice.text()).toContain('已批准知识候选')
    expect(notice.text()).toContain('知识文档 #41')
    expect(notice.text()).toContain('后端已确认建立索引')

    expect(tid(wrapper, 'inbox-status-candidate:101').text()).toBe('已通过')
    expect(tid(wrapper, 'inbox-doc-candidate:101').text()).toBe('知识文档 #41')
    expect(tid(wrapper, 'inbox-index-candidate:101').text()).toBe('已建立索引')
    expect(tid(wrapper, 'inbox-review-note-candidate:101').text()).toBe('审核备注：内容详实，批准入库')
    expect(tid(wrapper, 'approve-candidate:101').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-count-pending').text()).toBe('0')
    expect(tid(wrapper, 'inbox-count-approved').text()).toBe('1')
  })

  it('批准候选（无备注）但索引失败：不伪造成功，提示失败原因并刷新出可重试的 failed 行', async () => {
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([candidate()], { counts: { pending: 1, approved: 0, rejected: 0, failed_index: 0 } }),
    )
    const wrapper = mountInbox()
    await flushPromises()

    candidatesApi.reviewKnowledgeCandidate.mockResolvedValueOnce({
      ok: true,
      item: {
        id: 101,
        status: 'approved',
        status_label: '已通过',
        knowledge_doc_id: 42,
        index_state: 'failed',
        index_error: '向量写入超时（已脱敏）',
      },
    })
    const failedDoc = candidate({
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 42,
      index_state: 'failed',
      index_error: '向量写入超时（已脱敏）',
      doc_type: 'manual',
      category: 'knowledge_candidate',
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([failedDoc], { counts: { pending: 0, approved: 1, rejected: 0, failed_index: 1 } }),
    )

    await tid(wrapper, 'approve-candidate:101').trigger('click')
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()

    // 未填写备注时不发送 note 键
    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenCalledWith(101, { decision: 'approve' })
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(2)

    const notice = tid(wrapper, 'inbox-notice')
    expect(notice.classes()).toContain('notice-warning')
    expect(notice.classes()).not.toContain('notice-success')
    expect(notice.text()).toContain('已批准知识候选')
    expect(notice.text()).toContain('知识文档 #42')
    expect(notice.text()).toContain('索引建立失败')
    expect(notice.text()).toContain('向量写入超时（已脱敏）')
    expect(notice.text()).not.toContain('已确认建立索引')

    expect(tid(wrapper, 'inbox-status-candidate:101').text()).toBe('已通过')
    expect(tid(wrapper, 'inbox-index-candidate:101').text()).toBe('索引失败')
    expect(tid(wrapper, 'inbox-index-error-candidate:101').text()).toContain('失败原因：向量写入超时（已脱敏）')
    expect(tid(wrapper, 'retry-index-candidate:101').exists()).toBe(true)
    expect(tid(wrapper, 'inbox-count-failed_index').text()).toBe('1')
  })

  it('批准候选但索引仍 pending 或后端未确认批准时：不声称索引成功，不误关对话框', async () => {
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([candidate()]))
    const wrapper = mountInbox()
    await flushPromises()

    candidatesApi.reviewKnowledgeCandidate.mockResolvedValueOnce({
      ok: true,
      item: {
        id: 101,
        status: 'approved',
        status_label: '已通过',
        knowledge_doc_id: 43,
        index_state: 'pending',
        index_error: null,
      },
    })
    const pendingDoc = candidate({
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 43,
      index_state: 'pending',
      index_error: null,
    })
    const secondPending = candidate({ key: 'candidate:102', id: 102, title: '另一条待审核候选' })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([pendingDoc, secondPending], { counts: { pending: 1, approved: 1, rejected: 0, failed_index: 0 } }),
    )
    await tid(wrapper, 'approve-candidate:101').trigger('click')
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()

    const notice = tid(wrapper, 'inbox-notice')
    expect(notice.classes()).toContain('notice-warning')
    expect(notice.text()).toContain('索引处理中')
    expect(notice.text()).not.toContain('已确认建立索引')
    expect(tid(wrapper, 'inbox-index-candidate:101').text()).toBe('索引处理中（待索引）')
    expect(tid(wrapper, 'retry-index-candidate:101').exists()).toBe(false)

    // 第二轮：后端返回 ok:false / 仍 pending —— 对话框保留并提示核实，不刷新列表
    const callsBefore = inboxApi.listKnowledgeInbox.mock.calls.length
    candidatesApi.reviewKnowledgeCandidate.mockResolvedValueOnce({
      ok: false,
      item: { id: 102, status: 'pending', status_label: '待审核', knowledge_doc_id: null, index_state: null },
    })
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(false)
    await wrapper.find('.notice-close').trigger('click')
    expect(tid(wrapper, 'inbox-notice').exists()).toBe(false)
    await tid(wrapper, 'approve-candidate:102').trigger('click')
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(true)
    expect(wrapper.find('.dialog-target').text()).toContain('另一条待审核候选')
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()

    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenCalledTimes(2)
    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenLastCalledWith(102, { decision: 'approve' })
    expect(inboxApi.listKnowledgeInbox.mock.calls.length).toBe(callsBefore)
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(true)
    expect(tid(wrapper, 'inbox-dialog-error').text()).toContain('后端未确认本次审核结果')
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeUndefined()
  })

  it('驳回候选：调用 review(decision=reject, note)，刷新后保留记录并展示驳回原因', async () => {
    const rejected = candidate({
      status: 'rejected',
      status_label: '已驳回',
      note: null,
      review_note: '与已有知识重复',
      reviewed_at: '2026-12-24T10:10:00',
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([candidate()], { counts: { pending: 1, approved: 0, rejected: 0, failed_index: 0 } }),
    )
    const wrapper = mountInbox()
    await flushPromises()

    candidatesApi.reviewKnowledgeCandidate.mockResolvedValueOnce({
      ok: true,
      item: { id: 101, status: 'rejected', status_label: '已驳回', knowledge_doc_id: null, index_state: null },
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([rejected], { counts: { pending: 0, approved: 0, rejected: 1, failed_index: 0 } }),
    )

    await tid(wrapper, 'reject-candidate:101').trigger('click')
    expect(wrapper.find('.dialog-title').text()).toBe('驳回知识候选')
    expect(tid(wrapper, 'inbox-note-input').attributes('maxlength')).toBe('1000')
    expect(wrapper.find('label[for="inbox-note-input"]').text()).toBe('驳回备注（可选）')
    await tid(wrapper, 'inbox-note-input').setValue('与已有知识重复')
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()

    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenCalledTimes(1)
    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenCalledWith(101, {
      decision: 'reject',
      note: '与已有知识重复',
    })
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(2)
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-notice').text()).toContain('已驳回知识候选')
    expect(tid(wrapper, 'inbox-status-candidate:101').text()).toBe('已驳回')
    expect(tid(wrapper, 'inbox-review-note-candidate:101').text()).toBe('驳回原因：与已有知识重复')
    expect(tid(wrapper, 'approve-candidate:101').exists()).toBe(false)
    expect(tid(wrapper, 'reject-candidate:101').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-count-pending').text()).toBe('0')
    expect(tid(wrapper, 'inbox-count-rejected').text()).toBe('1')
  })

  it('审核提交中上锁：并发点击只发一次请求，对话框与整页操作禁用，完成后按服务端结果刷新', async () => {
    const secondPending = candidate({ key: 'candidate:103', id: 103, title: '另一条待审核候选' })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([candidate(), secondPending], { counts: { pending: 2, approved: 0, rejected: 0, failed_index: 0 } }),
    )
    const wrapper = mountInbox()
    await flushPromises()

    const gate = deferred<{ ok: boolean; item: Record<string, unknown> }>()
    candidatesApi.reviewKnowledgeCandidate.mockReturnValueOnce(gate.promise)

    await tid(wrapper, 'approve-candidate:101').trigger('click')
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()

    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenCalledTimes(1)
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-confirm').text()).toBe('提交中…')
    expect(tid(wrapper, 'inbox-dialog-cancel').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-refresh').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'approve-candidate:103').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'reject-candidate:103').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-tab-pending').attributes('disabled')).toBeDefined()

    // 重复触发确认与取消：均被锁挡住
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await tid(wrapper, 'inbox-dialog-cancel').trigger('click')
    await flushPromises()
    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenCalledTimes(1)
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(true)

    const approved = candidate({
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 41,
      index_state: 'indexed',
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([approved, secondPending], { counts: { pending: 1, approved: 1, rejected: 0, failed_index: 0 } }),
    )
    gate.resolve({
      ok: true,
      item: { id: 101, status: 'approved', status_label: '已通过', knowledge_doc_id: 41, index_state: 'indexed' },
    })
    await flushPromises()

    expect(candidatesApi.reviewKnowledgeCandidate).toHaveBeenCalledTimes(1)
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(2)
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-refresh').attributes('disabled')).toBeUndefined()
    expect(tid(wrapper, 'approve-candidate:103').attributes('disabled')).toBeUndefined()
    expect(tid(wrapper, 'reject-candidate:103').attributes('disabled')).toBeUndefined()
    expect(tid(wrapper, 'inbox-notice').classes()).toContain('notice-success')
    expect(tid(wrapper, 'inbox-status-candidate:101').text()).toBe('已通过')
  })
})

// ── 反馈审核 ─────────────────────────────────────────────────────────
describe('知识收件箱：用户反馈审核', () => {
  it('通过反馈：加载知识路径、选路径后预检、切换目标类型再预检，提交真实 approve 并刷新', async () => {
    const paths = [
      {
        id: 1,
        title: '售后服务',
        children: [{ id: 11, title: '故障排查', children: [] }],
      },
      { id: 2, title: '产品知识', children: [] },
    ]
    feedbackApi.listKnowledgePaths.mockResolvedValue({ tree: paths })
    feedbackApi.checkApproval
      .mockResolvedValueOnce({
        ok: true,
        doc_type: 'case',
        parent_id: 11,
        quality_score: 86,
        issues: [{ code: 'advice_device', level: 'warn', message: '建议补充适用机型', section_key: null }],
        errors: [],
      })
      .mockResolvedValueOnce({
        ok: true,
        doc_type: 'faq',
        parent_id: 11,
        quality_score: 88,
        issues: [],
        errors: [],
      })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([feedback()], { counts: { pending: 1, approved: 0, rejected: 0, failed_index: 0 } }),
    )
    const wrapper = mountInbox()
    await flushPromises()

    await tid(wrapper, 'approve-feedback:34').trigger('click')
    await flushPromises()

    expect(feedbackApi.listKnowledgePaths).toHaveBeenCalledTimes(1)
    expect(wrapper.find('.dialog-title').text()).toBe('通过用户反馈并入知识库')
    expect(wrapper.find('.dialog-effect').text()).toContain('通过后进入知识库')
    expect(wrapper.find('.dialog-effect').text()).toContain('回归硬证据')
    expect(wrapper.find('.dialog-effect').text()).toContain('后端')
    expect((tid(wrapper, 'inbox-doc-type').element as HTMLSelectElement).value).toBe('case')
    expect(tid(wrapper, 'inbox-doc-type').findAll('option').map(option => option.element.value)).toEqual([
      'case',
      'faq',
      'code_logic',
      'knowledge',
    ])
    const pathSelect = tid(wrapper, 'inbox-path-select')
    expect(pathSelect.exists()).toBe(true)
    expect(pathSelect.findAll('option').map(option => option.text())).toEqual([
      '请选择入库文件夹',
      '售后服务',
      '售后服务 / 故障排查',
      '产品知识',
    ])
    expect(feedbackApi.checkApproval).not.toHaveBeenCalled()
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-check-box').text()).toContain('请选择知识库路径后自动进行格式预检')

    // 选路径 → 自动按默认类型 case 预检
    await pathSelect.setValue('11')
    await flushPromises()
    expect(feedbackApi.checkApproval).toHaveBeenCalledTimes(1)
    expect(feedbackApi.checkApproval).toHaveBeenLastCalledWith('fb-34', { parent_id: 11, doc_type: 'case' })
    expect(tid(wrapper, 'inbox-check-box').text()).toContain('格式预检')
    expect(tid(wrapper, 'inbox-check-box').text()).toContain('通过')
    expect(tid(wrapper, 'inbox-check-box').text()).toContain('质量分 86')
    expect(tid(wrapper, 'inbox-check-box').text()).toContain('提醒：建议补充适用机型')
    expect(tid(wrapper, 'inbox-check-issues').findAll('li')).toHaveLength(1)
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeUndefined()

    // 切换目标类型 → 重新预检 faq
    await tid(wrapper, 'inbox-doc-type').setValue('faq')
    await flushPromises()
    expect(feedbackApi.checkApproval).toHaveBeenCalledTimes(2)
    expect(feedbackApi.checkApproval).toHaveBeenLastCalledWith('fb-34', { parent_id: 11, doc_type: 'faq' })
    expect(tid(wrapper, 'inbox-check-box').text()).toContain('质量分 88')
    expect(tid(wrapper, 'inbox-check-issues').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeUndefined()

    const approvedFeedback = feedback({
      status: 'approved',
      status_label: '已通过',
      knowledge_doc_id: 77,
      index_state: 'indexed',
      index_error: null,
      doc_type: 'faq',
      category: 'feedback',
      reviewed_at: '2026-12-24T10:20:00',
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([approvedFeedback], { counts: { pending: 0, approved: 1, rejected: 0, failed_index: 0 } }),
    )
    feedbackApi.approveReviewItem.mockResolvedValueOnce({
      ok: true,
      id: 'fb-34',
      doc_id: 77,
      quality_score: 88,
      issues: [],
      index_state: 'indexed',
      index_error: null,
    })

    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()

    expect(feedbackApi.approveReviewItem).toHaveBeenCalledTimes(1)
    expect(feedbackApi.approveReviewItem).toHaveBeenCalledWith('fb-34', {
      parent_id: 11,
      doc_type: 'faq',
      path_label: '售后服务 / 故障排查',
    })
    expect(candidatesApi.reviewKnowledgeCandidate).not.toHaveBeenCalled()
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(2)
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(false)

    const notice = tid(wrapper, 'inbox-notice')
    expect(notice.classes()).toContain('notice-success')
    expect(notice.text()).toContain('已通过用户反馈')
    expect(notice.text()).toContain('知识文档 #77')
    expect(notice.text()).toContain('后端已确认建立索引')

    expect(tid(wrapper, 'inbox-status-feedback:34').text()).toBe('已通过')
    expect(tid(wrapper, 'inbox-doc-feedback:34').text()).toBe('知识文档 #77')
    expect(tid(wrapper, 'inbox-index-feedback:34').text()).toBe('已建立索引')
    expect(row(wrapper, 'feedback:34').find('.cell-doc').text()).toContain('FAQ（faq）')
    expect(tid(wrapper, 'approve-feedback:34').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-count-pending').text()).toBe('0')
  })

  it('通过反馈：格式预检未通过时展示后端问题清单并禁用确认，不调用 approve', async () => {
    const issue = { code: 'missing_section', level: 'error', message: '缺少「现象」小节', section_key: 'phenomenon' }
    feedbackApi.checkApproval.mockResolvedValueOnce({
      ok: false,
      doc_type: 'case',
      parent_id: null,
      quality_score: 30,
      issues: [issue, { code: 'advice_device', level: 'warn', message: '建议补充适用机型', section_key: null }],
      errors: [issue],
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([feedback()]))
    const wrapper = mountInbox()
    await flushPromises()

    await tid(wrapper, 'approve-feedback:34').trigger('click')
    await flushPromises()

    // 知识库无文件夹：入根目录，parent_id=null，立即预检
    expect(tid(wrapper, 'inbox-path-select').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-path-root').text()).toContain('parent_id 为空')
    expect(wrapper.find('.confirm-dialog .sub-line').text()).toBe('入库位置：（根目录）')
    expect(feedbackApi.checkApproval).toHaveBeenCalledTimes(1)
    expect(feedbackApi.checkApproval).toHaveBeenCalledWith('fb-34', { parent_id: null, doc_type: 'case' })

    const checkBox = tid(wrapper, 'inbox-check-box')
    expect(checkBox.text()).toContain('格式预检')
    expect(checkBox.text()).toContain('未通过')
    expect(checkBox.text()).toContain('质量分 30')
    expect(tid(wrapper, 'inbox-check-issues').findAll('li').map(li => li.text())).toEqual([
      '错误：缺少「现象」小节',
      '提醒：建议补充适用机型',
    ])
    expect(checkBox.classes()).toContain('check-box')
    expect(checkBox.find('.check-error').text()).toContain('格式要求，暂不能通过')
    expect(tid(wrapper, 'inbox-check-block').exists()).toBe(true)
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeDefined()

    // 即便强行触发，也不会调用通过接口
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()
    expect(feedbackApi.approveReviewItem).not.toHaveBeenCalled()
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(1)
  })

  it('通过反馈：预检通过后后端最终校验拒绝（422 detail）时在对话框展示 message 与问题清单，不关闭、不入库', async () => {
    const issue = { code: 'missing_steps', level: 'error', message: '缺少字段：处理步骤', section_key: 'steps' }
    feedbackApi.checkApproval.mockResolvedValueOnce({
      ok: true,
      doc_type: 'case',
      parent_id: null,
      quality_score: 80,
      issues: [{ code: 'advice', level: 'warn', message: '建议补充适用机型', section_key: null }],
      errors: [],
    })
    feedbackApi.approveReviewItem.mockRejectedValueOnce({
      response: {
        status: 422,
        data: {
          detail: {
            ok: false,
            reason: 'format_invalid',
            message: '内容不符合目标知识条目类型的格式要求，不能通过',
            doc_type: 'case',
            issues: [issue],
            errors: [issue],
          },
        },
      },
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([feedback()]))
    const wrapper = mountInbox()
    await flushPromises()

    await tid(wrapper, 'approve-feedback:34').trigger('click')
    await flushPromises()
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeUndefined()
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()

    expect(feedbackApi.approveReviewItem).toHaveBeenCalledTimes(1)
    expect(feedbackApi.approveReviewItem).toHaveBeenCalledWith('fb-34', {
      parent_id: null,
      doc_type: 'case',
      path_label: null,
    })
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(1) // 未入库，无刷新
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(true)
    expect(tid(wrapper, 'inbox-dialog-error').text()).toBe('内容不符合目标知识条目类型的格式要求，不能通过')
    const checkBox = tid(wrapper, 'inbox-check-box')
    expect(checkBox.text()).toContain('未通过')
    expect(tid(wrapper, 'inbox-check-issues').text()).toContain('缺少字段：处理步骤')
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-notice').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-status-feedback:34').text()).toBe('待审核')
  })

  it('通过反馈：路径加载失败时展示错误并阻止提交', async () => {
    feedbackApi.listKnowledgePaths.mockRejectedValueOnce({
      response: { data: { detail: '知识路径服务不可用' } },
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([feedback()]))
    const wrapper = mountInbox()
    await flushPromises()

    await tid(wrapper, 'approve-feedback:34').trigger('click')
    await flushPromises()

    expect(tid(wrapper, 'inbox-paths-error').text()).toContain('加载知识库路径失败：知识路径服务不可用')
    expect(tid(wrapper, 'inbox-confirm').attributes('disabled')).toBeDefined()
    expect(feedbackApi.checkApproval).not.toHaveBeenCalled()
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()
    expect(feedbackApi.approveReviewItem).not.toHaveBeenCalled()
  })

  it('驳回反馈：调用 reject 接口带原因，刷新后展示驳回原因且不关联知识文档', async () => {
    const rejected = feedback({
      status: 'rejected',
      status_label: '已驳回',
      review_note: '描述不具体，无法复现',
      reviewed_at: '2026-12-24T10:30:00',
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([feedback()], { counts: { pending: 1, approved: 0, rejected: 0, failed_index: 0 } }),
    )
    const wrapper = mountInbox()
    await flushPromises()

    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([rejected], { counts: { pending: 0, approved: 0, rejected: 1, failed_index: 0 } }),
    )
    await tid(wrapper, 'reject-feedback:34').trigger('click')
    expect(wrapper.find('.dialog-title').text()).toBe('驳回用户反馈')
    expect(wrapper.find('label[for="inbox-note-input"]').text()).toBe('驳回原因（可选）')
    expect(tid(wrapper, 'inbox-note-input').attributes('maxlength')).toBe('500')
    await tid(wrapper, 'inbox-note-input').setValue('描述不具体，无法复现')
    await tid(wrapper, 'inbox-confirm').trigger('click')
    await flushPromises()

    expect(feedbackApi.rejectReviewItem).toHaveBeenCalledTimes(1)
    expect(feedbackApi.rejectReviewItem).toHaveBeenCalledWith('fb-34', '描述不具体，无法复现')
    expect(feedbackApi.approveReviewItem).not.toHaveBeenCalled()
    expect(tid(wrapper, 'inbox-dialog').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-notice').text()).toContain('已驳回用户反馈')
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(2)

    expect(tid(wrapper, 'inbox-status-feedback:34').text()).toBe('已驳回')
    expect(tid(wrapper, 'inbox-review-note-feedback:34').text()).toBe('驳回原因：描述不具体，无法复现')
    expect(row(wrapper, 'feedback:34').find('.cell-doc').text()).toBe('—')
    expect(tid(wrapper, 'inbox-doc-feedback:34').exists()).toBe(false)
    expect(tid(wrapper, 'approve-feedback:34').exists()).toBe(false)
    expect(tid(wrapper, 'reject-feedback:34').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-count-rejected').text()).toBe('1')
  })
})

// ── 索引重试 ─────────────────────────────────────────────────────────
describe('知识收件箱：索引失败重试', () => {
  const failedFeedback = feedback({
    key: 'feedback:40',
    id: 40,
    title: '索引失败反馈',
    question: '索引失败反馈',
    status: 'approved',
    status_label: '已通过',
    knowledge_doc_id: 90,
    index_state: 'failed',
    index_error: 'Embedding service unavailable',
    doc_type: 'case',
    category: 'feedback',
  })
  const failedCandidate = candidate({
    key: 'candidate:42',
    id: 42,
    title: '索引失败候选',
    status: 'approved',
    status_label: '已通过',
    knowledge_doc_id: 42,
    index_state: 'failed',
    index_error: '向量写入超时',
    doc_type: 'manual',
    category: 'knowledge_candidate',
  })
  const counts: KnowledgeInboxCounts = { pending: 0, approved: 2, rejected: 0, failed_index: 2 }

  function mountWithFailures() {
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([failedFeedback, failedCandidate], { counts }))
    return mountInbox()
  }

  it('同源于候选的失败项也走统一 retry 接口；重试中锁住并防重复提交，只在 indexed 时提示成功并刷新', async () => {
    const wrapper = mountWithFailures()
    await flushPromises()

    // 候选失败行同样显示原因与重试按钮
    expect(tid(wrapper, 'inbox-index-error-candidate:42').text()).toContain('失败原因：向量写入超时')
    const gate = deferred<{ ok: boolean; doc_id: number; index_state: string; index_error: string | null }>()
    knowledgeApi.retryKnowledgeIndex.mockReturnValueOnce(gate.promise)

    await tid(wrapper, 'retry-index-feedback:40').trigger('click')
    await flushPromises()
    expect(knowledgeApi.retryKnowledgeIndex).toHaveBeenCalledTimes(1)
    expect(knowledgeApi.retryKnowledgeIndex).toHaveBeenCalledWith(90)
    expect(tid(wrapper, 'retry-index-feedback:40').text()).toBe('重试中…')
    expect(tid(wrapper, 'retry-index-feedback:40').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'retry-index-candidate:42').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-refresh').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-next').attributes('disabled')).toBeDefined()

    // 连点只发一次
    await tid(wrapper, 'retry-index-feedback:40').trigger('click')
    await wrapper.find('.btn-retry').trigger('click')
    await flushPromises()
    expect(knowledgeApi.retryKnowledgeIndex).toHaveBeenCalledTimes(1)

    const indexedFeedback = { ...failedFeedback, index_state: 'indexed', index_error: null }
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([indexedFeedback, failedCandidate], {
      counts: { pending: 0, approved: 2, rejected: 0, failed_index: 1 },
    }))
    gate.resolve({ ok: true, doc_id: 90, index_state: 'indexed', index_error: null })
    await flushPromises()

    expect(knowledgeApi.retryKnowledgeIndex).toHaveBeenCalledTimes(1)
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(2)
    const notice = tid(wrapper, 'inbox-notice')
    expect(notice.classes()).toContain('notice-success')
    expect(notice.text()).toContain('索引重试成功')
    expect(notice.text()).toContain('知识文档 #90')
    expect(notice.text()).toContain('已建立索引')
    expect(tid(wrapper, 'inbox-index-feedback:40').text()).toBe('已建立索引')
    expect(tid(wrapper, 'inbox-index-error-feedback:40').exists()).toBe(false)
    expect(tid(wrapper, 'retry-index-feedback:40').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-count-failed_index').text()).toBe('1')
    expect(tid(wrapper, 'inbox-refresh').attributes('disabled')).toBeUndefined()
    expect(tid(wrapper, 'retry-index-candidate:42').attributes('disabled')).toBeUndefined()
  })

  it('重试 HTTP 200 但 ok:false / 仍 failed：提示真实失败原因，刷新后保留失败状态与重试入口', async () => {
    const wrapper = mountWithFailures()
    await flushPromises()

    knowledgeApi.retryKnowledgeIndex.mockResolvedValueOnce({
      ok: false,
      doc_id: 42,
      index_state: 'failed',
      index_error: '向量库仍然连接失败',
    })
    const stillFailedCandidate = { ...failedCandidate, index_error: '向量库仍然连接失败' }
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([failedFeedback, stillFailedCandidate], { counts }))

    await tid(wrapper, 'retry-index-candidate:42').trigger('click')
    await flushPromises()

    expect(knowledgeApi.retryKnowledgeIndex).toHaveBeenCalledWith(42)
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(2)
    const notice = tid(wrapper, 'inbox-notice')
    expect(notice.classes()).toContain('notice-warning')
    expect(notice.classes()).not.toContain('notice-success')
    expect(notice.text()).toContain('索引重试失败')
    expect(notice.text()).toContain('向量库仍然连接失败')
    expect(tid(wrapper, 'inbox-index-candidate:42').text()).toBe('索引失败')
    expect(tid(wrapper, 'inbox-index-error-candidate:42').text()).toContain('失败原因：向量库仍然连接失败')
    expect(tid(wrapper, 'retry-index-candidate:42').text()).toBe('重试索引')
    expect(tid(wrapper, 'retry-index-candidate:42').attributes('disabled')).toBeUndefined()
    expect(tid(wrapper, 'inbox-count-failed_index').text()).toBe('2')
  })

  it('重试返回 ok:true 但索引仍 pending 时不声称成功；网络/接口错误展示后端信息并解除锁', async () => {
    const wrapper = mountWithFailures()
    await flushPromises()

    knowledgeApi.retryKnowledgeIndex.mockResolvedValueOnce({
      ok: true,
      doc_id: 90,
      index_state: 'pending',
      index_error: null,
    })
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([
      { ...failedFeedback, index_state: 'pending', index_error: null },
      failedCandidate,
    ], { counts: { pending: 0, approved: 2, rejected: 0, failed_index: 1 } }))

    await tid(wrapper, 'retry-index-feedback:40').trigger('click')
    await flushPromises()
    let notice = tid(wrapper, 'inbox-notice')
    expect(notice.classes()).toContain('notice-warning')
    expect(notice.text()).toContain('未确认索引完成')
    expect(notice.text()).toContain('pending')
    expect(notice.text()).not.toContain('索引重试成功')
    // 刷新后 pending 行不再显示失败/重试
    expect(tid(wrapper, 'inbox-index-feedback:40').text()).toBe('索引处理中（待索引）')
    expect(tid(wrapper, 'retry-index-feedback:40').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-count-failed_index').text()).toBe('1')

    // 接口异常：显示后端详情，不刷新列表，锁释放
    const callsBefore = inboxApi.listKnowledgeInbox.mock.calls.length
    knowledgeApi.retryKnowledgeIndex.mockRejectedValueOnce({
      response: { data: { detail: '索引服务暂时不可用' } },
    })
    await tid(wrapper, 'retry-index-candidate:42').trigger('click')
    await flushPromises()
    notice = tid(wrapper, 'inbox-notice')
    expect(notice.classes()).toContain('notice-error')
    expect(notice.text()).toContain('重试索引失败：索引服务暂时不可用')
    expect(inboxApi.listKnowledgeInbox.mock.calls.length).toBe(callsBefore)
    expect(tid(wrapper, 'retry-index-candidate:42').attributes('disabled')).toBeUndefined()
    expect(tid(wrapper, 'retry-index-candidate:42').text()).toBe('重试索引')
  })
})

// ── 加载/错误/空状态 ─────────────────────────────────────────────────
describe('知识收件箱：加载、失败重试与空状态', () => {
  it('首次加载显示加载态与禁用刷新；加载失败展示后端信息与重试入口，重试成功后恢复统计与列表', async () => {
    const gate = deferred<KnowledgeInboxListResponse>()
    inboxApi.listKnowledgeInbox.mockReturnValueOnce(gate.promise)
    const wrapper = mountInbox()
    await nextTick()

    expect(tid(wrapper, 'inbox-loading').exists()).toBe(true)
    expect(tid(wrapper, 'inbox-refresh').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-count-pending').text()).toBe('—')

    gate.reject({ response: { data: { detail: '数据库暂不可用' } } })
    await flushPromises()

    expect(tid(wrapper, 'inbox-loading').exists()).toBe(false)
    expect(tid(wrapper, 'inbox-error').exists()).toBe(true)
    expect(tid(wrapper, 'inbox-error').text()).toContain('加载知识收件箱失败：数据库暂不可用')
    expect(tid(wrapper, 'inbox-error').text()).toContain('重新加载')
    for (const key of ['pending', 'approved', 'rejected', 'failed_index']) {
      expect(tid(wrapper, `inbox-count-${key}`).text()).toBe('—')
    }

    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(
      pageOf([candidate(), approvedIndexedFeedback], { counts: { pending: 1, approved: 1, rejected: 0, failed_index: 0 } }),
    )
    await tid(wrapper, 'inbox-retry-load').trigger('click')
    await flushPromises()

    expect(tid(wrapper, 'inbox-error').exists()).toBe(false)
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(2)
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    expect(tid(wrapper, 'inbox-count-pending').text()).toBe('1')
    expect(tid(wrapper, 'inbox-count-approved').text()).toBe('1')
  })

  it('空结果展示空状态与 0 计数；筛选无结果时说明当前筛选条件', async () => {
    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([], { counts: { ...zeroCounts } }))
    const wrapper = mountInbox()
    await flushPromises()

    expect(tid(wrapper, 'inbox-empty').text()).toContain('收件箱暂无记录')
    for (const key of ['pending', 'approved', 'rejected', 'failed_index']) {
      expect(tid(wrapper, `inbox-count-${key}`).text()).toBe('0')
    }
    expect(tid(wrapper, 'inbox-pager').exists()).toBe(false)

    inboxApi.listKnowledgeInbox.mockResolvedValueOnce(pageOf([], { counts: { ...zeroCounts } }))
    await tid(wrapper, 'inbox-tab-pending').trigger('click')
    await flushPromises()
    expect(lastListParams()).toEqual({ status: 'pending', page: 1, page_size: 20 })
    expect(tid(wrapper, 'inbox-empty').text()).toContain('状态为「待审核」')
  })

  it('刷新加载中：按钮与筛选禁用，重复刷新被守卫忽略；返回后以服务端结果恢复可操作', async () => {
    const wrapper = mountInbox()
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)

    const slow = deferred<KnowledgeInboxListResponse>()
    inboxApi.listKnowledgeInbox.mockReturnValueOnce(slow.promise)

    await tid(wrapper, 'inbox-refresh').trigger('click')
    await nextTick()
    expect(tid(wrapper, 'inbox-refresh').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-tab-pending').attributes('disabled')).toBeDefined()
    expect(tid(wrapper, 'inbox-type-filter').attributes('disabled')).toBeDefined()
    // 加载期间旧列表仍可见但标为刷新中
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    expect(tid(wrapper, 'inbox-summary').text()).toContain('刷新中')

    const callsWhileLoading = inboxApi.listKnowledgeInbox.mock.calls.length
    expect(callsWhileLoading).toBe(2)
    // 测试中强制移除 DOM disabled 再点击：组件自身的 loading 守卫必须拦住第二次请求
    const refreshEl = tid(wrapper, 'inbox-refresh').element as HTMLButtonElement
    refreshEl.disabled = false
    await tid(wrapper, 'inbox-refresh').trigger('click')
    await nextTick()
    expect(inboxApi.listKnowledgeInbox).toHaveBeenCalledTimes(callsWhileLoading)

    // 返回后刷新按钮恢复，列表与统计都以后端本次响应为准
    const freshCandidate = candidate({ key: 'candidate:200', id: 200, title: '最新结果候选' })
    slow.resolve(pageOf([freshCandidate], { counts: { pending: 1, approved: 0, rejected: 0, failed_index: 0 } }))
    await flushPromises()
    expect(wrapper.findAll('tbody tr').map(tr => tr.attributes('data-testid'))).toEqual(['inbox-row-candidate:200'])
    expect(tid(wrapper, 'inbox-refresh').attributes('disabled')).toBeUndefined()
    expect(tid(wrapper, 'inbox-count-pending').text()).toBe('1')
    expect(tid(wrapper, 'inbox-tab-pending').attributes('disabled')).toBeUndefined()
    expect(tid(wrapper, 'inbox-type-filter').attributes('disabled')).toBeUndefined()
  })
})
