/**
 * 列表分页的纯函数工具：后端返回 { items, total, has_more? }，
 * 前端只按真实响应追加去重，不在本地假装全量。
 */

export interface PagedPayload<T> {
  items?: T[] | null
  total?: number | null
  has_more?: boolean | null
  page?: number | null
  page_size?: number | null
}

export interface MergedPage<T> {
  /** 去重后的完整列表（已有项在前，新增页在后） */
  items: T[]
  /** 本次响应实际收到并通过合法性过滤的条目数（用于推进 offset） */
  received: number
  /** 本次真正新增的条目数 */
  added: number
}

function idKey(value: unknown): string | null {
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (typeof value === 'string' && value.trim() !== '') return value
  return null
}

/** 按 id 追加去重：重复 id 保留先到达的那条，不丢已有数据。 */
export function mergePageById<T extends { id: number | string }>(
  existing: readonly T[],
  incoming: unknown,
): MergedPage<T> {
  const raw: T[] = Array.isArray(incoming)
    ? incoming.filter((item): item is T => !!item && typeof item === 'object' && idKey((item as any).id) !== null)
    : []
  const items = [...existing]
  const seen = new Set<string>()
  for (const item of items) {
    const key = idKey(item.id)
    if (key !== null) seen.add(key)
  }
  let added = 0
  for (const item of raw) {
    const key = idKey(item.id) as string
    if (seen.has(key)) continue
    seen.add(key)
    items.push(item)
    added += 1
  }
  return { items, received: raw.length, added }
}

/** total 缺失/非法时用回退值，缺失不当作 0。 */
export function normalizePageTotal(total: unknown, fallback: number): number {
  const n = Number(total)
  if (total === null || total === undefined || total === '' || !Number.isFinite(n)) {
    return Math.max(0, Math.floor(Number(fallback) || 0))
  }
  return Math.max(0, Math.floor(n))
}

export interface HasMoreInput {
  /** 后端显式返回的 has_more；优先使用 */
  hasMore?: unknown
  /** 下一次请求应使用的 offset（已收到的原始条目总数） */
  nextOffset: number
  total: number
  /** 本次响应返回的原始条目数 */
  received: number
  /** 当前已加载（去重后）条目数 */
  loaded: number
}

/**
 * 是否还有更多：
 * - 后端显式给出 boolean has_more 时以它为准（兼容旧响应没有该字段）；
 * - 旧响应只有 total 时，以 nextOffset < total 推断，且已加载数达到 total 时停止；
 * - 空页永远视为没有更多，避免无限加载。
 */
export function resolveHasMore(input: HasMoreInput): boolean {
  if (!Number.isFinite(input.received) || input.received <= 0) return false
  if (typeof input.hasMore === 'boolean') return input.hasMore
  if (input.total > 0 && input.loaded >= input.total) return false
  return input.nextOffset < input.total
}
