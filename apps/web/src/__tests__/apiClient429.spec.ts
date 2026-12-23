import { beforeEach, describe, expect, it, vi } from 'vitest'

const mockLogger = vi.hoisted(() => ({
  debug: vi.fn(),
  info: vi.fn(),
  warn: vi.fn(),
  error: vi.fn(),
}))

vi.mock('@/logger', () => ({ getLogger: () => mockLogger }))

import client from '@/api/client'

describe('API client 429 处理', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('限流响应不记 WARN，避免触发远端日志上报的自激循环', async () => {
    const adapter = async (config: any) => {
      const error: any = new Error('Request failed with status code 429')
      error.config = config
      error.response = { status: 429, data: { detail: '请求过于频繁' }, headers: {}, config }
      throw error
    }

    await expect(
      client.get('/quality/golden-samples/pending', { adapter }),
    ).rejects.toMatchObject({ response: { status: 429 } })

    expect(mockLogger.warn).not.toHaveBeenCalled()
    expect(mockLogger.error).not.toHaveBeenCalled()
    expect(mockLogger.debug).toHaveBeenCalledWith(
      'Rate limited',
      'api',
      expect.objectContaining({ url: '/quality/golden-samples/pending', extra: { status: 429 } }),
    )
  })

  it('普通服务端错误仍记录 ERROR', async () => {
    const adapter = async (config: any) => {
      const error: any = new Error('Request failed with status code 500')
      error.config = config
      error.response = { status: 500, data: { detail: '后台错误' }, headers: {}, config }
      throw error
    }

    await expect(client.get('/quality/golden-samples', { adapter })).rejects.toBeTruthy()
    expect(mockLogger.error).toHaveBeenCalledWith(
      'API 500: 后台错误',
      'api',
      expect.objectContaining({ url: '/quality/golden-samples', extra: { status: 500, method: 'get' } }),
    )
  })
})
