/**
 * 面向用户/管理界面的模型目录过滤：Mock（以及 Demo 演示）模型只允许用于后端内部测试，
 * 不得出现在公开模型选择、供应商配置或运营统计中。
 * 仅用于模型/供应商条目，不用于用户名、会话标题等业务数据。
 */
export interface PublicModelCandidate {
  value?: unknown
  model?: unknown
  provider?: unknown
  provider_label?: unknown
  label?: unknown
  is_mock?: unknown
}

const MOCK_MODEL_NAME = /mock|^demo(?:[-_/.:]|$)/i
const MOCK_MODEL_LABEL = /mock|demo|演示模式|演示模型/i

export function isMockModelValue(value: unknown): boolean {
  return typeof value === 'string' && MOCK_MODEL_NAME.test(value.trim())
}

export function isHiddenMockModel(candidate: PublicModelCandidate | null | undefined): boolean {
  if (!candidate || typeof candidate !== 'object') return false
  if (candidate.is_mock === true) return true
  if (isMockModelValue(candidate.value) || isMockModelValue(candidate.model)) return true
  if (isMockModelValue(candidate.provider)) return true
  return (typeof candidate.label === 'string' && MOCK_MODEL_LABEL.test(candidate.label))
    || (typeof candidate.provider_label === 'string' && MOCK_MODEL_LABEL.test(candidate.provider_label))
}

/** 过滤掉 Mock 演示模型，保留其余条目与顺序。 */
export function filterPublicModels<T extends PublicModelCandidate>(items: T[] | null | undefined): T[] {
  return Array.isArray(items) ? items.filter(item => !isHiddenMockModel(item)) : []
}

/** 过滤掉 Mock 供应商，并同步过滤供应商下的 Mock 建议模型。 */
export function filterPublicProviders<T extends { value?: unknown; label?: unknown; models?: PublicModelCandidate[] }>(
  items: T[] | null | undefined,
): T[] {
  if (!Array.isArray(items)) return []
  return items
    .filter(item => !isHiddenMockModel({ value: item.value, label: item.label }))
    .map(item => ({ ...item, models: filterPublicModels(item.models) }))
}
