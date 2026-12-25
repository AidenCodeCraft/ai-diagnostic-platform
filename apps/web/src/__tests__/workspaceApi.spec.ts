import { beforeEach, describe, expect, it, vi } from 'vitest'

const clientMock = vi.hoisted(() => ({
  get: vi.fn().mockResolvedValue({ data: {} }),
  post: vi.fn().mockResolvedValue({ data: {} }),
  patch: vi.fn().mockResolvedValue({ data: {} }),
  delete: vi.fn().mockResolvedValue({ data: {} }),
}))
vi.mock('@/api/client', () => ({ default: clientMock }))

import { workspaceApi } from '@/api/workspace'

describe('workspaceApi 使用统一鉴权 client 并遵守后端契约', () => {
  beforeEach(() => {
    clientMock.get.mockClear().mockResolvedValue({ data: {} })
    clientMock.post.mockClear().mockResolvedValue({ data: {} })
    clientMock.patch.mockClear().mockResolvedValue({ data: {} })
    clientMock.delete.mockClear().mockResolvedValue({ data: {} })
  })

  it('收藏：搜索过滤去掉空值，支持新增/局部更新/删除', async () => {
    await workspaceApi.listFavorites({ q: '上电', device_model: 'DT-100', fault_code: '', limit: 100, offset: 0 })
    expect(clientMock.get).toHaveBeenLastCalledWith('/workspace/favorites', {
      params: { q: '上电', device_model: 'DT-100', limit: 100, offset: 0 },
    })
    await workspaceApi.listFavorites()
    expect(clientMock.get).toHaveBeenLastCalledWith('/workspace/favorites', { params: {} })
    const input = { content: '完整回答', title: '排查思路', tags: ['电源'], note: '个人笔记' }
    await workspaceApi.createFavorite(input)
    expect(clientMock.post).toHaveBeenCalledWith('/workspace/favorites', input)
    await workspaceApi.updateFavorite(9, { title: '新标题', note: '' })
    expect(clientMock.patch).toHaveBeenCalledWith('/workspace/favorites/9', { title: '新标题', note: '' })
    await workspaceApi.deleteFavorite(9)
    expect(clientMock.delete).toHaveBeenCalledWith('/workspace/favorites/9')
  })

  it('诊断任务：仅列表/详情/已读标记/重试/取消；不提供创建任务接口，PATCH 只发送 is_read', async () => {
    expect((workspaceApi as any).createTask).toBeUndefined()
    await workspaceApi.listTasks({ status: 'failed', unread: true, limit: 50 })
    expect(clientMock.get).toHaveBeenLastCalledWith('/workspace/tasks', { params: { status: 'failed', unread: true, limit: 50 } })
    await workspaceApi.listTasks({ status: '' })
    expect(clientMock.get).toHaveBeenLastCalledWith('/workspace/tasks', { params: {} })
    await workspaceApi.getTask(7)
    expect(clientMock.get).toHaveBeenLastCalledWith('/workspace/tasks/7')

    await workspaceApi.updateTask(3, { is_read: false })
    expect(clientMock.patch).toHaveBeenLastCalledWith('/workspace/tasks/3', { is_read: false })
    // 即便调用方越权夹带状态/进度字段，客户端也只发送后端允许的 is_read。
    await (workspaceApi.updateTask as any)(3, {
      is_read: true, status: 'completed', progress: 100, result_summary: '保险丝熔断', error_message: 'x',
    })
    expect(clientMock.patch).toHaveBeenLastCalledWith('/workspace/tasks/3', { is_read: true })
    expect(clientMock.patch.mock.calls[clientMock.patch.mock.calls.length - 1][1]).toEqual({ is_read: true })
    expect(clientMock.post).not.toHaveBeenCalledWith('/workspace/tasks', expect.anything())

    await workspaceApi.retryTask(3)
    expect(clientMock.post).toHaveBeenCalledWith('/workspace/tasks/3/retry')
    await workspaceApi.cancelTask(4)
    expect(clientMock.post).toHaveBeenCalledWith('/workspace/tasks/4/cancel')
  })

  it('结论：GET 读取、POST 重新生成', async () => {
    await workspaceApi.getConclusion(7, 42)
    expect(clientMock.get).toHaveBeenCalledWith('/workspace/sessions/7/messages/42/conclusion')
    await workspaceApi.regenerateConclusion(7, 42)
    expect(clientMock.post).toHaveBeenCalledWith('/workspace/sessions/7/messages/42/conclusion')
  })

  it('快捷动作：动作名与可选问题进入请求体；证据按消息读取', async () => {
    await workspaceApi.runAction(7, 42, 'checklist', '无法上电')
    expect(clientMock.post).toHaveBeenCalledWith('/workspace/sessions/7/messages/42/actions', { action: 'checklist', question: '无法上电' })
    await workspaceApi.runAction(7, 42, 'customer_reply')
    expect(clientMock.post).toHaveBeenLastCalledWith('/workspace/sessions/7/messages/42/actions', { action: 'customer_reply' })
    await workspaceApi.getEvidence(7, 42)
    expect(clientMock.get).toHaveBeenCalledWith('/workspace/sessions/7/messages/42/evidence')
  })
})
