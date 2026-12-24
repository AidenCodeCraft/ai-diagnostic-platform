import { reactive } from 'vue'
import { chatApi } from '@/api/chat'

/**
 * 移动现场入口的离线队列。
 *
 * - 文件 Blob/File 存入 IndexedDB；IndexedDB 不可用时降级为 localStorage 元数据 + 内存 Blob，
 *   并在 UI 明确提示“刷新后需重新选择文件”。
 * - 上传通过现有 chatApi（日志分片 init/chunk/complete + request_id 幂等）与鉴权 fetch（截图）。
 * - 离线/失败自动指数退避重试，联网自动继续；刷新后从 IndexedDB 恢复并续传。
 */

export type MobileItemKind = 'image' | 'log'
export type MobileItemStatus = 'queued' | 'uploading' | 'recognized' | 'failed'
export type MobileStorageMode = 'unknown' | 'indexeddb' | 'fallback' | 'memory'

export interface MobileQueueItem {
  id: string
  kind: MobileItemKind
  name: string
  mime: string
  size: number
  createdAt: number
  updatedAt: number
  status: MobileItemStatus
  attempts: number
  nextAttemptAt: number | null
  requestId: string
  fingerprint?: string
  lastModified?: number
  /** 截图 image id 或日志 log id（识别成功/上传成功后写入） */
  remoteId?: number | null
  logId?: number | null
  analysisId?: number | null
  recognizePath?: string | null
  /** 原始 OCR 识别文本（AI/服务返回）。人工校对不会覆盖它，始终保留用于追溯 */
  text?: string
  /** 人工校对后的文本；null/undefined 表示尚未人工校对 */
  correctedText?: string | null
  /** 最近一次保存人工校对的时间（毫秒）；null/undefined 表示尚未人工校对 */
  proofreadAt?: number | null
  error?: string | null
  /** 仅日志分片上传使用：真实已确认分片进度 0-99；完成时 100 */
  progress?: number
  uploadId?: string
  chunkSize?: number
  totalChunks?: number
  recognizedAt?: number | null
}

export interface MobileQueueState {
  items: MobileQueueItem[]
  hydrated: boolean
  online: boolean
  storageMode: MobileStorageMode
  authBlocked: boolean
  running: boolean
}

type StoredMobileItem = MobileQueueItem & { blob?: Blob }

export const mobileQueueState = reactive<MobileQueueState>({
  items: [],
  hydrated: false,
  online: true,
  storageMode: 'unknown',
  authBlocked: false,
  running: false,
})

export const MOBILE_QUEUE_LS_KEY = 'dsh.mobileField.queue.v1'
export const MOBILE_QUEUE_DB_NAME = 'dsh-mobile-field'
export const MOBILE_QUEUE_STORE = 'items'
export const MAX_AUTO_ATTEMPTS = 5
export const IMAGE_POLL_INTERVAL_MS = 1500
export const IMAGE_POLL_TIMEOUT_MS = 180_000
const RETRY_BASE_MS = 2000
const RETRY_MAX_MS = 60_000
const DEFAULT_CHUNK_BYTES = 8 * 1024 * 1024

const blobs = new Map<string, Blob>()
let dbPromise: Promise<IDBDatabase> | null = null
let hydratePromise: Promise<void> | null = null
let listenersAttached = false
let retryTimer: ReturnType<typeof setTimeout> | null = null
let activeController: AbortController | null = null
let activeItemId: string | null = null
let kickRunning = false
let rerunRequested = false
let queueGeneration = 0

// ---------------------------------------------------------------------------
// 基础工具
// ---------------------------------------------------------------------------

function newId(): string {
  try {
    const c = globalThis.crypto as Crypto | undefined
    if (c?.randomUUID) return c.randomUUID()
  } catch { /* ignore */ }
  return `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

export function readMobileToken(): string | null {
  try {
    return sessionStorage.getItem('token')
  } catch {
    return null
  }
}

export function hasMobileAuthToken(): boolean {
  return !!readMobileToken()
}

export function isOnlineNow(): boolean {
  if (typeof navigator === 'undefined') return true
  return navigator.onLine !== false
}

export function retryDelayMs(attempts: number): number {
  const exponent = Math.max(0, Math.min(10, attempts - 1))
  return Math.min(RETRY_MAX_MS, RETRY_BASE_MS * Math.pow(2, exponent))
}

export function findMobileItem(id: string): MobileQueueItem | undefined {
  return mobileQueueState.items.find((item) => item.id === id)
}

export function getMobileItemBlob(id: string): Blob | undefined {
  return blobs.get(id)
}

export function stopMobileQueueListeners(): void {
  if (listenersAttached && typeof window !== 'undefined') {
    window.removeEventListener('online', handleOnline as EventListener)
    window.removeEventListener('offline', handleOffline as EventListener)
  }
  listenersAttached = false
  clearRetryTimer()
  if (activeController) {
    try { activeController.abort() } catch { /* ignore */ }
    activeController = null
  }
  activeItemId = null
}

// ---------------------------------------------------------------------------
// IndexedDB / localStorage 持久化
// ---------------------------------------------------------------------------

function hasIndexedDb(): boolean {
  return typeof indexedDB !== 'undefined' && indexedDB !== null
}

function openDb(): Promise<IDBDatabase> {
  if (!hasIndexedDb()) return Promise.reject(new Error('IndexedDB unavailable'))
  if (dbPromise) return dbPromise
  dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
    let settled = false
    let request: IDBOpenDBRequest
    try {
      request = indexedDB.open(MOBILE_QUEUE_DB_NAME, 1)
    } catch (error) {
      reject(error)
      return
    }
    request.onupgradeneeded = () => {
      const db = request.result
      if (!db.objectStoreNames.contains(MOBILE_QUEUE_STORE)) {
        db.createObjectStore(MOBILE_QUEUE_STORE, { keyPath: 'id' })
      }
    }
    request.onsuccess = () => {
      if (settled) return
      settled = true
      resolve(request.result)
    }
    request.onerror = () => {
      if (settled) return
      settled = true
      reject(request.error || new Error('IndexedDB open failed'))
    }
    request.onblocked = () => {
      if (settled) return
      settled = true
      reject(new Error('IndexedDB blocked'))
    }
  }).catch((error) => {
    dbPromise = null
    throw error
  })
  return dbPromise
}

function idbGetAll(): Promise<StoredMobileItem[]> {
  return openDb().then((db) => new Promise<StoredMobileItem[]>((resolve, reject) => {
    let request: IDBRequest
    try {
      request = db.transaction(MOBILE_QUEUE_STORE, 'readonly').objectStore(MOBILE_QUEUE_STORE).getAll()
    } catch (error) {
      reject(error)
      return
    }
    request.onsuccess = () => resolve((request.result || []) as StoredMobileItem[])
    request.onerror = () => reject(request.error || new Error('IndexedDB read failed'))
  }))
}

function idbPut(record: StoredMobileItem): Promise<void> {
  return openDb().then((db) => new Promise<void>((resolve, reject) => {
    let tx: IDBTransaction
    try {
      tx = db.transaction(MOBILE_QUEUE_STORE, 'readwrite')
      tx.objectStore(MOBILE_QUEUE_STORE).put(record)
    } catch (error) {
      reject(error)
      return
    }
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error || new Error('IndexedDB write failed'))
    tx.onabort = () => reject(tx.error || new Error('IndexedDB write aborted'))
  }))
}

function idbDelete(id: string): Promise<void> {
  return openDb().then((db) => new Promise<void>((resolve, reject) => {
    let tx: IDBTransaction
    try {
      tx = db.transaction(MOBILE_QUEUE_STORE, 'readwrite')
      tx.objectStore(MOBILE_QUEUE_STORE).delete(id)
    } catch (error) {
      reject(error)
      return
    }
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error || new Error('IndexedDB delete failed'))
    tx.onabort = () => reject(tx.error || new Error('IndexedDB delete aborted'))
  }))
}

function canUseLocalStorage(): boolean {
  if (typeof localStorage === 'undefined') return false
  try {
    const probe = '__dsh_mobile_probe__'
    localStorage.setItem(probe, '1')
    localStorage.removeItem(probe)
    return true
  } catch {
    return false
  }
}

function readLocalStorageRecords(): StoredMobileItem[] {
  if (typeof localStorage === 'undefined') return []
  try {
    const raw = localStorage.getItem(MOBILE_QUEUE_LS_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (Array.isArray(parsed)) return parsed as StoredMobileItem[]
    if (parsed && Array.isArray(parsed.items)) return parsed.items as StoredMobileItem[]
    return []
  } catch {
    return []
  }
}

function writeLocalStorageItems(): void {
  if (typeof localStorage === 'undefined') {
    mobileQueueState.storageMode = 'memory'
    return
  }
  try {
    localStorage.setItem(MOBILE_QUEUE_LS_KEY, JSON.stringify(mobileQueueState.items))
    if (mobileQueueState.storageMode === 'unknown') mobileQueueState.storageMode = 'fallback'
  } catch {
    mobileQueueState.storageMode = 'memory'
  }
}

function storedRecord(item: MobileQueueItem): StoredMobileItem {
  const record: StoredMobileItem = { ...item }
  const blob = blobs.get(item.id)
  if (blob) record.blob = blob
  else delete record.blob
  return record
}

async function persistAll(): Promise<void> {
  if (mobileQueueState.storageMode === 'indexeddb') {
    try {
      for (const item of mobileQueueState.items) await idbPut(storedRecord(item))
      return
    } catch {
      mobileQueueState.storageMode = canUseLocalStorage() ? 'fallback' : 'memory'
    }
  }
  if (mobileQueueState.storageMode === 'fallback') writeLocalStorageItems()
}

async function persistItem(id: string): Promise<void> {
  const item = findMobileItem(id)
  if (!item) return
  if (mobileQueueState.storageMode === 'indexeddb') {
    try {
      await idbPut(storedRecord(item))
      return
    } catch {
      mobileQueueState.storageMode = canUseLocalStorage() ? 'fallback' : 'memory'
    }
  }
  if (mobileQueueState.storageMode === 'fallback') writeLocalStorageItems()
}

function normalizeRestored(record: Partial<MobileQueueItem>): MobileQueueItem {
  const now = Date.now()
  const kind: MobileItemKind = record.kind === 'log' ? 'log' : 'image'
  const name = record.name || (kind === 'log' ? '现场日志.log' : '现场截图.jpg')
  const size = Number(record.size) || 0
  const id = String(record.id || newId())
  return {
    id,
    kind,
    name,
    mime: record.mime || (kind === 'image' ? 'image/jpeg' : 'application/octet-stream'),
    size,
    createdAt: Number(record.createdAt) || now,
    updatedAt: Number(record.updatedAt) || now,
    status: record.status === 'uploading' || record.status === 'recognized' || record.status === 'failed'
      ? record.status
      : 'queued',
    attempts: Number(record.attempts) || 0,
    nextAttemptAt: record.nextAttemptAt == null ? null : Number(record.nextAttemptAt),
    requestId: record.requestId || id,
    fingerprint: record.fingerprint,
    lastModified: record.lastModified,
    remoteId: record.remoteId == null ? null : Number(record.remoteId),
    logId: record.logId == null ? null : Number(record.logId),
    analysisId: record.analysisId == null ? null : Number(record.analysisId),
    recognizePath: record.recognizePath ?? null,
    text: record.text,
    correctedText: typeof record.correctedText === 'string' ? record.correctedText : null,
    proofreadAt: record.proofreadAt == null ? null : Number(record.proofreadAt) || null,
    error: record.error ?? null,
    progress: record.progress == null ? undefined : Number(record.progress),
    uploadId: record.uploadId,
    chunkSize: record.chunkSize,
    totalChunks: record.totalChunks,
    recognizedAt: record.recognizedAt == null ? null : Number(record.recognizedAt),
  }
}

async function hydrateMobileQueue(): Promise<void> {
  attachQueueListeners()
  mobileQueueState.online = isOnlineNow()

  let records: StoredMobileItem[] = []
  let mode: MobileStorageMode = 'memory'
  if (hasIndexedDb()) {
    try {
      records = await idbGetAll()
      mode = 'indexeddb'
    } catch {
      mode = canUseLocalStorage() ? 'fallback' : 'memory'
    }
  } else if (canUseLocalStorage()) {
    mode = 'fallback'
  }
  if (mode === 'fallback') records = readLocalStorageRecords()
  mobileQueueState.storageMode = mode

  const restored: MobileQueueItem[] = []
  let changed = false
  for (const raw of records) {
    if (!raw || typeof raw !== 'object' || !raw.id) continue
    const blob = raw.blob
    const { blob: _ignored, ...meta } = raw
    void _ignored
    const item = normalizeRestored(meta)
    if (typeof Blob !== 'undefined' && blob instanceof Blob) blobs.set(item.id, blob)
    // 上次页面关闭/刷新时正处于上传中的条目：恢复为排队，联网后自动继续。
    if (item.status === 'uploading') {
      item.status = 'queued'
      item.nextAttemptAt = 0
      item.error = null
      changed = true
    }
    const hasBlob = blobs.has(item.id)
    const canContinueWithoutBlob = item.kind === 'image' && item.remoteId != null && item.status !== 'recognized'
    if (!hasBlob && !canContinueWithoutBlob && item.status !== 'recognized') {
      if (item.status !== 'failed') changed = true
      item.status = 'failed'
      item.nextAttemptAt = null
      item.error = '本地文件未保存（当前浏览器不支持离线文件存储），请删除后重新选择文件'
    }
    restored.push(item)
  }
  restored.sort((a, b) => a.createdAt - b.createdAt)
  mobileQueueState.items.splice(0, mobileQueueState.items.length, ...restored)
  mobileQueueState.hydrated = true
  if (changed) await persistAll()

  if (restored.some((item) => item.status === 'queued')) {
    if (!hasMobileAuthToken()) mobileQueueState.authBlocked = true
    else if (isOnlineNow()) void kickMobileQueue()
  }
}

export function initMobileQueue(): Promise<void> {
  if (mobileQueueState.hydrated) return Promise.resolve()
  if (!hydratePromise) {
    hydratePromise = hydrateMobileQueue().catch((error) => {
      console.warn('[mobile-queue] 初始化离线队列失败，降级为内存队列：', error)
      mobileQueueState.storageMode = 'memory'
      mobileQueueState.hydrated = true
    })
  }
  return hydratePromise
}

// ---------------------------------------------------------------------------
// 网络事件 / 重试调度
// ---------------------------------------------------------------------------

function clearRetryTimer(): void {
  if (retryTimer !== null) {
    clearTimeout(retryTimer)
    retryTimer = null
  }
}

function scheduleRetry(delayMs: number): void {
  clearRetryTimer()
  retryTimer = setTimeout(() => {
    retryTimer = null
    void kickMobileQueue()
  }, Math.max(50, Math.round(delayMs)))
}

function attachQueueListeners(): void {
  if (listenersAttached || typeof window === 'undefined') return
  listenersAttached = true
  window.addEventListener('online', handleOnline)
  window.addEventListener('offline', handleOffline)
}

function handleOnline(): void {
  mobileQueueState.online = isOnlineNow()
  if (!mobileQueueState.online) return
  let changed = false
  for (const item of mobileQueueState.items) {
    if (item.status === 'queued' && (item.nextAttemptAt ?? 0) > Date.now()) {
      item.nextAttemptAt = 0
      item.updatedAt = Date.now()
      changed = true
    }
  }
  clearRetryTimer()
  void (changed ? persistAll() : Promise.resolve()).then(() => kickMobileQueue())
}

function handleOffline(): void {
  mobileQueueState.online = false
  clearRetryTimer()
  if (activeController) {
    try { activeController.abort() } catch { /* ignore */ }
  }
  for (const item of mobileQueueState.items) {
    if (item.status === 'uploading') {
      // 立即反馈，让用户知道进度已保存；上传协程捕获 abort 后也会补齐状态。
      item.error = '网络已断开，联网后自动继续'
    }
  }
}

// ---------------------------------------------------------------------------
// 上传错误模型
// ---------------------------------------------------------------------------

class MobileUploadError extends Error {
  status?: number
  retryable: boolean

  constructor(message: string, status?: number, retryable?: boolean) {
    super(message)
    this.name = 'MobileUploadError'
    this.status = status
    this.retryable = retryable ?? isRetryableStatus(status)
  }
}

function isRetryableStatus(status?: number): boolean {
  if (status == null || status === 0) return true
  return status === 408 || status === 425 || status === 429 || status >= 500
}

function isAbortError(error: unknown): boolean {
  return (error as any)?.name === 'AbortError'
}

function createAbortError(): Error {
  try {
    return new DOMException('上传已中断', 'AbortError')
  } catch {
    const error = new Error('上传已中断')
    error.name = 'AbortError'
    return error
  }
}

function errorDetailFrom(error: unknown): { status?: number; message: string } {
  const e = error as any
  const status = typeof e?.status === 'number' ? e.status : e?.response?.status
  let detail = e?.response?.data?.detail ?? e?.detail ?? e?.message
  if (typeof detail !== 'string' || !detail) detail = ''
  if (status === 401) detail = '登录已失效，请重新登录后自动继续'
  if (!detail && status) detail = `请求失败（HTTP ${status}）`
  if (!detail) detail = '网络连接失败'
  return { status, message: detail }
}

function toMobileError(error: unknown): MobileUploadError {
  if (error instanceof MobileUploadError) return error
  const { status, message } = errorDetailFrom(error)
  return new MobileUploadError(message, status, isRetryableStatus(status))
}

function abortableDelay(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    if (signal.aborted) {
      reject(createAbortError())
      return
    }
    const onAbort = () => {
      clearTimeout(timer)
      reject(createAbortError())
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

// ---------------------------------------------------------------------------
// 截图上传 + 状态查询
// ---------------------------------------------------------------------------

interface MobileImageResponse {
  id?: number
  status?: string
  recognize_path?: string | null
  text?: string
  text_preview?: string
  error_message?: string | null
}

async function parseFetchJson<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = ''
    try {
      const data = await resp.json()
      if (typeof data?.detail === 'string') detail = data.detail
      else if (Array.isArray(data?.detail)) detail = data.detail.map((d: any) => d?.msg || JSON.stringify(d)).join('；')
    } catch { /* ignore body parse error */ }
    if (resp.status === 401) detail = '登录已失效，请重新登录后自动继续'
    if (!detail) detail = resp.status >= 500 ? '服务暂时不可用' : `请求失败（HTTP ${resp.status}）`
    throw new MobileUploadError(`${detail}（HTTP ${resp.status}）`, resp.status, isRetryableStatus(resp.status))
  }
  try {
    return await resp.json() as T
  } catch {
    throw new MobileUploadError('服务器返回内容无法解析', undefined, true)
  }
}

function applyImageResult(item: MobileQueueItem, data: MobileImageResponse): boolean {
  if (data.status === 'succeeded') {
    item.status = 'recognized'
    item.remoteId = Number(data.id) || item.remoteId || null
    item.text = data.text || data.text_preview || ''
    item.recognizePath = data.recognize_path ?? null
    item.error = null
    item.attempts = 0
    item.nextAttemptAt = null
    item.recognizedAt = Date.now()
    item.updatedAt = Date.now()
    blobs.delete(item.id)
    return true
  }
  if (data.status === 'failed') {
    item.status = 'failed'
    item.error = data.error_message || '截图识别失败，请重试或重新拍摄'
    // 让手动重试重新上传，而不是反复查询一个已失败的 image id
    item.remoteId = null
    item.attempts = 0
    item.nextAttemptAt = null
    item.updatedAt = Date.now()
    return true
  }
  return false
}

async function pollImageResult(item: MobileQueueItem, token: string, signal: AbortSignal): Promise<void> {
  const deadline = Date.now() + IMAGE_POLL_TIMEOUT_MS
  while (!item.recognizedAt || item.status !== 'recognized') {
    if (signal.aborted) throw createAbortError()
    if (!isOnlineNow()) throw new MobileUploadError('网络已断开，联网后自动继续', undefined, true)
    if (Date.now() >= deadline) throw new MobileUploadError('识别等待超时，稍后自动继续查询', undefined, true)
    await abortableDelay(IMAGE_POLL_INTERVAL_MS, signal)
    const latest = findMobileItem(item.id)
    if (!latest || latest.status === 'recognized') return
    const resp = await fetch(`/api/v1/chat/images/${item.remoteId}`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      signal,
    })
    const data = await parseFetchJson<MobileImageResponse>(resp)
    if (applyImageResult(latest, data)) {
      await persistItem(latest.id)
      return
    }
  }
}

async function processImageItem(item: MobileQueueItem, blob: Blob | undefined, signal: AbortSignal): Promise<void> {
  const token = readMobileToken()
  if (!token) throw new MobileUploadError('请先登录后再上传', 401, false)

  if (item.remoteId == null) {
    if (!blob) throw new MobileUploadError('本地图片文件缺失，请重新选择', undefined, false)
    const form = new FormData()
    form.append('file', blob, item.name)
    let resp: Response
    try {
      resp = await fetch('/api/v1/chat/images', {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: form,
        signal,
      })
    } catch (error) {
      if (isAbortError(error)) throw error
      throw new MobileUploadError('网络连接失败', undefined, true)
    }
    const data = await parseFetchJson<MobileImageResponse>(resp)
    if (!data || !data.id) throw new MobileUploadError('上传成功但未返回截图编号', undefined, true)
    item.remoteId = Number(data.id)
    item.updatedAt = Date.now()
    await persistItem(item.id)
    if (applyImageResult(item, data)) {
      await persistItem(item.id)
      return
    }
  }
  await pollImageResult(item, token, signal)
}

// ---------------------------------------------------------------------------
// 日志分片上传（init -> 已收分片跳过 -> 缺块 PUT -> complete -> 创建分析任务）
// ---------------------------------------------------------------------------

function applyLogResult(item: MobileQueueItem, data: any): void {
  const logId = Number(data?.id)
  if (!logId) throw new MobileUploadError('日志上传完成但未返回日志编号', undefined, true)
  item.remoteId = logId
  item.logId = logId
  // 兼容仍返回 analysis_id 的响应；当前后端 LogResponse 没有该字段，缺失时由 ensureLogAnalysis 创建任务。
  const hinted = Number(data?.analysis_id)
  if (data?.analysis_id != null && Number.isFinite(hinted) && hinted > 0) {
    item.analysisId = hinted
  } else if (item.analysisId == null) {
    item.analysisId = null
  }
  item.error = null
  item.updatedAt = Date.now()
}

function finishLogItem(item: MobileQueueItem): void {
  item.status = 'recognized'
  item.error = null
  item.attempts = 0
  item.nextAttemptAt = null
  item.progress = 100
  item.recognizedAt = Date.now()
  item.updatedAt = Date.now()
  blobs.delete(item.id)
}

async function ensureLogAnalysis(item: MobileQueueItem, signal: AbortSignal): Promise<void> {
  if (item.analysisId != null) return
  const logId = Number(item.logId)
  if (!logId) throw new MobileUploadError('日志已上传，但缺少日志编号，无法创建分析任务', undefined, true)
  let resp: any
  try {
    resp = await chatApi.runAnalysisAsync(logId, undefined, '移动现场日志分析', {
      requestId: `${item.requestId}:analysis`,
    })
  } catch (error) {
    if (signal.aborted) throw createAbortError()
    const { status, message } = errorDetailFrom(error)
    if (status === 401) throw new MobileUploadError(message, 401, false)
    throw new MobileUploadError(`分析任务创建失败：${message}`, status, true)
  }
  if (signal.aborted) throw createAbortError()
  const analysisId = Number(resp?.data?.id)
  if (!Number.isFinite(analysisId) || analysisId <= 0) {
    throw new MobileUploadError('分析任务创建失败：未返回分析编号', undefined, true)
  }
  item.analysisId = analysisId
  item.updatedAt = Date.now()
  await persistItem(item.id)
}

async function processLogItem(item: MobileQueueItem, blob: Blob | undefined, signal: AbortSignal): Promise<void> {
  const token = readMobileToken()
  if (!token) throw new MobileUploadError('请先登录后再上传', 401, false)

  // 日志已落库但上一次分析任务创建失败/被中断：只补建分析，不重复上传与 complete。
  if (item.logId != null) {
    await ensureLogAnalysis(item, signal)
    finishLogItem(item)
    await persistItem(item.id)
    return
  }

  // 上一次 complete 可能已在服务端成功但响应丢失：先按幂等键找回日志。
  if (item.uploadId) {
    try {
      const recovered = await chatApi.getLogByRequest(item.requestId)
      if (recovered?.data?.id) {
        if (signal.aborted) throw createAbortError()
        applyLogResult(item, recovered.data)
        await persistItem(item.id)
        await ensureLogAnalysis(item, signal)
        finishLogItem(item)
        await persistItem(item.id)
        return
      }
    } catch (error) {
      const status = (error as any)?.response?.status
      if (status !== 404) throw toMobileError(error)
    }
  }
  if (signal.aborted) throw createAbortError()
  if (!blob) throw new MobileUploadError('本地日志文件缺失，请重新选择', undefined, false)

  const initResp = await chatApi.initChunkedUpload({
    filename: item.name,
    size: blob.size,
    description: '移动现场入口上传',
    fingerprint: item.fingerprint || `${item.name}:${blob.size}:${item.lastModified || 0}`,
    request_id: item.requestId,
  })
  if (signal.aborted) throw createAbortError()
  const initData = initResp?.data || {}
  const uploadId = String(initData.upload_id || '')
  if (!uploadId) throw new MobileUploadError('初始化分片上传失败：未返回 upload_id', undefined, true)
  const chunkSize = Number(initData.chunk_size) || DEFAULT_CHUNK_BYTES
  const total = Math.max(1, Number(initData.total_chunks) || Math.ceil(blob.size / chunkSize))
  const received = new Set<number>(
    (Array.isArray(initData.received) ? initData.received : [])
      .map((n: any) => Number(n))
      .filter((n: number) => Number.isInteger(n) && n >= 0 && n < total),
  )
  item.uploadId = uploadId
  item.chunkSize = chunkSize
  item.totalChunks = total
  item.progress = Math.min(99, Math.round((received.size / total) * 100))
  item.updatedAt = Date.now()
  await persistItem(item.id)

  for (let index = 0; index < total; index++) {
    if (received.has(index)) continue
    if (signal.aborted) throw createAbortError()
    if (!isOnlineNow()) throw new MobileUploadError('网络已断开，联网后自动继续', undefined, true)
    const start = index * chunkSize
    const end = Math.min(blob.size, start + chunkSize)
    if (end <= start) throw new MobileUploadError('日志文件内容不完整，请重新选择文件', undefined, false)
    const chunk = blob.slice(start, end)
    const completedBefore = received.size
    await chatApi.uploadChunk(uploadId, index, chunk, (percent) => {
      const live = findMobileItem(item.id)
      if (!live) return
      const p = Number(percent)
      if (!Number.isFinite(p)) return
      const clamped = Math.min(100, Math.max(0, p))
      live.progress = Math.min(99, Math.round(((completedBefore + clamped / 100) / total) * 100))
    })
    if (signal.aborted) throw createAbortError()
    received.add(index)
    item.progress = Math.min(99, Math.round((received.size / total) * 100))
    item.updatedAt = Date.now()
    await persistItem(item.id)
  }

  if (signal.aborted) throw createAbortError()
  if (!isOnlineNow()) throw new MobileUploadError('网络已断开，联网后自动继续', undefined, true)
  const done = await chatApi.completeChunkedUpload(uploadId)
  if (signal.aborted) throw createAbortError()
  applyLogResult(item, done?.data || {})
  // 日志已落库：先固化 logId，再创建分析任务；后续重试只补建分析。
  await persistItem(item.id)
  await ensureLogAnalysis(item, signal)
  finishLogItem(item)
  await persistItem(item.id)
}

// ---------------------------------------------------------------------------
// 调度与单条处理
// ---------------------------------------------------------------------------

function handleAttemptFailure(item: MobileQueueItem, error: MobileUploadError): void {
  item.updatedAt = Date.now()
  if (error.status === 401) {
    // 登录失效：保留在队列里，重新登录后自动继续。
    item.status = 'queued'
    item.error = error.message
    item.nextAttemptAt = 0
    mobileQueueState.authBlocked = true
    return
  }
  item.attempts = (item.attempts || 0) + 1
  if (error.status === 404 && item.kind === 'image') {
    // 远端 image 记录已不可查：下次手动重试重新上传
    item.remoteId = null
  }
  if (error.retryable) {
    if (item.attempts >= MAX_AUTO_ATTEMPTS) {
      item.status = 'failed'
      item.nextAttemptAt = null
      item.error = `${error.message}（已自动重试 ${item.attempts} 次，可手动重试）`
    } else {
      const delay = retryDelayMs(item.attempts)
      item.status = 'queued'
      item.nextAttemptAt = Date.now() + delay
      item.error = `${error.message}；约 ${Math.round(delay / 1000)} 秒后自动重试（第 ${item.attempts}/${MAX_AUTO_ATTEMPTS} 次）`
    }
  } else {
    item.status = 'failed'
    item.nextAttemptAt = null
    item.error = error.message
  }
}

async function processMobileItem(id: string, generation: number): Promise<void> {
  const item = findMobileItem(id)
  if (!item || item.status !== 'queued') return
  const blob = blobs.get(id)
  const canContinueWithoutBlob = (item.kind === 'image' && item.remoteId != null)
    || (item.kind === 'log' && item.logId != null)
  if (!blob && !canContinueWithoutBlob) {
    item.status = 'failed'
    item.nextAttemptAt = null
    item.error = '本地文件缺失，请删除后重新选择文件'
    item.updatedAt = Date.now()
    await persistItem(id)
    return
  }

  item.status = 'uploading'
  item.error = null
  item.nextAttemptAt = null
  item.updatedAt = Date.now()
  if (item.kind === 'log') item.progress = Number(item.progress) || 0
  await persistItem(id)

  const controller = new AbortController()
  activeController = controller
  activeItemId = id
  try {
    if (item.kind === 'image') await processImageItem(item, blob, controller.signal)
    else await processLogItem(item, blob, controller.signal)
  } catch (error) {
    const current = findMobileItem(id)
    if (!current || generation !== queueGeneration) return
    if (isAbortError(error) || controller.signal.aborted) {
      current.status = 'queued'
      current.error = isOnlineNow() ? null : '网络已断开，联网后自动继续'
      current.nextAttemptAt = 0
      current.updatedAt = Date.now()
      await persistItem(id)
    } else {
      const err = toMobileError(error)
      handleAttemptFailure(current, err)
      await persistItem(id)
    }
  } finally {
    if (activeController === controller) {
      activeController = null
      activeItemId = null
    }
  }
}

export async function kickMobileQueue(): Promise<void> {
  await initMobileQueue()
  const generation = queueGeneration
  if (kickRunning) {
    rerunRequested = true
    return
  }
  if (!isOnlineNow()) return
  if (!hasMobileAuthToken()) {
    if (mobileQueueState.items.some((item) => item.status === 'queued')) mobileQueueState.authBlocked = true
    return
  }
  mobileQueueState.authBlocked = false
  kickRunning = true
  mobileQueueState.running = true
  clearRetryTimer()
  let rerun = false
  try {
    while (generation === queueGeneration) {
      if (!isOnlineNow()) break
      if (!hasMobileAuthToken()) {
        mobileQueueState.authBlocked = true
        break
      }
      const now = Date.now()
      const queued = mobileQueueState.items
        .filter((item) => item.status === 'queued')
        .sort((a, b) => a.createdAt - b.createdAt)
      const ready = queued.find((item) => (item.nextAttemptAt ?? 0) <= now)
      if (!ready) {
        const future = queued
          .map((item) => item.nextAttemptAt)
          .filter((at): at is number => typeof at === 'number' && at > now)
        if (future.length) scheduleRetry(Math.min(...future) - now)
        break
      }
      await processMobileItem(ready.id, generation)
      // 401 时条目已回到 queued 等待重新登录；此时继续循环只会对过期 token 发起请求风暴。
      if (mobileQueueState.authBlocked) break
      if (!isOnlineNow()) break
    }
  } finally {
    if (generation === queueGeneration) {
      kickRunning = false
      mobileQueueState.running = false
      rerun = rerunRequested
      rerunRequested = false
      if (rerun && isOnlineNow() && hasMobileAuthToken()) void kickMobileQueue()
    }
  }
}

// ---------------------------------------------------------------------------
// 对外操作：入队 / 重试 / 删除 / 清空 / 导出
// ---------------------------------------------------------------------------

export interface EnqueueMobileInput {
  kind: MobileItemKind
  blob: Blob
  name: string
  mime?: string
  lastModified?: number
}

export async function enqueueMobileItem(input: EnqueueMobileInput): Promise<MobileQueueItem> {
  await initMobileQueue()
  if (!input.blob || input.blob.size <= 0) {
    throw new Error(input.kind === 'log' ? '日志文件为空，请重新选择' : '图片内容为空，请重新选择')
  }
  const now = Date.now()
  const id = newId()
  const name = input.name || (input.kind === 'log' ? `现场日志-${now}.log` : `现场截图-${now}.jpg`)
  const lastModified = input.lastModified ?? now
  const item: MobileQueueItem = {
    id,
    kind: input.kind,
    name,
    mime: input.mime || input.blob.type || (input.kind === 'image' ? 'image/jpeg' : 'application/octet-stream'),
    size: input.blob.size,
    createdAt: now,
    updatedAt: now,
    status: 'queued',
    attempts: 0,
    nextAttemptAt: null,
    requestId: newId(),
    lastModified,
    fingerprint: input.kind === 'log' ? `${name}:${input.blob.size}:${lastModified}` : undefined,
    remoteId: null,
    logId: null,
    analysisId: null,
    recognizePath: null,
    error: null,
    progress: input.kind === 'log' ? 0 : undefined,
    uploadId: undefined,
    chunkSize: undefined,
    totalChunks: undefined,
    recognizedAt: null,
  }
  blobs.set(id, input.blob)
  mobileQueueState.items.push(item)
  await persistItem(id)
  if (hasMobileAuthToken()) {
    if (isOnlineNow()) void kickMobileQueue()
  } else {
    mobileQueueState.authBlocked = true
  }
  return findMobileItem(id) || item
}

export async function retryMobileItem(id: string): Promise<void> {
  await initMobileQueue()
  const item = findMobileItem(id)
  if (!item || item.status === 'uploading') return
  if (!blobs.has(id) && !(item.kind === 'image' && item.remoteId != null)) {
    item.status = 'failed'
    item.nextAttemptAt = null
    item.error = '本地文件缺失，请删除后重新选择文件'
    item.updatedAt = Date.now()
    await persistItem(id)
    return
  }
  item.status = 'queued'
  item.attempts = 0
  item.nextAttemptAt = 0
  item.error = null
  item.updatedAt = Date.now()
  await persistItem(id)
  void kickMobileQueue()
}

export async function retryFailedMobileItems(): Promise<void> {
  await initMobileQueue()
  let changed = false
  for (const item of mobileQueueState.items) {
    if (item.status !== 'failed') continue
    if (!blobs.has(item.id) && !(item.kind === 'image' && item.remoteId != null)) continue
    item.status = 'queued'
    item.attempts = 0
    item.nextAttemptAt = 0
    item.error = null
    item.updatedAt = Date.now()
    changed = true
  }
  if (changed) {
    await persistAll()
    void kickMobileQueue()
  }
}

async function removeItems(ids: Set<string>): Promise<void> {
  if (!ids.size) return
  if (activeItemId && ids.has(activeItemId) && activeController) {
    try { activeController.abort() } catch { /* ignore */ }
  }
  let storageFailed = false
  if (mobileQueueState.storageMode === 'indexeddb') {
    for (const id of ids) {
      try {
        await idbDelete(id)
      } catch {
        storageFailed = true
      }
    }
  }
  for (const id of ids) {
    const index = mobileQueueState.items.findIndex((item) => item.id === id)
    if (index >= 0) mobileQueueState.items.splice(index, 1)
    blobs.delete(id)
  }
  if (storageFailed) mobileQueueState.storageMode = canUseLocalStorage() ? 'fallback' : 'memory'
  if (mobileQueueState.storageMode !== 'indexeddb') writeLocalStorageItems()
}

export async function removeMobileItem(id: string): Promise<void> {
  await initMobileQueue()
  await removeItems(new Set([id]))
}

export async function clearFinishedMobileItems(): Promise<void> {
  await initMobileQueue()
  const ids = new Set(mobileQueueState.items.filter((item) => item.status === 'recognized').map((item) => item.id))
  await removeItems(ids)
}

export async function clearAllMobileItems(): Promise<void> {
  await initMobileQueue()
  await removeItems(new Set(mobileQueueState.items.map((item) => item.id)))
}

// ---------------------------------------------------------------------------
// 完成项 OCR 人工校对：原始 OCR 保留在 text，校对结果写入 correctedText/proofreadAt 并持久化
// ---------------------------------------------------------------------------

/** 该完成项是否已人工校对（仅已识别的截图项） */
export function isMobileItemProofread(item: Pick<MobileQueueItem, 'kind' | 'status' | 'correctedText' | 'proofreadAt'>): boolean {
  return item.kind === 'image'
    && item.status === 'recognized'
    && item.proofreadAt != null
    && typeof item.correctedText === 'string'
}

/**
 * 用于“带着结果提问”/同一浏览器接力/跨设备交接的最终文本：
 * 已人工校对时用校对文本，否则用原始 OCR 文本。
 */
export function mobileItemFinalText(item: Pick<MobileQueueItem, 'kind' | 'status' | 'text' | 'correctedText' | 'proofreadAt'>): string {
  if (isMobileItemProofread(item)) return item.correctedText || ''
  return item.text || ''
}

/**
 * 保存人工校对文本（就地编辑后调用）。写入当前内存条目并通过 IndexedDB/回退存储持久化，
 * 刷新后由 normalizeRestored 恢复 correctedText/proofreadAt。原始 text 不被修改。
 */
export async function saveMobileItemProofread(id: string, correctedText: string): Promise<MobileQueueItem> {
  await initMobileQueue()
  const item = findMobileItem(id)
  if (!item) throw new Error('待校对的条目不存在或已被移除')
  if (item.kind !== 'image') throw new Error('仅截图识别结果支持文本校对')
  if (item.status !== 'recognized') throw new Error('识别完成后才能保存人工校对')
  const text = String(correctedText ?? '').replace(/\r\n/g, '\n')
  if (!text.trim()) throw new Error('校对文本不能为空')
  const now = Date.now()
  item.correctedText = text
  item.proofreadAt = now
  item.updatedAt = now
  await persistItem(id)
  return item
}

/** 导出队列元数据与识别结果（JSON 字符串）；不包含原始文件内容。 */
export function exportMobileQueueJson(): string {
  return JSON.stringify({
    version: 1,
    source: 'mobile-field',
    exportedAt: new Date().toISOString(),
    items: mobileQueueState.items.map((item) => ({
      ...item,
      hasLocalFile: blobs.has(item.id),
    })),
  }, null, 2)
}

/** 仅测试使用：释放全局监听与定时器，重置模块内存状态。 */
export async function __resetMobileQueueForTests(): Promise<void> {
  queueGeneration += 1
  stopMobileQueueListeners()
  if (activeController) {
    try { activeController.abort() } catch { /* ignore */ }
    activeController = null
  }
  activeItemId = null
  kickRunning = false
  rerunRequested = false
  hydratePromise = null
  dbPromise = null
  blobs.clear()
  mobileQueueState.items.splice(0, mobileQueueState.items.length)
  mobileQueueState.hydrated = false
  mobileQueueState.online = true
  mobileQueueState.storageMode = 'unknown'
  mobileQueueState.authBlocked = false
  mobileQueueState.running = false
  try {
    if (typeof localStorage !== 'undefined') localStorage.removeItem(MOBILE_QUEUE_LS_KEY)
  } catch { /* ignore */ }
}
