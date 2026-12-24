import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const STORAGE_KEY = 'dsh_upload_queue_v1'
let mod: typeof import('@/composables/useUploadQueue') | null = null

async function loadFresh() {
  vi.resetModules()
  mod = await import('@/composables/useUploadQueue')
  return mod
}

function item(id: string, kind: 'file' | 'image', status: string, extra: Record<string, any> = {}) {
  return {
    id, kind, name: `${id}.log`, size: 100, status, progress: 0, speedBps: 0,
    retryCount: 0, nextRetryAt: 0, updatedAt: 1, ...extra,
  }
}

describe('上传队列刷新后的重新选择语义', () => {
  beforeEach(() => {
    localStorage.clear()
    mod = null
  })

  afterEach(() => {
    mod?.resetUploadQueueForTests()
    mod = null
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('刷新后进行中的分片元数据转为失败并提示重新选择，已完成条目自动找回且不承诺继续上传', async () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      savedAt: 777,
      items: [
        item('uploading', 'file', 'uploading', { progress: 42, speedBps: 999 }),
        item('queued', 'image', 'queued_parse', { progress: 100 }),
        item('analyzing', 'file', 'analyzing', { progress: 100 }),
        item('done', 'file', 'completed', { progress: 100 }),
        item('failed', 'file', 'failed', { progress: 10, error: '原有错误', retryCount: 2, speedBps: 5 }),
      ],
    }))
    const m = await loadFresh()
    expect(m.uploadQueueState.savedAt).toBe(777)
    for (const id of ['uploading', 'queued', 'analyzing']) {
      const entry = m.uploadQueueState.items.find(entry => entry.id === id)!
      expect(entry.status).toBe('failed')
      expect(entry.error).toContain('页面刷新中断')
      expect(entry.error).toContain('重新选择文件继续')
      expect(entry.speedBps).toBe(0)
      expect(m.getQueuedRaw(id)).toBeNull()
    }
    expect(m.uploadQueueState.items.find(entry => entry.id === 'uploading')!.progress).toBe(42)
    expect(m.uploadQueueState.items.find(entry => entry.id === 'done')!.status).toBe('completed')
    const oldFailed = m.uploadQueueState.items.find(entry => entry.id === 'failed')!
    expect(oldFailed.error).toBe('原有错误')
    expect(oldFailed.retryCount).toBe(2)
  })

  it('仅缺少 File 句柄的条目触发 reselect 处理器，且未注册/未知/已完成条目返回 false', async () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      savedAt: 1,
      items: [item('missing', 'file', 'uploading'), item('done', 'image', 'completed')],
    }))
    const m = await loadFresh()
    const handler = vi.fn()
    expect(m.requestUploadReselect('missing')).toBe(false)
    m.registerUploadReselectHandler(handler)
    expect(m.requestUploadReselect('missing')).toBe(true)
    expect(handler).toHaveBeenCalledWith({ id: 'missing', kind: 'file', name: 'missing.log' })
    expect(m.requestUploadReselect('done')).toBe(false)
    expect(m.requestUploadReselect('unknown')).toBe(false)
    expect(handler).toHaveBeenCalledTimes(1)

    // 处理器抛错或异步失败不应误报成功，也不产生未处理拒绝。
    m.registerUploadReselectHandler(() => { throw new Error('picker failed') })
    expect(m.requestUploadReselect('missing')).toBe(false)
    m.registerUploadReselectHandler(() => Promise.reject(new Error('async picker failed')))
    expect(m.requestUploadReselect('missing')).toBe(true)
    await Promise.resolve()
    m.registerUploadReselectHandler(null)
    expect(m.requestUploadReselect('missing')).toBe(false)
  })
})
