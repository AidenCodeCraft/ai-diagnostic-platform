import { describe, expect, it } from 'vitest'
import {
  COL_BASE,
  FLEX_FLOOR,
  MAX_SCALE,
  MIN_SCALE,
  REF_WIDTH,
  absorbMax,
  columnScale,
  layoutColumns,
  textMax,
  type FixedSpec,
  type FlexSpec,
} from '@/utils/tableLayout'

/**
 * 五个后台表格的真实列配置，用来锁住四条规则：
 * 「表格填满容器（不留白）」+「同类列跨表同宽」+「单列不独大」+「窄屏不压短列」。
 * 配置与各 .vue 里 `colWidths` computed 一一对应，改动视图时请同步这里。
 */
type TableName =
  | '对话内容'
  | '用户反馈'
  | '黄金集我创建'
  | '黄金集待审'
  | '黄金集待复核'
  | '黄金集全部'
  | '用户管理'
  | '操作审计'

const CONFIGS: Record<TableName, { fixed: FixedSpec<string>[]; flex: (total: number) => FlexSpec<string>[] }> = {
  对话内容: {
    fixed: [
      { key: 'id', width: COL_BASE.id },
      { key: 'username', width: COL_BASE.name },
      { key: 'status', width: COL_BASE.short },
      { key: 'time', width: COL_BASE.time },
      { key: 'attach', width: COL_BASE.icon },
      { key: 'failed', width: COL_BASE.count },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [
      { key: 'title', weight: 4.2, min: 200, max: absorbMax(total) },
      { key: 'model', weight: 2, min: 140, max: Math.min(220, textMax(total)) },
    ],
  },
  用户反馈: {
    fixed: [
      { key: 'selection', width: COL_BASE.selection },
      { key: 'id', width: COL_BASE.id },
      { key: 'type', width: COL_BASE.category },
      { key: 'username', width: COL_BASE.name },
      { key: 'status', width: COL_BASE.short },
      { key: 'time', width: COL_BASE.time },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [{ key: 'title', weight: 1, min: 200, max: absorbMax(total) }],
  },
  // 黄金集四个页签统一列集合：ID、问题、类别、状态、产品、结论、版本、创建人、操作；
  // 仅「待我审核」额外多一列「审核进度」。
  黄金集我创建: {
    fixed: [
      { key: 'id', width: COL_BASE.id },
      { key: 'category', width: COL_BASE.category },
      { key: 'status', width: COL_BASE.short },
      { key: 'product', width: COL_BASE.device },
      { key: 'conclusion', width: COL_BASE.short },
      { key: 'version', width: COL_BASE.version },
      { key: 'creator', width: COL_BASE.name },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [{ key: 'question', weight: 1, min: 220, max: absorbMax(total) }],
  },
  黄金集待审: {
    fixed: [
      { key: 'id', width: COL_BASE.id },
      { key: 'category', width: COL_BASE.category },
      { key: 'status', width: COL_BASE.short },
      { key: 'product', width: COL_BASE.device },
      { key: 'conclusion', width: COL_BASE.short },
      { key: 'version', width: COL_BASE.version },
      { key: 'creator', width: COL_BASE.name },
      { key: 'progress', width: COL_BASE.progress },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [{ key: 'question', weight: 1, min: 220, max: absorbMax(total) }],
  },
  黄金集待复核: {
    fixed: [
      { key: 'id', width: COL_BASE.id },
      { key: 'category', width: COL_BASE.category },
      { key: 'status', width: COL_BASE.short },
      { key: 'product', width: COL_BASE.device },
      { key: 'conclusion', width: COL_BASE.short },
      { key: 'version', width: COL_BASE.version },
      { key: 'creator', width: COL_BASE.name },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [{ key: 'question', weight: 1, min: 220, max: absorbMax(total) }],
  },
  黄金集全部: {
    fixed: [
      { key: 'id', width: COL_BASE.id },
      { key: 'category', width: COL_BASE.category },
      { key: 'status', width: COL_BASE.short },
      { key: 'product', width: COL_BASE.device },
      { key: 'conclusion', width: COL_BASE.short },
      { key: 'version', width: COL_BASE.version },
      { key: 'creator', width: COL_BASE.name },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [{ key: 'question', weight: 1, min: 220, max: absorbMax(total) }],
  },
  用户管理: {
    fixed: [
      { key: 'id', width: COL_BASE.id },
      { key: 'username', width: COL_BASE.name },
      { key: 'role', width: COL_BASE.short },
      { key: 'permission', width: COL_BASE.permission },
      { key: 'status', width: COL_BASE.short },
      { key: 'time', width: COL_BASE.time },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [{ key: 'organization', weight: 3, min: 160, max: textMax(total) }],
  },
  操作审计: {
    fixed: [
      { key: 'time', width: COL_BASE.time },
      { key: 'operator', width: COL_BASE.name },
      { key: 'result', width: COL_BASE.short },
      { key: 'ip', width: COL_BASE.ip },
      { key: 'detail', width: COL_BASE.detail },
    ],
    flex: (total) => [
      { key: 'action', weight: 1.4, min: 160, max: textMax(total) },
      { key: 'target', weight: 1.4, min: 160, max: textMax(total) },
    ],
  },
}

function build(name: TableName, total: number): Record<string, number> {
  const { fixed, flex } = CONFIGS[name]
  return layoutColumns(total, fixed, flex(total))
}

function sum(widths: Record<string, number>): number {
  return Object.values(widths).reduce((acc, width) => acc + width, 0)
}

function widest(widths: Record<string, number>): number {
  return Math.max(...Object.values(widths))
}

const TABLE_NAMES = Object.keys(CONFIGS) as TableName[]
/** 放得下（不需要横向滚动）的视口，要求表格严格填满。 */
const FITTING_VIEWPORTS = [1184, 1280, 1440, 1600, 1920, 2560, 3440, 3840]
const VIEWPORTS = FITTING_VIEWPORTS

/** 单列占整表宽度的上限（列数 ≥4 的表）。 */
const MAX_SHARE = 0.6

describe('后台表格列宽统一规范', () => {
  it('统一缩放系数只取决于容器宽度，且落在 [MIN_SCALE, MAX_SCALE]', () => {
    expect(columnScale(0)).toBe(1)
    expect(columnScale(300)).toBe(MIN_SCALE)
    expect(columnScale(900)).toBeCloseTo(900 / REF_WIDTH, 5)
    expect(columnScale(REF_WIDTH)).toBe(1)
    expect(columnScale(1440)).toBeCloseTo(1440 / REF_WIDTH, 5)
    expect(columnScale(2560)).toBeCloseTo(2560 / REF_WIDTH, 5)
    expect(columnScale(3840)).toBe(MAX_SCALE)
    // 超出上限后不再放大，余量交给文本列
    expect(columnScale(7680)).toBe(MAX_SCALE)
  })

  it('任何放得下的视口，表格都严格填满容器（右侧不留白）', () => {
    for (const total of FITTING_VIEWPORTS) {
      for (const name of TABLE_NAMES) {
        expect(sum(build(name, total)), `${name} @${total}`).toBe(total)
      }
    }
  })

  it('基线与宽屏下同一列的宽度跨表完全相等', () => {
    for (const total of FITTING_VIEWPORTS) {
      const conv = build('对话内容', total)
      const feedback = build('用户反馈', total)
      const audit = build('操作审计', total)
      const users = build('用户管理', total)
      const golden = build('黄金集全部', total)

      expect(conv.id, `id @${total}`).toBe(golden.id)
      expect(feedback.id, `id @${total}`).toBe(users.id)
      expect(conv.id).toBe(feedback.id)

      expect(conv.username, `username @${total}`).toBe(feedback.username)
      expect(conv.username).toBe(users.username)
      expect(audit.operator).toBe(users.username)

      expect(conv.status, `status @${total}`).toBe(feedback.status)
      expect(conv.status).toBe(users.status)
      expect(conv.status).toBe(golden.status)
      expect(audit.result).toBe(conv.status)
      // 黄金集「创建人」与对话内容「用户名」引用同一个基准宽度
      expect(golden.creator).toBe(conv.username)

      expect(conv.time, `time @${total}`).toBe(feedback.time)
      expect(conv.time).toBe(audit.time)
      expect(conv.time).toBe(users.time)

      expect(conv.action, `action @${total}`).toBe(feedback.action)
      expect(conv.action).toBe(users.action)
      expect(conv.action).toBe(golden.action)
      // 操作审计没有「操作」列，它的 action 是「动作」文本列，不参与此比对
      expect(audit.action).toBeGreaterThan(COL_BASE.action)
    }
  })

  it('基准视口下短列宽度严格等于 COL_BASE', () => {
    const conv = build('对话内容', REF_WIDTH)
    expect(conv.id).toBe(COL_BASE.id)
    expect(conv.username).toBe(COL_BASE.name)
    expect(conv.status).toBe(COL_BASE.short)
    expect(conv.time).toBe(COL_BASE.time)
    expect(conv.action).toBe(COL_BASE.action)

    const audit = build('操作审计', REF_WIDTH)
    expect(audit.ip).toBe(COL_BASE.ip)
    expect(audit.detail).toBe(COL_BASE.detail)
  })

  it('单列不独大：列数 ≥4 的表里没有任何一列超过整表的 60%', () => {
    for (const total of FITTING_VIEWPORTS) {
      for (const name of TABLE_NAMES) {
        const widths = build(name, total)
        expect(widest(widths) / total, `${name} @${total}`).toBeLessThanOrEqual(MAX_SHARE)
      }
    }
  })

  it('企业/单位列被收敛：占比与绝对宽度都受控（历史反例）', () => {
    // 旧实现靠 el-table 默认 fit 把整表余量全塞给它，宽屏下曾撑到 900+
    for (const total of FITTING_VIEWPORTS) {
      const users = build('用户管理', total)
      expect(users.organization, `@${total}`).toBeLessThanOrEqual(textMax(total))
      expect(users.organization / total).toBeLessThan(0.4)
    }
    expect(build('用户管理', 2560).organization).toBeLessThan(1000)
    // 主文本列（对话标题）虽然被 LLM 模型列分走一部分额度，但占整表的比例仍然可观
    expect(build('对话内容', 2560).title / 2560).toBeGreaterThan(0.3)
    for (const total of FITTING_VIEWPORTS) {
      const conv = build('对话内容', total)
      expect(conv.title / total, `对话标题 @${total}`).toBeLessThanOrEqual(MAX_SHARE)
    }
  })

  it('黄金集四页签列集合统一，仅待我审核多一列审核进度', () => {
    const baseKeys = [
      'id', 'category', 'status', 'product', 'conclusion', 'version', 'creator', 'action', 'question',
    ]
    const mine = build('黄金集我创建', REF_WIDTH)
    expect(Object.keys(mine).sort()).toEqual([...baseKeys].sort())
    expect(Object.keys(build('黄金集待复核', REF_WIDTH)).sort()).toEqual([...baseKeys].sort())
    expect(Object.keys(build('黄金集全部', REF_WIDTH)).sort()).toEqual([...baseKeys].sort())
    const pending = build('黄金集待审', REF_WIDTH)
    expect(Object.keys(pending).sort()).toEqual([...baseKeys, 'progress'].sort())
    // 同名列跨页签完全同宽；待审多出的一列审核进度参与平铺，仍严格填满
    for (const total of FITTING_VIEWPORTS) {
      const mineW = build('黄金集我创建', total)
      const recheckW = build('黄金集待复核', total)
      const allW = build('黄金集全部', total)
      const pendingW = build('黄金集待审', total)
      expect(recheckW).toEqual(mineW)
      expect(allW).toEqual(mineW)
      for (const key of baseKeys) {
        if (key === 'question') continue
        expect(pendingW[key], `${key} @${total}`).toBe(mineW[key])
      }
      // 待我审核多一列审核进度：固定列不变，问题列吸收剩余宽度后相应变窄
      expect(pendingW.question).toBeLessThan(mineW.question)
      expect(pendingW.progress).toBeGreaterThan(0)
      expect(sum(pendingW)).toBe(total)
    }
  })

  it('窄屏（放得下）时整表等比收窄，仍然严格填满容器', () => {
    // 1022px 是 1280 视口下的真实容器宽度，曾是唯一溢出的档位；
    // 700px 对应 1024 笔记本视口扣掉侧栏后的极端容器
    const NARROW = [700, 766, 860, 900, 1022, 1100]
    for (const total of NARROW) {
      for (const name of TABLE_NAMES) {
        expect(sum(build(name, total)), `${name} @${total}`).toBe(total)
      }
    }
  })

  it('窄屏下短列同步收窄，同类列跨表依旧同宽', () => {
    for (const total of [900, 1022]) {
      const conv = build('对话内容', total)
      const feedback = build('用户反馈', total)
      const users = build('用户管理', total)
      const audit = build('操作审计', total)
      const golden = build('黄金集全部', total)

      expect(conv.id, `id @${total}`).toBe(golden.id)
      expect(conv.id).toBe(users.id)
      expect(conv.username).toBe(feedback.username)
      expect(conv.time).toBe(feedback.time)
      expect(conv.time).toBe(audit.time)
      expect(conv.time).toBe(users.time)
      expect(conv.action).toBe(users.action)
    }
  })

  it('极端窄屏才退到横向滚动，且文本列不低于绝对下限', () => {
    // 420px 连短列都放不下：短列保底 MIN_SCALE，文本列退到 FLEX_FLOOR
    const tiny = build('对话内容', 300)
    expect(sum(tiny)).toBeGreaterThan(300)
    expect(tiny.title).toBeGreaterThanOrEqual(110)
    expect(tiny.model).toBeGreaterThanOrEqual(110)
    // 短列不会缩到 0
    expect(build('操作审计', 300).ip).toBeGreaterThanOrEqual(
      Math.round(COL_BASE.ip * MIN_SCALE),
    )
  })

  it('视口变宽时每一列都只增不减', () => {
    for (const name of TABLE_NAMES) {
      const widths = VIEWPORTS.map((total) => build(name, total))
      for (let index = 1; index < widths.length; index += 1) {
        for (const key of Object.keys(widths[index])) {
          expect(widths[index][key], `${name}.${key}`).toBeGreaterThanOrEqual(widths[index - 1][key])
        }
      }
    }
  })

  it('文本列上限函数随视口单调增长，且主文本列额度高于普通文本列', () => {
    expect(textMax(REF_WIDTH)).toBe(533)
    expect(textMax(2560)).toBe(1152)
    expect(textMax(3840)).toBe(1728)
    expect(absorbMax(REF_WIDTH)).toBe(710)
    expect(absorbMax(2560)).toBe(1536)
    expect(absorbMax(3840)).toBe(2304)
    expect(absorbMax(3840)).toBeGreaterThan(textMax(3840))
    // 上限始终低于整表（留出短列的空间）
    expect(absorbMax(3840) / 3840).toBeLessThanOrEqual(0.6)
  })
})
