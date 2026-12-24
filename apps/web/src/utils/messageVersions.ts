/**
 * 消息编辑重发的版本历史工具。
 *
 * 约定：
 *  - msg.versions：版本数组 [{ content, sources?, thinking? }, ...]（下标即版本号）；
 *  - msg.activeVersion：当前展示的版本下标；
 *  - content / sources / thinking 始终与 versions[activeVersion] 保持一致（写透式）。
 *  - 提问消息与其回答消息的版本下标一一对应（回答随提问版本一起切换）。
 */

export interface MessageLike {
  content: string
  /** 消息自身的真实创建时间（毫秒或后端时间串），仅在归档无时间版本时作为回退来源 */
  createdAt?: any
  created_at?: any
  sources?: any
  thinking?: any
  versions?: any[]
  activeVersion?: number
}

/** 追加一个新版本（内容为 newContent），把消息写透到该版本，返回其下标 */
export function appendVersion(msg: MessageLike, newContent: string): number {
  const list: any[] = msg.versions && msg.versions.length ? [...msg.versions] : [{ content: msg.content || '' }]
  // 新版本记录真实创建/更新时间，版本对比才能显示该版本的时间而不是“未知”
  const now = Date.now()
  list.push({ content: newContent, createdAt: now, updatedAt: now })
  msg.versions = list
  msg.activeVersion = list.length - 1
  msg.content = newContent
  return list.length - 1
}

// 快照重建版本条目时保留的元数据字段（模型、时间、分支截断点），避免归档时被抹掉
const SNAPSHOT_META_KEYS = ['model', 'createdAt', 'created_at', 'updatedAt', 'updated_at', 'truncates'] as const

/** 把消息当前内容（含 sources/thinking）快照进 versions[idx]（默认追加），返回其下标 */
export function snapshotVersion(msg: MessageLike, idx?: number): number {
  const list: any[] = msg.versions && msg.versions.length ? [...msg.versions] : []
  const at = idx ?? list.length
  const previous = list[at] && typeof list[at] === 'object' ? list[at] : undefined
  const item: any = { content: msg.content || '' }
  if (msg.sources !== undefined) item.sources = msg.sources
  if (msg.thinking !== undefined) item.thinking = { ...(msg.thinking as any) }
  if (previous) {
    for (const key of SNAPSHOT_META_KEYS) {
      if (previous[key] !== undefined) item[key] = previous[key]
    }
  }
  const now = Date.now()
  if (item.createdAt === undefined && item.created_at === undefined) {
    // 该版本此前没有时间记录：优先沿用消息自身的真实创建时间（原回答生成时刻）；
    // 连消息也没有时间时才记为归档时刻，绝不把“现在”冒充成更早的创建时间。
    const base = msg.createdAt ?? msg.created_at
    item.createdAt = base !== undefined && base !== null && base !== '' ? base : now
  }
  item.updatedAt = now
  list[at] = item
  msg.versions = list
  return at
}

/** 切换到第 idx 个版本并把内容写回消息；版本不存在时返回 false 且不改动 */
export function applyVersion(msg: MessageLike, idx: number): boolean {
  const item = msg.versions?.[idx]
  if (!item) return false
  msg.activeVersion = idx
  msg.content = item.content
  if (item.sources !== undefined) msg.sources = item.sources
  if (item.thinking !== undefined && item.thinking) msg.thinking = { ...(item.thinking as any) }
  return true
}
