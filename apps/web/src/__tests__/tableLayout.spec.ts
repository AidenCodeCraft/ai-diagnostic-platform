import { describe, expect, it } from 'vitest'
import {
  COL_BASE,
  MAX_SCALE,
  REF_WIDTH,
  absorbMax,
  columnScale,
  layoutColumns,
  textMax,
  type FixedSpec,
  type FlexSpec,
} from '@/utils/tableLayout'

/**
 * 五个后台表格的真实列配置，用来锁住三条规则：
 * 「同类列跨表同宽」+「文本列有硬上限」+「总宽不溢出」。
 * 配置与各 .vue 里 `colWidths` computed 一一对应，改动视图时请同步这里。
 */
type TableName =
  | '对话内容'
  | '用户反馈'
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
  黄金集待审: {
    fixed: [
      { key: 'id', width: COL_BASE.id },
      { key: 'category', width: COL_BASE.category },
      { key: 'device', width: COL_BASE.device },
      { key: 'conclusion', width: COL_BASE.short },
      { key: 'progress', width: COL_BASE.progress },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [{ key: 'question', weight: 1, min: 220, max: absorbMax(total) }],
  },
  黄金集待复核: {
    fixed: [
      { key: 'id', width: COL_BASE.id },
      { key: 'category', width: COL_BASE.category },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [{ key: 'question', weight: 1, min: 240, max: absorbMax(total) }],
  },
  黄金集全部: {
    fixed: [
      { key: 'id', width: COL_BASE.id },
      { key: 'category', width: COL_BASE.category },
      { key: 'status', width: COL_BASE.short },
      { key: 'version', width: COL_BASE.version },
      { key: 'time', width: COL_BASE.time },
      { key: 'action', width: COL_BASE.action },
    ],
    flex: (total) => [{ key: 'question', weight: 1, min: 240, max: absorbMax(total) }],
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

const TABLE_NAMES = Object.keys(CONFIGS) as TableName[]
const VIEWPORTS = [1184, 1440, 1920, 2560]

/** 任何列都不允许超过的上限（主文本列硬顶 560）。 */
const GLOBAL_MAX = 560

describe('后台表格列宽统一规范', () => {
  it('统一缩放系数只取决于容器宽度，且落在 [1, MAX_SCALE]', () => {
    expect(columnScale(0)).toBe(1)
    expect(columnScale(900)).toBe(1)
    expect(columnScale(REF_WIDTH)).toBe(1)
    expect(columnScale(1440)).toBeCloseTo(1440 / REF_WIDTH, 5)
    expect(columnScale(2560)).toBe(MAX_SCALE)
  })

  it('任何视口、任何表都不溢出可用宽度（宁留白，不塞满）', () => {
    // 900 属于「放不下 → 横向滚动」的窄屏场景，单独在窄屏用例里断言
    for (const total of [...VIEWPORTS, 2400]) {
      for (const name of TABLE_NAMES) {
        expect(sum(build(name, total)), `${name} @${total}`).toBeLessThanOrEqual(total)
      }
    }
  })

  it('任何列都不超过 560px 硬上限（宽屏也不许某列独大）', () => {
    for (const total of [...VIEWPORTS, 2560, 3840]) {
      for (const name of TABLE_NAMES) {
        const widths = build(name, total)
        for (const [key, width] of Object.entries(widths)) {
          expect(width, `${name}.${key} @${total}`).toBeLessThanOrEqual(GLOBAL_MAX)
        }
      }
    }
  })

  it('同类列跨表同宽：ID / 名称 / 状态 / 时间 / 操作', () => {
    for (const total of VIEWPORTS) {
      const conv = build('对话内容', total)
      const feedback = build('用户反馈', total)
      const audit = build('操作审计', total)
      const users = build('用户管理', total)
      const golden = build('黄金集全部', total)

      expect(conv.id).toBe(golden.id)
      expect(feedback.id).toBe(users.id)

      expect(conv.username).toBe(feedback.username)
      expect(conv.username).toBe(users.username)
      expect(audit.operator).toBe(users.username)

      expect(conv.status).toBe(feedback.status)
      expect(conv.status).toBe(users.status)
      expect(conv.status).toBe(golden.status)
      expect(audit.result).toBe(conv.status)

      expect(conv.time).toBe(feedback.time)
      expect(conv.time).toBe(audit.time)
      expect(conv.time).toBe(users.time)
      expect(conv.time).toBe(golden.time)

      expect(conv.action).toBe(feedback.action)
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

  it('文本列上限：主文本列 560 硬顶，普通文本列 480 硬顶', () => {
    expect(textMax(REF_WIDTH)).toBe(355)
    expect(textMax(2560)).toBe(480)
    expect(absorbMax(REF_WIDTH)).toBe(533)
    expect(absorbMax(2560)).toBe(560)

    // 用户管理 → 企业/单位：历史反例（曾被 el-table 默认 fit 撑到 900+），
    // 按普通文本列收敛到 480 硬顶，且绝不能吃掉超过半屏
    expect(build('用户管理', REF_WIDTH).organization).toBeLessThanOrEqual(textMax(REF_WIDTH))
    expect(build('用户管理', 1920).organization).toBeLessThanOrEqual(textMax(1920))
    expect(build('用户管理', 2560).organization).toBe(textMax(2560))
    expect(build('用户管理', 2560).organization).toBe(480)
    expect(build('用户管理', 2560).organization).toBeLessThan(2560 / 2)

    // 主文本列比普通文本列宽，但同样有上限
    expect(build('对话内容', 2560).title).toBe(absorbMax(2560))
    expect(build('对话内容', 2560).title).toBeGreaterThan(build('用户管理', 2560).organization)

    expect(build('操作审计', 1920).action).toBeLessThanOrEqual(textMax(1920))
    expect(build('操作审计', 1920).target).toBeLessThanOrEqual(textMax(1920))
  })

  it('窄屏时文本列退到 min，且不把短列压到不可读', () => {
    // 列多的表：短列 + 文本列 min 已经超过容器 → 横向滚动，而不是继续压缩
    const total = 900
    const conv = build('对话内容', total)
    expect(conv.title).toBe(200)
    expect(conv.model).toBe(140)
    expect(conv.id).toBe(COL_BASE.id)
    expect(conv.time).toBe(COL_BASE.time)
    expect(sum(conv)).toBeGreaterThan(total)

    // 列少的表：容器窄到放不下时就退到 min，绝不再压短列
    const tiny = build('黄金集待复核', 420)
    expect(tiny.question).toBe(240)
    expect(tiny.id).toBe(COL_BASE.id)
    expect(tiny.category).toBe(COL_BASE.category)

    expect(build('操作审计', 420).action).toBe(160)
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

  it('余量留白：列数少的表在宽屏下留白，而不是把某列撑爆', () => {
    const thin = build('黄金集待复核', 2560)
    const blank = 2560 - sum(thin)
    expect(blank).toBeGreaterThan(0)
    expect(thin.question).toBe(GLOBAL_MAX)
  })
})
