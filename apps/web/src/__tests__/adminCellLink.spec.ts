import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

/**
 * 三个后台表格的「点文本查看」一致性验证。
 *
 * 断言的核心是「同一条实现」：点击标题/问题的文本，走的是行内「更多 → 查看/详情」
 * 所用的同一条命令通道（AdminLogs 的 handleRowAction、Audit 的 handleRowAction、
 * Quality 的 onPendingAction / onRecheckAction / onAllAction），
 * 因此最终触发的 API 与菜单项完全一致。
 */

const convApi = vi.hoisted(() => ({ list: vi.fn(), detail: vi.fn(), remove: vi.fn() }))
const feedbackApi = vi.hoisted(() => ({
  listReviewItems: vi.fn(),
  getReviewItem: vi.fn(),
  updateReviewItem: vi.fn(),
  listKnowledgePaths: vi.fn(),
  checkApproval: vi.fn(),
  approveReviewItem: vi.fn(),
  rejectReviewItem: vi.fn(),
  batchReviewItems: vi.fn(),
}))
const qualityApi = vi.hoisted(() => ({
  listGoldenSamples: vi.fn(),
  listPendingSamples: vi.fn(),
  listSampleReviews: vi.fn(),
  getRetrievalTrace: vi.fn(),
  createGoldenSample: vi.fn(),
  updateGoldenSample: vi.fn(),
  deleteGoldenSample: vi.fn(),
  reviewGoldenSample: vi.fn(),
  confirmGoldenSample: vi.fn(),
  supersedeGoldenSample: vi.fn(),
  listRecheckSamples: vi.fn(),
  // 质量页挂载即会拉体检数字与回归门禁，缺 mock 会产生未处理 rejection
  getGoldenStats: vi.fn(),
  getRegressionGate: vi.fn(),
  getSampleSnapshot: vi.fn(),
  captureSampleSnapshot: vi.fn(),
  goldenExportUrl: () => '/api/v1/quality/golden-samples/export?format=jsonl',
}))
const messages = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  info: vi.fn(),
  warning: vi.fn(),
}))

vi.mock('@/api/adminConversations', () => ({ adminConversationApi: convApi }))
vi.mock('@/api/admin', () => ({ adminApi: { listUsers: vi.fn() } }))
vi.mock('@/api/feedback', () => feedbackApi)
vi.mock('@/api/quality', () => ({
  ...qualityApi,
  sampleStatusLabel: (status: string) => ({ text: status, type: 'info' }),
  roleLabel: (role: string) => role,
}))
vi.mock('element-plus', () => ({ ElMessage: messages, ElMessageBox: { confirm: vi.fn() } }))

import AdminLogs from '@/views/admin/AdminLogs.vue'
import Audit from '@/views/admin/Audit.vue'
import Quality from '@/views/admin/Quality.vue'

/** 当前表格行的替身：让 el-table-column 的默认插槽拿到「第一行」 */
let currentRow: any = {}

const stubs = {
  'el-button': {
    props: ['type', 'size', 'loading', 'plain', 'disabled'],
    template: '<button class="el-button"><slot /></button>',
  },
  'el-select': { template: '<div class="el-select"><slot /></div>' },
  'el-option': { props: ['label'], template: '<div class="el-option">{{ label }}</div>' },
  'el-input': { props: ['modelValue'], template: '<div class="el-input"><slot name="prefix" /></div>' },
  'el-icon': { template: '<i><slot /></i>' },
  'el-tag': { template: '<span class="el-tag"><slot /></span>' },
  'el-table': { template: '<div class="el-table"><slot /></div>' },
  'el-table-column': {
    props: ['label', 'prop'],
    template: '<div class="el-table-column" :data-label="label" :data-prop="prop"><slot :row="row" /></div>',
    computed: {
      row() {
        return currentRow
      },
    },
  },
  'el-tabs': { template: '<div class="el-tabs"><slot /></div>' },
  'el-tab-pane': { template: '<div class="el-tab-pane"><slot /></div>' },
  'el-pagination': true,
  'el-dialog': true,
  'el-drawer': true,
  'el-dropdown': { template: '<div class="el-dropdown"><slot /><slot name="dropdown" /></div>' },
  'el-dropdown-menu': { template: '<div><slot /></div>' },
  'el-dropdown-item': { props: ['command'], template: '<div class="el-dropdown-item"><slot /></div>' },
  'el-descriptions': { template: '<div><slot /></div>' },
  'el-descriptions-item': { template: '<div><slot /></div>' },
  'el-form': { template: '<form><slot /></form>' },
  'el-form-item': { template: '<div><slot /></div>' },
  'el-tree': true,
  'el-timeline': true,
  'el-timeline-item': true,
  'el-checkbox': true,
  'el-radio-group': true,
  'el-radio': true,
  'el-checkbox-group': true,
  Search: true,
}

function mountView(view: any) {
  return mount(view, {
    global: { stubs, directives: { loading: () => {} } },
  })
}

function payload(rows: any[]) {
  return { items: rows, total: rows.length, snapshot_at: '2026-12-03T04:00:00Z' }
}

afterEach(() => {
  document.body.innerHTML = ''
  currentRow = {}
  vi.clearAllMocks()
})

// ── 对话内容 ──────────────────────────────────────────────────────
describe('对话内容：点标题查看与「更多 → 查看」同源', () => {
  const convRow = {
    id: 7,
    title: '黑屏排查对话',
    username: 'admin',
    model: 'deepseek',
    status_label: '正常',
    is_deleted: false,
    message_count: 3,
    image_count: 0,
    created_at: '2026-12-03T02:00:00Z',
    updated_at: '2026-12-03T02:00:00Z',
  }

  beforeEach(() => {
    currentRow = convRow
    convApi.list.mockResolvedValue({ items: [convRow], total: 1 })
    convApi.detail.mockResolvedValue({ data: { id: 7, title: '黑屏排查对话', messages: [], hard_delete_allowed: false } })
  })

  it('标题列渲染成可点击元素并带手型点击态', async () => {
    const wrapper = mountView(AdminLogs)
    await flushPromises()
    const link = wrapper.find('.cell-link')
    expect(link.exists()).toBe(true)
    expect(link.attributes('role')).toBe('button')
    expect(link.attributes('tabindex')).toBe('0')
    expect(link.text()).toContain('黑屏排查对话')
  })

  it('点击标题走 handleRowAction(\'view\')，与菜单项同一入口', async () => {
    const wrapper = mountView(AdminLogs)
    await flushPromises()
    await wrapper.find('.cell-link').trigger('click')
    await flushPromises()
    expect(convApi.detail).toHaveBeenCalledWith(7)
  })

  it('键盘回车同样可触发', async () => {
    const wrapper = mountView(AdminLogs)
    await flushPromises()
    await wrapper.find('.cell-link').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(convApi.detail).toHaveBeenCalledWith(7)
  })
})

// ── 用户反馈 ──────────────────────────────────────────────────────
describe('用户反馈：点提问 / 标题查看与「更多 → 查看」同源', () => {
  const fbRow = {
    id: 'fb-1',
    type_label: '分析错误',
    title: '分析结果与日志不符',
    question: '为什么分析结果和日志不符？',
    username: 'tester',
    session_title: '会话',
    status: 'pending',
    status_label: '待审核',
    created_at: null,
  }

  beforeEach(() => {
    currentRow = fbRow
    feedbackApi.listReviewItems.mockResolvedValue({ items: [fbRow], total: 1, type_options: [] })
    feedbackApi.listKnowledgePaths.mockResolvedValue({ tree: [] })
    feedbackApi.getReviewItem.mockResolvedValue({ id: 'fb-1', question: '详情' })
  })

  it('提问 / 标题列渲染成可点击元素', async () => {
    const wrapper = mountView(Audit)
    await flushPromises()
    const link = wrapper.find('.cell-link')
    expect(link.exists()).toBe(true)
    expect(link.text()).toContain('分析结果与日志不符')
  })

  it('点击文本走 openView，与菜单「查看」同一实现', async () => {
    const wrapper = mountView(Audit)
    await flushPromises()
    await wrapper.find('.cell-link').trigger('click')
    await flushPromises()
    expect(feedbackApi.getReviewItem).toHaveBeenCalledWith('fb-1')
  })
})

// ── 黄金集 ────────────────────────────────────────────────────────
describe('黄金集：三个页签的问题列点击查看', () => {
  const sample = {
    id: 11,
    question: 'L13 设备黑屏如何排查？',
    category: '显示异常',
    device_model: 'L13',
    expected_conclusion: 'answered',
    status: 'in_review',
    sample_version: 1,
    review_chain: ['developer', 'admin'],
    review_step: 0,
    next_reviewer: 'developer',
    created_at: '2026-12-03T02:00:00Z',
    updated_at: '2026-12-03T02:00:00Z',
  }

  beforeEach(() => {
    currentRow = sample
    qualityApi.listPendingSamples.mockResolvedValue(payload([sample]))
    qualityApi.listGoldenSamples.mockResolvedValue(payload([sample]))
    qualityApi.listSampleReviews.mockResolvedValue({ items: [] })
    qualityApi.getRetrievalTrace.mockResolvedValue({})
    qualityApi.getGoldenStats.mockResolvedValue(null)
    qualityApi.getRegressionGate.mockResolvedValue(null)
    qualityApi.getSampleSnapshot.mockResolvedValue(null)
  })

  it('问题列渲染成可点击元素，且四个页签的表格都覆盖到', async () => {
    const wrapper = mountView(Quality)
    await flushPromises()
    const links = wrapper.findAll('.cell-link')
    // 我创建 / 待我审核 / 待复核 / 全部样本 四个表格各一列
    expect(links.length).toBe(4)
    links.forEach(link => {
      expect(link.attributes('role')).toBe('button')
      expect(link.text()).toContain('L13 设备黑屏如何排查？')
    })
  })

  it('四个页签的点击都落到 openDetail（与「更多 → 详情」同一实现）', async () => {
    const wrapper = mountView(Quality)
    await flushPromises()
    const links = wrapper.findAll('.cell-link')
    expect(links.length).toBe(4)

    for (const link of links) {
      qualityApi.listSampleReviews.mockClear()
      await link.trigger('click')
      await flushPromises()
      expect(qualityApi.listSampleReviews).toHaveBeenCalledWith(11)
    }
  })
})
