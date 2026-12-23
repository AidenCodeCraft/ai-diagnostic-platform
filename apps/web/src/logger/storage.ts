/**
 * 日志本地持久化存储
 *
 * 基于 IndexedDB 实现：
 * - 失败日志的本地缓存
 * - 网络恢复后的自动重传
 * - 过期日志自动清理
 */

import type { LogEntry } from './types'

// ── 常量 ─────────────────────────────────────────────────────

const DB_NAME = 'ai_diagnostic_logs'
const DB_VERSION = 1
const STORE_NAME = 'failed_logs'

type StoredLogEntry = LogEntry & { ownerId?: string }

/** 获取当前登录用户的日志归属键；未登录时返回 null。 */
export function getLogOwnerId(): string | null {
  try {
    const raw = sessionStorage.getItem('user')
    if (!raw) return null
    const parsed = JSON.parse(raw)
    return parsed?.id != null ? String(parsed.id) : (parsed?.username ? String(parsed.username) : null)
  } catch {
    return null
  }
}

function stripOwner(entry: StoredLogEntry): LogEntry {
  const { ownerId: _ownerId, ...log } = entry
  return log
}

// ── DB 初始化 ───────────────────────────────────────────────

function openDB(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION)

    request.onupgradeneeded = () => {
      const db = request.result
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        const store = db.createObjectStore(STORE_NAME, { keyPath: 'id' })
        store.createIndex('timestamp', 'timestamp', { unique: false })
      }
    }

    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

// ── 存储操作 ────────────────────────────────────────────────

/** 批量保存失败日志 */
export async function saveFailedLogs(entries: LogEntry[], ownerId = getLogOwnerId()): Promise<void> {
  if (!ownerId || entries.length === 0) return
  try {
    const db = await openDB()
    const tx = db.transaction(STORE_NAME, 'readwrite')
    const store = tx.objectStore(STORE_NAME)
    for (const entry of entries) {
      store.put({ ...entry, ownerId } satisfies StoredLogEntry)
    }
    return new Promise((resolve, reject) => {
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
    })
  } catch {
    // IndexedDB 不可用时静默失败（如隐私模式）
  }
}

/** 获取所有失败日志（按时间排序） */
export async function getFailedLogs(ownerId = getLogOwnerId()): Promise<LogEntry[]> {
  if (!ownerId) return []
  try {
    const db = await openDB()
    return new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, 'readonly')
      const store = tx.objectStore(STORE_NAME)
      const request = store.getAll()
      request.onsuccess = () => {
        const logs = (request.result as StoredLogEntry[])
          .filter((entry) => entry.ownerId === ownerId)
          .map(stripOwner)
        logs.sort((a, b) => a.timestamp - b.timestamp)
        resolve(logs)
      }
      request.onerror = () => reject(request.error)
    })
  } catch {
    return []
  }
}

/** 删除指定 ID 的日志 */
export async function removeFailedLogs(ids: string[], ownerId = getLogOwnerId()): Promise<void> {
  if (!ownerId || ids.length === 0) return
  try {
    const db = await openDB()
    const tx = db.transaction(STORE_NAME, 'readwrite')
    const store = tx.objectStore(STORE_NAME)
    const wanted = new Set(ids)
    const records = await new Promise<StoredLogEntry[]>((resolve, reject) => {
      const request = store.getAll()
      request.onsuccess = () => resolve(request.result as StoredLogEntry[])
      request.onerror = () => reject(request.error)
    })
    for (const record of records) {
      if (record.ownerId === ownerId && wanted.has(record.id)) {
        store.delete(record.id)
      }
    }
    return new Promise((resolve, reject) => {
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
    })
  } catch {
    // ignore
  }
}

/** 清理超过 maxDays 天的旧日志 */
export async function cleanExpiredLogs(maxDays: number, ownerId = getLogOwnerId()): Promise<void> {
  if (!ownerId) return
  try {
    const cutoff = Date.now() - maxDays * 24 * 60 * 60 * 1000
    const logs = await getFailedLogs(ownerId)
    const expired = logs.filter((l) => l.timestamp < cutoff)
    if (expired.length > 0) {
      await removeFailedLogs(expired.map((l) => l.id), ownerId)
    }
  } catch {
    // ignore
  }
}

/** 获取失败日志总数 */
export async function getFailedLogCount(ownerId = getLogOwnerId()): Promise<number> {
  if (!ownerId) return 0
  try {
    return (await getFailedLogs(ownerId)).length
  } catch {
    return 0
  }
}

/** 退出登录时删除指定用户尚未上报的本地日志，避免下一个账号继承。 */
export async function clearFailedLogs(ownerId = getLogOwnerId()): Promise<void> {
  if (!ownerId) return
  try {
    const db = await openDB()
    const ids = await getFailedLogs(ownerId)
    if (ids.length === 0) return
    const tx = db.transaction(STORE_NAME, 'readwrite')
    const store = tx.objectStore(STORE_NAME)
    const records = await new Promise<StoredLogEntry[]>((resolve, reject) => {
      const request = store.getAll()
      request.onsuccess = () => resolve(request.result as StoredLogEntry[])
      request.onerror = () => reject(request.error)
    })
    for (const record of records) {
      if (record.ownerId === ownerId) store.delete(record.id)
    }
    await new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve()
      tx.onerror = () => reject(tx.error)
    })
  } catch {
    // ignore
  }
}
