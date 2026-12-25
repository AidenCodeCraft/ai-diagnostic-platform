import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'

const feedbackApi = vi.hoisted(() => ({
  listReviewItems: vi.fn(),
  getReviewItem: vi.fn(),
  updateReviewItem: vi.fn(),
  listKnowledgePaths: vi.fn(),
  checkApproval: vi.fn(),
  approveReviewItem: vi.fn(),
  rejectReviewItem: vi.fn(),
  batchReviewItems: vi.fn(),
  getFeedbackStats: vi.fn(),
}))
const opsApi = vi.hoisted(() => ({
  getFeedbackClusters: vi.fn(),
  updateFeedbackWorkflow: vi.fn(),
  createGoldenSampleFromFeedback: vi.fn(),
  listFeedbackAssignees: vi.fn(),
}))
const knowledgeApi = vi.hoisted(() => ({
  getKnowledgeIndex: vi.fn(),
  retryKnowledgeIndex: vi.fn(),
}))
const routeState = vi.hoisted(() => ({
  path: '/admin/audit',
  query: {} as Record<string, any>,
}))
const routerPush = vi.hoisted(() => vi.fn())
const routerReplace = vi.hoisted(() => vi.fn())
const messages = vi.hoisted(() => ({
  success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn(),
}))

vi.mock('@/api/feedback', () => feedbackApi)
vi.mock('@/api/feedbackOps', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/feedbackOps')>()
  return { ...actual, ...opsApi }
})
vi.mock('@/api/knowledge', () => knowledgeApi)
vi.mock('element-plus', () => ({ ElMessage: messages }))
vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ push: routerPush, replace: routerReplace }),
}))

import Audit from '@/views/admin/Audit.vue'
import Stats from '@/views/admin/Stats.vue'

let wrappers: VueWrapper[] = []

function mountAudit() {
  const wrapper = shallowMount(Audit, {
    global: {
      stubs: {
        Stats: { name: 'Stats', template: '<div class="stats-stub" />' },
        'el-table': { props: ['data'], template: '<div><slot /></div>' },
        'el-table-column': { template: '<div><slot :row="{}" /></div>' },
        'el-drawer': true,
        'el-dialog': true,
        'el-form': true,
        'el-form-item': true,
        'el-tree': true,
        'el-input': true,
        'el-select': true,
        'el-option': true,
        'el-button': true,
        'el-tag': true,
        'el-pagination': true,
        'el-dropdown': true,
        'el-dropdown-menu': true,
        'el-dropdown-item': true,
        AdminDetailDrawer: true,
        FeedbackAssigneeSelect: true,
      },
      directives: { loading: () => {} },
    },
  })
  wrappers.push(wrapper)
  return wrapper
}

beforeEach(() => {
  routeState.path = '/admin/audit'
  routeState.query = {}
  feedbackApi.listReviewItems.mockResolvedValue({ items: [], total: 0, type_options: [] })
  feedbackApi.listKnowledgePaths.mockResolvedValue({ tree: [] })
  opsApi.getFeedbackClusters.mockResolvedValue({ summary: {}, clusters: [] })
  feedbackApi.getFeedbackStats.mockResolvedValue({})
  routerReplace.mockClear()
  routerPush.mockClear()
})

afterEach(() => {
  while (wrappers.length) wrappers.pop()?.unmount()
  vi.clearAllMocks()
})

describe('用户反馈页内聚合理念', () => {
  it('提供反馈处置与用户满意度两个同屏入口，默认只显示反馈处置，不加载统计组件', async () => {
    const wrapper = mountAudit()
    await flushPromises()

    const buttons = wrapper.findAll('.feedback-view-tab')
    expect(buttons.map(button => button.text())).toEqual(['反馈处置', '用户满意度'])
    expect(buttons[0].attributes('aria-selected')).toBe('true')
    expect(wrapper.find('.stats-stub').exists()).toBe(false)
    expect(wrapper.find('.feedback-review-view').exists()).toBe(true)
    expect(feedbackApi.listReviewItems).toHaveBeenCalled()
  })

  it('点击用户满意度时切换视图并同步 URL query，切回时恢复反馈处置', async () => {
    const wrapper = mountAudit()
    await flushPromises()

    await wrapper.findAll('.feedback-view-tab')[1].trigger('click')
    await nextTick()
    expect(wrapper.find('.stats-stub').exists()).toBe(true)
    expect(wrapper.find('.feedback-review-view').attributes('style')).toContain('display: none')
    expect(wrapper.findAll('.feedback-view-tab')[1].attributes('aria-selected')).toBe('true')
    expect(routerReplace).toHaveBeenLastCalledWith({
      path: '/admin/audit',
      query: { tab: 'satisfaction' },
    })

    await wrapper.findAll('.feedback-view-tab')[0].trigger('click')
    await nextTick()
    expect(wrapper.find('.stats-stub').exists()).toBe(false)
    expect(wrapper.find('.feedback-review-view').attributes('style') || '').not.toContain('display: none')
    expect(routerReplace).toHaveBeenLastCalledWith({ path: '/admin/audit', query: {} })
  })

  it('?tab=satisfaction 直接打开用户满意度；保留原 query 并在切回时只移除 tab', async () => {
    routeState.query = { tab: 'satisfaction', feedback_id: '42' }
    const wrapper = mountAudit()
    await flushPromises()

    expect(wrapper.find('.stats-stub').exists()).toBe(true)
    expect(wrapper.find('.feedback-review-view').attributes('style')).toContain('display: none')
    expect(wrapper.findAll('.feedback-view-tab')[1].attributes('aria-selected')).toBe('true')

    await wrapper.findAll('.feedback-view-tab')[0].trigger('click')
    await nextTick()
    expect(routerReplace).toHaveBeenLastCalledWith({
      path: '/admin/audit',
      query: { feedback_id: '42' },
    })
  })

  it('用户满意度直接复用 Stats.vue，不在反馈页复制统计实现', async () => {
    const { readFileSync } = await import('node:fs')
    const { resolve } = await import('node:path')
    const source = readFileSync(resolve(process.cwd(), 'src/views/admin/Audit.vue'), 'utf-8')
    expect(source).toContain("import Stats from './Stats.vue'")
    expect(source).toContain('<Stats v-if="activeView === \'satisfaction\'" embedded />')
    expect(source).not.toContain('getFeedbackStats(')
    expect(Stats).toBeTruthy()
  })
})
