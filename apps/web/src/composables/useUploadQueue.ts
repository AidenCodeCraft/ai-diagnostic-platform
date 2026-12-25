import { reactive } from 'vue'
import type { FileAttachment, ImageAttachment } from '@/components/chat/types'

export type QueueStatus = 'pending' | 'uploading' | 'verifying' | 'queued_parse' | 'analyzing' | 'failed' | 'completed'

export interface UploadQueueItem {
  id: string
  kind: 'file' | 'image'
  name: string
  size: number
  status: QueueStatus
  progress: number
  speedBps: number
  error?: string
  stage?: string
  retryCount: number
  nextRetryAt: number
  chatId?: number
  lowConfidence?: boolean
  updatedAt: number
}

interface RawRef { raw: any; kind: 'file' | 'image'; chatId?: number; queryText?: string; activeRun: boolean }
const STORAGE_KEY = 'dsh_upload_queue_v1'
const refs = new Map<string, RawRef>()
let lastProgress = new Map<string, { progress: number; at: number }>()
let retryHandler: ((id: string) => void) | null = null
let reselectHandler: ((request: UploadReselectRequest) => void | Promise<void>) | null = null
let tickTimer: ReturnType<typeof setInterval> | null = null
let countdownTimer: ReturnType<typeof setInterval> | null = null
let listenersBound = false
const pauseWaiters: Array<() => void> = []
const onlineWaiters: Array<() => void> = []

export const uploadQueueState = reactive({
  items: [] as UploadQueueItem[],
  paused: false,
  online: typeof navigator === 'undefined' ? true : navigator.onLine !== false,
  savedAt: 0,
  breakpointSaved: false,
})

function now() { return Date.now() }
function strip(item: UploadQueueItem): UploadQueueItem { return { ...item } }

function persist() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      items: uploadQueueState.items.map(strip), paused: uploadQueueState.paused, savedAt: uploadQueueState.savedAt,
    }))
  } catch { /* storage disabled or quota exceeded */ }
}
function restore() {
  if (uploadQueueState.items.length) return
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null')
    if (!raw || !Array.isArray(raw.items)) return
    uploadQueueState.items = raw.items.filter((x: any) => x && typeof x.id === 'string').map((x: any) => ({
      ...x,
      // 刷新后失去浏览器 File 句柄：进行中的条目必须提示重新选择，不能假装继续上传
      status: ['uploading', 'verifying', 'queued_parse', 'analyzing'].includes(x.status) ? 'failed' : x.status,
      error: ['uploading', 'verifying', 'queued_parse', 'analyzing'].includes(x.status) ? '页面刷新中断，进度元数据已保存，请重新选择文件继续' : x.error,
      speedBps: 0,
    }))
    uploadQueueState.savedAt = Number(raw.savedAt) || 0
  } catch { /* corrupted queue metadata */ }
}
restore()

function notifyPauseWaiters() {
  if (uploadQueueState.paused) return
  while (pauseWaiters.length) pauseWaiters.shift()?.()
}
function notifyOnlineWaiters() {
  if (!uploadQueueState.online) return
  while (onlineWaiters.length) onlineWaiters.shift()?.()
}
export function bindUploadQueueNetworkEvents(): void {
  if (listenersBound || typeof window === 'undefined') return
  listenersBound = true
  window.addEventListener('offline', () => { uploadQueueState.online = false; persist() })
  window.addEventListener('online', () => {
    uploadQueueState.online = true
    notifyOnlineWaiters()
    notifyPauseWaiters()
    // 离线失败的条目联网后可自动重试（由调用方注册的处理函数执行真实上传）
    for (const it of uploadQueueState.items) {
      if (it.status === 'failed' && it.nextRetryAt && !uploadQueueState.paused) {
        it.nextRetryAt = 0
        retryHandler?.(it.id)
      }
    }
    ensureTickers()
  })
}
export function unbindUploadQueueNetworkEvents(): void {
  // 事件使用一次性模块级监听；不随单个组件卸载移除，避免列表切换后丢失。只在应用销毁时停止 ticker。
  stopTickers()
}

export function registerUploadRetryHandler(handler: ((id: string) => void) | null): void { retryHandler = handler }

/**
 * 触发接线方注册的重试处理器（返回是否已交给接线方处理）。
 * 统一诊断中心内嵌上传队列时，ChatLayout 已注册真实的重试函数，可直接复用而无需新增事件接线。
 * 只有仍保留文件句柄的失败条目才会触发，避免把已完成/缺少句柄的条目误当重试。
 */
export function requestUploadRetry(id: string): boolean {
  const item = uploadQueueState.items.find(i => i.id === id)
  if (!item || item.status !== 'failed' || !getQueuedRaw(id)) return false
  if (!retryHandler) return false
  try {
    retryHandler(id)
    return true
  } catch {
    return false
  }
}

export interface UploadReselectRequest {
  id: string
  kind: 'file' | 'image'
  name: string
}
/**
 * 页面刷新后内存中的 File/Blob 句柄会丢失，已持久化的进度元数据不能直接续传。
 * 输入区接线方可注册此处理器来打开文件选择器（或监听 reselect 事件重新选择文件）。
 */
export function registerUploadReselectHandler(
  handler: ((request: UploadReselectRequest) => void | Promise<void>) | null,
): void { reselectHandler = handler }
/** 仅当当前条目确实缺少 File 句柄时触发重新选择；仍可重试的条目不会误触。 */
export function requestUploadReselect(id: string): boolean {
  const item = uploadQueueState.items.find(i => i.id === id)
  // 已完成条目的日志/文本已自动找回，不应被误当作缺少句柄再次选择文件。
  if (!item || item.status === 'completed' || getQueuedRaw(id)) return false
  const request: UploadReselectRequest = { id: item.id, kind: item.kind, name: item.name }
  if (!reselectHandler) return false
  try {
    const result = reselectHandler(request)
    if (result && typeof (result as Promise<void>).catch === 'function') {
      (result as Promise<void>).catch(() => { /* 文件选择由接线方处理，失败不影响队列状态 */ })
    }
    return true
  } catch {
    return false
  }
}

export function isUploadGateClosed(): boolean { return uploadQueueState.paused || !uploadQueueState.online }
/** 在文件开始、分片之间、分析开始前等待：支持暂停全部与断网恢复自动继续。 */
export function waitWhileUploadPaused(): Promise<void> {
  if (!uploadQueueState.paused && uploadQueueState.online) return Promise.resolve()
  return new Promise(resolve => {
    const check = () => {
      if (!uploadQueueState.paused && uploadQueueState.online) resolve()
      else if (uploadQueueState.paused) pauseWaiters.push(check)
      else onlineWaiters.push(check)
    }
    check()
  })
}
export function pauseUploadQueue(): void { uploadQueueState.paused = true; persist() }
export function resumeUploadQueue(): void {
  uploadQueueState.paused = false
  notifyPauseWaiters()
  persist()
}

function statusFromFile(fa: FileAttachment): QueueStatus {
  if (fa.status === 'pending') return 'pending'
  if (fa.status === 'uploading') return fa.progress >= 100 ? 'verifying' : 'uploading'
  if (fa.status === 'parsing') {
    if (fa.ingest?.failed) return 'failed'
    // 日志导入预处理完成即上传链路结束；真正的分析进度只由诊断任务中心展示。
    if (fa.ingest?.total && fa.ingest.done >= fa.ingest.total) return 'completed'
    return 'queued_parse'
  }
  if (fa.status === 'done') return 'completed'
  // 已上传且导入预处理完成后的失败属于真实分析任务失败（任务中心/对话消息会展示），
  // 本地上传队列不得把它重新标成“上传失败”，也不提供伪装的重传。
  if (fa.ingest && !fa.ingest.failed && fa.ingest.total && fa.ingest.done >= fa.ingest.total) return 'completed'
  return 'failed'
}
function statusLabelFromIngest(fa: FileAttachment): string {
  // 仅有阶段字符串时直接保留在进度字段旁（不捏造百分比）
  return fa.ingest?.stage ? `阶段：${fa.ingest.stage}` : ''
}
function ingestPercent(fa: FileAttachment): number {
  if (fa.status === 'parsing' && fa.ingest?.total) return Math.min(100, Math.round((fa.ingest.done / fa.ingest.total) * 100))
  return Math.max(0, Math.min(100, Math.round(Number(fa.progress) || 0)))
}

function upsertFromRaw(id: string, ref: RawRef): UploadQueueItem {
  const t = now()
  let next: UploadQueueItem
  if (ref.kind === 'file') {
    const fa = ref.raw as FileAttachment
    const status = statusFromFile(fa)
    const progress = ingestPercent(fa)
    const prevItem = uploadQueueState.items.find(i => i.id === id)
    const prevP = lastProgress.get(id)
    let speed = 0
    if (status === 'uploading' && prevP && t > prevP.at && progress > prevP.progress) {
      speed = Math.max(0, Math.round(((progress - prevP.progress) / 100) * (fa.file?.size || 0) / ((t - prevP.at) / 1000)))
    }
    if (status === 'uploading') lastProgress.set(id, { progress, at: t })
    const ingestStage = status === 'failed' ? statusLabelFromIngest(fa) : ''
    const parsingStage = fa.status === 'parsing' && !fa.ingest?.failed ? String(fa.ingest?.stage || '') : ''
    next = {
      id, kind: 'file', name: fa.name, size: fa.file?.size || 0,
      status, progress: status === 'completed' ? 100 : progress, speedBps: speed,
      error: status === 'completed' ? undefined : fa.error || ingestStage || (fa.ingest?.failed ? '预处理失败' : undefined),
      stage: status === 'completed' ? undefined : parsingStage || undefined,
      retryCount: prevItem?.retryCount || 0, nextRetryAt: prevItem?.nextRetryAt || 0,
      chatId: ref.chatId, updatedAt: t,
    }
  } else {
    const img = ref.raw as ImageAttachment
    const prevItem = uploadQueueState.items.find(i => i.id === id)
    const done = img.status === 'done'
    const text = String(img.text || '').trim()
    const low = done && text.length < 8
    next = {
      id, kind: 'image', name: img.name, size: img.file?.size || 0,
      status: img.status === 'uploading' ? 'uploading' : img.status === 'done' ? 'completed' : 'failed',
      progress: img.status === 'done' ? 100 : img.status === 'error' ? 0 : 35, speedBps: 0,
      error: img.error || (low ? '识别文本为空或很短，请校对' : undefined),
      retryCount: prevItem?.retryCount || 0, nextRetryAt: prevItem?.nextRetryAt || 0,
      chatId: ref.chatId, lowConfidence: low, updatedAt: t,
    }
  }
  const idx = uploadQueueState.items.findIndex(i => i.id === id)
  if (idx >= 0) uploadQueueState.items[idx] = next
  else uploadQueueState.items.push(next)
  return next
}

/** 将 ChatInputArea 现有 attachedFiles / attachedImages 的真实状态映射进队列并持久化。 */
export function syncUploadQueue(
  files: FileAttachment[], images: ImageAttachment[] = [], options: { chatId?: number; queryText?: string; prune?: boolean } = {},
): void {
  bindUploadQueueNetworkEvents()
  const currentIds = new Set<string>()
  for (const fa of files) {
    const id = `file:${fa.id}`
    currentIds.add(id)
    let ref = refs.get(id)
    if (!ref) { ref = { raw: fa, kind: 'file', chatId: options.chatId, queryText: options.queryText, activeRun: false }; refs.set(id, ref) }
    ref.raw = fa
    if (options.chatId) ref.chatId = options.chatId
    if (options.queryText !== undefined) ref.queryText = options.queryText
    upsertFromRaw(id, ref)
  }
  for (const img of images) {
    const id = `image:${img.id}`
    currentIds.add(id)
    let ref = refs.get(id)
    if (!ref) { ref = { raw: img, kind: 'image', chatId: options.chatId, activeRun: false }; refs.set(id, ref) }
    ref.raw = img
    if (options.chatId) ref.chatId = options.chatId
    upsertFromRaw(id, ref)
  }
  // 已从前端列表移除且未在运行的条目同步移除
  for (const item of [...uploadQueueState.items]) {
    const ref = refs.get(item.id)
    if (!currentIds.has(item.id) && !(ref?.activeRun)) {
      uploadQueueState.items = uploadQueueState.items.filter(i => i.id !== item.id)
      refs.delete(item.id)
    }
  }
  uploadQueueState.savedAt = now()
  persist()
  ensureTickers()
}

/** 发送时列表清空前调用：保留这些附件并继续跟踪 processFiles 里的真实进度。 */
export function detachUploadQueue(files: FileAttachment[], images: ImageAttachment[], chatId: number, queryText: string): void {
  bindUploadQueueNetworkEvents()
  for (const fa of files) {
    const id = `file:${fa.id}`
    const ref = refs.get(id) || { raw: fa, kind: 'file' as const, chatId, queryText, activeRun: true }
    ref.raw = fa; ref.chatId = chatId; ref.queryText = queryText; ref.activeRun = true
    refs.set(id, ref)
    upsertFromRaw(id, ref)
  }
  for (const img of images) {
    const id = `image:${img.id}`
    const ref = refs.get(id) || { raw: img, kind: 'image' as const, chatId, activeRun: true }
    ref.raw = img; ref.chatId = chatId; ref.activeRun = true
    refs.set(id, ref)
    upsertFromRaw(id, ref)
  }
  uploadQueueState.breakpointSaved = true
  uploadQueueState.savedAt = now()
  persist()
  ensureTickers()
}

/** processFiles 结束（成功/失败）后停止轮询该批对象并保留结果供用户查看/重试。 */
export function finishUploadQueueBatch(files: FileAttachment[]): void {
  for (const fa of files) {
    const id = `file:${fa.id}`
    const ref = refs.get(id)
    if (ref) { upsertFromRaw(id, ref); ref.activeRun = false }
  }
  ensureTickers()
  persist()
}
export function markQueueFailure(id: string, error: string, autoRetry = false): void {
  const idx = uploadQueueState.items.findIndex(i => i.id === id)
  if (idx < 0) return
  const item = uploadQueueState.items[idx]
  item.status = 'failed'
  item.error = error || '上传失败'
  item.speedBps = 0
  item.updatedAt = now()
  if (autoRetry) {
    item.retryCount += 1
    item.nextRetryAt = now() + 5000
    item.error = `${item.error}（第 ${item.retryCount} 次重试将在 5 秒后进行）`
  }
  persist()
  ensureTickers()
}
export function incrementQueueRetry(id: string): void {
  const item = uploadQueueState.items.find(i => i.id === id)
  if (!item) return
  item.retryCount += 1
  item.nextRetryAt = 0
  item.error = undefined
  item.speedBps = 0
  item.updatedAt = now()
  persist()
  ensureTickers()
}
export function getQueuedRaw(id: string): { raw: any; kind: 'file' | 'image'; chatId?: number; queryText?: string } | null {
  const ref = refs.get(id)
  return ref ? { raw: ref.raw, kind: ref.kind, chatId: ref.chatId, queryText: ref.queryText } : null
}
export function dismissQueueItem(id: string): void {
  const ref = refs.get(id)
  if (ref?.activeRun && ['uploading', 'verifying', 'queued_parse', 'analyzing'].includes(uploadQueueState.items.find(i => i.id === id)?.status || '')) return
  uploadQueueState.items = uploadQueueState.items.filter(i => i.id !== id)
  refs.delete(id)
  lastProgress.delete(id)
  persist()
}

function ensureTickers() {
  syncActiveRefs()
  const needsTick = [...refs.values()].some(r => r.activeRun)
  if (needsTick && tickTimer === null) {
    tickTimer = setInterval(() => { syncActiveRefs(); persist() }, 350)
  } else if (!needsTick && tickTimer !== null) {
    clearInterval(tickTimer); tickTimer = null
  }
  const hasCountdown = uploadQueueState.items.some(i => i.status === 'failed' && i.nextRetryAt > 0)
  if (hasCountdown && countdownTimer === null) {
    countdownTimer = setInterval(() => {
      let changed = false
      for (const item of uploadQueueState.items) {
        if (item.status === 'failed' && item.nextRetryAt && now() >= item.nextRetryAt) {
          item.nextRetryAt = 0; changed = true
          if (uploadQueueState.online && !uploadQueueState.paused) retryHandler?.(item.id)
        }
      }
      if (changed) persist()
    }, 1000)
  } else if (!hasCountdown && countdownTimer !== null) {
    clearInterval(countdownTimer); countdownTimer = null
  }
}
function syncActiveRefs() {
  for (const [id, ref] of refs) {
    if (ref.activeRun) upsertFromRaw(id, ref)
  }
}
export function stopTickers(): void {
  if (tickTimer !== null) { clearInterval(tickTimer); tickTimer = null }
  if (countdownTimer !== null) { clearInterval(countdownTimer); countdownTimer = null }
}
export function resetUploadQueueForTests(): void {
  stopTickers()
  uploadQueueState.items = []
  uploadQueueState.paused = false
  uploadQueueState.breakpointSaved = false
  uploadQueueState.savedAt = 0
  refs.clear()
  lastProgress = new Map()
  retryHandler = null
  reselectHandler = null
  pauseWaiters.length = 0
  onlineWaiters.length = 0
}
