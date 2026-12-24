import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const chatApiMock = vi.hoisted(() => ({
  initChunkedUpload: vi.fn(),
  uploadChunk: vi.fn(),
  completeChunkedUpload: vi.fn(),
  getLogByRequest: vi.fn(),
  runAnalysisAsync: vi.fn(),
}))

vi.mock('@/api/chat', () => ({ chatApi: chatApiMock }))

import {
  IMAGE_POLL_INTERVAL_MS,
  MOBILE_QUEUE_DB_NAME,
  MOBILE_QUEUE_LS_KEY,
  MOBILE_QUEUE_STORE,
  __resetMobileQueueForTests,
  enqueueMobileItem,
  getMobileItemBlob,
  initMobileQueue,
  mobileQueueState,
  retryDelayMs,
} from '@/api/mobileQueue'

// ---------------------------------------------------------------------------
// 测试辅助：浏览器能力桩
// ---------------------------------------------------------------------------

function setOnline(value: boolean): void {
  Object.defineProperty(window.navigator, 'onLine', { configurable: true, value })
}

function setToken(token = 'test-token'): void {
  sessionStorage.setItem('token', token)
}

/** 只实现 mobileQueue 用到的最小 fetch Response 形状，避免依赖环境全局 Response。 */
function jsonResponse(body: unknown, status = 200): any {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

function makeIdbRequest(exec: () => any): any {
  const request: any = {}
  queueMicrotask(() => {
    try {
      request.result = exec()
      request.onsuccess?.({ target: request })
    } catch (error) {
      request.error = error
      request.onerror?.({ target: request })
    }
  })
  return request
}

class FakeTransaction {
  oncomplete: (() => void) | null = null
  onerror: (() => void) | null = null
  onabort: (() => void) | null = null
  error: unknown = null

  constructor(private readonly store: Map<string, any>) {}

  objectStore() {
    const store = this.store
    const tx = this
    return {
      getAll: () => makeIdbRequest(() => Array.from(store.values())),
      put: (record: any) => {
        const request = makeIdbRequest(() => {
          store.set(record.id, record)
        })
        // idbPut 在 put() 返回后才同步挂上 tx.oncomplete；这里排到后续微任务再触发。
        queueMicrotask(() => tx.oncomplete?.())
        return request
      },
      delete: (key: string) => {
        const request = makeIdbRequest(() => {
          store.delete(key)
        })
        queueMicrotask(() => tx.oncomplete?.())
        return request
      },
    }
  }
}

class FakeDB {
  stores = new Map<string, Map<string, any>>()
  objectStoreNames = {
    contains: (name: string) => this.stores.has(name),
  }

  createObjectStore(name: string, _options?: { keyPath?: string }) {
    if (!this.stores.has(name)) this.stores.set(name, new Map())
    return {}
  }

  transaction(name: string) {
    const store = this.stores.get(name)
    if (!store) throw new Error(`Fake IndexedDB store not found: ${name}`)
    return new FakeTransaction(store)
  }
}

/** 安装一个最小可用的内存版 IndexedDB（open / createObjectStore / transaction / put / getAll / delete）。 */
function installFakeIndexedDb() {
  const databases = new Map<string, FakeDB>()
  const factory = {
    open(name: string) {
      const request: any = {}
      queueMicrotask(() => {
        try {
          let db = databases.get(name)
          const isNew = !db
          if (!db) {
            db = new FakeDB()
            databases.set(name, db)
          }
          request.result = db
          if (isNew) request.onupgradeneeded?.({ target: request })
          request.onsuccess?.({ target: request })
        } catch (error) {
          request.error = error
          request.onerror?.({ target: request })
        }
      })
      return request
    },
  }
  vi.stubGlobal('indexedDB', factory)
  return { databases, factory }
}

beforeEach(async () => {
  vi.clearAllMocks()
  chatApiMock.runAnalysisAsync.mockReset()
  vi.useRealTimers()
  sessionStorage.clear()
  localStorage.clear()
  setOnline(true)
  await __resetMobileQueueForTests()
})

afterEach(async () => {
  await __resetMobileQueueForTests()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  sessionStorage.clear()
  localStorage.clear()
  setOnline(true)
})

// ---------------------------------------------------------------------------
// 纯逻辑
// ---------------------------------------------------------------------------

describe('mobile image 纯逻辑', () => {
  it('capDimension 限制最大边 1600 且不放大小图', async () => {
    const { capDimension } = await import('@/mobile/image')
    expect(capDimension(4000, 3000)).toEqual({ width: 1600, height: 1200 })
    expect(capDimension(3000, 4000)).toEqual({ width: 1200, height: 1600 })
    expect(capDimension(1600, 900)).toEqual({ width: 1600, height: 900 })
    expect(capDimension(800, 600)).toEqual({ width: 800, height: 600 })
  })

  it('normalizeDragRect / unionNormalizedRects 处理反向拖拽、误触与多框合并', async () => {
    const { normalizeDragRect, unionNormalizedRects } = await import('@/mobile/image')
    expect(normalizeDragRect(100, 100, 100, 180, 1000, 1000)).toBeNull()
    expect(normalizeDragRect(100, 100, 102, 101, 1000, 1000)).toBeNull()

    const rect = normalizeDragRect(500, 400, 100, 100, 1000, 1000)
    expect(rect).not.toBeNull()
    expect(rect!.x).toBeCloseTo(0.1, 5)
    expect(rect!.y).toBeCloseTo(0.1, 5)
    expect(rect!.w).toBeCloseTo(0.4, 5)
    expect(rect!.h).toBeCloseTo(0.3, 5)

    const union = unionNormalizedRects([
      { x: 0.1, y: 0.2, w: 0.2, h: 0.1 },
      { x: 0.5, y: 0.4, w: 0.1, h: 0.3 },
    ])
    expect(union).not.toBeNull()
    expect(union!.x).toBeCloseTo(0.1, 5)
    expect(union!.y).toBeCloseTo(0.2, 5)
    expect(union!.w).toBeCloseTo(0.5, 5)
    expect(union!.h).toBeCloseTo(0.5, 5)
    expect(unionNormalizedRects([])).toBeNull()
  })

  it('retryDelayMs 指数退避且封顶 60 秒', () => {
    expect(retryDelayMs(1)).toBe(2000)
    expect(retryDelayMs(2)).toBe(4000)
    expect(retryDelayMs(3)).toBe(8000)
    expect(retryDelayMs(4)).toBe(16000)
    expect(retryDelayMs(5)).toBe(32000)
    expect(retryDelayMs(6)).toBe(60000)
    expect(retryDelayMs(50)).toBe(60000)
  })
})

// ---------------------------------------------------------------------------
// 离线持久化
// ---------------------------------------------------------------------------

describe('mobileQueue 离线持久化', () => {
  it('IndexedDB 保存压缩后的图片 Blob 与日志 File，刷新后恢复并保持 queued', async () => {
    installFakeIndexedDb()
    setOnline(false)
    setToken('tok-idb')
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await initMobileQueue()
    expect(mobileQueueState.storageMode).toBe('indexeddb')

    const logBlob = new Blob(['line-1\nline-2'], { type: 'text/plain' })
    const log = await enqueueMobileItem({
      kind: 'log',
      blob: logBlob,
      name: 'device.log',
      mime: 'text/plain',
      lastModified: 1700000000000,
    })
    const imageBlob = new Blob([new Uint8Array([1, 2, 3, 4])], { type: 'image/jpeg' })
    const image = await enqueueMobileItem({ kind: 'image', blob: imageBlob, name: 'screen.jpg', mime: 'image/jpeg' })

    expect(getMobileItemBlob(log.id)).toBe(logBlob)
    expect(getMobileItemBlob(image.id)).toBe(imageBlob)
    // 离线时不会触发上传
    expect(fetchMock).not.toHaveBeenCalled()

    // 模拟刷新：清空模块内存状态，但保留 IndexedDB 中的数据
    await __resetMobileQueueForTests()
    expect(getMobileItemBlob(log.id)).toBeUndefined()

    await initMobileQueue()
    expect(mobileQueueState.storageMode).toBe('indexeddb')
    expect(mobileQueueState.items).toHaveLength(2)
    const restoredLog = mobileQueueState.items.find((item) => item.id === log.id)!
    const restoredImage = mobileQueueState.items.find((item) => item.id === image.id)!
    expect(restoredLog.status).toBe('queued')
    expect(restoredLog.attempts).toBe(0)
    expect(restoredLog.nextAttemptAt).toBeNull()
    expect(getMobileItemBlob(restoredLog.id)).toBe(logBlob)
    expect(getMobileItemBlob(restoredImage.id)).toBe(imageBlob)
    expect(restoredImage.recognizePath).toBeNull()
    expect(mobileQueueState.online).toBe(false)
  })

  it('IndexedDB 不可用时降级为 localStorage 元数据，并明确提示刷新后文件需重新选择', async () => {
    vi.stubGlobal('indexedDB', undefined)
    setOnline(false)
    setToken('tok-fallback')
    await initMobileQueue()
    expect(mobileQueueState.storageMode).toBe('fallback')

    const logBlob = new Blob(['abc'], { type: 'text/plain' })
    const item = await enqueueMobileItem({ kind: 'log', blob: logBlob, name: 'a.log', mime: 'text/plain' })
    const saved = localStorage.getItem(MOBILE_QUEUE_LS_KEY)
    expect(saved).toBeTruthy()
    const raw = JSON.parse(saved || '[]')
    expect(raw).toHaveLength(1)
    expect(raw[0].id).toBe(item.id)
    expect(raw[0].status).toBe('queued')
    expect(raw[0].blob).toBeUndefined()

    // 模拟刷新：__reset 会清掉 localStorage，这里先保存原始持久化内容再放回
    await __resetMobileQueueForTests()
    localStorage.setItem(MOBILE_QUEUE_LS_KEY, saved as string)
    await initMobileQueue()

    expect(mobileQueueState.storageMode).toBe('fallback')
    const restored = mobileQueueState.items[0]
    expect(restored.id).toBe(item.id)
    expect(restored.status).toBe('failed')
    expect(restored.nextAttemptAt).toBeNull()
    expect(restored.error).toContain('本地文件未保存')
    expect(getMobileItemBlob(restored.id)).toBeUndefined()
  })
})

// ---------------------------------------------------------------------------
// 截图上传 + 轮询
// ---------------------------------------------------------------------------

describe('mobileQueue 截图上传', () => {
  it('POST /api/v1/chat/images 携带 Bearer token 与 multipart file，成功返回后记录 imageId 与识别文本', async () => {
    setToken('tok-img')
    setOnline(true)
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ id: 321, status: 'succeeded', text: 'E101: sensor timeout', recognize_path: '/tmp/rec.png' }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await initMobileQueue()
    const blob = new Blob([new Uint8Array([9, 8, 7])], { type: 'image/jpeg' })
    const item = await enqueueMobileItem({ kind: 'image', blob, name: 'screen.jpg', mime: 'image/jpeg' })

    await vi.waitFor(() => expect(item.status).toBe('recognized'))
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/v1/chat/images')
    expect(init.method).toBe('POST')
    expect(init.headers.Authorization).toBe('Bearer tok-img')
    expect(init.body).toBeInstanceOf(FormData)
    const uploaded = (init.body as FormData).get('file') as File
    expect(uploaded.name).toBe('screen.jpg')
    expect(uploaded.size).toBe(3)

    expect(item.remoteId).toBe(321)
    expect(item.text).toContain('E101')
    expect(item.recognizePath).toBe('/tmp/rec.png')
    expect(item.error).toBeNull()
    expect(getMobileItemBlob(item.id)).toBeUndefined()
  })

  it('识别中轮询 GET /api/v1/chat/images/{id} 直到 succeeded，且使用 no-store + Authorization', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    setToken('tok-poll')
    setOnline(true)
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ id: 88, status: 'recognizing' }))
      .mockResolvedValueOnce(jsonResponse({ id: 88, status: 'recognizing' }))
      .mockResolvedValueOnce(jsonResponse({ id: 88, status: 'succeeded', text: 'ERR-7 磁盘满', recognize_path: '/tmp/err.png' }))
    vi.stubGlobal('fetch', fetchMock)

    await initMobileQueue()
    const item = await enqueueMobileItem({ kind: 'image', blob: new Blob(['x'], { type: 'image/jpeg' }), name: 'poll.jpg', mime: 'image/jpeg' })
    await vi.advanceTimersByTimeAsync(0)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(item.status).toBe('uploading')
    expect(item.remoteId).toBe(88)

    await vi.advanceTimersByTimeAsync(IMAGE_POLL_INTERVAL_MS)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(item.status).toBe('uploading')

    await vi.advanceTimersByTimeAsync(IMAGE_POLL_INTERVAL_MS)
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(item.status).toBe('recognized')
    expect(item.text).toBe('ERR-7 磁盘满')
    expect(item.recognizePath).toBe('/tmp/err.png')

    const [getUrl, getInit] = fetchMock.mock.calls[1]
    expect(getUrl).toBe('/api/v1/chat/images/88')
    expect(getInit.headers.Authorization).toBe('Bearer tok-poll')
    expect(getInit.cache).toBe('no-store')
    expect(getInit.signal).toBeInstanceOf(AbortSignal)
  })

  it('服务端失败 status=failed 时展示 error_message，并清空 remoteId 以便手动重试重新上传', async () => {
    setToken('tok-fail')
    setOnline(true)
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ id: 50, status: 'failed', error_message: '未配置 OCR 凭据' }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await initMobileQueue()
    const item = await enqueueMobileItem({ kind: 'image', blob: new Blob(['x'], { type: 'image/jpeg' }), name: 'bad.jpg', mime: 'image/jpeg' })
    await vi.waitFor(() => expect(item.status).toBe('failed'))
    expect(item.error).toBe('未配置 OCR 凭据')
    expect(item.remoteId).toBeNull()
    expect(item.attempts).toBe(0)
    // 失败的压缩图仍保留在本地，可手动重试（或删除重选）
    expect(getMobileItemBlob(item.id)).toBeDefined()
  })

  it('可重试的 500 失败进入退避队列，约 2 秒后自动重试并成功', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    setToken('tok-retry')
    setOnline(true)
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: '服务器忙' }, 500))
      .mockResolvedValueOnce(jsonResponse({ id: 9, status: 'succeeded', text: 'recovered', recognize_path: null }))
    vi.stubGlobal('fetch', fetchMock)

    await initMobileQueue()
    const item = await enqueueMobileItem({ kind: 'image', blob: new Blob(['x'], { type: 'image/jpeg' }), name: 'retry.jpg', mime: 'image/jpeg' })
    await vi.advanceTimersByTimeAsync(0)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(item.status).toBe('queued')
    expect(item.attempts).toBe(1)
    expect(item.error).toContain('服务器忙')
    expect(item.error).toContain('自动重试')
    expect(item.nextAttemptAt).not.toBeNull()

    await vi.advanceTimersByTimeAsync(1999)
    expect(fetchMock).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(1)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(item.status).toBe('recognized')
    expect(item.remoteId).toBe(9)
    expect(item.attempts).toBe(0)
  })

  it('未登录时离线队列显示需要登录，且不发起任何上传请求', async () => {
    setOnline(false)
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await initMobileQueue()
    const item = await enqueueMobileItem({ kind: 'image', blob: new Blob(['x'], { type: 'image/jpeg' }), name: 'login.jpg', mime: 'image/jpeg' })
    expect(mobileQueueState.authBlocked).toBe(true)
    expect(item.status).toBe('queued')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('登录失效 401：停止自动重试并保留排队，重新登录联网后只再请求一次并成功', async () => {
    setToken('tok-expired')
    setOnline(true)
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: 'Not authenticated' }, 401))
      .mockResolvedValueOnce(jsonResponse({ id: 66, status: 'succeeded', text: '恢复后识别成功', recognize_path: null }))
    vi.stubGlobal('fetch', fetchMock)

    await initMobileQueue()
    const item = await enqueueMobileItem({ kind: 'image', blob: new Blob(['x'], { type: 'image/jpeg' }), name: 'expired.jpg', mime: 'image/jpeg' })
    await vi.waitFor(() => expect(mobileQueueState.authBlocked).toBe(true))
    await new Promise((resolve) => setTimeout(resolve, 20))

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(item.status).toBe('queued')
    expect(item.attempts).toBe(0)
    expect(item.error).toContain('登录已失效')
    expect(mobileQueueState.running).toBe(false)
    expect(getMobileItemBlob(item.id)).toBeDefined()

    setToken('tok-fresh')
    window.dispatchEvent(new Event('online'))
    await vi.waitFor(() => expect(item.status).toBe('recognized'))
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(mobileQueueState.authBlocked).toBe(false)
    expect(item.remoteId).toBe(66)
    expect(item.text).toBe('恢复后识别成功')
  })
})

// ---------------------------------------------------------------------------
// 日志分片上传 + 联网自动继续
// ---------------------------------------------------------------------------

describe('mobileQueue 日志分片上传', () => {
  it('离线入队不请求；联网事件后自动 init → 上传缺少分片 → complete，保存 logId/analysisId', async () => {
    setToken('tok-log')
    setOnline(false)
    chatApiMock.initChunkedUpload.mockResolvedValue({
      data: { upload_id: 'up-1', chunk_size: 4, total_chunks: 2, received: [] },
    })
    chatApiMock.uploadChunk.mockImplementation(
      async (_uploadId: string, _index: number, _chunk: Blob, onProgress?: (percent: number) => void) => {
        onProgress?.(50)
        return { data: { ok: true } }
      },
    )
    chatApiMock.completeChunkedUpload.mockResolvedValue({ data: { id: 501, analysis_id: 77 } })
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    await initMobileQueue()
    const blob = new Blob(['abcdef'], { type: 'text/plain' })
    const item = await enqueueMobileItem({
      kind: 'log',
      blob,
      name: 'device.log',
      mime: 'text/plain',
      lastModified: 1700000000000,
    })
    expect(item.status).toBe('queued')
    expect(chatApiMock.initChunkedUpload).not.toHaveBeenCalled()
    expect(fetchMock).not.toHaveBeenCalled()

    setOnline(true)
    window.dispatchEvent(new Event('online'))
    expect(mobileQueueState.online).toBe(true)
    await vi.waitFor(() => expect(item.status).toBe('recognized'))

    expect(chatApiMock.initChunkedUpload).toHaveBeenCalledTimes(1)
    const initArg = chatApiMock.initChunkedUpload.mock.calls[0][0]
    expect(initArg).toMatchObject({
      filename: 'device.log',
      size: 6,
      request_id: item.requestId,
      fingerprint: 'device.log:6:1700000000000',
    })
    expect(chatApiMock.uploadChunk).toHaveBeenCalledTimes(2)
    const [firstUploadId, firstIndex, firstChunk] = chatApiMock.uploadChunk.mock.calls[0]
    expect(firstUploadId).toBe('up-1')
    expect(firstIndex).toBe(0)
    expect(firstChunk.size).toBe(4)
    const [, secondIndex, secondChunk] = chatApiMock.uploadChunk.mock.calls[1]
    expect(secondIndex).toBe(1)
    expect(secondChunk.size).toBe(2)
    expect(chatApiMock.completeChunkedUpload).toHaveBeenCalledWith('up-1')

    expect(item.logId).toBe(501)
    expect(item.remoteId).toBe(501)
    expect(item.analysisId).toBe(77)
    expect(item.progress).toBe(100)
    expect(item.error).toBeNull()
    expect(getMobileItemBlob(item.id)).toBeUndefined()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('刷新后从 IndexedDB 恢复半途日志：跳过服务端已收分片、续传剩余分片并完成', async () => {
    const { databases } = installFakeIndexedDb()
    setToken('tok-resume')
    setOnline(true)
    const db = new FakeDB()
    databases.set(MOBILE_QUEUE_DB_NAME, db)
    db.createObjectStore(MOBILE_QUEUE_STORE, { keyPath: 'id' })
    const store = db.stores.get(MOBILE_QUEUE_STORE)!
    const blob = new Blob(['abcdef'], { type: 'text/plain' })
    store.set('seed-1', {
      id: 'seed-1',
      kind: 'log',
      name: 'resume.log',
      mime: 'text/plain',
      size: 6,
      createdAt: 1000,
      updatedAt: 1000,
      status: 'uploading',
      attempts: 0,
      nextAttemptAt: null,
      requestId: 'req-resume-1',
      fingerprint: 'resume.log:6:1700000000000',
      lastModified: 1700000000000,
      uploadId: 'up-resume',
      chunkSize: 4,
      totalChunks: 2,
      progress: 50,
      remoteId: null,
      logId: null,
      analysisId: null,
      error: null,
      blob,
    })

    chatApiMock.getLogByRequest.mockRejectedValue({ response: { status: 404 } })
    chatApiMock.initChunkedUpload.mockResolvedValue({
      data: { upload_id: 'up-resume', chunk_size: 4, total_chunks: 2, received: [0] },
    })
    chatApiMock.uploadChunk.mockImplementation(
      async (_uploadId: string, _index: number, _chunk: Blob, onProgress?: (percent: number) => void) => {
        onProgress?.(100)
        return { data: { ok: true } }
      },
    )
    // 真实 LogResponse 不含 analysis_id，必须走 runAnalysisAsync 创建分析任务。
    chatApiMock.completeChunkedUpload.mockResolvedValue({ data: { id: 901 } })
    chatApiMock.runAnalysisAsync.mockResolvedValue({ data: { id: 9101, status: 'pending' } })

    await initMobileQueue()
    await vi.waitFor(() => expect(mobileQueueState.items[0]?.status).toBe('recognized'))

    expect(mobileQueueState.items[0].id).toBe('seed-1')
    expect(mobileQueueState.items[0].attempts).toBe(0)
    expect(chatApiMock.getLogByRequest).toHaveBeenCalledWith('req-resume-1')
    expect(chatApiMock.initChunkedUpload).toHaveBeenCalledTimes(1)
    const initArg = chatApiMock.initChunkedUpload.mock.calls[0][0]
    expect(initArg.request_id).toBe('req-resume-1')
    expect(chatApiMock.uploadChunk).toHaveBeenCalledTimes(1)
    expect(chatApiMock.uploadChunk.mock.calls[0][0]).toBe('up-resume')
    expect(chatApiMock.uploadChunk.mock.calls[0][1]).toBe(1)
    expect(chatApiMock.uploadChunk.mock.calls[0][2].size).toBe(2)
    expect(chatApiMock.completeChunkedUpload).toHaveBeenCalledWith('up-resume')

    const item = mobileQueueState.items[0]
    expect(item.logId).toBe(901)
    expect(item.analysisId).toBe(9101)
    expect(item.progress).toBe(100)
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledWith(
      901,
      undefined,
      '移动现场日志分析',
      { requestId: 'req-resume-1:analysis' },
    )
    expect(getMobileItemBlob('seed-1')).toBeUndefined()
    const persisted = store.get('seed-1')
    expect(persisted.status).toBe('recognized')
    expect(persisted.blob).toBeUndefined()
  })

  it('complete 响应丢失后先按 request_id 幂等找回已上传日志，不重复分片', async () => {
    setToken('tok-find')
    setOnline(true)
    const db = new FakeDB()
    // 用与上面相同的数据库名塞入一条已有 uploadId 的排队日志
    const { databases } = installFakeIndexedDb()
    databases.set(MOBILE_QUEUE_DB_NAME, db)
    db.createObjectStore(MOBILE_QUEUE_STORE, { keyPath: 'id' })
    const store = db.stores.get(MOBILE_QUEUE_STORE)!
    store.set('seed-2', {
      id: 'seed-2',
      kind: 'log',
      name: 'recover.log',
      mime: 'text/plain',
      size: 6,
      createdAt: 1000,
      updatedAt: 1000,
      status: 'queued',
      attempts: 0,
      nextAttemptAt: 0,
      requestId: 'req-recover-2',
      uploadId: 'up-recover',
      chunkSize: 4,
      totalChunks: 2,
      progress: 99,
      remoteId: null,
      logId: null,
      analysisId: null,
      error: null,
      blob: new Blob(['abcdef'], { type: 'text/plain' }),
    })
    chatApiMock.getLogByRequest.mockResolvedValue({ data: { id: 902, analysis_id: 55 } })

    await initMobileQueue()
    await vi.waitFor(() => expect(mobileQueueState.items[0]?.status).toBe('recognized'))
    expect(chatApiMock.getLogByRequest).toHaveBeenCalledWith('req-recover-2')
    expect(chatApiMock.initChunkedUpload).not.toHaveBeenCalled()
    expect(chatApiMock.uploadChunk).not.toHaveBeenCalled()
    expect(chatApiMock.completeChunkedUpload).not.toHaveBeenCalled()
    expect(mobileQueueState.items[0].logId).toBe(902)
    expect(mobileQueueState.items[0].analysisId).toBe(55)
    // 旧字段已存在时保持兼容，不再额外创建分析任务。
    expect(chatApiMock.runAnalysisAsync).not.toHaveBeenCalled()
  })

  it('complete 成功但缺 analysis_id：真实调用 runAnalysisAsync，失败后同一幂等键重试且不重复上传分片', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    setToken('tok-analysis')
    setOnline(true)
    chatApiMock.initChunkedUpload.mockResolvedValue({
      data: { upload_id: 'up-analysis', chunk_size: 4, total_chunks: 1, received: [] },
    })
    chatApiMock.uploadChunk.mockResolvedValue({ data: { ok: true } })
    chatApiMock.completeChunkedUpload.mockResolvedValue({ data: { id: 503 } })
    chatApiMock.runAnalysisAsync
      .mockRejectedValueOnce({ response: { status: 503, data: { detail: '分析服务忙' } } })
      .mockResolvedValueOnce({ data: { id: 8801, status: 'pending' } })

    await initMobileQueue()
    const item = await enqueueMobileItem({
      kind: 'log',
      blob: new Blob(['abcd'], { type: 'text/plain' }),
      name: 'analysis.log',
      mime: 'text/plain',
      lastModified: 1700000000100,
    })
    await vi.advanceTimersByTimeAsync(0)

    // 日志已上传但分析任务创建失败：保留 logId、可重试，且不把条目误标为已识别。
    expect(item.status).toBe('queued')
    expect(item.attempts).toBe(1)
    expect(item.logId).toBe(503)
    expect(item.analysisId ?? null).toBeNull()
    expect(item.error).toContain('分析任务创建失败')
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledWith(
      503,
      undefined,
      '移动现场日志分析',
      { requestId: `${item.requestId}:analysis` },
    )
    expect(item.requestId.length + ':analysis'.length).toBeLessThanOrEqual(64)
    expect(chatApiMock.initChunkedUpload).toHaveBeenCalledTimes(1)
    expect(chatApiMock.uploadChunk).toHaveBeenCalledTimes(1)
    expect(chatApiMock.completeChunkedUpload).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(1999)
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)

    expect(item.status).toBe('recognized')
    expect(item.logId).toBe(503)
    expect(item.analysisId).toBe(8801)
    expect(item.attempts).toBe(0)
    expect(item.progress).toBe(100)
    expect(item.error).toBeNull()
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(2)
    expect(chatApiMock.runAnalysisAsync.mock.calls[0]).toEqual(chatApiMock.runAnalysisAsync.mock.calls[1])
    expect(chatApiMock.initChunkedUpload).toHaveBeenCalledTimes(1)
    expect(chatApiMock.uploadChunk).toHaveBeenCalledTimes(1)
    expect(chatApiMock.completeChunkedUpload).toHaveBeenCalledTimes(1)
    expect(getMobileItemBlob(item.id)).toBeUndefined()
  })

  it('按 request_id 恢复日志但缺 analysis_id：同样创建分析任务并写回 analysisId', async () => {
    setToken('tok-recover-analysis')
    setOnline(true)
    const db = new FakeDB()
    const { databases } = installFakeIndexedDb()
    databases.set(MOBILE_QUEUE_DB_NAME, db)
    db.createObjectStore(MOBILE_QUEUE_STORE, { keyPath: 'id' })
    const store = db.stores.get(MOBILE_QUEUE_STORE)!
    store.set('seed-3', {
      id: 'seed-3',
      kind: 'log',
      name: 'recover-analysis.log',
      mime: 'text/plain',
      size: 6,
      createdAt: 1000,
      updatedAt: 1000,
      status: 'queued',
      attempts: 0,
      nextAttemptAt: 0,
      requestId: 'req-recover-analysis-3',
      uploadId: 'up-recover-analysis',
      chunkSize: 4,
      totalChunks: 2,
      progress: 99,
      remoteId: null,
      logId: null,
      analysisId: null,
      error: null,
      blob: new Blob(['abcdef'], { type: 'text/plain' }),
    })
    chatApiMock.getLogByRequest.mockResolvedValue({ data: { id: 904 } })
    chatApiMock.runAnalysisAsync.mockResolvedValue({ data: { id: 8802, status: 'pending' } })

    await initMobileQueue()
    await vi.waitFor(() => expect(mobileQueueState.items[0]?.status).toBe('recognized'))

    const item = mobileQueueState.items[0]
    expect(chatApiMock.getLogByRequest).toHaveBeenCalledWith('req-recover-analysis-3')
    expect(chatApiMock.initChunkedUpload).not.toHaveBeenCalled()
    expect(chatApiMock.uploadChunk).not.toHaveBeenCalled()
    expect(chatApiMock.completeChunkedUpload).not.toHaveBeenCalled()
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledTimes(1)
    expect(chatApiMock.runAnalysisAsync).toHaveBeenCalledWith(
      904,
      undefined,
      '移动现场日志分析',
      { requestId: 'req-recover-analysis-3:analysis' },
    )
    expect(item.logId).toBe(904)
    expect(item.remoteId).toBe(904)
    expect(item.analysisId).toBe(8802)
    expect(item.progress).toBe(100)
    expect(getMobileItemBlob('seed-3')).toBeUndefined()
    expect(store.get('seed-3').blob).toBeUndefined()
  })
})
