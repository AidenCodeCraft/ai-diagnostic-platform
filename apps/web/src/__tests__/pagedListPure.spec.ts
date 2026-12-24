import { describe, expect, it } from 'vitest'
import { mergePageById, normalizePageTotal, resolveHasMore } from '@/utils/pagedList'

interface Row { id: number | string; title?: string }

describe('pagedList 纯函数：追加去重与 has_more 判定', () => {
  it('mergePageById 追加新页、按 id 去重（已有项优先保留）', () => {
    const existing: Row[] = [{ id: 1, title: '旧 1' }, { id: 2, title: '旧 2' }]
    const page2 = [{ id: 2, title: '新 2' }, { id: 3, title: '新 3' }, { id: 3, title: '重复 3' }, { id: 4, title: '新 4' }]
    const result = mergePageById(existing, page2)
    expect(result.items).toEqual([
      { id: 1, title: '旧 1' }, { id: 2, title: '旧 2' }, { id: 3, title: '新 3' }, { id: 4, title: '新 4' },
    ])
    expect(result.received).toBe(4)
    expect(result.added).toBe(2)
    // 不修改传入的 existing 数组
    expect(existing).toHaveLength(2)
  })

  it('mergePageById 把数字与字符串形式的同一 id 视为重复（不重复展示）', () => {
    const result = mergePageById([{ id: 5, title: '数字' }], [{ id: '5', title: '字符串' }, { id: '6', title: '新' }])
    expect(result.items.map(item => item.title)).toEqual(['数字', '新'])
    expect(result.received).toBe(2)
    expect(result.added).toBe(1)
  })

  it('mergePageById 过滤非法条目，空/非数组输入保留已有并返回 received=0', () => {
    const existing: Row[] = [{ id: 9 }]
    expect(mergePageById(existing, null)).toEqual({ items: existing, received: 0, added: 0 })
    expect(mergePageById(existing, { items: [{ id: 10 }] })).toEqual({ items: existing, received: 0, added: 0 })
    const dirty: unknown[] = [null, undefined, 'x', {}, { id: null }, { id: '' }, { id: '   ' }, { id: NaN }, { id: Infinity }, { id: 10 }]
    const result = mergePageById(existing, dirty)
    expect(result.items).toEqual([{ id: 9 }, { id: 10 }])
    expect(result.received).toBe(1)
    expect(result.added).toBe(1)
  })

  it('normalizePageTotal 缺失/非法不当作 0，而用回退值', () => {
    expect(normalizePageTotal(undefined, 7)).toBe(7)
    expect(normalizePageTotal(null, 7)).toBe(7)
    expect(normalizePageTotal('', 7)).toBe(7)
    expect(normalizePageTotal('abc', 7)).toBe(7)
    expect(normalizePageTotal(NaN, 7)).toBe(7)
    expect(normalizePageTotal(Infinity, 7)).toBe(7)
    expect(normalizePageTotal(-3, 7)).toBe(0)
    expect(normalizePageTotal(12.9, 7)).toBe(12)
    expect(normalizePageTotal('42', 7)).toBe(42)
    // 后端明确返回 0 是有效总数，不用回退值覆盖
    expect(normalizePageTotal(0, 7)).toBe(0)
    expect(normalizePageTotal(5, NaN)).toBe(5)
  })

  it('resolveHasMore 以后端显式 has_more 为准（缺省时按 total/offset 兼容推断）', () => {
    // 显式 false：即使 nextOffset < total 也停止（服务端过滤后 total 口径不同的场景）
    expect(resolveHasMore({ hasMore: false, nextOffset: 50, total: 120, received: 50, loaded: 50 })).toBe(false)
    // 显式 true：即使 loaded 已达 total 也继续（不能前端自行截断）
    expect(resolveHasMore({ hasMore: true, nextOffset: 60, total: 60, received: 10, loaded: 60 })).toBe(true)
    // 旧响应没有 has_more：按 offset 与 total 推断
    expect(resolveHasMore({ nextOffset: 50, total: 120, received: 50, loaded: 50 })).toBe(true)
    expect(resolveHasMore({ hasMore: undefined, nextOffset: 100, total: 120, received: 50, loaded: 100 })).toBe(true)
    expect(resolveHasMore({ hasMore: null, nextOffset: 120, total: 120, received: 20, loaded: 120 })).toBe(false)
    // 已加载数达到 total 即停止
    expect(resolveHasMore({ nextOffset: 90, total: 100, received: 40, loaded: 100 })).toBe(false)
    // 非 boolean 的 has_more 被忽略，走 total 推断
    expect(resolveHasMore({ hasMore: 'yes', nextOffset: 50, total: 120, received: 50, loaded: 50 })).toBe(true)
    // 空页/非法 received 永远没有更多，避免无限加载
    expect(resolveHasMore({ hasMore: true, nextOffset: 0, total: 120, received: 0, loaded: 0 })).toBe(false)
    expect(resolveHasMore({ hasMore: true, nextOffset: 50, total: 120, received: -1, loaded: 50 })).toBe(false)
    expect(resolveHasMore({ hasMore: true, nextOffset: 50, total: 120, received: NaN, loaded: 50 })).toBe(false)
    // total 未知为 0 时不臆测还有更多
    expect(resolveHasMore({ nextOffset: 50, total: 0, received: 50, loaded: 50 })).toBe(false)
  })
})
