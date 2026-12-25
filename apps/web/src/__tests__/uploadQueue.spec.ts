import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FileAttachment, ImageAttachment } from '@/components/chat/types'
import {
  detachUploadQueue,
  dismissQueueItem,
  finishUploadQueueBatch,
  getQueuedRaw,
  incrementQueueRetry,
  isUploadGateClosed,
  markQueueFailure,
  pauseUploadQueue,
  registerUploadRetryHandler,
  resetUploadQueueForTests,
  resumeUploadQueue,
  stopTickers,
  syncUploadQueue,
  uploadQueueState,
  waitWhileUploadPaused,
} from '@/composables/useUploadQueue'

const file = (id: string, extra: Partial<FileAttachment> = {}): FileAttachment => ({
  id, name: `${id}.log`, status: 'pending', progress: 0,
  file: { name: `${id}.log`, size: 4000, type: 'text/plain' } as any,
  ...extra,
})
const image = (id: string, extra: Partial<ImageAttachment> = {}): ImageAttachment => ({
  id, name: `${id}.png`, status: 'uploading', previewUrl: 'blob:test-image',
  file: { name: `${id}.png`, size: 2048, type: 'image/png' } as any,
  ...extra,
})
function deferred<T = void>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  const promise = new Promise<T>(r => { resolve = r })
  return { promise, resolve }
}

beforeEach(() => {
  resetUploadQueueForTests()
  localStorage.clear()
})
afterEach(() => {
  resetUploadQueueForTests()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('TU-O2 上传队列：真实状态映射', () => {
  it('映射待上传/上传中/校验中/日志预处理/上传完成/失败/完成，并保留失败原因；上传完成不冒充分析进度', () => {
    syncUploadQueue([
      file('pending'),
      file('uploading', { status: 'uploading', progress: 45 }),
      file('verifying', { status: 'uploading', progress: 100 }),
      file('parse', { status: 'parsing', progress: 10, ingest: { total: 5, done: 2, stage: '解析中', failed: false } }),
      file('analyze', { status: 'parsing', progress: 100, ingest: { total: 5, done: 5, stage: '', failed: false } }),
      file('done', { status: 'done', progress: 100 }),
      file('fail', { status: 'error', progress: 30, error: '服务端拒绝了此文件' }),
      file('ingestFail', { status: 'parsing', ingest: { failed: true, stage: '日志预处理失败', done: 0, total: 1 } }),
    ], [
      image('imgUploading'),
      image('imgDone', { status: 'done', text: '已识别到完整的电压与保险丝日志内容' }),
      image('imgLow', { status: 'done', text: '短' }),
      image('imgError', { status: 'error', error: 'OCR 识别失败' }),
    ], { chatId: 12 })

    const byId = Object.fromEntries(uploadQueueState.items.map(i => [i.id, i]))
    expect(byId['file:pending'].status).toBe('pending')
    expect(byId['file:uploading']).toMatchObject({ status: 'uploading', progress: 45, speedBps: 0, chatId: 12 })
    expect(byId['file:verifying'].status).toBe('verifying')
    expect(byId['file:parse']).toMatchObject({ status: 'queued_parse', progress: 40, stage: '解析中' })
    expect(byId['file:parse'].error).toBeUndefined()
    expect(byId['file:analyze']).toMatchObject({ status: 'completed', progress: 100, error: undefined, stage: undefined })
    expect(byId['file:done']).toMatchObject({ status: 'completed', progress: 100 })
    expect(byId['file:fail']).toMatchObject({ status: 'failed', error: '服务端拒绝了此文件' })
    expect(byId['file:ingestFail']).toMatchObject({ status: 'failed', error: '阶段：日志预处理失败' })
    expect(byId['image:imgUploading']).toMatchObject({ status: 'uploading', progress: 35 })
    expect(byId['image:imgDone']).toMatchObject({ status: 'completed', progress: 100, lowConfidence: false })
    expect(byId['image:imgLow']).toMatchObject({ status: 'completed', lowConfidence: true, error: '识别文本为空或很短，请校对' })
    expect(byId['image:imgError']).toMatchObject({ status: 'failed', error: 'OCR 识别失败' })
    expect(uploadQueueState.items).toHaveLength(12)

    const stored = JSON.parse(localStorage.getItem('dsh_upload_queue_v1') || '{}')
    expect(stored.savedAt).toBeGreaterThan(0)
    expect(stored.items.map((i: any) => i.id)).toContain('file:uploading')
    expect(stored.paused).toBe(false)
  })

  it('同步移除已从前端删掉且不在运行的附件；脱离列表后保留引用供后续跟踪', () => {
    const a = file('a', { status: 'uploading', progress: 20 })
    const b = file('b')
    syncUploadQueue([a, b])
    expect(uploadQueueState.items.map(i => i.id)).toEqual(['file:a', 'file:b'])
    syncUploadQueue([a])
    expect(uploadQueueState.items.map(i => i.id)).toEqual(['file:a'])

    detachUploadQueue([a], [], 9, '设备无法上电')
    expect(uploadQueueState.items[0]).toMatchObject({ chatId: 9, status: 'uploading', progress: 20 })
    expect(uploadQueueState.breakpointSaved).toBe(true)
    expect(getQueuedRaw('file:a')).toMatchObject({ kind: 'file', chatId: 9, queryText: '设备无法上电' })
    expect(JSON.parse(localStorage.getItem('dsh_upload_queue_v1') || '{}').items[0].chatId).toBe(9)
    // 发送后列表被清空也不能丢掉运行中的任务
    syncUploadQueue([], [])
    expect(uploadQueueState.items.map(i => i.id)).toEqual(['file:a'])
  })

  it('按真实 FileAttachment 变更刷新阶段，并拒绝移除仍在运行的条目', () => {
    vi.useFakeTimers()
    const a = file('a', { status: 'uploading', progress: 10 })
    syncUploadQueue([a])
    detachUploadQueue([a], [], 5, '日志分析')
    expect(uploadQueueState.items[0].status).toBe('uploading')

    a.status = 'parsing'
    a.progress = 100
    a.ingest = { total: 4, done: 2, stage: '解析日志中', failed: false }
    vi.advanceTimersByTime(350)
    expect(uploadQueueState.items[0]).toMatchObject({ status: 'queued_parse', progress: 50, stage: '解析日志中' })
    expect(uploadQueueState.items[0].error).toBeUndefined()
    dismissQueueItem('file:a')
    expect(uploadQueueState.items).toHaveLength(1)

    a.ingest = { total: 4, done: 4, stage: '', failed: false }
    vi.advanceTimersByTime(350)
    expect(uploadQueueState.items[0]).toMatchObject({ status: 'completed', progress: 100 })
    a.status = 'done'
    finishUploadQueueBatch([a])
    expect(uploadQueueState.items[0]).toMatchObject({ status: 'completed', progress: 100, speedBps: 0 })
    dismissQueueItem('file:a')
    expect(uploadQueueState.items).toHaveLength(0)
    expect(getQueuedRaw('file:a')).toBeNull()
  })

  it('真实分析失败不会把已完成上传的条目改回上传失败，也没有伪重传；未完成导入的失败仍保留为上传失败', () => {
    const uploaded = file('uploaded', { status: 'parsing', ingest: { total: 3, done: 3, stage: '', failed: false } })
    const beforeIngest = file('beforeIngest', { status: 'parsing', ingest: { total: 3, done: 1, stage: '解析日志中', failed: false } })
    syncUploadQueue([uploaded, beforeIngest])
    detachUploadQueue([uploaded, beforeIngest], [], 7, '分析失败场景')
    expect(uploadQueueState.items.find(i => i.id === 'file:uploaded')?.status).toBe('completed')

    uploaded.status = 'error'
    uploaded.error = '分析失败：模型超时'
    beforeIngest.status = 'error'
    beforeIngest.error = '上传响应丢失'
    finishUploadQueueBatch([uploaded, beforeIngest])

    const doneItem = uploadQueueState.items.find(i => i.id === 'file:uploaded')!
    expect(doneItem).toMatchObject({ status: 'completed', progress: 100 })
    expect(doneItem.error).toBeUndefined()
    expect(doneItem.stage).toBeUndefined()
    expect(uploadQueueState.items.find(i => i.id === 'file:beforeIngest')).toMatchObject({
      status: 'failed', error: '上传响应丢失',
    })
  })

  it('上传速度按两次真实进度与时间差计算', () => {
    vi.useFakeTimers()
    vi.setSystemTime(100_000)
    const a = file('speed', { status: 'uploading', progress: 20, file: { name: 'speed.log', size: 4000, type: 'text/plain' } as any })
    syncUploadQueue([a])
    expect(uploadQueueState.items[0].speedBps).toBe(0)
    vi.advanceTimersByTime(1000)
    a.progress = 60
    syncUploadQueue([a])
    expect(uploadQueueState.items[0].speedBps).toBe(1600)
    // 暂停不会丢进度；完成时速度归零
    pauseUploadQueue()
    a.status = 'done'
    syncUploadQueue([a])
    expect(uploadQueueState.items[0]).toMatchObject({ status: 'completed', progress: 100, speedBps: 0 })
  })
})

describe('TU-O2 暂停/断网/重试与持久化', () => {
  it('暂停全部会真实阻塞上传闸门，恢复后放行', async () => {
    expect(isUploadGateClosed()).toBe(false)
    pauseUploadQueue()
    expect(uploadQueueState.paused).toBe(true)
    expect(isUploadGateClosed()).toBe(true)
    const gate = deferred<boolean>()
    const wait = waitWhileUploadPaused().then(() => gate.resolve(true))
    await Promise.resolve()
    expect(gate.promise).toBeDefined()
    let resolved = false
    void gate.promise.then(() => { resolved = true })
    await Promise.resolve()
    expect(resolved).toBe(false)
    resumeUploadQueue()
    await wait
    expect(resolved).toBe(true)
    expect(isUploadGateClosed()).toBe(false)
  })

  it('断网时显示离线并阻塞等待，恢复网络后自动放行', async () => {
    syncUploadQueue([file('net')])
    window.dispatchEvent(new Event('offline'))
    expect(uploadQueueState.online).toBe(false)
    expect(isUploadGateClosed()).toBe(true)
    let released = false
    const pending = waitWhileUploadPaused().then(() => { released = true })
    await Promise.resolve()
    expect(released).toBe(false)
    window.dispatchEvent(new Event('online'))
    await pending
    expect(uploadQueueState.online).toBe(true)
    expect(released).toBe(true)
  })

  it('失败重试计数与倒计时到点后触发注册的真实重试处理', () => {
    vi.useFakeTimers()
    vi.setSystemTime(200_000)
    const retry = vi.fn()
    registerUploadRetryHandler(retry)
    syncUploadQueue([file('retry'), file('manual')])
    markQueueFailure('file:retry', '网络中断', true)
    const failed = uploadQueueState.items.find(i => i.id === 'file:retry')!
    expect(failed).toMatchObject({ status: 'failed', retryCount: 1, nextRetryAt: 205_000, speedBps: 0 })
    expect(failed.error).toContain('第 1 次重试将在 5 秒后进行')

    // 暂停时倒计时结束不自动发起请求
    pauseUploadQueue()
    vi.advanceTimersByTime(5000)
    expect(failed.nextRetryAt).toBe(0)
    expect(retry).not.toHaveBeenCalled()
    resumeUploadQueue()
    expect(retry).not.toHaveBeenCalled()

    // 手动重试：清空错误与倒计时并累计计数
    markQueueFailure('file:manual', 'HTTP 500')
    incrementQueueRetry('file:manual')
    expect(uploadQueueState.items.find(i => i.id === 'file:manual')).toMatchObject({ status: 'failed', error: undefined, retryCount: 1, nextRetryAt: 0 })

    // 下一次自动重试在联网且未暂停时触发 handler
    markQueueFailure('file:retry', '仍失败', true)
    expect(uploadQueueState.items.find(i => i.id === 'file:retry')?.retryCount).toBe(2)
    vi.advanceTimersByTime(5000)
    expect(retry).toHaveBeenCalledWith('file:retry')
  })

  it('失败条目可在联网时由 online 事件自动重新入队重试', () => {
    const retry = vi.fn()
    registerUploadRetryHandler(retry)
    syncUploadQueue([file('offline-fail')])
    window.dispatchEvent(new Event('offline'))
    markQueueFailure('file:offline-fail', '断网保存失败', true)
    window.dispatchEvent(new Event('online'))
    expect(retry).toHaveBeenCalledWith('file:offline-fail')
    expect(uploadQueueState.online).toBe(true)
  })

  it('刷新后从 localStorage 恢复元数据；进行中的条目明确标记为页面刷新中断，不假称继续', async () => {
    localStorage.setItem('dsh_upload_queue_v1', JSON.stringify({
      savedAt: 123456,
      paused: true,
      items: [
        { id: 'file:a', kind: 'file', name: 'a.log', size: 10, status: 'queued_parse', progress: 70, speedBps: 9, retryCount: 2, nextRetryAt: 0, updatedAt: 1 },
        { id: 'file:b', kind: 'file', name: 'b.log', size: 10, status: 'pending', progress: 0, speedBps: 0, retryCount: 0, nextRetryAt: 0, updatedAt: 1 },
        { id: 'file:c', kind: 'file', name: 'c.log', size: 10, status: 'completed', progress: 100, speedBps: 0, retryCount: 0, nextRetryAt: 0, updatedAt: 1 },
        { id: 'file:d', kind: 'file', name: 'd.log', size: 10, status: 'failed', progress: 0, speedBps: 0, error: '校验失败', retryCount: 1, nextRetryAt: 0, updatedAt: 1 },
      ],
    }))
    resetUploadQueueForTests()
    vi.resetModules()
    const fresh = await import('@/composables/useUploadQueue')
    try {
      expect(fresh.uploadQueueState.paused).toBe(false)
      expect(fresh.uploadQueueState.savedAt).toBe(123456)
      const byId = Object.fromEntries(fresh.uploadQueueState.items.map(i => [i.id, i]))
      expect(byId['file:a']).toMatchObject({ status: 'failed', progress: 70, speedBps: 0, retryCount: 2 })
      expect(byId['file:a'].error).toContain('页面刷新中断')
      expect(byId['file:b'].status).toBe('pending')
      expect(byId['file:c'].status).toBe('completed')
      expect(byId['file:d']).toMatchObject({ status: 'failed', error: '校验失败', retryCount: 1 })
    } finally {
      fresh.stopTickers()
      fresh.resetUploadQueueForTests()
    }
  })

  it('stopTickers 后不再自动轮询更新或触发重试', () => {
    vi.useFakeTimers()
    const retry = vi.fn()
    registerUploadRetryHandler(retry)
    const a = file('stopped', { status: 'uploading', progress: 5 })
    syncUploadQueue([a])
    detachUploadQueue([a], [], 3, 'x')
    stopTickers()
    a.progress = 80
    vi.advanceTimersByTime(2000)
    expect(uploadQueueState.items[0].progress).toBe(5)
    expect(retry).not.toHaveBeenCalled()
    // 保证复位时不会再启动定时器
    resetUploadQueueForTests()
    vi.clearAllTimers()
  })
})
