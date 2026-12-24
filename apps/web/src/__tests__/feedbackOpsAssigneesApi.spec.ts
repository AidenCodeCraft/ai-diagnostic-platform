import { beforeEach, describe, expect, it, vi } from 'vitest'

const clientMock = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
}))
vi.mock('@/api/client', () => ({ default: clientMock }))

import { listFeedbackAssignees } from '@/api/feedbackOps'

describe('listFeedbackAssignees API 封装', () => {
  beforeEach(() => {
    clientMock.get.mockReset()
    clientMock.get.mockResolvedValue({ data: { items: [], total: 0 } })
  })

  it('按契约请求 /admin/feedbacks/assignees，并传递去空白的 query 与 limit', async () => {
    await listFeedbackAssignees('  engineer  ', 20)
    expect(clientMock.get).toHaveBeenCalledWith('/admin/feedbacks/assignees', {
      params: { query: 'engineer', limit: 20 },
    })
  })

  it('无关键字时只传 limit，不传空 query', async () => {
    await listFeedbackAssignees()
    expect(clientMock.get).toHaveBeenLastCalledWith('/admin/feedbacks/assignees', {
      params: { limit: 50 },
    })
    await listFeedbackAssignees('   ')
    expect(clientMock.get).toHaveBeenLastCalledWith('/admin/feedbacks/assignees', {
      params: { limit: 50 },
    })
  })
})
