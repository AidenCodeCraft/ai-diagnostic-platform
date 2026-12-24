import client from './client'

/**
 * 动态上传限额（GET /config/upload-policy，公开配置）。
 *
 * 服务端是唯一来源：ChatLayout 挂载时拉取，并在 `upload-policy-updated`
 * 事件后重新拉取。这里的 DEFAULT_UPLOAD_POLICY 只是「请求尚未返回 / 请求失败」
 * 时的保守兜底，不代表服务端当前配置，界面也不能把它标成服务端当前值。
 */
export interface UploadPolicy {
  max_upload_mb: number
  max_upload_bytes: number
  max_image_size_mb: number
  max_image_bytes: number
  max_chat_images: number
  max_chunk_size_mb: number
  max_chunk_size_bytes: number
  accepted_chat_extensions: string[]
  accepted_screenshot_types: string[]
}

const MiB = 1024 * 1024
const FALLBACK_UPLOAD_MB = 200
const FALLBACK_CHUNK_MB = 8

export const FALLBACK_UPLOAD_POLICY: UploadPolicy = {
  max_upload_mb: FALLBACK_UPLOAD_MB,
  max_upload_bytes: FALLBACK_UPLOAD_MB * MiB,
  max_image_size_mb: FALLBACK_UPLOAD_MB,
  max_image_bytes: FALLBACK_UPLOAD_MB * MiB,
  max_chat_images: 5,
  max_chunk_size_mb: FALLBACK_CHUNK_MB,
  max_chunk_size_bytes: FALLBACK_CHUNK_MB * MiB,
  accepted_chat_extensions: ['.log', '.txt', '.zip', '.md'],
  accepted_screenshot_types: ['image/png', 'image/jpeg', 'image/webp'],
}

export function fallbackUploadPolicy(): UploadPolicy {
  return {
    ...FALLBACK_UPLOAD_POLICY,
    accepted_chat_extensions: [...FALLBACK_UPLOAD_POLICY.accepted_chat_extensions],
    accepted_screenshot_types: [...FALLBACK_UPLOAD_POLICY.accepted_screenshot_types],
  }
}

function positiveNumber(value: unknown, fallback: number): number {
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? n : fallback
}

function nonNegativeInteger(value: unknown, fallback: number): number {
  const n = Number(value)
  return Number.isInteger(n) && n >= 0 ? n : fallback
}

function stringList(value: unknown, fallback: string[]): string[] {
  if (!Array.isArray(value)) return [...fallback]
  const list = value.filter((v): v is string => typeof v === 'string' && !!v.trim())
  return list.length ? list.map(v => v.trim()) : [...fallback]
}

/** 把服务端返回归一为完整策略；缺字段/脏字段用保守兜底补齐 */
export function normalizeUploadPolicy(raw: any): UploadPolicy {
  const maxUploadMb = positiveNumber(raw?.max_upload_mb, FALLBACK_UPLOAD_MB)
  const maxUploadBytes = positiveNumber(raw?.max_upload_bytes, maxUploadMb * MiB)
  const maxImageMb = positiveNumber(raw?.max_image_size_mb, maxUploadBytes / MiB)
  const maxImageBytes = positiveNumber(raw?.max_image_bytes, maxImageMb * MiB)
  const maxChunkMb = positiveNumber(raw?.max_chunk_size_mb, FALLBACK_CHUNK_MB)
  const maxChunkBytes = positiveNumber(raw?.max_chunk_size_bytes, maxChunkMb * MiB)
  return {
    max_upload_mb: maxUploadMb,
    max_upload_bytes: maxUploadBytes,
    max_image_size_mb: maxImageMb,
    max_image_bytes: maxImageBytes,
    max_chat_images: nonNegativeInteger(raw?.max_chat_images, FALLBACK_UPLOAD_POLICY.max_chat_images),
    max_chunk_size_mb: maxChunkMb,
    max_chunk_size_bytes: maxChunkBytes,
    accepted_chat_extensions: stringList(raw?.accepted_chat_extensions, FALLBACK_UPLOAD_POLICY.accepted_chat_extensions),
    accepted_screenshot_types: stringList(raw?.accepted_screenshot_types, FALLBACK_UPLOAD_POLICY.accepted_screenshot_types),
  }
}

/** 拉取当前生效的上传限额（失败时抛出，由调用方保留兜底并提示） */
export async function getUploadPolicy(): Promise<UploadPolicy> {
  const { data } = await client.get('/config/upload-policy')
  if (!data || typeof data !== 'object') throw new Error('上传限额响应无效')
  return normalizeUploadPolicy(data)
}
