/**
 * 后台表格列宽统一规范。
 *
 * 五个后台表格（对话内容 / 用户反馈 / 黄金集 / 用户管理 / 操作审计）全部经由本模块计算
 * 列宽，规则只有三条：
 *
 * 1. **基准宽度**：每一类列在 `COL_BASE` 里有一个基准宽度（ID 70、名称 140、状态 100、
 *    时间 170、操作 72 ……）。同类列在五张表里引用**同一个常量**，因此宽度天然一致。
 * 2. **统一缩放**：所有列乘以同一个系数 `k = clamp(表格可用宽度 / 1184, 1, 1.25)`。
 *    `k` 只取决于容器宽度，与表内数据、列数量无关 —— 所以同一屏下五张表的「时间列」
 *    永远是同一个像素值，这就是「同类列跨表同宽」的实现方式。
 * 3. **长文本列封顶**：长文本列（对话标题 / 会话 / 问题 / 企业单位 / 动作 / 对象）在
 *    `[min, max]` 区间内分配剩余宽度，`max` 由 `textMax()`（普通文本列）或
 *    `absorbMax()`（该表唯一的主文本列）给出，硬上限分别 480 / 560px。
 *    内容超长一律靠 `show-overflow-tooltip` 省略 + 悬浮查看，**不再用列宽去容纳文本**。
 *
 * ⚠️ 五张表必须同时设 `:fit="false"`：el-table 的默认 `fit` 会把用不完的宽度**偷偷塞给
 * 最后一列**，这正是「用户管理 → 企业/单位」被撑到失控宽度的历史原因。关掉 fit 后，
 * 文本列顶到上限就停，余量表现为表格右侧留白（列数少的表如「黄金集待复核」尤其明显），
 * 这是有意的取舍：宁可留白，也不允许某一列独大。
 */

/** 同类列的基准宽度（px），引用同一常量即保证跨表一致。 */
export const COL_BASE = {
  selection: 44,
  id: 70,
  version: 70,
  name: 140,
  short: 100,
  category: 110,
  device: 100,
  time: 170,
  action: 72,
  icon: 70,
  count: 90,
  ip: 140,
  detail: 120,
  progress: 150,
  permission: 120,
} as const

export type ColBaseKey = keyof typeof COL_BASE

/** 基准宽度：k = 1 的临界点。 */
export const REF_WIDTH = 1184
/** 统一放大系数上限，防止宽屏把短列也撑得过分。 */
export const MAX_SCALE = 1.25

/** 统一缩放系数，只取决于表格可用宽度，与列内容无关。 */
export function columnScale(total: number): number {
  const width = total > 0 ? total : REF_WIDTH
  return Math.min(MAX_SCALE, Math.max(1, width / REF_WIDTH))
}

/**
 * 普通文本列宽度上限：可用宽度的 30%，硬上限 480px
 * （1184 → 355、1440 → 432、1600 及更宽 → 480）。
 */
export function textMax(total: number, hardMax = 480, share = 0.3): number {
  const width = total > 0 ? total : REF_WIDTH
  return Math.max(180, Math.min(hardMax, Math.round(width * share)))
}

/**
 * 主文本列（每张表唯一的那一条长文本列）宽度上限：可用宽度的 45%，硬上限 560px
 * （1184 → 533、1440 → 560）。比普通文本列更宽，但**依然有上限**。
 */
export function absorbMax(total: number, hardMax = 560, share = 0.45): number {
  const width = total > 0 ? total : REF_WIDTH
  return Math.max(240, Math.min(hardMax, Math.round(width * share)))
}

export interface FixedSpec<K extends string> {
  key: K
  /** 基准宽度，直接取 `COL_BASE.xxx`。 */
  width: number
}

export interface FlexSpec<K extends string> {
  key: K
  weight: number
  min: number
  /** 该列允许的最大宽度：`textMax()` / `absorbMax()`，或更小的定值。 */
  max: number
}

/**
 * 在 `[min, max]` 内按权重分配 `budget`：先给到各列 min，再按权重逐轮上涨直到 min 用尽；
 * 全部封顶后剩余的宽度**不分配**（表格右侧留白），绝不硬塞给某一列。
 */
function distribute(budget: number, specs: readonly FlexSpec<string>[]): number[] {
  const widths = specs.map((spec) => spec.min)
  let extra = budget - widths.reduce((sum, width) => sum + width, 0)
  if (extra <= 0) return widths

  let guard = specs.length * 8 + 16
  while (extra > 0 && guard > 0) {
    guard -= 1
    const open = specs.map((_spec, index) => index).filter((index) => widths[index] < specs[index].max)
    if (open.length === 0) break

    const openWeight = open.reduce((sum, index) => sum + specs[index].weight, 0) || 1
    let moved = 0
    for (const index of open) {
      const want = Math.floor((extra * specs[index].weight) / openWeight)
      const give = Math.min(want, specs[index].max - widths[index])
      if (give > 0) {
        widths[index] += give
        moved += give
      }
    }

    if (moved === 0) {
      // 权重太小、取整后为 0 时逐像素补给仍有余量的列，避免死循环。
      for (const index of open) {
        if (extra <= 0) break
        if (widths[index] >= specs[index].max) continue
        widths[index] += 1
        moved += 1
        extra -= 1
      }
      if (moved === 0) break
    }
    extra -= moved
  }
  return widths
}

/**
 * 计算一张表的全部列宽。
 *
 * @param total 表格可用宽度（容器实测宽度）
 * @param fixed 短列：`COL_BASE.xxx * k`，任何内容下都不变
 * @param flex  文本列：在 `[min, max]` 内按 `weight` 分剩余宽度，顶到 `max` 即停止
 */
export function layoutColumns(
  total: number,
  fixed: readonly FixedSpec<string>[],
  flex: readonly FlexSpec<string>[],
): Record<string, number> {
  const width = total > 0 ? total : REF_WIDTH
  const scale = columnScale(width)

  const result: Record<string, number> = {}
  let fixedSum = 0
  for (const spec of fixed) {
    const columnWidth = Math.round(spec.width * scale)
    result[spec.key] = columnWidth
    fixedSum += columnWidth
  }

  if (flex.length === 0) return result

  const budget = Math.max(Math.round(width) - fixedSum, flex.reduce((sum, spec) => sum + spec.min, 0))
  const flexWidths = distribute(budget, flex)
  flex.forEach((spec, index) => {
    result[spec.key] = flexWidths[index]
  })

  return result
}
