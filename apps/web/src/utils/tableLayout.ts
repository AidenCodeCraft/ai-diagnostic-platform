/**
 * 后台表格列宽统一规范。
 *
 * 五个后台表格（对话内容 / 用户反馈 / 黄金集 / 用户管理 / 操作审计）全部经由本模块计算
 * 列宽。核心是**按比例平铺**：短列宽度只由容器宽度决定，文本列吸收剩下的全部宽度，
 * 因此任何视口下表格都恰好填满容器、右侧不留白，同时同类列跨表同宽。
 *
 * 规则：
 *
 * 1. **基准宽度**：每一类列在 `COL_BASE` 里有一个基准宽度（ID 70、名称 140、状态 100、
 *    时间 170、操作 72 ……）。同类列在五张表里引用**同一个常量**。
 * 2. **统一缩放**：所有短列乘以同一个系数 `k = clamp(表格可用宽度 / 1184, 0.62, 3.2)`。
 *    `k` 只取决于容器宽度，与表内数据、列数量无关 —— 因此同一屏下五张表的「时间列」
 *    永远是同一个像素值，这就是「同类列跨表同宽」的实现方式。窄屏时 `k` 也一起变小，
 *    五个表格同步收窄（绝不出现某张表缩、另一张表不缩的错位）。
 * 3. **文本列吸收余量**：短列定好之后，剩余宽度全部给文本列（按 `weight` 分配）。
 *    因为短列是等比例缩放的，文本列占整表的比例是**常数**：
 *    - 对话内容 → 对话标题 25%~35%、LLM 模型 15%→6%（到 1600px 触顶 220px 后不再增长）
 *    - 用户反馈 → 会话 40%
 *    - 黄金集待审 / 全部 → 问题 49%~51%
 *    - 用户管理 → 企业/单位 35%（历史反例：曾靠 el-table 默认 fit 吃到 900+，即 70%+）
 *    - 操作审计 → 动作 22% / 对象 22%
 *    - 黄金集待复核（只有 4 列）→ 问题 79%，这是列数决定的，问题列本就是主体
 *    文本列另有 `textMax()` / `absorbMax()` 两道占比上限（45% / 60%）兜底，
 *    防止将来列结构调整后某一列失控。
 * 4. **窄屏仍平铺**：剩余宽度连文本列的 `min` 都放不下时，按各自 `min` 等比压缩
 *    （下限 `FLEX_FLOOR`），而不是硬顶 min 把表格撑出横向滚动条。
 * 5. **超长内容**：一律靠 `show-overflow-tooltip` 省略 + 悬浮查看，不再用列宽容纳文本。
 *
 * ⚠️ 五张表必须同时设 `:fit="false"`：el-table 的默认 `fit` 会把用不完的宽度偷偷塞给
 * 最后一列，那样就绕过了本模块的计算。关掉 fit 后每一列宽度完全由这里决定。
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
/** 短列放大系数上限。3.2 对应约 3790px 的容器，覆盖到 4K 全屏，再宽就转由文本列吸收。 */
export const MAX_SCALE = 3.2
/**
 * 短列缩小系数下限（对应约 734px 的容器）。
 * 低于基准宽度时不退化成「短列不动、文本列硬顶」，而是整表一起等比收窄 ——
 * 这样窄屏下五张表的同类列依然同宽。
 */
export const MIN_SCALE = 0.62
/** 文本列在极端窄屏下的绝对下限；再放不下就让表格横向滚动。 */
export const FLEX_FLOOR = 110
/** 短列数量达到此值的表，文本列才受 `absorbMax` 占比上限约束（列数太少的表本就需要一个主力列）。 */
export const ABSORB_MIN_FIXED_COLUMNS = 4

/** 统一缩放系数，只取决于表格可用宽度，与列内容无关。 */
export function columnScale(total: number): number {
  const width = total > 0 ? total : REF_WIDTH
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, width / REF_WIDTH))
}

/**
 * 普通文本列宽度占比上限：可用宽度的 45%。
 * 硬上限 2400px 在实际视口下永不生效，只作为防止列结构变动后某一列失控的保险丝。
 */
export function textMax(total: number, share = 0.45, hardMax = 2400): number {
  const width = total > 0 ? total : REF_WIDTH
  return Math.max(180, Math.min(hardMax, Math.round(width * share)))
}

/** 主文本列（每张表唯一的那条长文本列）宽度占比上限：可用宽度的 60%（硬上限 3200px 为保险丝）。 */
export function absorbMax(total: number, share = 0.6, hardMax = 3200): number {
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
 * 把 `budget` 差额摊到 `widths` 上：
 * - `diff > 0`：优先把各列补回自己的 `min`（按权重），仍有余量再按权重上涨，单列不越过 `max`；
 * - `diff < 0`：从最宽的列（且高于下限的）开始逐像素回收，尽量不让任何一列掉到下限以下。
 */
function rebalance(widths: number[], specs: readonly FlexSpec<string>[], budget: number): void {
  let diff = budget - widths.reduce((sum, width) => sum + width, 0)
  // 逐像素补齐/回收：单轮只动 1px，上限按差额再留余量（差额最多几千像素，远低于此值）。
  let guard = Math.abs(diff) + 64
  while (diff !== 0 && guard > 0) {
    guard -= 1

    if (diff > 0) {
      const open = specs
        .map((_spec, index) => index)
        .filter((index) => widths[index] < specs[index].min)
      if (open.length > 0) {
        const index = open.reduce((best, cur) => (specs[cur].weight > specs[best].weight ? cur : best), open[0])
        widths[index] += 1
        diff -= 1
        continue
      }
      const roomy = specs
        .map((_spec, index) => index)
        .filter((index) => widths[index] < specs[index].max)
      if (roomy.length === 0) break
      const index = roomy.reduce((best, cur) => (specs[cur].weight > specs[best].weight ? cur : best), roomy[0])
      widths[index] += 1
      diff -= 1
      continue
    }

    // diff < 0：找最宽且仍高于下限的列回收
    const shrinkable = specs
      .map((_spec, index) => index)
      .filter((index) => widths[index] > FLEX_FLOOR)
    if (shrinkable.length === 0) break
    const index = shrinkable.reduce((best, cur) => (widths[cur] > widths[best] ? cur : best), shrinkable[0])
    widths[index] -= 1
    diff += 1
  }
}

/**
 * 在 `[min, max]` 内按权重分配 `budget`：先给到各列 min，再按权重逐轮上涨直到预算用尽
 * 或全部封顶。
 */
function distribute(budget: number, specs: readonly FlexSpec<string>[]): number[] {
  const widths = specs.map((spec) => spec.min)
  let extra = budget - widths.reduce((sum, width) => sum + width, 0)
  if (extra <= 0) {
    rebalance(widths, specs, budget)
    return widths
  }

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

  rebalance(widths, specs, budget)
  return widths
}

/** 预算连各列 min 都放不下时：按 min 等比压缩，下限 `FLEX_FLOOR`。 */
function shrinkToBudget(budget: number, specs: readonly FlexSpec<string>[]): number[] {
  const minSum = specs.reduce((sum, spec) => sum + spec.min, 0) || 1
  const ratio = Math.min(1, budget / minSum)
  const widths = specs.map((spec) => Math.max(FLEX_FLOOR, Math.floor(spec.min * ratio)))
  rebalance(widths, specs, budget)
  return widths
}

/**
 * 计算一张表的全部列宽，结果之和**恰好等于** `total`（放得下时），表格不留白。
 *
 * @param total 表格可用宽度（容器实测宽度）
 * @param fixed 短列：`COL_BASE.xxx * k`，任何内容、任何表下都只随容器宽度变化
 * @param flex  文本列：吸收短列之外的剩余宽度，按 `weight` 分配
 */
export function layoutColumns(
  total: number,
  fixed: readonly FixedSpec<string>[],
  flex: readonly FlexSpec<string>[],
): Record<string, number> {
  const width = Math.round(total > 0 ? total : REF_WIDTH)
  const scale = columnScale(width)

  const result: Record<string, number> = {}
  let fixedSum = 0
  for (const spec of fixed) {
    const columnWidth = Math.round(spec.width * scale)
    result[spec.key] = columnWidth
    fixedSum += columnWidth
  }

  // 没有文本列的极端表：整表都是短列，余量（或缺口）按基准比例摊回去，仍然保证平铺
  if (flex.length === 0) {
    const gap = width - fixedSum
    if (gap > 0 && fixed.length > 0) {
      const baseSum = fixed.reduce((sum, spec) => sum + spec.width, 0) || 1
      let distributed = 0
      fixed.forEach((spec) => {
        const give = Math.floor((gap * spec.width) / baseSum)
        if (give > 0) {
          result[spec.key] += give
          distributed += give
        }
      })
      const rest = gap - distributed
      if (rest !== 0) {
        const target = [...fixed].sort((a, b) => b.width - a.width)[0]
        result[target.key] += rest
      }
    }
    return result
  }

  // 短列之外的全部宽度交给文本列；连 min 都放不下时等比压缩（不再硬顶 min 撑出滚动条）
  const remaining = width - fixedSum
  const minFlexSum = flex.reduce((sum, spec) => sum + spec.min, 0)

  // 列数充足的表才启用占比上限；列数极少的表（如黄金集待复核只有 4 列）需要主力列兜住整表
  const capped = fixed.length >= ABSORB_MIN_FIXED_COLUMNS
  const specs = flex.map((spec) => (capped ? spec : { ...spec, max: Math.max(spec.max, width) }))

  const flexWidths =
    remaining >= minFlexSum ? distribute(remaining, specs) : shrinkToBudget(remaining, specs)

  flex.forEach((spec, index) => {
    result[spec.key] = flexWidths[index]
  })

  // 取整残差（最多几像素）：补给权重最大的文本列，保证总和严格等于容器宽度。
  // 负残差只会出现在「连下限都放不下」的极端窄屏（此时允许横向滚动），不再回吃文本列。
  const leftover = width - fixedSum - flexWidths.reduce((sum, columnWidth) => sum + columnWidth, 0)
  if (leftover > 0) {
    const target = [...flex].sort((a, b) => b.weight - a.weight)[0]
    result[target.key] += leftover
  }

  return result
}
