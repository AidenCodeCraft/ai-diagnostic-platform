import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { RemoteTransport } from '@/logger/transport'
import { LogLevel, type LogEntry } from '@/logger/types'

const entry: LogEntry = {
  id: '1',
  timestamp: Date.now(),
  level: LogLevel.ERROR,
  category: 'system',
  message: 'boom',
}

describe('RemoteTransport 鉴权', () => {
  beforeEach(() => {
    sessionStorage.clear()
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true }))
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('未登录时不发请求，避免登录页 401', async () => {
    const transport = new RemoteTransport('/api/v1/client-logs/batch')
    const ok = await transport.sendBatch([entry])
    expect(ok).toBe(true)
    expect(fetch).not.toHaveBeenCalled()
  })

  it('已登录时携带 Bearer token', async () => {
    sessionStorage.setItem('token', 't-123')
    const transport = new RemoteTransport('/api/v1/client-logs/batch')
    await transport.sendBatch([entry])

    expect(fetch).toHaveBeenCalledTimes(1)
    const init = (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0][1]
    expect(init.headers.Authorization).toBe('Bearer t-123')
  })
})
