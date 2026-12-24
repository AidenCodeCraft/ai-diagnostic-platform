export interface DiffPart {
  text: string
  changed: boolean
}

function tokenize(text: string): string[] {
  return text.match(/\s+|[\u4e00-\u9fff]|[A-Za-z0-9_.-]+|[^\s]/g) || []
}

function prefixSuffixDiff(expected: string, actual: string): { expected: DiffPart[]; actual: DiffPart[] } {
  const a = expected
  const b = actual
  let start = 0
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1
  let endA = a.length
  let endB = b.length
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA -= 1
    endB -= 1
  }
  const build = (text: string, end: number): DiffPart[] => {
    const parts: DiffPart[] = []
    if (start > 0) parts.push({ text: text.slice(0, start), changed: false })
    if (end > start) parts.push({ text: text.slice(start, end), changed: true })
    if (end < text.length) parts.push({ text: text.slice(end), changed: false })
    return parts.filter(part => part.text.length > 0)
  }
  return { expected: build(a, endA), actual: build(b, endB) }
}

/**
 * 轻量词元级 LCS 差异：只用于展示标准答案和实际回答的差异，
 * 长文本退化为公共前后缀，不把用户/模型内容写成 HTML。
 */
export function diffText(expected: string, actual: string): { expected: DiffPart[]; actual: DiffPart[] } {
  const a = expected || ''
  const b = actual || ''
  if (!a || !b) {
    return {
      expected: a ? [{ text: a, changed: true }] : [],
      actual: b ? [{ text: b, changed: true }] : [],
    }
  }
  const ta = tokenize(a)
  const tb = tokenize(b)
  // 超过约 640 个 token 时不分配大 DP 表，保证详情侧栏不被超长回答卡死。
  if (ta.length > 640 || tb.length > 640) return prefixSuffixDiff(a, b)

  const rows = ta.length + 1
  const cols = tb.length + 1
  const dp = new Uint16Array(rows * cols)
  for (let i = ta.length - 1; i >= 0; i -= 1) {
    for (let j = tb.length - 1; j >= 0; j -= 1) {
      dp[i * cols + j] = ta[i] === tb[j]
        ? dp[(i + 1) * cols + j + 1] + 1
        : Math.max(dp[(i + 1) * cols + j], dp[i * cols + j + 1])
    }
  }
  const ra: Array<{ text: string; changed: boolean }> = []
  const rb: Array<{ text: string; changed: boolean }> = []
  let i = 0
  let j = 0
  while (i < ta.length || j < tb.length) {
    if (i < ta.length && j < tb.length && ta[i] === tb[j]) {
      ra.push({ text: ta[i], changed: false })
      rb.push({ text: tb[j], changed: false })
      i += 1
      j += 1
    } else if (j >= tb.length || (i < ta.length && dp[(i + 1) * cols + j] >= dp[i * cols + j + 1])) {
      ra.push({ text: ta[i], changed: true })
      i += 1
    } else {
      rb.push({ text: tb[j], changed: true })
      j += 1
    }
  }
  const merge = (parts: Array<{ text: string; changed: boolean }>): DiffPart[] => {
    const out: DiffPart[] = []
    for (const part of parts) {
      const last = out[out.length - 1]
      if (last && last.changed === part.changed) last.text += part.text
      else out.push({ ...part })
    }
    return out
  }
  return { expected: merge(ra), actual: merge(rb) }
}
