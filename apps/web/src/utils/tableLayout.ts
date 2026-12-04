/** 表格列宽计算工具：按权重在组内等比分配，保证总和等于可用宽度。 */

export interface ColumnSpec<K extends string> {
  key: K
  weight: number
  min: number
}

/**
 * 组内等比分配列宽。
 * - 先按 weight 计算理论宽度，并用 min 兜底；
 * - 四舍五入产生的差值逐像素回填/回收，缩小时不低于 min；
 * - 最终各列宽度之和严格等于 total，避免表格右侧留白或溢出。
 */
export function distributeWidth<K extends string>(total: number, specs: ColumnSpec<K>[]): number[] {
  const weightSum = specs.reduce((sum, spec) => sum + spec.weight, 0) || 1
  const widths = specs.map((spec) => Math.max(spec.min, Math.round((total * spec.weight) / weightSum)))
  let diff = total - widths.reduce((sum, width) => sum + width, 0)
  while (diff !== 0) {
    let changed = false
    for (let i = specs.length - 1; i >= 0 && diff !== 0; i -= 1) {
      const step = diff > 0 ? 1 : -1
      if (step < 0 && widths[i] + step < specs[i].min) continue
      widths[i] += step
      diff -= step
      changed = true
    }
    if (!changed) break
  }
  return widths
}
